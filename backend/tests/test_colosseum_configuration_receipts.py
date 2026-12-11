"""Actual 6D51 team-only contract and recovery of ignored legacy targets."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_permanent_combat import ModeLedger,_configuration
from assistant_permanent_recovery import reconcile_permanent
from battle_engine.inputs import clone
from game_workflows import WorkflowPrecondition
from permanent_combat_rules import signature

ROOT=Path(__file__).resolve().parents[2]
CONTEXT=dict(account='offline-account',data_version='offline-design')
DECK=[dict(char_inven_index=10,costume_inven_index=11,position=0,sequence=1)]


class ConfigService:
    def __init__(self,directory):
        self.api=NS(client=NS(directory=Path(directory),state_context=dict(CONTEXT)))
        self.before=pb.ColosseumDeckInfoResponse(deck_item_info=[dict(char_inven_index=10,connect_potential_costume=105)])
        self.after=pb.ColosseumDeckInfoResponse(deck_info=DECK,deck_item_info=self.before.deck_item_info)
        self.current=self.before;self.sent=[];self.reads=[]
        self.tables=Mock()
        self.tables.get.side_effect=lambda n,k:NS(uniqueCharId=1)if n=='CharTable'else NS(useUniqueCharId=1)
    def read(self,name,**params):
        self.reads.append(name)
        if name=='ColosseumDeckInfo':return clone(self.current)
        if name=='CharInfo':return pb.CharInfoResponse(char_info=[dict(inven_index=10,id=100)])
        if name=='CostumeInfo':return pb.CostumeInfoResponse(costume_info=[dict(inven_index=11,id=101)])
        if name=='ColosseumUserInfo':return pb.ColosseumUserInfoResponse(season=50)
        raise AssertionError(name)
    def mutation(self,name,**params):
        self.sent.append((name,clone(params['request'])))
        self.current=self.after
        return getattr(pb,name+'Response')()
    def verified(self,name,value,checks):return dict(value,checks=list(checks))
    def export(self,value):return value


class ColosseumConfigurationReceiptTests(unittest.TestCase):
    def test_new_team_save_sends_only_actual_client_fields(self):
        with tempfile.TemporaryDirectory()as root,patch('assistant_permanent_combat._colosseum_deck_check'):
            service=ConfigService(root)
            value=dict(expected=signature(service.before),configuration=dict(deck_info=DECK,battle_power=123))
            result=_configuration(service,'colosseum_team',value)
            self.assertEqual(result['checks'],['deck'])
            self.assertEqual(len(service.sent),1)
            name,request=service.sent[0]
            self.assertEqual(name,'ColosseumDeckSave')
            self.assertEqual(list(request.contents_item_info),[])
            self.assertEqual(request.battle_power,123)
            self.assertNotIn('EquipInfo',service.reads)

    def test_new_unsupported_equipment_or_connection_target_never_sends(self):
        for content in([dict(char_inven_index=10,equip_info=[dict(equip_inven_index=70)])],
                       [dict(char_inven_index=10,connect_potential_costume=103)]):
            with self.subTest(content=content),tempfile.TemporaryDirectory()as root:
                service=ConfigService(root)
                value=dict(expected=signature(service.before),configuration=dict(deck_info=DECK,contents_item_info=content))
                with self.assertRaisesRegex(WorkflowPrecondition,'不支持'):_configuration(service,'colosseum_team',value)
                self.assertEqual(service.sent,[])
                self.assertFalse(list(Path(root).glob('*claim*')))

    def original(self,root):
        service=ConfigService(root)
        params=dict(expected=signature(service.before),configuration=dict(deck_info=DECK,contents_item_info=[
            dict(char_inven_index=10,equip_info=[dict(equip_inven_index=70,equip_type=1)],connect_potential_costume=103)]))
        ledger=ModeLedger(service,'colosseum_team');ledger.context_file(dict(parameters=params))
        ledger.send('ColosseumDeckSave',**params['configuration'])
        return service,dict(name='colosseum_team',parameters=params,evidence=str(root),**CONTEXT)

    def test_acknowledged_legacy_target_resolves_as_explicit_partial_without_resend(self):
        with tempfile.TemporaryDirectory()as root:
            service,case=self.original(root)
            result=reconcile_permanent(service,case)
            self.assertTrue(result['resolved']);self.assertTrue(result['partial'])
            self.assertEqual(result['goals_incomplete'],['independent_equipment','connect_potential'])
            self.assertEqual(result['completed_goals'],['deck'])
            self.assertEqual(result['checks'],dict(deck=True))
            self.assertEqual(result['mutation_requests_sent'],0)
            self.assertEqual(result['original_evidence'],str(root))
            self.assertEqual(len(service.sent),1)

    def test_legacy_save_missing_response_or_current_deck_mismatch_stays_unresolved(self):
        with tempfile.TemporaryDirectory()as root:
            service,case=self.original(root)
            service.current=pb.ColosseumDeckInfoResponse()
            with self.assertRaisesRegex(ValueError,'战队保存'):reconcile_permanent(service,case)
            (Path(root)/'permanent-001-ColosseumDeckSave-response.private.pb').unlink()
            with self.assertRaisesRegex(ValueError,'未收到回执'):reconcile_permanent(service,case)
            self.assertEqual(len(service.sent),1)

    def test_legacy_save_cannot_resolve_a_different_account_or_extra_mutation(self):
        with tempfile.TemporaryDirectory()as root:
            service,case=self.original(root)
            with self.assertRaisesRegex(ValueError,'账号'):reconcile_permanent(service,dict(case,account='another'))
            ledger=ModeLedger(service,'colosseum_team',resume=True)
            ledger.send('ColosseumDeckSave',deck_info=DECK)
            with self.assertRaisesRegex(ValueError,'单次保存'):reconcile_permanent(service,case)

    def test_actual_20261118_team_receipt_reproduces_partial_without_network(self):
        root=ROOT/'local-validation/2026-11-18/webui/live/20261118-004421-487215-ed4be568619f29e5'
        if not root.is_dir():self.skipTest('Private live receipt is local validation evidence')
        saved=json.loads((root/'permanent-context.private.json').read_text('utf8'))
        service=ConfigService(root)
        service.api.client.state_context=saved['context']
        service.current=pb.ColosseumDeckInfoResponse.FromString((root/'008-ColosseumDeckInfo.response.private.pb').read_bytes())
        service.mutation=Mock(side_effect=AssertionError('Recovery must never resend'))
        case=dict(name='colosseum_team',parameters=saved['data']['parameters'],evidence=str(root),**saved['context'])
        result=reconcile_permanent(service,case)
        self.assertEqual(result['checks'],dict(deck=True))
        self.assertTrue(result['resolved']);self.assertTrue(result['partial'])
        self.assertEqual(result['goals_incomplete'],['independent_equipment','connect_potential'])
        service.mutation.assert_not_called()


if __name__=='__main__':unittest.main()
