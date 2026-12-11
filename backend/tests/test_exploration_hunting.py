"""Real pack-1 hunting source, finite prerequisites and shared free rice."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

import protos_pb2 as pb
from assistant_exploration import JOURNAL,run_exploration,resume_quest,_record_rice
from assistant_service import normalize,AssistantCondition
from exploration_rules import World,UnsupportedExploration
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure
from routine_design import SceneCatalog
from test_exploration_battle import HuntService
import test_exploration_battle as battle_fixture
from test_exploration_manual import parameters


class ExplorationHuntingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.s=HuntService(self.catalog,Path(self.temp.name)/'source');self.s.encounters=[204,205]
        self.proofs={};self.boss_appears=True;self.defeat=False
        self.guards=[patch('socket.socket',side_effect=AssertionError('Offline only')),
            patch('assistant_permanent_combat.run_quest_battle',side_effect=self.battle),
            patch('assistant_permanent_recovery.field_terminal_proof',side_effect=lambda d:self.proofs[str(Path(d).resolve())])]
        for guard in self.guards:guard.start();self.addCleanup(guard.stop)
    def battle(self,service,quests,row,*,encounter,charge_baseline=None):
        deck=World(service.tables,row.packId).design.rows('BattleDeckTable')[encounter['battle_deck']]
        service.deaths=[]if self.defeat else[i for i in deck.charId if i>0]
        service.outcome=2 if self.defeat else 1
        result=battle_fixture.ExplorationBattleTests.battle(self,service,quests,row,encounter=encounter,charge_baseline=charge_baseline)
        if not service.encounters and encounter['monster_id']!=206 and self.boss_appears:service.encounters=[206]
        return result
    def response(self):
        return pb.HuntingGroundInfoResponse(hunting_ground_info=dict(pack_id=1,current_id=1,
            monster_info=[dict(monster_id=i,battle_deck=i,active_flag=True)for i in(204,205)]))
    def checkpoint(self,limit,*,marker=True,spent=0):
        root=Path(self.temp.name)
        step=dict(name='daily_explore',status='running')
        budget=dict(free_rice_limit=limit,free_rice_spent=spent)
        if marker:budget['exploration_rice_included']=True
        self.s.daily_checkpoint=dict(steps=[step],budget=budget,_checkpoint_path=str(root/'daily.json'))
        return self.s.daily_checkpoint
    def authorized(self,**changes):
        cap=dict(stage_id=1,allowed_monster_ids=[204,205,206],max_battles=3,free_rice_cap=3);cap.update(changes)
        return dict(parameters(self.s),hunting_limit=cap)
    def test_finite_authorization_is_normalized_without_allowing_duplicate_or_unbounded_values(self):
        params=self.authorized();self.assertEqual(normalize('exploration_quest',params),params)
        for change in(dict(max_battles=True),dict(free_rice_cap=-1),dict(allowed_monster_ids=[204,204,206]),dict(max_battles=4)):
            with self.subTest(change=change),self.assertRaises(AssistantCondition):
                normalize('exploration_quest',self.authorized(**change))
    def test_fresh_hunting_state_cannot_expand_the_caller_authorized_monsters(self):
        params=self.authorized();self.s.encounters=[201,204,205]
        result=run_exploration(self.s,params)
        self.assertTrue(result['incomplete']);self.assertEqual(self.s.battle_calls,0)
        self.assertFalse([p for n,p in self.s.calls if n=='BattleEnter'])
    def test_finite_rice_or_battle_cap_stops_before_the_third_real_encounter(self):
        for field in('max_battles','free_rice_cap'):
            with self.subTest(field=field):
                if field=='free_rice_cap':
                    self.s=HuntService(self.catalog,Path(self.temp.name)/field);self.s.encounters=[204,205]
                result=run_exploration(self.s,self.authorized(**{field:2}))
                self.assertTrue(result['incomplete']);self.assertEqual(self.s.battle_calls,2)
                self.assertEqual([p['monster_id']for n,p in self.s.calls if n=='BattleEnter'],[204,205])
    def test_resume_keeps_original_finite_budget_and_counts_already_settled_prerequisites(self):
        params=self.authorized(max_battles=2,free_rice_cap=2)
        original=self.s.mutation
        def interrupt(name,**values):
            if name=='SaveUserPosition'and self.s.battle_calls==1:self.s.fail_route=name
            return original(name,**values)
        self.s.mutation=interrupt
        with self.assertRaises(WorkflowFailure):run_exploration(self.s,params)
        self.s.fail_after=None;self.assertEqual(self.s.battle_calls,1)
        current=HuntService(self.catalog,Path(self.temp.name)/'finite-resume')
        for field in('position','quests','missions','packs','objects','encounters','rice','deaths','active_hunt_id'):
            setattr(current,field,deepcopy(getattr(self.s,field)))
        case=dict(name='exploration_quest',parameters=params,evidence=str(self.s.api.client.directory),**self.s.api.client.state_context)
        result=resume_quest(current,case)
        self.assertTrue(result['incomplete']);self.assertEqual(current.battle_calls,1)
        self.assertEqual([p['monster_id']for n,p in current.calls if n=='BattleEnter'],[205])
        journal=json.loads((current.api.client.directory/JOURNAL).read_text('utf8'))
        self.assertEqual(journal['parameters']['hunting_limit'],params['hunting_limit'])
    def test_real_current_hunting_records_select_204_then_205_then_only_a_server_boss(self):
        result=run_exploration(self.s,parameters(self.s))
        self.assertFalse(result['incomplete']);self.assertEqual(result['actual_free_rice'],3)
        self.assertEqual([p['monster_id']for n,p in self.s.calls if n=='BattleEnter'],[204,205,206])
        self.assertTrue(all(p['battle_mode']==5 and p['group_id']==0 for n,p in self.s.calls if n=='BattleEnter'))
        self.assertEqual([p['quest_value']for n,p in self.s.calls if n=='QuestUpdate'and p['quest_id']==100042],[[1]])
        journal=json.loads((self.s.api.client.directory/JOURNAL).read_text('utf8'))
        self.assertEqual([b['source']['hunting_plan']['prerequisite']for b in journal['battles']],[True,True,False])
        self.assertEqual([b['hunting_settlement']['spent']for b in journal['battles']],[1,1,1])
        self.assertFalse(any(n=='HuntingGroundEnter'for n,_ in self.s.calls))
    def test_missing_server_boss_stops_without_generating_or_repeating_an_encounter(self):
        self.boss_appears=False
        result=run_exploration(self.s,parameters(self.s))
        self.assertTrue(result['incomplete']);self.assertEqual(result['actual_free_rice'],2)
        self.assertEqual([p['monster_id']for n,p in self.s.calls if n=='BattleEnter'],[204,205])
        self.assertFalse([p for n,p in self.s.calls if n=='QuestUpdate'and p['quest_id']==100042])
    def test_shared_daily_budget_is_enforced_and_counted_for_each_settled_prerequisite(self):
        cp=self.checkpoint(2);result=run_exploration(self.s)
        self.assertTrue(result['incomplete']);self.assertEqual(self.s.battle_calls,2)
        self.assertEqual(cp['budget']['free_rice_spent'],2)
        self.assertEqual(cp['steps'][0]['exploration_rice_spent'],2)
        self.assertEqual(result['actual_free_rice'],2)
        state=json.loads((self.s.api.client.directory/JOURNAL).read_text('utf8'))['battles'][0]
        _record_rice(self.s,state,1)
        self.assertEqual(cp['budget']['free_rice_spent'],2)
    def test_budget_zero_or_legacy_checkpoint_never_spends_rice_or_uses_stacked_rice(self):
        for marker,limit in((True,0),(False,90)):
            with self.subTest(marker=marker):
                self.checkpoint(limit,marker=marker);self.s.calls=[]
                result=run_exploration(self.s)
                self.assertTrue(result['incomplete']);self.assertEqual(self.s.battle_calls,0)
                self.assertTrue(result['skipped']);self.assertFalse(result['partial'])
                self.assertFalse([p for n,p in self.s.calls if n=='QuestAccept'])
                self.assertFalse([p for n,p in self.s.calls if n in('BattleEnter','HuntingGroundEnter')])
    def test_a_real_prerequisite_defeat_is_settled_once_and_never_retried(self):
        self.defeat=True
        result=run_exploration(self.s,parameters(self.s))
        self.assertTrue(result['incomplete']);self.assertEqual(result['actual_free_rice'],1)
        self.assertEqual([p['monster_id']for n,p in self.s.calls if n=='BattleEnter'],[204])
        self.assertEqual([p['battle_result']for n,p in self.s.calls if n=='BattleEnd'],[2])
        self.assertFalse([p for n,p in self.s.calls if n=='QuestUpdate'and p['quest_id']==100042])
    def test_wrong_pack_current_difficulty_group_deck_or_repeated_state_fail_closed(self):
        world=World(self.catalog.tables,1);row=self.catalog.tables.rows('TodayQuestTable')[100042]
        for change in('pack','difficulty','map','group','deck','duplicate','inactive','repeat'):
            response=self.response();source=deepcopy(row)
            if change=='pack':response.hunting_ground_info.pack_id=2
            elif change=='difficulty':response.hunting_ground_info.current_id=2
            elif change=='map':source.mapId=1
            elif change=='group':response.hunting_ground_info.monster_info[0].group_id=1
            elif change=='deck':response.hunting_ground_info.monster_info[0].battle_deck=206
            elif change=='duplicate':response.hunting_ground_info.monster_info.add().CopyFrom(response.hunting_ground_info.monster_info[0])
            elif change=='inactive':
                for monster in response.hunting_ground_info.monster_info:monster.active_flag=False
            with self.subTest(change=change),self.assertRaises((UnsupportedExploration,ValueError)):
                world.hunting_encounter(source,response,10000,excluded=[204]if change=='repeat'else[])
    def test_ordinary_monster_info_cannot_synthesize_the_missing_hunting_boss(self):
        world=World(self.catalog.tables,1);row=self.catalog.tables.rows('TodayQuestTable')[100042]
        plan,_,goal=world.hunting_encounter(row,self.response(),10000)
        self.assertEqual(plan['monster_id'],204);self.assertTrue(goal['prerequisite'])
        definition=world.design.rows('FieldMonsterTable')[206]
        self.assertEqual(list(definition.questRange),[0]);self.assertEqual(definition.regenId,0)
        self.assertEqual(SceneCatalog(self.catalog.tables).object(1,13,'monster',206)['scene_object_id'],1601)


if __name__=='__main__':unittest.main()
