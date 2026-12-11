"""Bound passive reputation seconds without hiding unrelated/unknown updates."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import protos_pb2 as pb
from assistant_field_talents import (_observed_time,_verify_reputation,_verify_talent_states,
    _active_research,_research_key,_RESEARCH_LEASES,run_field_talent,reconcile_field_talent,JOURNAL)
from game_workflows import WorkflowFailure
import test_field_talents as fixtures


class ReputationClockTests(unittest.TestCase):
    def setUp(self):
        self.before=pb.PackInGameInfoResponse(reputation_info=[dict(group_id=1,state=1,elapsed_seconds=100)])
        self.after=deepcopy(self.before);self.after.reputation_info[0].elapsed_seconds=104
        self.receipt=pb.TalentSkillUseResponse()
        self.times=dict(before_time=100000,receipt_time=103000,after_time=104128)

    def check(self):_verify_reputation(self.before,self.receipt,self.after,**self.times)

    def test_passive_seconds_advance_inside_server_interval(self):self.check()

    def test_receipt_updates_only_named_group_and_can_reset_its_counter(self):
        self.before.reputation_info.add(group_id=2,state=1,elapsed_seconds=200)
        self.after.reputation_info.add(group_id=2,state=2,elapsed_seconds=1)
        self.receipt.reputation_info.add(group_id=2,state=2,elapsed_seconds=0)
        self.check()

    def test_elapsed_decrease_or_impossible_forward_jump_or_missing_clock_blocks(self):
        for elapsed in (99,106):
            self.after.reputation_info[0].elapsed_seconds=elapsed
            with self.subTest(elapsed=elapsed),self.assertRaisesRegex(WorkflowFailure,'server-time interval'):self.check()
        self.after.reputation_info[0].elapsed_seconds=104
        self.times['after_time']=None
        with self.assertRaisesRegex(WorkflowFailure,'server-time interval'):self.check()

    def test_receipt_counter_uses_receipt_time_rather_than_older_snapshot(self):
        self.receipt.reputation_info.add(group_id=1,state=1,elapsed_seconds=100)
        with self.assertRaisesRegex(WorkflowFailure,'server-time interval'):self.check()

    def test_changed_state_added_missing_duplicate_or_unknown_field_remains_blocked(self):
        mutations=(lambda row:setattr(row.reputation_info[0],'state',2),
            lambda row:row.reputation_info.add(group_id=2,state=1),
            lambda row:row.ClearField('reputation_info'),
            lambda row:row.reputation_info.add().CopyFrom(row.reputation_info[0]),
            lambda row:row.reputation_info[0].MergeFromString(b'\xa0\x06\x01'))
        for mutate in mutations:
            after=deepcopy(self.after);mutate(after)
            with self.subTest(mutate=mutate),self.assertRaises((WorkflowFailure,ValueError)):
                _verify_reputation(self.before,self.receipt,after,**self.times)

    def test_unchanged_unknown_field_is_preserved_instead_of_discarded(self):
        for message in (self.before,self.after):message.reputation_info[0].MergeFromString(b'\xa0\x06\x01')
        self.check()

    def test_actual_successful_investigation_reproduces_four_second_passive_change(self):
        root=Path(__file__).resolve().parents[2]/'local-validation/2026-11-18/webui/live/20261118-011450-826715-1e32cfcd470ed989'
        if not root.is_dir():self.skipTest('Private evidence is only present locally')
        rows=json.loads((root/'ledger.private.json').read_text('utf8'))
        before=pb.PackInGameInfoResponse.FromString((root/'004-PackInGameInfo.response.private.pb').read_bytes())
        after=pb.PackInGameInfoResponse.FromString((root/'012-PackInGameInfo.response.private.pb').read_bytes())
        receipt=pb.TalentSkillUseResponse.FromString((root/'011-TalentSkillUse.response.private.pb').read_bytes())
        times={key:_observed_time(rows,root,route,message)for key,route,message in (
            ('before_time','PackInGameInfo',before),('receipt_time','TalentSkillUse',receipt),('after_time','PackInGameInfo',after))}
        self.assertTrue(receipt.is_success);self.assertEqual(len(receipt.reputation_info),0)
        self.assertEqual(after.reputation_info[0].elapsed_seconds-before.reputation_info[0].elapsed_seconds,4)
        _verify_reputation(before,receipt,after,**times)
        journal=json.loads((root/'field-talents.private.json').read_text('utf8'))
        effect=_verify_talent_states(before,receipt,after,journal['actions'][-1]['context']['plan'],
            journal['actions'][-1]['context']['server_time'],times['after_time'])
        self.assertTrue(effect['receipt_activated']);self.assertFalse(effect['persistent_state_queryable'])
        self.assertFalse(effect['independently_observed_in_pack']);self.assertFalse(effect['expired_at_postcheck'])
        wrong=deepcopy(after);wrong.reputation_info[0].state+=1
        with self.assertRaises(WorkflowFailure):_verify_reputation(before,receipt,wrong,**times)

    def test_only_pure_new_transient_research_group_may_be_absent_from_pack(self):
        before=pb.PackInGameInfoResponse(talent_skill_info=[dict(group_id=1504,cool_time=42)])
        after=deepcopy(before);current=dict(class_type=6,group_id=614)
        receipt=pb.TalentSkillUseResponse(is_success=True,talent_skill_info=dict(group_id=614,end_time=106000))
        effect=_verify_talent_states(before,receipt,after,current,100000,104000)
        self.assertFalse(effect['persistent_state_queryable'])
        for kind in ('cooldown','count','unknown','unrelated','other_class','failure'):
            changed=deepcopy(receipt);state=deepcopy(after);plan=dict(current)
            if kind=='cooldown':changed.talent_skill_info.cool_time=1
            elif kind=='count':changed.talent_skill_info.use_count=1
            elif kind=='unknown':changed.talent_skill_info.MergeFromString(b'\xa0\x06\x01')
            elif kind=='unrelated':state.talent_skill_info[0].cool_time+=1
            elif kind=='other_class':plan['class_type']=4
            else:changed.is_success=False
            with self.subTest(kind=kind),self.assertRaises(WorkflowFailure):
                _verify_talent_states(before,changed,state,plan,100000,104000)

    def test_local_lease_is_scoped_and_expires_without_reading_old_journals(self):
        from types import SimpleNamespace as NS
        service=NS(api=NS(client=NS(state_context=dict(account='lease-test',data_version='v1'))),
            tables=NS(rows=lambda _: {614:NS(groupId=614,classType=6)}))
        info=pb.PackInGameInfoResponse();key=_research_key(service,1,10)
        self.addCleanup(_RESEARCH_LEASES.pop,key,None)
        self.assertFalse(_active_research(service,info,101000,1,10))
        _RESEARCH_LEASES[key]=dict(group_id=614,activated_at=100000,end_time=106000)
        self.assertTrue(_active_research(service,info,105999,1,10))
        for now,pack,map_id in ((106000,1,10),(99999,1,10),(101000,2,10),(101000,1,11)):
            self.assertFalse(_active_research(service,info,now,pack,map_id))
        for field,value in (('account','other'),('data_version','v2')):
            original=service.api.client.state_context[field];service.api.client.state_context[field]=value
            self.assertFalse(_active_research(service,info,101000,1,10));service.api.client.state_context[field]=original


class TimedFieldAssistant(fixtures.FieldAssistant):
    def __init__(self,*args):
        super().__init__(*args);self.clock=1000000
        self.info.reputation_info.add(group_id=1,state=1,elapsed_seconds=100)
    def read(self,name,**params):
        if name=='PackInGameInfo':self.info.reputation_info[0].elapsed_seconds=100+(self.clock-1000000)//1000
        return super().read(name,**params)
    def record(self,name,params,response):
        result=super().record(name,params,response)
        self.api.client.rows[-1]['transport']['server_now_time']=self.clock;self.clock+=1000
        (self.api.client.directory/'ledger.private.json').write_text(json.dumps(self.api.client.rows),'utf8')
        return result


class ReputationRecoveryTests(unittest.TestCase):
    value=fixtures.FieldTalentTests.value
    case=fixtures.FieldTalentTests.case
    @classmethod
    def setUpClass(cls):cls.catalog=fixtures.NameCatalog()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.s=TimedFieldAssistant(self.catalog,self.temp.name)
    def test_passive_timer_does_not_lock_a_successful_single_investigation(self):
        value=self.value(6);result=run_field_talent(self.s,value)
        self.assertTrue(result['resolved']);self.assertFalse(self.s.pending)
        self.assertEqual(len(self.s.mutations()),1)
    def test_original_check_uses_original_response_clocks_and_does_not_resend(self):
        value=self.value(6)
        with patch('assistant_field_talents._verify_reputation',side_effect=WorkflowFailure('original strict reputation check',reconciliation_required=True)):
            with self.assertRaises(WorkflowFailure):run_field_talent(self.s,value)
        count=len(self.s.mutations());self.s.clock+=600000
        result=reconcile_field_talent(self.s,self.case('field_talent',value))
        self.assertTrue(result['resolved']);self.assertEqual(result['mutation_requests_sent'],0)
        self.assertEqual(Path(result['original_evidence']),Path(self.temp.name))
        self.assertEqual(result['original_operation'],'field_talent');self.assertEqual(len(self.s.mutations()),count)
        self.assertFalse(self.s.pending)


if __name__=='__main__':unittest.main()
