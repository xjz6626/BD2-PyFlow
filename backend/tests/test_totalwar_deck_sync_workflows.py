"""Conditional source roster Save, exact post-read and durable stage recovery."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import protos_pb2 as pb
from assistant_permanent_combat import run_totalwar,_configuration
from assistant_permanent_recovery import permanent_recovery_status,resume_permanent,reconcile_permanent
from battle_engine.inputs import clone
from battle_engine.native_pve import encoded,decode
from game_workflows import WorkflowFailure
from permanent_combat_rules import signature
import test_permanent_recovery_workflows as fixtures


class SyncDriver(fixtures.FakeDriver):
    def plan_deck(self):
        self.directory.mkdir(parents=True,exist_ok=True)
        saved=decode(self.data['runtime']['totalwar_deck'],pb.TotalWarDeckInfoResponse)
        desired=clone(saved);desired.deck_info.add(inven_index=22,char_inven_index=10,play_type=1)
        request=pb.TotalWarDeckSaveRequest(deck_info=desired.deck_info,contents_item_info=desired.contents_item_info)
        value=dict(kind='deck_plan',source='TotalWarUI14425/1439D/1439E/143C5/143C3',needed=True,
            saved=encoded(saved),desired=encoded(desired),request=encoded(request))
        (self.directory/'native-input.private.json').write_text(json.dumps(self.data),'utf8')
        (self.directory/'deck-plan.private.json').write_text(json.dumps(value),'utf8')
        return dict(needed=True,request=request,desired=desired,added_costumes=1)


class SyncService(fixtures.Service):
    def __init__(self,directory,states,*,synced=False,bad_postcheck=False,reverse_contents=False,duplicate_contents=False):
        super().__init__(directory,states)
        self.deck=pb.TotalWarDeckInfoResponse(deck_info=[dict(inven_index=21,char_inven_index=10)],
            contents_item_info=[dict(char_inven_index=10),dict(char_inven_index=11)])
        if synced:self.deck.deck_info.add(inven_index=22,char_inven_index=10,play_type=1)
        self.bad_postcheck=bad_postcheck
        self.synced=synced;self.reverse_contents=reverse_contents;self.duplicate_contents=duplicate_contents
    def read(self,name,**params):
        if name=='TotalWarDeckInfo':
            value=clone(self.deck)
            if self.bad_postcheck and self.sent and self.sent[-1][0]=='TotalWarDeckSave':value.deck_info[0].play_type=1
            if self.synced or any(name=='TotalWarDeckSave'for name,_ in self.sent):
                if self.reverse_contents:
                    rows=list(value.contents_item_info);del value.contents_item_info[:];value.contents_item_info.extend(reversed(rows))
                if self.duplicate_contents:value.contents_item_info.append(value.contents_item_info[0])
            return value
        if name=='CharInfo':return pb.CharInfoResponse(char_info=[dict(inven_index=10,id=100)])
        if name=='CostumeInfo':return pb.CostumeInfoResponse(costume_info=[dict(inven_index=21,id=1001),dict(inven_index=22,id=1002)])
        return super().read(name,**params)
    def mutation(self,name,**params):
        if name=='TotalWarDeckSave':
            request=params['request'];self.sent.append((name,clone(request)))
            self.deck=pb.TotalWarDeckInfoResponse(deck_info=request.deck_info,contents_item_info=request.contents_item_info)
            return pb.TotalWarDeckSaveResponse()
        return super().mutation(name,**params)


class TotalWarDeckSyncWorkflowTests(unittest.TestCase):
    def patches(self):
        stack=fixtures.PermanentRecoveryWorkflowTests().patches()
        stack.enter_context(patch('battle_engine.totalwar.NativeTotalWarDriver',SyncDriver))
        return stack
    def case(self,root):return fixtures.PermanentRecoveryWorkflowTests().case(root)

    def test_save_occurs_once_before_refresh_then_start_and_successful_postcheck(self):
        idle=pb.BattleVerifyStateResponse(state=3)
        with tempfile.TemporaryDirectory()as root,self.patches():
            service=SyncService(root,[idle,fixtures.FINAL,fixtures.FINAL,idle])
            result=run_totalwar(service,{})
            self.assertTrue(result['verified'])
            self.assertEqual([n for n,_ in service.sent],['TotalWarDeckSave','AllCharRefresh','TotalWarBattleStart','TotalWarBattleEnd','BattleExit'])
            self.assertEqual(len(service.sent[0][1].deck_info),2)

    def test_successful_save_with_bad_independent_read_stops_before_refresh(self):
        with tempfile.TemporaryDirectory()as root,self.patches():
            service=SyncService(root,[pb.BattleVerifyStateResponse(state=3)],bad_postcheck=True)
            with self.assertRaises(WorkflowFailure):run_totalwar(service,{})
            self.assertEqual([n for n,_ in service.sent],['TotalWarDeckSave'])

    def test_server_reorders_only_contents_rows_after_save_then_completes(self):
        idle=pb.BattleVerifyStateResponse(state=3)
        with tempfile.TemporaryDirectory()as root,self.patches():
            service=SyncService(root,[idle,fixtures.FINAL,fixtures.FINAL,idle],reverse_contents=True)
            self.assertTrue(run_totalwar(service,{})['verified'])
            self.assertEqual([n for n,_ in service.sent],['TotalWarDeckSave','AllCharRefresh','TotalWarBattleStart','TotalWarBattleEnd','BattleExit'])

    def test_duplicate_server_contents_stops_after_save_before_refresh(self):
        with tempfile.TemporaryDirectory()as root,self.patches():
            service=SyncService(root,[pb.BattleVerifyStateResponse(state=3)],duplicate_contents=True)
            with self.assertRaises(WorkflowFailure):run_totalwar(service,{})
            self.assertEqual([n for n,_ in service.sent],['TotalWarDeckSave'])

    def test_save_only_resume_never_repeats_save_and_only_then_refreshes(self):
        idle=pb.BattleVerifyStateResponse(state=3)
        with tempfile.TemporaryDirectory()as source,tempfile.TemporaryDirectory()as target,self.patches():
            first=SyncService(source,[idle]);stops=iter([False,True]);first.stopped=lambda:next(stops)
            with self.assertRaises(WorkflowFailure):run_totalwar(first,{})
            self.assertEqual([n for n,_ in first.sent],['TotalWarDeckSave'])
            self.assertTrue(permanent_recovery_status(self.case(source))['can_resume'])
            second=SyncService(target,[idle,idle,fixtures.FINAL,fixtures.FINAL,idle],synced=True,reverse_contents=True)
            result=resume_permanent(second,self.case(source))
            self.assertTrue(result['resumed'])
            self.assertEqual([n for n,_ in second.sent],['AllCharRefresh','TotalWarBattleStart','TotalWarBattleEnd','BattleExit'])

    def test_manual_team_save_accepts_reordered_contents_without_extra_save(self):
        with tempfile.TemporaryDirectory()as root,self.patches():
            service=SyncService(root,[],reverse_contents=True)
            desired=clone(service.deck);desired.deck_info.add(inven_index=22,char_inven_index=10,play_type=1)
            from google.protobuf.json_format import MessageToDict
            value=dict(expected=signature(service.deck),configuration=MessageToDict(desired,preserving_proto_field_name=True))
            result=_configuration(service,'totalwar_team',value)
            self.assertEqual(result['verification']['checks'],['deck','equipment'])
            self.assertEqual([n for n,_ in service.sent],['TotalWarDeckSave'])

    def test_manual_team_reconciliation_accepts_reordered_contents_without_mutation(self):
        with tempfile.TemporaryDirectory()as source,tempfile.TemporaryDirectory()as target,self.patches():
            first=SyncService(source,[],bad_postcheck=True)
            desired=clone(first.deck);desired.deck_info.add(inven_index=22,char_inven_index=10,play_type=1)
            from google.protobuf.json_format import MessageToDict
            value=dict(expected=signature(first.deck),configuration=MessageToDict(desired,preserving_proto_field_name=True))
            with self.assertRaises(WorkflowFailure):_configuration(first,'totalwar_team',value)
            case=dict(name='totalwar_team',evidence=source,parameters=value,**fixtures.CONTEXT)
            second=SyncService(target,[],synced=True,reverse_contents=True)
            result=reconcile_permanent(second,case)
            self.assertTrue(result['resolved']);self.assertTrue(all(result['checks'].values()))
            self.assertEqual(second.sent,[])

    def test_save_refresh_resume_repeats_neither_completed_step(self):
        idle=pb.BattleVerifyStateResponse(state=3)
        with tempfile.TemporaryDirectory()as source,tempfile.TemporaryDirectory()as target,self.patches():
            first=SyncService(source,[idle]);stops=iter([False,False,True]);first.stopped=lambda:next(stops)
            with self.assertRaises(WorkflowFailure):run_totalwar(first,{})
            self.assertEqual([n for n,_ in first.sent],['TotalWarDeckSave','AllCharRefresh'])
            second=SyncService(target,[idle,fixtures.FINAL,fixtures.FINAL,idle],synced=True)
            resume_permanent(second,self.case(source))
            self.assertEqual([n for n,_ in second.sent],['TotalWarBattleStart','TotalWarBattleEnd','BattleExit'])

    def test_missing_save_receipt_or_changed_current_inventory_cannot_resume(self):
        idle=pb.BattleVerifyStateResponse(state=3)
        for missing in (True,False):
            with self.subTest(missing=missing),tempfile.TemporaryDirectory()as source,tempfile.TemporaryDirectory()as target,self.patches():
                first=SyncService(source,[idle]);stops=iter([False,True]);first.stopped=lambda:next(stops)
                with self.assertRaises(WorkflowFailure):run_totalwar(first,{})
                second=SyncService(target,[idle],synced=True)
                if missing:(Path(source)/'permanent-001-TotalWarDeckSave-response.private.pb').unlink()
                else:
                    read=second.read
                    second.read=lambda name,**kw:pb.CostumeInfoResponse()if name=='CostumeInfo'else read(name,**kw)
                with self.assertRaises(ValueError):resume_permanent(second,self.case(source))
                self.assertEqual(second.sent,[])


if __name__=='__main__':unittest.main()
