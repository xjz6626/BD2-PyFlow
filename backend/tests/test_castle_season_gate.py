"""Offline content-2 season entry contract from 0600EBAC/0601AA69."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
import assistant_permanent_combat as combat
from game_workflows import WorkflowPrecondition


START=1794800000000
END=START+86400000


def schedules(**changes):
    current=dict(season=21,start_time=START,end_time=END)
    current.update(changes)
    return pb.ScheduleInfoResponse(schedule_info=[dict(content_id=2,current_season=current,
        next_season=dict(season=22,start_time=END+86400000,end_time=END+172800000))])


class CastleSeasonGateTests(unittest.TestCase):
    def service(self,directory,*,now=START,schedule=None):
        service=Mock()
        service.api.client=NS(directory=directory,state_context={})
        before=pb.EvilCastleInfoResponse(season=21,evil_castle_info=[dict(stage_index=1,point=100)])
        values={'BattleVerifyState':pb.BattleVerifyStateResponse(state=3),
            'EvilCastleInfo':before,'ScheduleInfo':schedules() if schedule is None else schedule,
            'ServerNowTime':pb.ServerNowTimeResponse(server_time=now)}
        service.read.side_effect=lambda name,**kwargs:values[name]
        service.tables.get.side_effect=lambda name,ident:NS(id=3003,packType=4) if name=='PackTable' else NS(id=1)
        service.export.side_effect=lambda value:value
        service.verified.side_effect=lambda name,value,checks:value
        service.mutation.return_value=pb.EvilCastleEnterResponse(monster_info=[dict(monster_id=201)])
        return service,values

    def test_inclusive_start_and_exclusive_end_use_server_time(self):
        for now,allowed in ((START-1,False),(START,True),(END-1,True),(END,False),
                            (END+1,False),(END+86400000,False)):
            with self.subTest(now=now),tempfile.TemporaryDirectory() as directory:
                service,_=self.service(directory,now=now)
                if allowed:
                    proof=combat._castle_season_gate(service)
                    self.assertEqual(proof[1].server_time,now)
                else:
                    with self.assertRaises(WorkflowPrecondition):combat._castle_season_gate(service)
                self.assertEqual([call.args[0] for call in service.read.call_args_list],
                                 ['ScheduleInfo','ServerNowTime'])
                service.mutation.assert_not_called()

    def test_unavailable_or_ambiguous_current_never_uses_next(self):
        missing=pb.ScheduleInfoResponse(schedule_info=[dict(content_id=2,
            next_season=dict(season=22,start_time=START,end_time=END))])
        duplicate=schedules();duplicate.schedule_info.add().CopyFrom(duplicate.schedule_info[0])
        for schedule in (pb.ScheduleInfoResponse(),missing,duplicate,
                         schedules(season=-1),schedules(start_time=0),
                         schedules(start_time=86400000),schedules(end_time=START),
                         schedules(start_time=END,end_time=START),object()):
            with self.subTest(schedule=type(schedule).__name__),tempfile.TemporaryDirectory() as directory:
                service,_=self.service(directory,schedule=schedule)
                with self.assertRaises(WorkflowPrecondition):combat._castle_season_gate(service)
                service.mutation.assert_not_called()

    def test_missing_server_clock_has_no_local_time_fallback(self):
        for clock in (pb.ServerNowTimeResponse(),pb.ServerNowTimeResponse(server_time=-1),object()):
            with self.subTest(clock=clock),tempfile.TemporaryDirectory() as directory:
                service,values=self.service(directory)
                values['ServerNowTime']=clock
                with patch.object(combat.time,'time',side_effect=AssertionError('local clock used')):
                    with self.assertRaises(WorkflowPrecondition):combat._castle_season_gate(service)

    def test_error_and_return_flags_do_not_invent_a_client_state_rule(self):
        with tempfile.TemporaryDirectory() as directory:
            service,_=self.service(directory,schedule=schedules(error_flag=True,return_flag=True))
            self.assertEqual(combat._castle_season_gate(service)[0].schedule_info[0].content_id,2)

    def test_closed_season_rejects_before_ledger_or_field_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            service,_=self.service(directory,now=END)
            with patch.object(combat,'ModeLedger') as ledger,patch.object(combat,'validate_field_host') as native:
                with self.assertRaisesRegex(WorkflowPrecondition,'开放赛季'):
                    combat._castle(service,'castle_battle',dict(pack_id=3003,stage_index=1))
                ledger.assert_not_called();native.assert_not_called()
            service.mutation.assert_not_called()
            self.assertEqual(list(Path(directory).iterdir()),[])

    def test_open_previously_completed_floor_keeps_original_non_retry_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            service,_=self.service(directory)
            with patch.object(combat,'validate_field_host'),patch.object(combat,'_field_pack_context'),\
                    patch.object(combat,'continue_castle',return_value='continued') as continued:
                self.assertEqual(combat._castle(service,'castle_battle',dict(pack_id=3003,stage_index=1)),
                                 'continued')
                continued.assert_called_once()
            service.mutation.assert_called_once()
            request=service.mutation.call_args.kwargs['request']
            self.assertEqual(service.mutation.call_args.args[0],'EvilCastleEnter')
            self.assertEqual((request.pack_id,request.stage_index,request.is_retry),(3003,1,False))
            saved=Path(directory)/'permanent-observed-castle-server-time.private.pb'
            self.assertEqual(pb.ServerNowTimeResponse.FromString(saved.read_bytes()).server_time,START)
            self.assertTrue((Path(directory)/'permanent-observed-castle-schedules.private.pb').is_file())

    def test_floor_reward_has_no_schedule_or_clock_dependency(self):
        with tempfile.TemporaryDirectory() as directory:
            service,values=self.service(directory,now=END,schedule=pb.ScheduleInfoResponse())
            after=pb.EvilCastleInfoResponse(evil_castle_info=[dict(stage_index=1,point=100,is_rewarded=True)])
            original_read=service.read.side_effect
            def read(name,**kwargs):
                if name=='EvilCastleInfo' and service.mutation.called:return after
                if name in ('ScheduleInfo','ServerNowTime'):raise AssertionError('reward gated on schedule')
                return original_read(name,**kwargs)
            service.read.side_effect=read
            service.mutation.return_value=pb.EvilCastleStageClearRewardResponse()
            combat._castle(service,'castle_reward',dict(pack_id=3003,stage_index=1))
            self.assertEqual(service.mutation.call_args.args[0],'EvilCastleStageClearReward')

    def test_all_three_other_towers_return_before_castle_schedule_gate(self):
        for mode in (16,19,20):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as directory:
                service,_=self.service(directory,now=END)
                service.tables.rows.return_value={3003:NS(id=3003,packType=4)}
                service.tables.get.side_effect=lambda name,ident:NS(id=1,battleDeckId=90001)
                def read(name,**kwargs):
                    if name=='BattleVerifyState':return pb.BattleVerifyStateResponse(state=3)
                    if name=='EvilCastleTowerInfo':return pb.EvilCastleTowerInfoResponse()
                    raise AssertionError('non-tower read: '+name)
                service.read.side_effect=read
                with patch.object(combat,'run_field_battle',return_value='tower') as run,\
                        patch.object(combat,'_castle_season_gate') as gate:
                    self.assertEqual(combat._castle(service,'tower_battle',dict(mode=mode,stage_index=1)),'tower')
                    gate.assert_not_called()
                    self.assertEqual(run.call_args.args[1].mode,mode)
                service.mutation.assert_not_called()


if __name__=='__main__':unittest.main()
