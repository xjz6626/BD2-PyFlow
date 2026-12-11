"""Explicit one-chain exploration, including already-satisfied weekly tasks.

Uses installed source tables/scenes and typed local receipts only; no sockets.
"""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_exploration import (JOURNAL,quest_options,run_exploration,
    reconcile_exploration,resume_quest,exploration_battle_case,reconcile_exploration_battle,resume_exploration_battle)
from assistant_service import normalize,AssistantCondition
from assistant_routine_tasks import run
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure
from test_exploration_workflow import Service
import test_exploration_battle as battle_fixture


def parameters(service,root=None):
    rows=quest_options(service,service.quests,service.packs,service.missions)['quests']
    row=next(r for r in rows if r['quest_id']==root)if root else next(r for r in rows if r['available'])
    return {k:row[k]for k in('quest_id','pack_id','expected')}


class ManualExplorationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.s=Service(self.catalog,Path(self.temp.name)/'original');self.s.missions.mission_info[0].value=1
        self.params=parameters(self.s)
    def case(self):
        return dict(name='exploration_quest',evidence=str(self.s.api.client.directory),parameters=self.params,
            **self.s.api.client.state_context)
    def current(self):
        current=Service(self.catalog,Path(self.temp.name)/'recovery')
        for name in('position','quests','missions','packs','objects'):setattr(current,name,deepcopy(getattr(self.s,name)))
        return current
    def test_exact_managed_parameters_reject_progress_and_missing_snapshot(self):
        self.assertEqual(normalize('exploration_quest',self.params),self.params)
        for bad in({},{**self.params,'value':99},{**self.params,'quest_id':True},{**self.params,'expected':'old'}):
            with self.subTest(bad=bad),self.assertRaises(AssistantCondition):normalize('exploration_quest',bad)
    def test_one_chain_executes_when_weekly_already_satisfied_and_stops_at_tail(self):
        self.s.quests.today_quest_id.append(100011);self.params=parameters(self.s,100001)
        result=run(self.s,'exploration_quest',self.params)
        self.assertFalse(result['incomplete']);self.assertEqual(result['root_quest_id'],100001)
        self.assertEqual([p['quest_id']for n,p in self.s.calls if n=='QuestAccept'],[100001])
        self.assertEqual([p['quest_id']for n,p in self.s.calls if n=='QuestClear'],[100001,100002,100003,100004])
        self.assertTrue(all(not p['is_quick_play']for n,p in self.s.calls if n=='QuestClear'))
        self.assertEqual(self.s.missions.mission_info[0].value,2)
    def test_accepted_middle_stage_is_grouped_under_original_root_and_continued(self):
        self.s.quests.ClearField('today_quest_id');self.s.quests.quest_info.add(id=100002,pack_id=1)
        self.s.quests.clear_quest_ids.append(100001)
        options=quest_options(self.s,self.s.quests,self.s.packs,self.s.missions)['quests']
        self.assertEqual([(r['quest_id'],r['current_quest_id'],r['accepted'])for r in options],[(100001,100002,True)])
        self.params=parameters(self.s);result=run_exploration(self.s,self.params)
        self.assertFalse(result['incomplete']);self.assertFalse([p for n,p in self.s.calls if n=='QuestAccept'])
        self.assertEqual([p['quest_id']for n,p in self.s.calls if n=='QuestClear'],[100002,100003,100004])
    def test_countdown_can_decrease_without_staling_fingerprint(self):
        self.s.quests.today_end_time-=123
        self.assertEqual(parameters(self.s),self.params)
        self.assertFalse(run_exploration(self.s,self.params)['incomplete'])
    def test_stale_board_or_pack_or_period_is_rejected_before_any_send(self):
        for change in('board','pack','period','progress'):
            current=Service(self.catalog,Path(self.temp.name)/change);current.missions.CopyFrom(self.s.missions)
            if change=='board':current.quests.today_quest_id.append(100011)
            elif change=='pack':current.packs.pack_info[0].active_time+=1
            elif change=='period':current.missions.weekly_mission_reset_time+=1
            else:current.quests.quest_info.add(id=100001,pack_id=1,value=1)
            with self.subTest(change=change),self.assertRaisesRegex(ValueError,'已变化'):run_exploration(current,self.params)
            self.assertEqual(current.writes,0)
    def test_unoffered_stage_retry_pack_and_wrong_pack_cannot_authorize_send(self):
        for change in('not_offered','stage','retry','pack','expired'):
            current=Service(self.catalog,Path(self.temp.name)/change);current.missions.CopyFrom(self.s.missions);params=dict(self.params)
            if change=='not_offered':current.quests.ClearField('today_quest_id')
            elif change=='stage':params['quest_id']=100002
            elif change=='retry':current.packs.pack_info[0].is_retry=True
            elif change=='pack':params['pack_id']=2
            else:current.quests.today_end_time=0
            with self.subTest(change=change),self.assertRaises(ValueError):run_exploration(current,params)
            self.assertEqual(current.writes,0)
    def test_other_active_chain_disables_offered_choices(self):
        self.s.quests.today_quest_id.append(100011);self.s.quests.quest_info.add(id=100012,pack_id=1)
        rows=quest_options(self.s,self.s.quests,self.s.packs,self.s.missions)['quests']
        self.assertFalse(next(r for r in rows if r['quest_id']==100001)['available'])
        self.assertTrue(next(r for r in rows if r['quest_id']==100011)['available'])
    def test_full_remaining_source_chain_is_preflighted_before_accepting(self):
        from exploration_rules import World,UnsupportedExploration
        original=World.interactions
        def interactions(world,quest,row):
            if row.id==100004:raise UnsupportedExploration('offline missing tail source')
            return original(world,quest,row)
        with patch.object(World,'interactions',interactions),self.assertRaisesRegex(ValueError,'missing tail'):
            run_exploration(self.s,self.params)
        self.assertEqual(self.s.writes,0)
    def interrupt(self,route='QuestUpdate'):
        self.s.fail_route=route
        with self.assertRaises(WorkflowFailure):run_exploration(self.s,self.params)
        self.s.fail_after=None
    def test_received_action_check_is_readonly_and_reports_remaining_chain(self):
        self.interrupt();current=self.current();result=reconcile_exploration(current,self.case())
        self.assertTrue(result['resolved']);self.assertTrue(result['incomplete']);self.assertGreater(result['remaining'],0)
        self.assertEqual(result['name'],'exploration_quest');self.assertEqual(current.writes,0)
    def test_explicit_resume_finishes_only_original_chain_without_repeating_received_update(self):
        self.interrupt();current=self.current();result=resume_quest(current,self.case())
        self.assertFalse(result['incomplete']);self.assertTrue(result['resumed'])
        self.assertFalse([p for n,p in current.calls if n=='QuestAccept'])
        self.assertFalse([p for n,p in current.calls if n=='QuestUpdate'and p['quest_id']==100001])
        self.assertEqual([p['quest_id']for n,p in current.calls if n=='QuestClear'],[100001,100002,100003,100004])
    def test_unknown_sent_receipt_is_never_resent_by_resume(self):
        self.interrupt();path=self.s.api.client.directory/JOURNAL;j=json.loads(path.read_text('utf8'))
        j['current'].pop('response');path.write_text(json.dumps(j),encoding='utf8');current=self.current()
        with self.assertRaisesRegex(ValueError,'不能自动重发'):resume_quest(current,self.case())
        self.assertEqual(current.writes,0)
    def test_modified_original_selection_is_rejected(self):
        self.interrupt();case=self.case();case['parameters']={**self.params,'quest_id':100011}
        current=self.current()
        with self.assertRaisesRegex(ValueError,'参数已变化'):resume_quest(current,case)
        self.assertEqual(current.writes,0)
    def test_original_period_or_board_restart_blocks_resume(self):
        self.interrupt()
        for changed in('period','timer'):
            current=self.current()
            if changed=='period':current.missions.daily_mission_reset_time+=1
            else:current.quests.today_end_time+=1
            with self.subTest(changed=changed),self.assertRaises((ValueError,WorkflowFailure)):resume_quest(current,self.case())
            self.assertEqual(current.writes,0)
    def test_new_journal_callback_binds_resumed_evidence_before_mutation(self):
        self.interrupt();current=self.current();bound=[]
        current.api.client.exploration_quest_started=lambda params:bound.append((params,current.writes,(current.api.client.directory/JOURNAL).is_file()))
        resume_quest(current,self.case())
        self.assertEqual(len(bound),1);self.assertEqual(bound[0][1:],(0,True));self.assertEqual(bound[0][0]['quest_id'],100001)
    def resumed_source(self):
        self.interrupt();current=self.current();resume_quest(current,self.case())
        root=current.api.client.directory;journal=json.loads((root/JOURNAL).read_text('utf8'))
        third=Service(self.catalog,Path(self.temp.name)/'third')
        for name in('position','quests','missions','packs','objects'):setattr(third,name,deepcopy(getattr(current,name)))
        case=dict(name='exploration_quest',evidence=str(root),parameters=journal['parameters'],**current.api.client.state_context)
        return current,journal,third,case
    def test_resumed_chain_retains_raw_original_and_check_proof_for_independent_recovery(self):
        current,journal,third,case=self.resumed_source()
        self.assertEqual(journal['continuation']['evidence'],str(self.s.api.client.directory.resolve()))
        self.assertGreater(journal['continuation']['check_proof']['end'],journal['continuation']['check_proof']['start'])
        result=reconcile_exploration(third,case)
        self.assertTrue(result['resolved']);self.assertFalse(result['incomplete']);self.assertEqual(third.writes,0)
    def test_changed_prior_journal_blocks_recovered_continuation_proof(self):
        current,journal,third,case=self.resumed_source();source=self.s.api.client.directory/JOURNAL
        source.write_text(source.read_text('utf8')+' ',encoding='utf8')
        with self.assertRaisesRegex(ValueError,'原始证据已经变化'):reconcile_exploration(third,case)
        self.assertEqual(third.writes,0)
    def test_changed_recovery_check_ledger_hash_cannot_resolve_continuation(self):
        current,journal,third,case=self.resumed_source();journal['continuation']['check_proof']['ledger_hash']='0'*64
        (current.api.client.directory/JOURNAL).write_text(json.dumps(journal),encoding='utf8')
        with self.assertRaisesRegex(ValueError,'核对的原始账本'):reconcile_exploration(third,case)
        self.assertEqual(third.writes,0)


