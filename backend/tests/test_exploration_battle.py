"""Offline explorer/field integration; the separate worker tests prove HP/RNG."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from test_exploration_workflow import Service
import protos_pb2 as pb
from assistant_exploration import (JOURNAL,run_exploration,reconcile_exploration,
    exploration_battle_case,reconcile_exploration_battle,resume_exploration_battle,resolve_exploration_battle_step)
from battle_engine.native_pve import encoded
from event_combat import CombatJournal
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure


class HuntService(Service):
    def __init__(self,catalog,directory):
        super().__init__(catalog,directory,board=100041)
        self.api.client.save=lambda:(self.api.client.directory/'ledger.private.json').write_text(json.dumps(self.api.client.rows),encoding='utf8')
        self.hunt_fail=False;self.fake_battle_fail=False;self.battle_calls=0;self.deaths=[80060];self.natural=False
        self.encounters=[206];self.rice=90;self.active_hunt_id=None
    def record(self,name,params,response):
        result=super().record(name,params,response)
        if name=='BattleEnter':self.active_hunt_id=params.get('monster_id')
        if name=='BattleEnd':
            self.rice-=1
            ident=self.active_hunt_id or(next(iter(self.encounters),None))
            if response.battle_result==1 and ident in self.encounters:self.encounters.remove(ident)
            self.active_hunt_id=None
        return result
    def read(self,name,**params):
        if name=='BattleVerifyState':
            self.calls.append((name,params));return self.record(name,params,pb.BattleVerifyStateResponse(state=3))
        if name=='SupporterBattleInfo':
            self.calls.append((name,params));return self.record(name,params,pb.SupporterBattleInfoResponse())
        if name=='MonsterInfo':
            self.calls.append((name,params))
            return self.record(name,params,pb.MonsterInfoResponse())
        if name=='HuntingGroundInfo':
            self.calls.append((name,params))
            return self.record(name,params,pb.HuntingGroundInfoResponse(hunting_ground_info=dict(pack_id=1,current_id=1,
                monster_info=[dict(monster_id=i,battle_deck=i,active_flag=True,life_end_time=-32400000)for i in self.encounters])))
        if name=='ChargeCostInfo':
            self.calls.append((name,params))
            return self.record(name,params,pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=kind,item_count=self.rice if kind==21 else 0))for kind in params['element_type']]))
        return super().read(name,**params)
    def mutation(self,name,**params):
        result=super().mutation(name,**params)
        if self.hunt_fail and name=='QuestUpdate'and params['quest_id']==100042:self.fail_after=self.writes
        return result


class ExplorationBattleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.s=HuntService(self.catalog,Path(self.temp.name)/'original')
        self.proofs={}
        self.patch=patch('assistant_permanent_combat.run_quest_battle',side_effect=self.battle);self.patch.start();self.addCleanup(self.patch.stop)
        self.proof_patch=patch('assistant_permanent_recovery.field_terminal_proof',side_effect=lambda directory:self.proofs[str(Path(directory).resolve())]);self.proof_patch.start();self.addCleanup(self.proof_patch.stop)
    def battle(self,service,quests,row,*,encounter,charge_baseline=None):
        from assistant_permanent_combat import initialize_field_charge_costs,field_charge_state
        initialized=initialize_field_charge_costs(service)
        if charge_baseline is not None:self.assertEqual(field_charge_state(initialized),field_charge_state(charge_baseline))
        service.battle_calls+=1;root=service.api.client.directory
        outcome=getattr(service,'outcome',1)
        plan={'mode':4,'stage_index':0,**encounter}
        before=service.read('TodayQuestInfo')
        (root/'permanent-field-context.private.json').write_text(json.dumps(dict(plan=plan,context=service.api.client.state_context,before=encoded(before),
            charge_initialized=encoded(initialized),charge_baseline=encoded(charge_baseline)if charge_baseline is not None else None)),encoding='utf8')
        from battle_engine.permanent import FieldPlan
        journal=CombatJournal(service.api.client,FieldPlan(**plan))
        phases=[('enter','BattleEnter',dict(battle_mode=plan['mode'],battle_deck=encounter['battle_deck'],group_id=encounter['group_id'],monster_id=encounter['monster_id'])),
            ('turn-1','BattleStart',dict(battle_index=encounter['battle_deck'])),('end','BattleEnd',dict(pack_id=row.packId,battle_result=outcome)),('exit','BattleExit',{})]
        for phase,route,params in phases:
            request=getattr(pb,route+'Request')(**params);response=getattr(pb,route+'Response')(**(dict(battle_result=outcome)if route=='BattleEnd'else{}))
            journal.claim(phase,request);service.pending=True;service.writes+=1;service.calls.append((route,params));service.record(route,params,response);journal.receive(phase,response)
            if phase=='enter':journal.read_once('supporter',pb.SupporterBattleInfoResponse,
                lambda:service.read('SupporterBattleInfo',battle_mode=plan['mode']))
            if service.fake_battle_fail and phase=='turn-1':raise WorkflowFailure('offline battle interrupted',reconciliation_required=True)
        self.proofs[str(root.resolve())]=dict(field_plan=plan,defeated_chars=service.deaths,battle_result=outcome)
        if service.natural:
            next(q for q in service.quests.quest_info if q.id==row.id).value+=1
        service.verified('field_battle',{})
        return dict(field_plan=plan,defeated_chars=service.deaths)
    def current(self):
        value=HuntService(self.catalog,Path(self.temp.name)/'recovery')
        for name in('position','quests','missions','packs','objects','encounters','rice','deaths','active_hunt_id'):setattr(value,name,deepcopy(getattr(self.s,name)))
        value.tables=self.s.tables
        return value
    def multiple_targets(self):
        base=self.s.tables;rows=dict(base.rows('TodayQuestTable'));row=deepcopy(rows[100042]);row.conditionCount=2;row.magicValue[:]=[80010];rows[row.id]=row
        class Overlay:
            def __getattr__(self,name):return getattr(base,name)
            def rows(self,name,**params):return rows if name=='TodayQuestTable'else base.rows(name,**params)
        self.s.tables=Overlay();self.s.encounters=[204,205];self.s.deaths=[80010]
    def case(self):return dict(name='daily_explore',evidence=str(self.s.api.client.directory),account='exploration-offline',data_version='current-offline')
    def checkpoint(self):
        from assistant_daily import _save,_digest
        root=self.s.api.client.directory;rows=self.s.api.client.rows;j=json.loads((root/JOURNAL).read_text('utf8'))
        step=dict(name='daily_explore',status='uncertain',ledger_start=0,operation_start=0,result={},exploration_battle=j.get('battle'))
        step.update(result_hash=_digest({}),proof=dict(evidence=str(root),start=0,end=len(rows),ledger_hash=_digest(rows)))
        payments={str(Path(b['evidence']).resolve()):b['hunting_settlement']['spent']for b in j.get('battles',[])if b.get('hunting_settlement')}
        step.update(exploration_rice_battles=payments,exploration_rice_spent=sum(payments.values()))
        cp=dict(schema=2,account='exploration-offline',data_version='current-offline',steps=[step],status='uncertain',
            budget=dict(free_rice_limit=90,free_rice_spent=sum(payments.values()),exploration_rice_included=True),_checkpoint_path=str(root/'daily-checkpoint.private.json'))
        _save(cp);return cp
    def test_real_authored_encounter_full_chain_reports_only_actual_kill(self):
        result=run_exploration(self.s)
        self.assertFalse(result['incomplete']);self.assertEqual(self.s.battle_calls,1)
        update=[p for n,p in self.s.calls if n=='QuestUpdate'and p['quest_id']==100042]
        self.assertEqual([p['quest_value']for p in update],[[1]])
        j=json.loads((self.s.api.client.directory/JOURNAL).read_text('utf8'))
        self.assertIsNone(j['battle']);self.assertEqual(len(j['battles']),1)
        self.assertEqual(j['battles'][0]['encounter'],dict(mode=5,pack_id=1,battle_deck=206,group_id=0,monster_id=206))
    def test_current_catalog_routine_dispatches_full_exploration(self):
        from assistant_routine_tasks import run
        result=run(self.s,'daily_explore',{})
        self.assertFalse(result['incomplete']);self.assertEqual(self.s.battle_calls,1)
    def test_server_natural_kill_progress_is_not_added_twice(self):
        self.s.natural=True;result=run_exploration(self.s)
        self.assertFalse(result['incomplete']);self.assertEqual(self.s.battle_calls,1)
        self.assertFalse([p for n,p in self.s.calls if n=='QuestUpdate'and p['quest_id']==100042])
    def test_multiple_real_encounters_have_separate_children_and_absolute_kill_steps(self):
        self.multiple_targets();result=run_exploration(self.s)
        self.assertFalse(result['incomplete']);self.assertEqual(self.s.battle_calls,2)
        self.assertEqual([p['quest_value']for n,p in self.s.calls if n=='QuestUpdate'and p['quest_id']==100042],[[1],[2]])
        j=json.loads((self.s.api.client.directory/JOURNAL).read_text('utf8'))
        self.assertEqual([s['index']for s in j['battles']],[1,2]);self.assertIsNone(j['battle'])
        self.assertEqual([s['encounter']['monster_id']for s in j['battles']],[204,205])
        self.assertEqual([pb.QuestDBInfo.FromString(__import__('base64').b64decode(s['quest'])).value for s in j['battles']],[0,1])
    def test_second_encounter_cross_directory_recovery_does_not_reopen_first(self):
        self.multiple_targets()
        def interrupted(service,*args,**kwargs):
            service.fake_battle_fail=service.battle_calls==1
            return self.battle(service,*args,**kwargs)
        with patch('assistant_permanent_combat.run_quest_battle',side_effect=interrupted):
            with self.assertRaises(WorkflowFailure):run_exploration(self.s)
        cp=self.checkpoint();current=self.current();state=cp['steps'][0]['exploration_battle'];child=Path(state['evidence'])
        self.assertEqual(state['index'],2);self.assertEqual(state['encounter']['monster_id'],205)
        def resume(service,directory):
            from battle_engine.permanent import FieldPlan
            saved=json.loads((Path(directory)/'permanent-field-context.private.json').read_text('utf8'))
            journal=CombatJournal(service.api.client,FieldPlan(**saved['plan']),directory=directory,restore=True)
            for phase,route,params in(('end','BattleEnd',dict(pack_id=1,battle_result=1)),('exit','BattleExit',{})):
                request=getattr(pb,route+'Request')(**params);response=getattr(pb,route+'Response')(**(dict(battle_result=1)if phase=='end'else{}))
                journal.claim(phase,request);service.writes+=1;service.calls.append((route,params));service.record(route,params,response);journal.receive(phase,response)
            self.proofs[str(Path(directory).resolve())]=dict(field_plan=saved['plan'],defeated_chars=service.deaths,battle_result=1)
        with patch('assistant_permanent_recovery.resume_field',side_effect=resume):
            result=resume_exploration_battle(current,dict(self.case(),name='daily_run'))
        self.assertEqual(result['expected_value'],2);self.assertEqual(result['original_value'],1)
        with patch('game_catalog.NameCatalog',return_value=NS(tables=self.s.tables)):
            resolve_exploration_battle_step(cp,evidence=current.api.client.directory,outcome='completed',result=result)
        current.daily_checkpoint=cp;cp['steps'][0]['status']='running'
        result=run_exploration(current)
        self.assertFalse(result['incomplete']);self.assertEqual(current.battle_calls,0)
        self.assertFalse([p for n,p in current.calls if n in('BattleEnter','BattleStart')])
        self.assertEqual([p['quest_value']for n,p in current.calls if n=='QuestUpdate'and p['quest_id']==100042],[[2]])
    def test_board_remaining_seconds_may_decrease_between_root_child_and_recovery(self):
        original=self.s.read
        def countdown(name,**params):
            if name=='TodayQuestInfo':self.s.quests.today_end_time-=1
            return original(name,**params)
        self.s.read=countdown;self.s.hunt_fail=True
        with self.assertRaises(WorkflowFailure):run_exploration(self.s)
        current=self.current();current.quests.today_end_time-=5
        result=reconcile_exploration(current,self.case());self.assertTrue(result['resolved']);self.assertEqual(current.writes,0)
    def test_zero_matching_kills_keeps_remaining_and_archives_known_result(self):
        self.s.deaths=[80010];result=run_exploration(self.s)
        self.assertTrue(result['incomplete']);self.assertEqual(self.s.battle_calls,1)
        self.assertFalse([p for n,p in self.s.calls if n=='QuestUpdate'and p['quest_id']==100042])
        j=json.loads((self.s.api.client.directory/JOURNAL).read_text('utf8'));self.assertIsNone(j['battle']);self.assertEqual(len(j['battles']),1)
    def test_received_hunt_update_recovers_true_deaths_without_another_battle(self):
        self.s.hunt_fail=True
        with self.assertRaises(WorkflowFailure):run_exploration(self.s)
        current=self.current();result=reconcile_exploration(current,self.case())
        self.assertTrue(result['resolved']);self.assertEqual(current.writes,0);self.assertEqual(current.battle_calls,0)
    def test_hunt_update_forged_absolute_target_rejected(self):
        self.s.hunt_fail=True
        with self.assertRaises(WorkflowFailure):run_exploration(self.s)
        root=self.s.api.client.directory;path=root/JOURNAL;j=json.loads(path.read_text('utf8'))
        j['current']['context']['interaction']['battle']['encounter']['monster_id']=201;path.write_text(json.dumps(j),encoding='utf8')
        with self.assertRaisesRegex(ValueError,'检查点'):reconcile_exploration(self.current(),self.case())
    def test_server_rounded_saved_positions_keep_authored_object_recovery(self):
        original=self.s.mutation
        def rounded(name,**params):
            result=original(name,**params)
            if name=='SaveUserPosition':
                self.s.position['PlayerPosition']={k:round(v,3)for k,v in self.s.position['PlayerPosition'].items()}
            return result
        self.s.mutation=rounded;self.s.hunt_fail=True
        with self.assertRaises(WorkflowFailure):run_exploration(self.s)
        current=self.current();result=reconcile_exploration(current,self.case())
        self.assertTrue(result['resolved']);self.assertEqual(current.writes,0)
    def test_running_battle_has_separate_case_and_cannot_be_ordinary_atomic_recovery(self):
        self.s.fake_battle_fail=True
        with self.assertRaises(WorkflowFailure):run_exploration(self.s)
        case=exploration_battle_case(self.case());self.assertEqual(Path(case['evidence']).name,'exploration-battle-0001')
        with self.assertRaisesRegex(ValueError,'原战斗'):reconcile_exploration(self.current(),self.case())
        with self.assertRaises((KeyError,ValueError)):reconcile_exploration_battle(self.current(),self.case())
    def test_original_hunt_is_not_reported_after_period_or_board_timer_restarts(self):
        self.s.fake_battle_fail=True
        with self.assertRaises(WorkflowFailure):run_exploration(self.s)
        child=Path(exploration_battle_case(self.case())['evidence']);saved=json.loads((child/'permanent-field-context.private.json').read_text('utf8'))
        from battle_engine.permanent import FieldPlan
        journal=CombatJournal(self.s.api.client,FieldPlan(**saved['plan']),directory=child,restore=True)
        # Complete the original isolated offline claims so this test reaches
        # the current-period check, rather than failing on an absent terminal.
        original_dir=self.s.api.client.directory;original_rows=self.s.api.client.rows
        self.s.api.client.directory=child;self.s.api.client.rows=json.loads((child/'ledger.private.json').read_text('utf8'))
        try:
            for phase,route,params in(('end','BattleEnd',dict(pack_id=1,battle_result=1)),('exit','BattleExit',{})):
                request=getattr(pb,route+'Request')(**params);response=getattr(pb,route+'Response')(**(dict(battle_result=1)if phase=='end'else{}))
                journal.claim(phase,request);self.s.record(route,params,response);journal.receive(phase,response)
        finally:self.s.api.client.directory=original_dir;self.s.api.client.rows=original_rows
        self.proofs[str(child.resolve())]=dict(field_plan=saved['plan'],defeated_chars=[80060],battle_result=1)
        for changed in('period','timer'):
            current=self.current()
            if changed=='period':current.missions.weekly_mission_reset_time+=1
            else:current.quests.today_end_time+=1
            with self.subTest(changed=changed),self.assertRaisesRegex(ValueError,'周期已变化'):
                reconcile_exploration_battle(current,self.case())
            self.assertEqual(current.writes,0);self.assertEqual(current.battle_calls,0)
    def test_unknown_sent_phase_is_never_reconciled_or_resent(self):
        self.s.fake_battle_fail=True
        with self.assertRaises(WorkflowFailure):run_exploration(self.s)
        child=Path(exploration_battle_case(self.case())['evidence'])
        (child/'combat-received-turn-1.private.pb').unlink()
        current=self.current()
        with self.assertRaisesRegex(ValueError,'没有回执'):reconcile_exploration_battle(current,self.case())
        self.assertEqual(current.writes,0);self.assertEqual(current.battle_calls,0)
    def test_original_monster_prequery_cannot_be_changed_to_another_encounter(self):
        self.s.fake_battle_fail=True
        with self.assertRaises(WorkflowFailure):run_exploration(self.s)
        root=self.s.api.client.directory;path=root/JOURNAL;j=json.loads(path.read_text('utf8'))
        j['battle']['encounter']['monster_id']=201;path.write_text(json.dumps(j),encoding='utf8')
        with self.assertRaisesRegex(ValueError,'真实地图'):reconcile_exploration_battle(self.current(),self.case())
    def test_resume_only_unsent_phases_then_daily_reports_original_kill(self):
        self.s.fake_battle_fail=True
        with self.assertRaises(WorkflowFailure):run_exploration(self.s)
        cp=self.checkpoint();current=self.current();state=cp['steps'][0]['exploration_battle'];child=Path(state['evidence'])
        def resume(service,directory):
            from battle_engine.permanent import FieldPlan
            saved=json.loads((Path(directory)/'permanent-field-context.private.json').read_text('utf8'))
            journal=CombatJournal(service.api.client,FieldPlan(**saved['plan']),directory=directory,restore=True)
            for phase,route,params in(('end','BattleEnd',dict(pack_id=1,battle_result=1)),('exit','BattleExit',{})):
                request=getattr(pb,route+'Request')(**params);response=getattr(pb,route+'Response')(**(dict(battle_result=1)if phase=='end'else{}))
                journal.claim(phase,request);service.writes+=1;service.calls.append((route,params));service.record(route,params,response);journal.receive(phase,response)
            self.proofs[str(Path(directory).resolve())]=dict(field_plan=saved['plan'],defeated_chars=[80060],battle_result=1)
        with patch('assistant_permanent_recovery.resume_field',side_effect=resume):
            result=resume_exploration_battle(current,dict(self.case(),name='daily_run'))
        self.assertEqual(result['mutation_requests_sent'],2)
        self.assertFalse([p for n,p in current.calls if n in('BattleEnter','BattleStart')])
        resolved=resolve_exploration_battle_step(cp,evidence=current.api.client.directory,outcome='completed',result=result)
        self.assertTrue(resolved['incomplete']);self.assertEqual(cp['steps'][0]['exploration_battle']['evidence'],str(child))
        current.daily_checkpoint=cp;cp['steps'][0]['status']='running'
        value=run_exploration(current);self.assertFalse(value['incomplete']);self.assertEqual(current.battle_calls,0)
    def test_finished_but_unreported_battle_readonly_resolution_keeps_original_pointer(self):
        self.s.hunt_fail=True
        with self.assertRaises(WorkflowFailure):run_exploration(self.s)
        # Model a crash before QuestUpdate: remove its immutable last wire send
        # and restore only that objective to the observed pre-send value.
        root=self.s.api.client.directory;path=root/JOURNAL;j=json.loads(path.read_text('utf8'));record=j['current'];index=record['ledger_start']
        self.s.api.client.rows=self.s.api.client.rows[:index];self.s.api.client.save();j['current']=None
        self.s.quests.quest_info[0].value=0;path.write_text(json.dumps(j),encoding='utf8')
        cp=self.checkpoint();current=self.current();result=reconcile_exploration_battle(current,dict(self.case(),name='daily_run'))
        resolved=resolve_exploration_battle_step(cp,evidence=current.api.client.directory,outcome='completed',result=result)
        self.assertTrue(resolved['incomplete']);self.assertEqual(cp['steps'][0]['status'],'partial')
        self.assertEqual(cp['steps'][0]['exploration_battle']['status'],'reconciled');self.assertEqual(current.writes,0)
        # Continuation reports the already proved original kill and never
        # starts another battle before settling that stage.
        current.daily_checkpoint=cp;cp['steps'][0]['status']='running'
        result=run_exploration(current)
        self.assertFalse(result['incomplete']);self.assertEqual(current.battle_calls,0)
    def test_raw_battle_resolution_rejects_forged_completion_and_count(self):
        self.s.hunt_fail=True
        with self.assertRaises(WorkflowFailure):run_exploration(self.s)
        root=self.s.api.client.directory;path=root/JOURNAL;j=json.loads(path.read_text('utf8'));index=j['current']['ledger_start']
        self.s.api.client.rows=self.s.api.client.rows[:index];self.s.api.client.save();j['current']=None
        self.s.quests.quest_info[0].value=0;path.write_text(json.dumps(j),encoding='utf8')
        cp=self.checkpoint();current=self.current();result=reconcile_exploration_battle(current,dict(self.case(),name='daily_run'))
        result.update(incomplete=False,remaining=0,expected_value=999)
        from assistant_daily import DailyPlanError
        with self.assertRaises(DailyPlanError):resolve_exploration_battle_step(cp,evidence=current.api.client.directory,outcome='completed',result=result)
        self.assertEqual(cp['steps'][0]['status'],'uncertain')


if __name__=='__main__':unittest.main()
