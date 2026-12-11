"""Canonical server empty slots preserve the exact source default party."""
from pathlib import Path
import importlib.util
import json
import sys
import tempfile
from unittest.mock import Mock
from unittest.mock import patch
from types import SimpleNamespace as NS
import unittest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import protos_pb2 as pb
from battle_engine.inputs import clone
from assistant_permanent_combat import _roguelike
from assistant_permanent_recovery import reconcile_permanent
from permanent_combat_rules import roguelike_deck_equal
from test_roguelike_initial_party import states,VALUE,CONTEXT
import test_roguelike_initial_party as fixtures
import test_castle_roguelike_acceptance as audit_fixtures
from game_workflows import WorkflowFailure


class RogueEmptySlotTests(unittest.TestCase):
    def test_only_canonical_empty_padding_can_differ(self):
        _,_,_,deck=states()
        empty=pb.DeckDBInfo(position=-1,sequence=5)
        padded=[*deck,empty]
        self.assertTrue(roguelike_deck_equal(deck,padded))
        self.assertTrue(roguelike_deck_equal(padded,deck))
        for values in((dict(position=0,sequence=5)),dict(position=-1,sequence=0),dict(position=-1,sequence=6),
                       dict(position=-1,sequence=4),dict(char_inven_index=123,position=-1,sequence=5)):
            with self.subTest(values=values):self.assertFalse(roguelike_deck_equal(deck,[*deck,pb.DeckDBInfo(**values)]))
        for name,value in(('char_inven_index',123),('position',10),('sequence',9)):
            changed=[clone(r)for r in padded];setattr(changed[0],name,value)
            with self.subTest(name=name):self.assertFalse(roguelike_deck_equal(deck,changed))
        unknown=pb.DeckDBInfo.FromString(empty.SerializeToString()+b'\x20\x01')
        self.assertFalse(roguelike_deck_equal(deck,[*deck,unknown]))

    def test_full_after_info_and_save_receipt_accept_same_four_real_units(self):
        before,receipt,after,deck=states();after.deck_info.add(position=-1,sequence=5)
        with tempfile.TemporaryDirectory()as directory:
            service,events=fixtures.InitialPartyTests().service(directory,before,receipt,after,deck)
            service.mutation.side_effect=[receipt,pb.EvilCastleRogueLikeDeckSaveResponse(deck_info=after.deck_info)]
            result=_roguelike(service,'roguelike_select',dict(VALUE))
            self.assertIn('source_default_deck',result['checks'])
            self.assertEqual(service.mutation.call_count,2)
            self.assertEqual(service.read.call_count,2)

    def test_original_acknowledged_save_before_after_query_recovers_read_only(self):
        before,receipt,after,deck=states();after.deck_info.add(position=-1,sequence=5)
        with tempfile.TemporaryDirectory()as directory:
            service,_=fixtures.InitialPartyTests().service(directory,before,receipt,after,deck)
            service.mutation.side_effect=[receipt,pb.EvilCastleRogueLikeDeckSaveResponse(deck_info=after.deck_info)]
            service.read.side_effect=[before,RuntimeError('Original local postquery interrupted')]
            with self.assertRaises(RuntimeError):_roguelike(service,'roguelike_select',dict(VALUE))
            frozen={p.name:p.read_bytes()for p in Path(directory).iterdir()}
            service.read.side_effect=None;service.read.return_value=after;service.read.reset_mock()
            service.verified.side_effect=lambda name,value,checks:value
            service.mutation.reset_mock()
            value=reconcile_permanent(service,dict(name='roguelike_select',parameters=dict(VALUE),evidence=directory,**CONTEXT))
            self.assertTrue(value['resolved']);self.assertTrue(all(value['checks'].values()))
            self.assertEqual(value['mutation_requests_sent'],0)
            service.read.assert_called_once_with('EvilCastleRogueLikeInfo');service.mutation.assert_not_called()
            self.assertEqual(frozen,{p.name:p.read_bytes()for p in Path(directory).iterdir()})

    def recovered_original(self):
        audit_fixtures.CastleRescueAcceptanceTests.setUpClass()
        case=audit_fixtures.CastleRescueAcceptanceTests();case.setUp();self.addCleanup(case.doCleanups)
        before,receipt,after,deck=states();receipt.costume_info.id=202;before.choice_info.id[:]=[202,104]
        after.costume_info[-1].id=202;after.deck_info.add(position=-1,sequence=5)
        root=case.root/'source-final';root.mkdir();parameters=dict(type=1,id=202)
        selected=dict(route='EvilCastleRogueLikeSelectReward',request=pb.EvilCastleRogueLikeSelectRewardRequest(**parameters),response=receipt)
        saved=dict(route='EvilCastleRogueLikeDeckSave',request=pb.EvilCastleRogueLikeDeckSaveRequest(deck_info=deck),response=pb.EvilCastleRogueLikeDeckSaveResponse(deck_info=after.deck_info))
        pre=dict(route='EvilCastleRogueLikeInfo',request=pb.EvilCastleRogueLikeInfoRequest(),response=before)
        post=dict(route='EvilCastleRogueLikeInfo',request=pb.EvilCastleRogueLikeInfoRequest(),response=after)
        label='permanent-rogue-source-default-party-006';check='rogue-source006-default-slot-readonly-check-once'
        case.parent(root,'roguelike_select',parameters,[selected,saved])
        (root/'permanent-observed-roguelike-before.private.pb').write_bytes(before.SerializeToString())
        case.record_job(label,'roguelike_select',parameters,root,[pre,selected,saved],case.verified(),state='failed')
        for kind in('submission','summary','job'):
            path=case.output/f'{label}-{kind}.private.json';value=json.loads(path.read_text('utf8'))
            value['id'if kind=='job'else'job_id']='be227edcad257519';case.save(path.name,value)
        service=NS(api=NS(client=NS(state_context=case.context)),tables=Mock(),read=Mock(return_value=after),
            mutation=Mock(side_effect=AssertionError('Never resend')),export=lambda value:value,
            verified=lambda name,value,checks:dict(value,verification=dict(level='business_postconditions',checks=list(checks))))
        recovery=reconcile_permanent(service,dict(name='roguelike_select',parameters=parameters,evidence=str(root),**case.context))
        checked=case.root/'readonly';checked.mkdir()
        case.record_job(check,'permanent_check',{},checked,[post],recovery)
        return case,label,check,service

    def test_raw_audit_accepts_first_after_info_from_exact_readonly_check(self):
        case,label,check,service=self.recovered_original()
        before={p:p.read_bytes()for p in(case.root/'source-final').iterdir()}
        proof=case.audit.completed(case.api,label,'roguelike_select',case.catalog)
        self.assertEqual(proof['completion_job_id'],check+'-job')
        self.assertTrue(proof['explicit_reward']);self.assertFalse(proof['battle'])
        service.read.assert_called_once_with('EvilCastleRogueLikeInfo');service.mutation.assert_not_called()
        self.assertEqual(before,{p:p.read_bytes()for p in before})
        job=json.loads((case.output/(label+'-job.private.json')).read_text('utf8'))
        self.assertEqual(job['state'],'failed')

    def test_same_progress_continuation_requires_exact_check_and_starts_at_seven(self):
        case,label,check,_=self.recovered_original()
        script=Path(__file__).resolve().parents[2]/'local-validation/2026-11-17/todo-completion/continue-roguelike-source-default-party.py'
        spec=importlib.util.spec_from_file_location('tested_same_source_continuation',script)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        actions=[dict(label=module.M.PREFIX+str(i).zfill(3),name='roguelike_enter'if i==1 else'roguelike_select',
            parameters=dict(level=1)if i==1 else dict(type=1,id=202),finished=i<6)for i in range(1,7)]
        progress=dict(label_prefix=module.M.PREFIX,new_entry_limit=1,actions=actions,complete=False)
        case.save(module.M.PROGRESS,progress)
        with patch.object(module,'A',case.api),patch.object(module.M,'NameCatalog',return_value=case.catalog),patch.object(module.M,'run',return_value={'continued':True})as send:
            self.assertEqual(module.run(25),{'continued':True});send.assert_called_once_with(25)
        proof=json.loads((case.output/module.PROOF).read_text('utf8'))
        self.assertEqual(proof['original_job_state'],'failed');self.assertFalse(proof['new_enter_authorized'])
        self.assertEqual(proof['continuation_label'],module.M.PREFIX+'007')
        (case.output/(check+'-summary.private.json')).unlink()
        with patch.object(module,'A',case.api),patch.object(module.M,'run')as send:
            with self.assertRaises(AssertionError):module.run(25)
        send.assert_not_called()

    def test_actual_team_configuration_snapshot_is_audited_without_resending(self):
        audit_fixtures.CastleRescueAcceptanceTests.setUpClass()
        case=audit_fixtures.CastleRescueAcceptanceTests();case.setUp();self.addCleanup(case.doCleanups)
        before,_,after,deck=states()
        before.ClearField('choice_info');before.state_info.CopyFrom(pb.EvilCastleRogueLikeStateInfo(floor=1,room=1,state=3))
        after.CopyFrom(before);del after.deck_info[:]
        target=[clone(row)for row in deck]
        for i,row in enumerate(target):row.position=(1,2,3,7)[i]
        after.deck_info.extend(target);after.deck_info.add(position=-1,sequence=5)
        from google.protobuf.json_format import MessageToDict
        from permanent_combat_rules import signature
        request=pb.EvilCastleRogueLikeDeckSaveRequest(deck_info=target)
        parameters=dict(configuration=MessageToDict(request,preserving_proto_field_name=True),expected=signature(before))
        root=case.root/'team';root.mkdir();label='permanent-rogue-source-default-party-008'
        action=dict(route='EvilCastleRogueLikeDeckSave',request=request,response=pb.EvilCastleRogueLikeDeckSaveResponse(deck_info=after.deck_info))
        case.parent(root,'roguelike_team',parameters,[action])
        (root/'permanent-observed-configuration-before.private.pb').write_bytes(before.SerializeToString())
        pre=dict(route='EvilCastleRogueLikeInfo',request=pb.EvilCastleRogueLikeInfoRequest(),response=before)
        post=dict(route='EvilCastleRogueLikeInfo',request=pb.EvilCastleRogueLikeInfoRequest(),response=after)
        case.record_job(label,'roguelike_team',parameters,root,[pre,action,post],case.verified())
        frozen={p:p.read_bytes()for p in root.iterdir()}
        proof=case.audit.completed(case.api,label,'roguelike_team',case.catalog)
        self.assertFalse(proof['battle']);self.assertFalse(proof['explicit_reward'])
        self.assertEqual(proof['before_signature'],signature(before))
        self.assertEqual(proof['after_signature'],signature(after))
        self.assertEqual(frozen,{p:p.read_bytes()for p in frozen})


if __name__=='__main__':unittest.main()