class ManualExplorationBattleTests(unittest.TestCase):
    setUpClass=classmethod(lambda cls:setattr(cls,'catalog',NameCatalog()))
    battle=battle_fixture.ExplorationBattleTests.battle
    current=battle_fixture.ExplorationBattleTests.current
    def setUp(self):
        battle_fixture.ExplorationBattleTests.setUp(self);self.s.missions.mission_info[0].value=1;self.params=parameters(self.s)
    def case(self):
        return dict(name='exploration_quest',evidence=str(self.s.api.client.directory),parameters=self.params,**self.s.api.client.state_context)
    def wire_remaining(self,service,directory,phases=('end','exit')):
        from battle_engine.permanent import FieldPlan
        from event_combat import CombatJournal
        saved=json.loads((Path(directory)/'permanent-field-context.private.json').read_text('utf8'))
        journal=CombatJournal(service.api.client,FieldPlan(**saved['plan']),directory=directory,restore=True)
        for phase in phases:
            route='BattleEnd'if phase=='end'else'BattleExit';params=dict(pack_id=1,battle_result=1)if phase=='end'else{}
            request=getattr(pb,route+'Request')(**params);response=getattr(pb,route+'Response')(**(dict(battle_result=1)if phase=='end'else{}))
            journal.claim(phase,request);service.writes+=1;service.calls.append((route,params));service.record(route,params,response);journal.receive(phase,response)
        if 'exit'in phases:self.proofs[str(Path(directory).resolve())]=dict(field_plan=saved['plan'],defeated_chars=[80060],battle_result=1)
    def another_current(self,name,source=None):
        value=battle_fixture.HuntService(self.catalog,Path(self.temp.name)/name)
        for field in('position','quests','missions','packs','objects','encounters','rice','deaths','active_hunt_id'):setattr(value,field,deepcopy(getattr(source or self.s,field)))
        return value
    def test_selected_real_battle_chain_is_complete_despite_satisfied_weekly(self):
        self.s.quests.today_quest_id.append(100001);self.params=parameters(self.s,100041)
        result=run_exploration(self.s,self.params)
        self.assertFalse(result['incomplete']);self.assertEqual(self.s.battle_calls,1)
        self.assertEqual([p['quest_id']for n,p in self.s.calls if n=='QuestAccept'],[100041])
        self.assertEqual([p['quest_id']for n,p in self.s.calls if n=='QuestClear'],[100041,100042,100043])
    def interrupted_before_report(self):
        self.s.hunt_fail=True
        with self.assertRaises(WorkflowFailure):run_exploration(self.s,self.params)
        root=self.s.api.client.directory;path=root/JOURNAL;j=json.loads(path.read_text('utf8'));index=j['current']['ledger_start']
        self.s.api.client.rows=self.s.api.client.rows[:index];self.s.api.client.save();j['current']=None
        self.s.quests.quest_info[0].value=0;path.write_text(json.dumps(j),encoding='utf8')
    def test_finished_unreported_battle_check_keeps_chain_incomplete_and_is_readonly(self):
        self.interrupted_before_report();current=self.current();result=reconcile_exploration_battle(current,self.case())
        self.assertTrue(result['resolved']);self.assertTrue(result['incomplete']);self.assertEqual(result['name'],'exploration_quest')
        self.assertEqual(current.writes,0);self.assertEqual(current.battle_calls,0)
    def test_finished_original_battle_resume_reports_once_and_finishes_without_new_battle(self):
        self.interrupted_before_report();current=self.current();result=resume_quest(current,self.case())
        self.assertFalse(result['incomplete']);self.assertEqual(current.battle_calls,0)
        self.assertFalse([p for n,p in current.calls if n in('BattleEnter','BattleStart')])
        self.assertEqual([p['quest_value']for n,p in current.calls if n=='QuestUpdate'and p['quest_id']==100042],[[1]])
    def test_partial_original_battle_only_sends_unsent_phases_then_finishes_fixed_chain(self):
        self.s.fake_battle_fail=True
        with self.assertRaises(WorkflowFailure):run_exploration(self.s,self.params)
        current=self.current();canonical=exploration_battle_case(self.case())
        def resume(service,directory):
            from battle_engine.permanent import FieldPlan
            from event_combat import CombatJournal
            saved=json.loads((Path(directory)/'permanent-field-context.private.json').read_text('utf8'))
            journal=CombatJournal(service.api.client,FieldPlan(**saved['plan']),directory=directory,restore=True)
            for phase,route,params in(('end','BattleEnd',dict(pack_id=1,battle_result=1)),('exit','BattleExit',{})):
                request=getattr(pb,route+'Request')(**params);response=getattr(pb,route+'Response')(**(dict(battle_result=1)if phase=='end'else{}))
                journal.claim(phase,request);service.writes+=1;service.calls.append((route,params));service.record(route,params,response);journal.receive(phase,response)
            self.proofs[str(Path(directory).resolve())]=dict(field_plan=saved['plan'],defeated_chars=[80060],battle_result=1)
        with patch('assistant_permanent_recovery.resume_field',side_effect=resume):checked=resume_exploration_battle(current,self.case())
        self.assertEqual(checked['mutation_requests_sent'],2)
        result=resume_quest(current,self.case(),battle_checked=True)
        self.assertFalse(result['incomplete']);self.assertEqual(current.battle_calls,0)
        self.assertFalse([p for n,p in current.calls if n in('BattleEnter','BattleStart')])
        self.assertEqual(Path(canonical['evidence']).name,'exploration-battle-0001')
    def test_successful_resumed_phases_survive_a_later_failed_postquery(self):
        self.s.fake_battle_fail=True
        with self.assertRaises(WorkflowFailure):run_exploration(self.s,self.params)
        current=self.current()
        def finished_then_fail(service,directory):
            self.wire_remaining(service,directory)
            service.record('TodayQuestInfo',{},pb.TodayQuestInfoResponse())
            service.api.client.rows[-1].update(status='failed',decoded=False,transport=dict(http_status=503,error_type=None))
            service.api.client.save();raise WorkflowFailure('offline final postquery failed')
        with patch('assistant_permanent_recovery.resume_field',side_effect=finished_then_fail),self.assertRaises(WorkflowFailure):
            resume_exploration_battle(current,self.case())
        source=json.loads((self.s.api.client.directory/JOURNAL).read_text('utf8'))
        self.assertEqual(source['battle_recoveries'][0]['status'],'incomplete')
        next_current=self.another_current('check-after-failed-resume',current);checked=reconcile_exploration_battle(next_current,self.case())
        self.assertTrue(checked['resolved']);self.assertEqual(next_current.writes,0)
        result=resume_quest(next_current,self.case());self.assertFalse(result['incomplete']);self.assertEqual(next_current.battle_calls,0)
    def test_second_resume_sends_only_exit_after_first_resume_saved_end_receipt(self):
        self.s.fake_battle_fail=True
        with self.assertRaises(WorkflowFailure):run_exploration(self.s,self.params)
        first=self.current()
        def end_then_stop(service,directory):
            self.wire_remaining(service,directory,('end',));raise WorkflowFailure('offline after successful resumed end')
        with patch('assistant_permanent_recovery.resume_field',side_effect=end_then_stop),self.assertRaises(WorkflowFailure):
            resume_exploration_battle(first,self.case())
        second=self.another_current('resume-exit-only',first)
        with patch('assistant_permanent_recovery.resume_field',side_effect=lambda s,d:self.wire_remaining(s,d,('exit',))):
            result=resume_exploration_battle(second,self.case())
        self.assertEqual(result['mutation_requests_sent'],1)
        self.assertEqual([n for n,p in second.calls if n in('BattleEnter','BattleStart','BattleEnd','BattleExit')],['BattleExit'])
        third=self.another_current('final-original-check',second);self.assertTrue(reconcile_exploration_battle(third,self.case())['resolved'])
        self.assertEqual(third.writes,0)
    def test_changed_prior_recovery_ledger_or_unknown_phase_still_blocks_resend(self):
        self.s.fake_battle_fail=True
        with self.assertRaises(WorkflowFailure):run_exploration(self.s,self.params)
        first=self.current()
        def end_then_stop(service,directory):
            self.wire_remaining(service,directory,('end',));raise WorkflowFailure('offline after successful resumed end')
        with patch('assistant_permanent_recovery.resume_field',side_effect=end_then_stop),self.assertRaises(WorkflowFailure):
            resume_exploration_battle(first,self.case())
        path=first.api.client.directory/'ledger.private.json';rows=json.loads(path.read_text('utf8'));rows[0]['elapsed_ms']=98765
        path.write_text(json.dumps(rows),encoding='utf8');current=self.another_current('tampered-recovery')
        with self.assertRaisesRegex(ValueError,'尝试账本已变化'):reconcile_exploration_battle(current,self.case())
        self.assertEqual(current.writes,0)
