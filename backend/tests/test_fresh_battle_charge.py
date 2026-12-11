"""Offline source-clock ordering at fresh gameplay entry boundaries."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from battle_charge import SOURCE_CHARGE_TYPES, source_charge_state, initialize_battle_charge_costs
from game_workflows import PvpFlow, WorkflowPrecondition, WorkflowFailure
from assistant_permanent_combat import run_colosseum, run_totalwar, run_roguelike_battle, _roguelike
from assistant_event_combat import CombatAdapter


IDLE=pb.BattleVerifyStateResponse(state=3)
ALL8=list(SOURCE_CHARGE_TYPES)


def costs(*rows):
    return pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=k,item_count=n),last_charge_time=t)
                                                    for k,n,t in rows])


class BaselineReached(RuntimeError):pass


class FreshBattleChargeTests(unittest.TestCase):
    def test_exact_original_request_with_unlocked_subset_and_empty_callback(self):
        calls=[]
        def read(name,**params):
            calls.append((name,params))
            return IDLE if name=='BattleVerifyState'else costs((15,2,123),(21,0,456))
        value=initialize_battle_charge_costs(read)
        self.assertEqual(calls,[('BattleVerifyState',{}),('ChargeCostInfo',dict(element_type=ALL8))])
        self.assertEqual(source_charge_state(value),{15:(2,123),21:(0,456)})
        self.assertNotIn(30,source_charge_state(value))
        self.assertEqual(source_charge_state(pb.ChargeCostInfoResponse()),{})

    def test_source_callback_accepts_extra_type_and_last_initialize_wins(self):
        self.assertEqual(source_charge_state(costs((52,3,100),(15,2,100),(15,1,200))),
                         {52:(3,100),15:(1,200)})

    def test_local_malformed_state_stops_and_never_authorizes_a_payment(self):
        for value in (None,Mock(),costs((15,-1,0)),costs((15,1,-1)),
                      pb.ChargeCostInfoResponse(cost_time_info=[pb.CostTimeDBInfo()])):
            with self.subTest(value=type(value).__name__),self.assertRaises(WorkflowPrecondition):
                source_charge_state(value)

    def test_active_battle_does_not_initialize_or_login(self):
        read=Mock(return_value=pb.BattleVerifyStateResponse(state=1))
        with self.assertRaises(WorkflowPrecondition):initialize_battle_charge_costs(read)
        self.assertEqual([c.args[0]for c in read.call_args_list],['BattleVerifyState'])
        api=Mock();api.battle.battle_verify_state.return_value=pb.BattleVerifyStateResponse(state=1)
        with self.assertRaises(WorkflowFailure):PvpFlow(api).run(1,Mock(),persistent_tickets=1)
        api.call.assert_not_called();api.client.arena_refresh_wallet.assert_not_called()

    def test_pvp_all8_precedes_wallet_and_eligibility_without_missing_as_zero(self):
        calls=[];api=Mock();api.client=NS()
        api.battle.battle_verify_state.side_effect=lambda:calls.append('idle')or IDLE
        api.call.side_effect=lambda name,**params:calls.append((name,params))or costs((15,0,100))
        api.client.arena_refresh_wallet=lambda phase:calls.append('wallet')or pb.UserDBInfo(pvp_ticket_stack=0)
        api.pvp.pvp_battle_user_info.side_effect=lambda:calls.append('user')or pb.PvpBattleUserInfoResponse(engine_type=1)
        with self.assertRaises(WorkflowPrecondition):PvpFlow(api).run(1,Mock(),persistent_tickets=1)
        self.assertEqual(calls,['idle',('ChargeCostInfo',dict(element_type=ALL8)),'wallet','user'])
        api.pvp.pvp_battle_matching.assert_not_called()

    def test_omitted_pvp_payment_type_remains_unknown_and_cannot_match(self):
        api=Mock();api.client=NS()
        api.battle.battle_verify_state.return_value=IDLE
        api.call.return_value=costs((21,0,100))
        api.pvp.pvp_battle_user_info.return_value=pb.PvpBattleUserInfoResponse(engine_type=1)
        with self.assertRaises(WorkflowPrecondition)as stopped:PvpFlow(api).run(1,Mock())
        self.assertEqual(stopped.exception.eligibility['missing_state'],['ChargeCostInfo.type15'])
        api.pvp.pvp_battle_matching.assert_not_called()

    def boundary(self,operation,first_snapshot):
        calls=[];service=Mock()
        service.api.client=NS(directory=None);service.stopped.return_value=False
        service.tables.rows.return_value={0:NS(VP_Min=0)}
        def read(name,**params):
            calls.append((name,params))
            if name=='BattleVerifyState':return IDLE
            if name=='ChargeCostInfo':
                if params.get('element_type')==ALL8:return pb.ChargeCostInfoResponse()
                raise BaselineReached()
            if name==first_snapshot:raise BaselineReached()
            raise AssertionError(name)
        service.read.side_effect=read
        with tempfile.TemporaryDirectory()as directory:
            service.api.client.directory=Path(directory)
            with self.assertRaises(BaselineReached):operation(service)
        service.mutation.assert_not_called()
        self.assertEqual(calls[:2],[('BattleVerifyState',{}),('ChargeCostInfo',dict(element_type=ALL8))])
        return calls

    def test_golden_keeps_its_separate_52_gate_after_global_initialize(self):
        calls=self.boundary(lambda s:run_colosseum(s,dict(count=1)),'ColosseumUserInfo')
        self.assertEqual(calls[2],('ChargeCostInfo',dict(element_type=[52])))

    def test_totalwar_initializes_before_pack_and_native_input_capture(self):
        calls=self.boundary(lambda s:run_totalwar(s,{}),'PackInfo')
        self.assertEqual(calls[2],('PackInfo',{}))

    def test_rogue_new_run_and_quick_initialize_before_info(self):
        for name in('roguelike_enter','roguelike_quick'):
            with self.subTest(name=name):
                calls=self.boundary(lambda s:_roguelike(s,name,dict(level=1)),'EvilCastleRogueLikeInfo')
                self.assertEqual(calls[2],('EvilCastleRogueLikeInfo',{}))

    def test_rogue_room_battle_initializes_before_room_input(self):
        calls=self.boundary(lambda s:run_roguelike_battle(s,{}),'EvilCastleRogueLikeInfo')
        self.assertEqual(calls[2],('EvilCastleRogueLikeInfo',{}))

    def test_rogue_non_entry_choice_preserves_callback_order_without_initialize(self):
        service=Mock();service.read.side_effect=BaselineReached()
        with self.assertRaises(BaselineReached):_roguelike(service,'roguelike_select',dict(type=1,id=1))
        self.assertEqual([c.args[0]for c in service.read.call_args_list],['EvilCastleRogueLikeInfo'])

    def test_event_hunt_practice_and_sweep_initialize_before_live_snapshots(self):
        for name,practice in(('event_battle',False),('monster_hunt',False),('monster_hunt',True),('event_sweep',False)):
            with self.subTest(name=name,practice=practice),patch('assistant_event_combat.validate_host'):
                calls=self.boundary(lambda s:CombatAdapter(s).run(name,dict(practice=practice)),'EventScheduleInfo')
                self.assertEqual(calls[2],('EventScheduleInfo',{}))


if __name__=='__main__':unittest.main()
