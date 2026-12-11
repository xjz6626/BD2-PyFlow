"""Original all-eight clock initialization; synthetic transport and no HTTP."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_permanent_combat import (FIELD_CHARGE_TYPES,field_charge_state,
    initialize_field_charge_costs,run_field_battle,run_quest_battle)
from assistant_exploration import run_exploration,JOURNAL
from battle_engine.permanent import FieldPlan
from game_catalog import NameCatalog
from game_workflows import WorkflowPrecondition
from test_exploration_stacked_rice import StackedHuntService
from test_exploration_manual import parameters


def clocks(**counts):
    return pb.ChargeCostInfoResponse(cost_time_info=[dict(last_charge_time=100,
        cost_item_info=dict(type=kind,item_count=counts.get(str(kind),0)))for kind in FIELD_CHARGE_TYPES])


class FieldChargeInitializationTests(unittest.TestCase):
    def setUp(self):
        guard=patch('socket.socket',side_effect=AssertionError('No HTTP in clock tests'))
        guard.start();self.addCleanup(guard.stop)

    def test_original_list_and_idle_initialization_request_are_exact(self):
        self.assertEqual(FIELD_CHARGE_TYPES,(15,21,30,32,35,41,55,71))
        response=clocks();service=NS(read=Mock(side_effect=[pb.BattleVerifyStateResponse(state=3),response]))
        self.assertIs(initialize_field_charge_costs(service),response)
        self.assertEqual([(c.args,c.kwargs)for c in service.read.call_args_list],[(('BattleVerifyState',),{}),
            (('ChargeCostInfo',),dict(element_type=list(FIELD_CHARGE_TYPES)))])

    def test_source_callback_can_omit_locked_resources_without_inventing_zero(self):
        value=pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=21,item_count=4))])
        self.assertEqual(field_charge_state(value),{21:(4,0)})
        self.assertEqual(field_charge_state(pb.ChargeCostInfoResponse()),{})

    def test_source_callback_retains_extra_types_and_last_returned_duplicate(self):
        value=pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=21,item_count=1)),
            dict(cost_item_info=dict(type=23,item_count=9)),dict(cost_item_info=dict(type=21,item_count=2))])
        self.assertEqual(field_charge_state(value),{21:(2,0),23:(9,0)})

    def test_negative_or_untyped_clock_is_rejected_by_local_integrity_gate(self):
        cases=[pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=21,item_count=-1))]),
            pb.ChargeCostInfoResponse(cost_time_info=[dict(last_charge_time=-1,cost_item_info=dict(type=21))]),
            pb.ChargeCostInfoResponse(cost_time_info=[dict()]),pb.ServerNowTimeResponse()]
        for value in cases:
            with self.subTest(value=str(value)),self.assertRaises(WorkflowPrecondition):field_charge_state(value)

    def test_active_original_battle_prevents_clock_initialization(self):
        service=NS(read=Mock(return_value=pb.BattleVerifyStateResponse(state=1,blue_char_info=[pb.BattleCharDBInfo()])))
        with self.assertRaises(WorkflowPrecondition):initialize_field_charge_costs(service)
        service.read.assert_called_once_with('BattleVerifyState')

    def run_field(self,current,baseline):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);directory=Path(temp.name)
        seen=[];before=pb.TodayQuestInfoResponse();driver=NS(action=dict(death_events=[],state={}))
        def read(route,**params):
            seen.append(route)
            if route=='BattleVerifyState':return pb.BattleVerifyStateResponse(state=3)
            if route=='ChargeCostInfo':
                self.assertEqual(params,dict(element_type=list(FIELD_CHARGE_TYPES)));return current
            if route=='TodayQuestInfo':return before
            if route=='DeckCostumeSettingInfo':return pb.DeckCostumeSettingInfoResponse()
            raise AssertionError(route)
        service=NS(api=NS(client=NS(directory=directory,state_context={})),tables=NS(),read=read,
            stopped=lambda:False,begin=lambda:None,export=lambda x:x,verified=lambda n,v,c:v)
        messages={name:getattr(pb,name+'Response')()for name in('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo')}
        def native(*args):seen.append('NativeFieldDriver');return driver
        flow=NS(run=Mock(side_effect=lambda check:seen.append('fresh-flow')or dict(postcheck=dict(checks=dict(observed=True)))))
        with patch('routine_design.PackDesign',return_value=NS(rows=lambda n:{204:NS()})),\
            patch('assistant_permanent_combat._field_pack_context',return_value={}),\
            patch('assistant_permanent_combat.selected_queues',return_value=[]),\
            patch('assistant_permanent_combat.field_runtime',return_value={}),\
            patch('assistant_permanent_combat.NativeFieldDriver',side_effect=native)as launch,\
            patch('assistant_permanent_combat.EventCombatFlow',return_value=flow):
            try:result=run_field_battle(service,FieldPlan(5,204,1,0,204),lambda x:None,
                messages=messages,teams=[NS()],charge_baseline=baseline)
            except WorkflowPrecondition:return dict(stopped=True,seen=seen,launched=launch.called,directory=directory)
        return dict(stopped=False,seen=seen,launched=launch.called,directory=directory,result=result)

    def test_fresh_field_initializes_before_native_and_records_same_frozen_baseline(self):
        result=self.run_field(clocks(),clocks());self.assertFalse(result['stopped'])
        self.assertLess(result['seen'].index('ChargeCostInfo'),result['seen'].index('NativeFieldDriver'))
        saved=json.loads((result['directory']/'permanent-field-context.private.json').read_text('utf8'))
        self.assertEqual(saved['charge_initialized'],saved['charge_baseline'])

    def test_any_reset_changed_balance_or_timestamp_stops_before_enter(self):
        for kind in (21,30):
            with self.subTest(kind=kind):
                changed=clocks(**{str(kind):1});result=self.run_field(changed,clocks())
                self.assertTrue(result['stopped']);self.assertFalse(result['launched'])
        changed=clocks();changed.cost_time_info[0].last_charge_time+=1
        result=self.run_field(changed,clocks());self.assertTrue(result['stopped']);self.assertFalse(result['launched'])

    def test_field_without_payment_baseline_still_initializes_before_new_flow(self):
        result=self.run_field(clocks(),None);self.assertFalse(result['stopped'])
        self.assertLess(result['seen'].index('ChargeCostInfo'),result['seen'].index('fresh-flow'))

    def test_quest_bridge_preserves_the_explicit_frozen_clock_response(self):
        baseline=clocks()
        with patch('assistant_permanent_combat.run_field_battle',return_value='bridge')as run:
            self.assertEqual(run_quest_battle(NS(),pb.TodayQuestInfoResponse(),NS(),
                encounter=dict(mode=5,pack_id=1,battle_deck=204,group_id=0,monster_id=204),charge_baseline=baseline),'bridge')
        self.assertIs(run.call_args.kwargs['charge_baseline'],baseline)


class ExplorationClockBudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.service=StackedHuntService(self.catalog,Path(temp.name)/'new')
        guard=patch('socket.socket',side_effect=AssertionError('No HTTP in budget tests'))
        guard.start();self.addCleanup(guard.stop)

    def params(self):
        return dict(parameters(self.service),hunting_limit=dict(stage_id=1,allowed_monster_ids=[204,205,206],
            max_battles=3,free_rice_cap=0,stacked_rice_cap=3))

    def test_reset_is_before_current_wallet_and_cannot_expand_zero_free_authorization(self):
        original=self.service.read;reset=[]
        def read(name,**params):
            if name=='ChargeCostInfo'and params['element_type']==list(FIELD_CHARGE_TYPES):
                self.service.rice=5;reset.append(True)
            return original(name,**params)
        self.service.read=read
        result=run_exploration(self.service,self.params())
        self.assertTrue(result['incomplete']);self.assertTrue(reset)
        self.assertEqual(self.service.battle_calls,0);self.assertEqual(self.service.stacked,3)
        rows=self.service.api.client.rows;all8=next(i for i,r in enumerate(rows)if r['path']=='/ChargeCostInfo')
        login=next(i for i,r in enumerate(rows)if r['path']=='/LoginUser');self.assertLess(all8,login)
        journal=json.loads((self.service.api.client.directory/JOURNAL).read_text('utf8'))
        self.assertEqual(journal['parameters']['hunting_limit']['free_rice_cap'],0)
        self.assertEqual(journal['parameters']['hunting_limit']['stacked_rice_cap'],3)


if __name__=='__main__':unittest.main()
