"""The finite acceptance auditor is itself checked against local typed ledgers."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from assistant_exploration import JOURNAL,quest_options,run_exploration,resume_quest
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure
import protos_pb2 as pb
import test_exploration_battle as battle_fixture
from test_exploration_manual import parameters
from test_exploration_stacked_rice import StackedHuntService
from exploration_rules import World

REPO=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('manual_acceptance_audit',REPO/'local-validation/2026-11-17/todo-completion/accept-exploration-manual.py')
M=importlib.util.module_from_spec(spec);spec.loader.exec_module(M)


class PredecessorService(battle_fixture.HuntService):
    def read(self,name,**params):
        if name=='HuntingGroundInfo':
            self.calls.append((name,params))
            return self.record(name,params,pb.HuntingGroundInfoResponse(hunting_ground_info=dict(pack_id=1,current_id=1)))
        return super().read(name,**params)
    def record(self,name,params,response):
        if name=='QuestClear':
            response=deepcopy(response);row=self.tables.rows('TodayQuestTable')[params['quest_id']]
            if row.nextQuestId:response.quest_info.id=row.nextQuestId
        return super().record(name,params,response)


class ExplorationAcceptanceTests(unittest.TestCase):
    battle=battle_fixture.ExplorationBattleTests.battle
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)/'workspace'
        self.directory=self.root/'local-validation'/'source';self.s=battle_fixture.HuntService(self.catalog,self.directory)
        self.s.missions.mission_info[0].value=1;self.params=parameters(self.s);self.proofs={}
        self.output=self.root/'authorized';self.output.mkdir()
        self.patches=[patch('assistant_permanent_combat.run_quest_battle',side_effect=self.battle),
            patch('assistant_permanent_recovery.field_terminal_proof',side_effect=lambda d:self.proofs[str(Path(d).resolve())]),
            patch.object(M,'ROOT',self.root),patch.object(M.A,'DIRECTORY',self.output)]
        for value in self.patches:value.start();self.addCleanup(value.stop)
    def job(self,label,service,state,ident=None):
        (self.output/(label+'-job.private.json')).write_text(json.dumps(dict(id=ident or label,state=state,evidence=str(service.api.client.directory))),encoding='utf8')
    def test_offline_plan_requires_exact_fresh_root_and_one_remaining_battle(self):
        state=dict(panels=dict(routine=dict(stale=False,exploration=quest_options(self.s,self.s.quests,self.s.packs,self.s.missions))))
        with patch.object(M.A,'get',side_effect=AssertionError('Unexpected HTTP')):
            result=M.snapshot_plan(state)
        self.assertEqual(result['chain'],[100041,100042,100043]);self.assertEqual(result['max_battles'],1)
        state['panels']['routine']['stale']=True
        with self.assertRaises(AssertionError):M.snapshot_plan(state)
    def test_three_stage_real_fixture_passes_independent_source_and_receipt_audit(self):
        result=run_exploration(self.s,self.params);self.assertFalse(result['incomplete']);self.job(M.LABEL,self.s,'succeeded')
        proof=M.audit();self.assertTrue(proof['validation_passed'],proof)
        self.assertEqual(proof['cleared'],M.CHAIN);self.assertEqual(len(proof['battles']),1)
    def test_old_received_clear_then_original_chain_resume_passes_without_rewriting_old_journal(self):
        self.s.fail_route='QuestClear';self.s.fail_quest_id=100041
        with self.assertRaises(WorkflowFailure):run_exploration(self.s,self.params)
        self.s.fail_after=None;self.job(M.LABEL,self.s,'failed');before=(self.directory/JOURNAL).read_bytes()
        current=battle_fixture.HuntService(self.catalog,self.root/'local-validation'/'resume')
        for name in('position','quests','missions','packs','objects','encounters','rice','deaths','active_hunt_id'):setattr(current,name,deepcopy(getattr(self.s,name)))
        case=dict(name='exploration_quest',evidence=str(self.directory),parameters=self.params,**self.s.api.client.state_context)
        result=resume_quest(current,case);self.assertFalse(result['incomplete']);self.job(M.RESUME_LABEL,current,'succeeded')
        self.assertEqual((self.directory/JOURNAL).read_bytes(),before)
        proof=M.audit();self.assertTrue(proof['validation_passed'],proof);self.assertEqual(proof['cleared'],M.CHAIN)
    def test_tampered_clear_cannot_become_a_successful_acceptance(self):
        run_exploration(self.s,self.params);self.job(M.LABEL,self.s,'succeeded');path=self.directory/JOURNAL
        journal=json.loads(path.read_text('utf8'));next(a for a in journal['actions']if a['route']=='QuestClear')['parameters']['is_quick_play']=True
        path.write_text(json.dumps(journal),encoding='utf8');proof=M.audit()
        self.assertFalse(proof['validation_passed']);self.assertTrue(proof['errors'])
    def predecessors(self,suffix):
        old=PredecessorService(self.catalog,self.root/'local-validation'/('old-'+suffix));params=parameters(old)
        old.fail_route='QuestAccept'
        with self.assertRaises(WorkflowFailure):run_exploration(old,params)
        old.fail_after=None;self.job(M.LABEL,old,'failed',M.ORIGINAL_JOB)
        current=PredecessorService(self.catalog,self.root/'local-validation'/('remaining-'+suffix))
        for name in('position','quests','missions','packs','objects','encounters','rice','deaths','active_hunt_id'):setattr(current,name,deepcopy(getattr(old,name)))
        case=dict(name='exploration_quest',evidence=str(old.api.client.directory),parameters=params,**old.api.client.state_context)
        result=resume_quest(current,case)
        self.assertTrue(result['incomplete']);self.assertEqual(current.battle_calls,0)
        self.job(M.RESUME_LABEL,current,'succeeded',M.RESUMED_JOB)
        return old,current
    def test_remaining_label_gate_proves_settled_41_and_active_42_with_zero_http(self):
        old,current=self.predecessors('gate')
        before={str(s.api.client.directory):M._files(s.api.client.directory)for s in(old,current)}
        with patch.object(M.A,'get',side_effect=AssertionError('Unexpected HTTP')),patch('socket.socket',side_effect=AssertionError('Offline gate')):
            proof=M.remaining_predecessor()
        self.assertEqual(proof['remaining_chain'],[100042,100043]);self.assertEqual(proof['max_battles'],3)
        self.assertEqual(before,{str(s.api.client.directory):M._files(s.api.client.directory)for s in(old,current)})
        state=dict(panels=dict(routine=dict(stale=False,exploration=quest_options(current,current.quests,current.packs,current.missions))))
        plan=M.remaining_snapshot_plan(state);self.assertEqual(plan['max_stages'],2);self.assertEqual(plan['max_free_rice'],3)
        self.assertEqual(plan['parameters']['hunting_limit'],dict(stage_id=1,allowed_monster_ids=[204,205,206],max_battles=3,free_rice_cap=3))
    def test_remaining_label_rejects_wrong_predecessor_id_battle_current_or_completed_journal(self):
        for change in('job','battle','current','completed'):
            with self.subTest(change=change):
                old,current=self.predecessors(change);path=current.api.client.directory/JOURNAL
                journal=json.loads(path.read_text('utf8'))
                if change=='job':self.job(M.RESUME_LABEL,current,'succeeded','wrong-original')
                elif change=='battle':journal['battles']=[{}]
                elif change=='current':journal['current']=journal['actions'][-1]
                else:journal['status']='completed'
                path.write_text(json.dumps(journal),encoding='utf8')
                with self.assertRaises((AssertionError,ValueError)):M.remaining_predecessor()
    def test_new_stacked_label_preserves_predecessors_and_proves_exact_split(self):
        old,current=self.predecessors('stacked')
        gate=M.remaining_predecessor();originals={str(s.api.client.directory):M._files(s.api.client.directory)for s in(old,current)}
        state=dict(panels=dict(routine=dict(stale=False,exploration=quest_options(current,current.quests,current.packs,current.missions))))
        plan=M.remaining_snapshot_plan(state,stacked=True)
        self.assertNotIn(plan['label'],(M.LABEL,M.RESUME_LABEL,M.REMAINING_LABEL))
        self.assertEqual(plan['parameters']['hunting_limit'],dict(stage_id=1,allowed_monster_ids=[204,205,206],max_battles=3,free_rice_cap=0,stacked_rice_cap=3))
        paid=StackedHuntService(self.catalog,self.root/'local-validation'/'stacked')
        for name in('position','quests','missions','packs','objects'):setattr(paid,name,deepcopy(getattr(current,name)))
        def battle(service,quests,row,*,encounter,charge_baseline=None):
            deck=World(service.tables,row.packId).design.rows('BattleDeckTable')[encounter['battle_deck']]
            service.deaths=[i for i in deck.charId if i>0]
            result=self.battle(service,quests,row,encounter=encounter,charge_baseline=charge_baseline)
            if not service.encounters and encounter['monster_id']!=206:service.encounters=[206]
            return result
        with patch('socket.socket',side_effect=AssertionError('Offline acceptance')),patch('assistant_permanent_combat.run_quest_battle',side_effect=battle):
            result=run_exploration(paid,plan['parameters']);self.assertFalse(result['incomplete'])
            self.job(M.STACKED_LABEL,paid,'succeeded')
            gate.update(max_free_rice=0,max_stacked_rice=3)
            (self.output/(M.STACKED_LABEL+'-predecessor-proof.private.json')).write_text(json.dumps(gate),encoding='utf8')
            proof=M.audit()
        self.assertTrue(proof['validation_passed'],proof)
        self.assertEqual(proof['label'],M.STACKED_LABEL)
        self.assertTrue(proof['checks']['zero_actual_free_rice'])
        self.assertTrue(proof['checks']['exact_actual_stacked_rice'])
        self.assertEqual(originals,{str(s.api.client.directory):M._files(s.api.client.directory)for s in(old,current)})

    def clock_gate_fixture(self,suffix):
        old,current=self.predecessors(suffix)
        failed=PredecessorService(self.catalog,self.root/'local-validation'/('failed-'+suffix))
        failed.api.client.directory.mkdir(parents=True,exist_ok=True)
        (failed.api.client.directory/JOURNAL).write_bytes((current.api.client.directory/JOURNAL).read_bytes())
        self.job(M.STACKED_LABEL,failed,'failed',M.FAILED_STACKED_JOB)
        source=json.loads((failed.api.client.directory/JOURNAL).read_text('utf8'))
        source['parameters']['hunting_limit']=dict(stage_id=1,allowed_monster_ids=[204,205,206],max_battles=3,free_rice_cap=0,stacked_rice_cap=3)
        hashes=M._files(failed.api.client.directory)
        recovery=self.root/'local-validation'/('recovery-'+suffix);recovery.mkdir()
        (recovery/'exploration-clock-recovery.private.json').write_text(json.dumps(dict(original_evidence=str(failed.api.client.directory),resolved=True)),encoding='utf8')
        proof=dict(verified=True,validation_passed=True,checks=dict(raw_bound=True),original_start_rejected=True,
            battle_not_started=True,not_started=True,no_battle_seed=True,zero_rice_consumption_proven=True,
            battle_completed=False,stage_completed=False,actual_free_rice=0,actual_stacked_rice=0,
            original_evidence=str(failed.api.client.directory),source_sha256=hashes,mutation_requests_sent=1)
        return old,current,failed,dict(journal=source,hashes=hashes),proof,recovery

    def test_new_clock_gate_requires_audited_zero_effect_and_exact_failed_original(self):
        old,current,failed,bundle,proof,recovery=self.clock_gate_fixture('gate-clock')
        with patch('socket.socket',side_effect=AssertionError('Offline clock gate')),\
            patch('assistant_exploration_clock_rejection.original_clock_rejection',return_value=bundle),\
            patch('assistant_exploration_clock_rejection.audit_clock_recovery',return_value=proof)as audit:
            gate=M.charge_initialized_predecessor()
        self.assertEqual(gate['rejected_original']['job'],M.FAILED_STACKED_JOB)
        self.assertEqual(gate['max_free_rice'],0);self.assertEqual(gate['max_stacked_rice'],3)
        audit.assert_called_once();self.assertEqual(audit.call_args.args,(recovery,))
        self.assertEqual(audit.call_args.kwargs['tables'].rows('TodayQuestTable')[100042].SerializeToString(deterministic=True),
            self.catalog.tables.rows('TodayQuestTable')[100042].SerializeToString(deterministic=True))
        self.assertEqual(gate['rejected_original']['files'],M._files(failed.api.client.directory))

    def test_new_clock_gate_rejects_false_completion_cost_seed_or_changed_source(self):
        old,current,failed,bundle,proof,recovery=self.clock_gate_fixture('bad-clock')
        cases=[dict(validation_passed=False),dict(zero_rice_consumption_proven=False),dict(no_battle_seed=False),
            dict(battle_completed=True),dict(stage_completed=True),dict(actual_stacked_rice=1),dict(actual_free_rice=1),
            dict(source_sha256={}),dict(mutation_requests_sent=2),dict(checks=dict(raw_bound=False))]
        for change in cases:
            with self.subTest(change=change),patch('assistant_exploration_clock_rejection.original_clock_rejection',return_value=bundle),\
                patch('assistant_exploration_clock_rejection.audit_clock_recovery',return_value=dict(proof,**change)),\
                self.assertRaises(AssertionError):M.charge_initialized_predecessor()
        self.job(M.STACKED_LABEL,failed,'failed','other-job')
        with self.assertRaises(AssertionError):M.charge_initialized_predecessor()

    def test_new_clock_label_audits_only_new_wins_and_retains_cancelled_original(self):
        old,current,failed,bundle,proof,recovery=self.clock_gate_fixture('audit-clock')
        with patch('assistant_exploration_clock_rejection.original_clock_rejection',return_value=bundle),\
            patch('assistant_exploration_clock_rejection.audit_clock_recovery',return_value=proof):
            gate=M.charge_initialized_predecessor()
        originals={str(s.api.client.directory):M._files(s.api.client.directory)for s in(old,current,failed)}
        paid=StackedHuntService(self.catalog,self.root/'local-validation'/'clock-initialized')
        for name in('position','quests','missions','packs','objects'):setattr(paid,name,deepcopy(getattr(current,name)))
        state=dict(panels=dict(routine=dict(stale=False,exploration=quest_options(paid,paid.quests,paid.packs,paid.missions))))
        plan=M.remaining_snapshot_plan(state,stacked=True)
        def battle(service,quests,row,*,encounter,charge_baseline=None):
            deck=World(service.tables,row.packId).design.rows('BattleDeckTable')[encounter['battle_deck']]
            service.deaths=[i for i in deck.charId if i>0]
            result=self.battle(service,quests,row,encounter=encounter,charge_baseline=charge_baseline)
            if not service.encounters and encounter['monster_id']!=206:service.encounters=[206]
            return result
        with patch('socket.socket',side_effect=AssertionError('Offline initialized acceptance')),\
            patch('assistant_permanent_combat.run_quest_battle',side_effect=battle):
            result=run_exploration(paid,plan['parameters']);self.assertFalse(result['incomplete'])
        self.job(M.CLOCK_LABEL,paid,'succeeded')
        (self.output/(M.CLOCK_LABEL+'-predecessor-proof.private.json')).write_text(json.dumps(gate),encoding='utf8')
        with patch.object(M,'charge_initialized_predecessor',return_value=gate):report=M.audit()
        self.assertTrue(report['validation_passed'],report);self.assertEqual(report['label'],M.CLOCK_LABEL)
        self.assertEqual(len(report['battles']),3);self.assertEqual(report['cleared'],M.CHAIN)
        self.assertTrue(report['checks']['failed_original_cancelled_without_battle_or_rice'])
        self.assertEqual(report['rejected_original']['job'],M.FAILED_STACKED_JOB)
        self.assertEqual(originals,{str(s.api.client.directory):M._files(s.api.client.directory)for s in(old,current,failed)})

    def test_completed_first_hunt_resumes_postcheck_then_only_205_206_with_total_budget_three(self):
        old,current,failed,bundle,proof,recovery=self.clock_gate_fixture('postcheck-clock')
        with patch('assistant_exploration_clock_rejection.original_clock_rejection',return_value=bundle),\
            patch('assistant_exploration_clock_rejection.audit_clock_recovery',return_value=proof):gate=M.charge_initialized_predecessor()
        first=StackedHuntService(self.catalog,self.root/'local-validation'/'completed204')
        for name in('position','quests','missions','packs','objects'):setattr(first,name,deepcopy(getattr(current,name)))
        state=dict(panels=dict(routine=dict(stale=False,exploration=quest_options(first,first.quests,first.packs,first.missions))))
        plan=M.remaining_snapshot_plan(state,stacked=True)
        def battle(service,quests,row,*,encounter,charge_baseline=None):
            deck=World(service.tables,row.packId).design.rows('BattleDeckTable')[encounter['battle_deck']]
            service.deaths=[i for i in deck.charId if i>0]
            result=self.battle(service,quests,row,encounter=encounter,charge_baseline=charge_baseline)
            if not service.encounters and encounter['monster_id']!=206:service.encounters=[206]
            return result
        with patch('assistant_permanent_combat.run_quest_battle',side_effect=battle),\
            patch('exploration_battle_recovery._receipts',side_effect=ValueError('Injected original postcheck validator failure')):
            with self.assertRaisesRegex(ValueError,'Injected'):run_exploration(first,plan['parameters'])
        self.assertEqual(first.battle_calls,1);self.assertEqual(first.stacked,2)
        original=json.loads((first.api.client.directory/JOURNAL).read_text('utf8'))
        self.assertEqual(original['battle']['status'],'finished');self.assertNotIn('hunting_settlement',original['battle'])
        self.job(M.CLOCK_LABEL,first,'failed',M.CLOCK_JOB)
        originals=M._files(first.api.client.directory)
        resumed=StackedHuntService(self.catalog,self.root/'local-validation'/'postcheck-resumed')
        for name in('position','quests','missions','packs','objects','encounters','rice','stacked','deaths','active_hunt_id','wallet_values'):
            setattr(resumed,name,deepcopy(getattr(first,name)))
        case=dict(name='exploration_quest',evidence=str(first.api.client.directory),parameters=plan['parameters'],**first.api.client.state_context)
        with patch('assistant_permanent_combat.run_quest_battle',side_effect=battle):result=resume_quest(resumed,case)
        self.assertFalse(result['incomplete']);self.assertEqual(result['actual_free_rice'],0);self.assertEqual(result['actual_stacked_rice'],3)
        self.assertEqual([p['monster_id']for n,p in resumed.calls if n=='BattleEnter'],[205,206])
        self.assertEqual(resumed.stacked,0);self.assertEqual(M._files(first.api.client.directory),originals)
        self.job(M.CLOCK_RESUME_LABEL,resumed,'succeeded')
        (self.output/(M.CLOCK_LABEL+'-predecessor-proof.private.json')).write_text(json.dumps(gate),encoding='utf8')
        with patch.object(M,'charge_initialized_predecessor',return_value=gate):report=M.audit()
        self.assertTrue(report['validation_passed'],report)
        self.assertEqual([s['encounter']['monster_id']for s in report['battles']],[204,205,206])
        self.assertTrue(report['checks']['bounded_actual_stacked_rice'])


if __name__=='__main__':unittest.main()
