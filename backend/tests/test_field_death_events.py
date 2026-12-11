"""Confirmed original death events, source dedup and immutable draw/round proof."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from battle_engine.native_pve import encoded
from battle_engine.permanent import (FieldPlan,NativeFieldDriver,confirmed_deaths,
    verified_death_events,selection_records)


def event(ordinal,turn=1,batch=1,unique=2,char=80060,team=2):
    return dict(ordinal=ordinal,turn=turn,batch=batch,unique_index=unique,char=char,team=team)


def snapshot(turn,hp):
    return dict(turn=turn,result=1,teams=dict(
        blue=dict(units=[dict(unique_index=1,char=100,inventory=10,position=0,hp=10)]),
        red=dict(units=[dict(unique_index=2,char=80060,inventory=0,position=0,hp=hp)])))


def remote(value):
    return pb.BattleVerifyStateResponse(state=3,team_type=1,**{side+'_char_info':[
        dict(unique_index=u['unique_index'],id=u['char'],inven_index=u['inventory'],grid_index=u['position'],hp=u['hp'])
        for u in value['teams'][side]['units']]for side in('blue','red')})


class FieldDeathEventsTests(unittest.TestCase):
    def test_real_death_survives_later_revival_and_source_batch_dedup(self):
        events=[event(1),event(2),event(3,batch=2),event(4,batch=2,unique=3),event(5,batch=2,unique=4,team=1)]
        self.assertEqual(confirmed_deaths(events),[80060,80060,80060])
    def test_identity_order_and_future_event_rejected(self):
        for values in([event(2)],[event(1),event(2,batch=0)],[event(1),event(2,char=80061)]):
            with self.subTest(values=values),self.assertRaises(ValueError):confirmed_deaths(values)
    def create(self,root):
        driver=NativeFieldDriver(FieldPlan(4,206,1,1,206),{},root)
        claims={};events=[event(1)]
        for turn,hp in((1,0),(2,5)):
            request=pb.BattleStartRequest(battle_index=206);response=pb.BattleStartResponse(battle_random_seed=-7-turn)
            driver.action=dict(kind='round',turn=turn,request=encoded(request),selection_draws=[49]if turn==1 else[49,80])
            driver.next_round();driver.last_response=response
            driver.action=dict(kind='terminal'if turn==2 else'round',state=snapshot(turn+1,hp),death_event_schema=1,death_events=deepcopy(events))
            driver._save_boundary();self.assertTrue(driver.verify_round_state(remote(driver.action['state'])))
            (root/('combat-request-turn-'+str(turn)+'.private.pb')).write_bytes(request.SerializeToString())
            (root/('combat-received-turn-'+str(turn)+'.private.pb')).write_bytes(response.SerializeToString())
            claims['turn-'+str(turn)]={}
        return driver,claims
    def test_original_dead_then_revived_unit_still_counts_from_immutable_events(self):
        with tempfile.TemporaryDirectory()as temporary:
            root=Path(temporary);driver,claims=self.create(root)
            boundary=json.loads((root/'native-boundary.private.json').read_text('utf8'))
            proof=verified_death_events(root,claims,boundary)
            self.assertEqual(proof['defeated_chars'],[80060]);self.assertEqual(boundary['snapshot']['teams']['red']['units'][0]['hp'],5)
    def test_replay_refuses_changed_original_local_draws(self):
        with tempfile.TemporaryDirectory()as temporary:
            root=Path(temporary);driver,claims=self.create(root)
            driver.action=dict(kind='round',turn=1,request=encoded(pb.BattleStartRequest(battle_index=206)),selection_draws=[50])
            with self.assertRaisesRegex(ValueError,'auto-selection'):driver.next_round()
    def test_rejected_trace_replay_does_not_overwrite_valid_native_boundary(self):
        with tempfile.TemporaryDirectory()as temporary:
            root=Path(temporary);driver,claims=self.create(root)
            boundary=(root/'native-boundary.private.json').read_bytes()
            trace=(root/'permanent-deaths-turn-2.private.json').read_bytes()
            driver.action['state']['teams']['red']['units'][0]['hp']=6
            with self.assertRaisesRegex(ValueError,'trace changed'):driver._save_boundary()
            self.assertEqual((root/'native-boundary.private.json').read_bytes(),boundary)
            self.assertEqual((root/'permanent-deaths-turn-2.private.json').read_bytes(),trace)
    def test_changed_raw_server_hp_or_event_chain_rejected(self):
        with tempfile.TemporaryDirectory()as temporary:
            root=Path(temporary);driver,claims=self.create(root);boundary=json.loads((root/'native-boundary.private.json').read_text('utf8'))
            path=root/'permanent-round-verified-turn-1.private.pb';message=pb.BattleVerifyStateResponse.FromString(path.read_bytes());message.red_char_info[0].hp=9;path.write_bytes(message.SerializeToString())
            with self.assertRaisesRegex(ValueError,'exact verified round'):verified_death_events(root,claims,boundary)
    def test_missing_draw_chain_or_server_round_proof_rejected(self):
        with tempfile.TemporaryDirectory()as temporary:
            root=Path(temporary);driver,claims=self.create(root);boundary=json.loads((root/'native-boundary.private.json').read_text('utf8'))
            (root/'permanent-selection-turn-1.private.json').unlink()
            with self.assertRaises(ValueError):verified_death_events(root,claims,boundary)
    def test_future_death_event_cannot_join_an_earlier_round(self):
        with tempfile.TemporaryDirectory()as temporary:
            driver=NativeFieldDriver(FieldPlan(4,206,1,1,206),{},temporary)
            driver.action=dict(kind='round',turn=1,request=encoded(pb.BattleStartRequest(battle_index=206)),selection_draws=[]);driver.next_round()
            driver.last_response=pb.BattleStartResponse();driver.action=dict(kind='terminal',state=snapshot(2,0),death_event_schema=1,death_events=[event(1,turn=2)])
            with self.assertRaisesRegex(ValueError,'future'):driver._save_boundary()
    def test_non_exploration_modes_do_not_require_new_event_schema(self):
        with tempfile.TemporaryDirectory()as temporary:
            root=Path(temporary);driver=NativeFieldDriver(FieldPlan(16,1,23,0,0),{},root)
            driver.last_request=pb.BattleStartRequest(battle_index=1);driver.last_response=pb.BattleStartResponse()
            driver.action=dict(kind='terminal',state=snapshot(2,0));driver._save_boundary()
            self.assertTrue(driver.verify_round_state(remote(driver.action['state'])))
            self.assertTrue((root/'native-boundary.private.json').is_file());self.assertFalse(list(root.glob('permanent-deaths-*')))


if __name__=='__main__':unittest.main()
