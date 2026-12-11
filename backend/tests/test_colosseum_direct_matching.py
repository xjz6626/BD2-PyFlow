"""Direct/choice source branches and repeated recovery, zero HTTP."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import protos_pb2 as pb
from assistant_permanent_combat import (ModeLedger,run_colosseum,_colosseum_match_target,
    _colosseum_started_opponent)
from assistant_permanent_recovery import (permanent_recovery_status,reconcile_permanent,
    resume_permanent)
from game_workflows import WorkflowFailure,WorkflowPrecondition
from permanent_combat_rules import colosseum_match_type
from test_permanent_recovery_workflows import GoldenService,CONTEXT

IDLE=pb.BattleVerifyStateResponse(state=3)
FINAL=pb.BattleVerifyStateResponse(state=3,team_type=1,
    blue_char_info=[dict(inven_index=10,id=100,costume_inven_index=11,costume_id=101,hp=1)],
    red_char_info=[dict(inven_index=20,id=200,costume_inven_index=21,costume_id=201)])


class DirectService(GoldenService):
    def __init__(self,directory,states):
        super().__init__(directory,states)
        original=self.tables.rows.side_effect
        self.mode=0;self.missing_enemy=False
        self.tables.rows.side_effect=lambda name:({1:NS(groupId=1,ruleType=3,ruleValue=[self.mode])}
            if name=='ColosseumRuleGroupTable'else original(name))
    def mutation(self,name,**params):
        if name=='ColosseumBattleMatching':
            request=params.get('request')or pb.ColosseumBattleMatchingRequest(**params)
            self.sent.append((name,deepcopy(request)))
            return pb.ColosseumBattleMatchingResponse(user_vp=100,first_attack_team=2,match_reload_count=1)
        if name=='ColosseumBattleStart'and self.missing_enemy:
            self.sent.append((name,deepcopy(params['request'])))
            return pb.ColosseumBattleStartResponse()
        return super().mutation(name,**params)


class ColosseumDirectMatchingTests(unittest.TestCase):
    def case(self,root):return dict(name='colosseum_battle',evidence=root,parameters=dict(count=1),**CONTEXT)
    def matching_only(self,root):
        first=DirectService(root,[IDLE])
        with patch('assistant_permanent_combat._colosseum_match_target',side_effect=WorkflowFailure('offline interruption',reconciliation_required=True)):
            with self.assertRaises(WorkflowFailure):run_colosseum(first,dict(count=1))
        self.assertEqual([n for n,_ in first.sent],['ColosseumBattleMatching'])
        return first

    def test_current_source_defaults_and_unknown_match_rule_fail_closed(self):
        with tempfile.TemporaryDirectory()as root:
            service=DirectService(root,[])
            self.assertEqual(colosseum_match_type(service.tables,4),0)
            service.mode=1;self.assertEqual(colosseum_match_type(service.tables,4),1)
            service.mode=2
            with self.assertRaises(WorkflowPrecondition):colosseum_match_type(service.tables,4)
            service.tables.rows.side_effect=lambda name:({'ColosseumSeasonTable':{4:NS(ruleGroupId=1)},'ColosseumRuleGroupTable':{}}[name])
            self.assertEqual(colosseum_match_type(service.tables,4),0)

    def test_direct_empty_matching_starts_owner_zero_then_uses_real_start_team(self):
        with tempfile.TemporaryDirectory()as root:
            service=DirectService(root,[IDLE,FINAL,FINAL,FINAL,IDLE])
            result=run_colosseum(service,dict(count=1))
            self.assertEqual([n for n,_ in service.sent],['ColosseumBattleMatching','ColosseumBattleStart','ColosseumBattleEnd','BattleExit'])
            self.assertFalse(service.sent[0][1].is_reload)
            self.assertEqual(service.sent[1][1].enemy_owner_index,0)
            self.assertEqual(result['completed'],1)
            self.assertTrue(all(result['matches'][0]['checks'].values()))

    def test_choice_mode_never_falls_back_to_direct_for_empty_candidates(self):
        with tempfile.TemporaryDirectory()as root:
            service=DirectService(root,[IDLE]);service.mode=1
            with self.assertRaisesRegex(WorkflowFailure,'choice matching returned no opponent'):run_colosseum(service,dict(count=1))
            self.assertEqual([n for n,_ in service.sent],['ColosseumBattleMatching'])

    def test_direct_start_requires_real_typed_enemy_before_verifier_or_end(self):
        with tempfile.TemporaryDirectory()as root:
            service=DirectService(root,[IDLE]);service.missing_enemy=True
            with self.assertRaisesRegex(WorkflowFailure,'direct Start returned no opponent'):run_colosseum(service,dict(count=1))
            self.assertEqual([n for n,_ in service.sent],['ColosseumBattleMatching','ColosseumBattleStart'])

    def test_original_matching_check_only_reads_and_keeps_pending_battle_goal(self):
        with tempfile.TemporaryDirectory()as root,tempfile.TemporaryDirectory()as check:
            self.matching_only(root);service=DirectService(check,[IDLE])
            result=reconcile_permanent(service,self.case(root))
            self.assertFalse(result['resolved']);self.assertTrue(result['can_resume']);self.assertEqual(service.sent,[])

    def test_matching_start_failure_then_second_resume_never_reissues_either(self):
        with tempfile.TemporaryDirectory()as root,tempfile.TemporaryDirectory()as recovery,tempfile.TemporaryDirectory()as second:
            self.matching_only(root)
            # The first continuation sends a new Start into a different HTTP
            # job directory, while ModeLedger persists its single-send claim
            # and typed receipt alongside the original Matching evidence.
            service=DirectService(recovery,[IDLE,pb.BattleVerifyStateResponse(state=1)]);service.stop=True
            with self.assertRaises(ValueError):resume_permanent(service,self.case(root))
            self.assertEqual([n for n,_ in service.sent],['ColosseumBattleStart'])
            self.assertEqual(service.sent[0][1].enemy_owner_index,0)
            self.assertTrue((Path(root)/'permanent-002-ColosseumBattleStart-response.private.pb').is_file())
            self.assertTrue(permanent_recovery_status(self.case(root))['can_resume'])
            checked=DirectService(second,[])
            self.assertFalse(reconcile_permanent(checked,self.case(root))['resolved'])
            self.assertEqual(checked.sent,[])
            last=DirectService(second,[FINAL,FINAL,IDLE])
            result=resume_permanent(last,self.case(root))
            self.assertEqual([n for n,_ in last.sent],['ColosseumBattleEnd','BattleExit'])
            self.assertTrue(result['resumed'])
            self.assertEqual(len(list(Path(root).glob('permanent-*-claim.private.json'))),4)

    def test_missing_new_start_receipt_blocks_further_resume_and_never_resends(self):
        with tempfile.TemporaryDirectory()as root,tempfile.TemporaryDirectory()as recovery:
            self.matching_only(root);service=DirectService(recovery,[IDLE,pb.BattleVerifyStateResponse(state=1)]);service.stop=True
            with self.assertRaises(ValueError):resume_permanent(service,self.case(root))
            (Path(root)/'permanent-002-ColosseumBattleStart-response.private.pb').unlink()
            self.assertFalse(permanent_recovery_status(self.case(root))['can_resume'])
            last=DirectService(recovery,[])
            with self.assertRaises(ValueError):resume_permanent(last,self.case(root))
            self.assertEqual(last.sent,[])

    def test_changed_user_or_free_ticket_prevents_original_start(self):
        for changed in ('user','cost'):
            with self.subTest(changed=changed),tempfile.TemporaryDirectory()as root,tempfile.TemporaryDirectory()as recovery:
                self.matching_only(root);service=DirectService(recovery,[IDLE]);original=service.read
                def read(name,**params):
                    result=original(name,**params)
                    if changed=='user'and name=='ColosseumUserInfo':result.base_info.win_count+=1
                    if changed=='cost'and name=='ChargeCostInfo':result.cost_time_info[0].cost_item_info.item_count-=1
                    return result
                service.read=read
                with self.assertRaisesRegex(ValueError,'原匹配后'):resume_permanent(service,self.case(root))
                self.assertEqual(service.sent,[])

    def test_original_real_empty_receipt_is_direct_by_its_actual_season(self):
        root=Path(__file__).resolve().parents[2]/'local-validation/2026-11-18/webui/live/20261118-014456-635207-63de6e0f32caf9d0'
        if not root.is_dir():self.skipTest('Original local evidence not installed')
        from game_catalog import NameCatalog
        catalog=NameCatalog()
        before=pb.ColosseumUserInfoResponse.FromString((root/'003-ColosseumUserInfo.response.private.pb').read_bytes())
        matched=pb.ColosseumBattleMatchingResponse.FromString((root/'009-ColosseumBattleMatching.response.private.pb').read_bytes())
        self.assertEqual(before.season,50);self.assertEqual(len(matched.enemyInfo),0)
        self.assertEqual(colosseum_match_type(catalog.tables,before.season),0)
        self.assertEqual(_colosseum_match_target(catalog.tables,before.season,matched),(0,None))

    def test_real_original_matching_copy_recovers_twice_without_changing_source(self):
        source=Path(__file__).resolve().parents[2]/'local-validation/2026-11-18/webui/live/20261118-014456-635207-63de6e0f32caf9d0'
        if not source.is_dir():self.skipTest('Original local evidence not installed')
        from game_catalog import NameCatalog
        tables=NameCatalog().tables
        names=['permanent-context.private.json','permanent-001-ColosseumBattleMatching-claim.private.json',
            'permanent-001-ColosseumBattleMatching-request.private.pb','permanent-001-ColosseumBattleMatching-response.private.pb']
        hashes={name:hashlib.sha256((source/name).read_bytes()).hexdigest()for name in names}
        with tempfile.TemporaryDirectory()as scratch:
            directory=Path(scratch);root=directory/'original';root.mkdir()
            # Copy only the frozen original Matching scope. A real root
            # acceptance continuation may independently append later claims.
            for path in source.iterdir():
                if path.is_file()and(path.name in names or path.name.startswith('permanent-observed-colosseum-0-')
                        and path.name!='permanent-observed-colosseum-0-verified.private.pb'):
                    shutil.copy2(path,root/path.name)
            context=json.loads((root/'permanent-context.private.json').read_text('utf8'))
            before=pb.ColosseumUserInfoResponse.FromString((root/'permanent-observed-colosseum-0-before.private.pb').read_bytes())
            costs=pb.ChargeCostInfoResponse.FromString((root/'permanent-observed-colosseum-0-costs.private.pb').read_bytes())
            deck=pb.ColosseumDeckInfoResponse.FromString((root/'permanent-observed-colosseum-0-deck.private.pb').read_bytes())
            chars=pb.CharInfoResponse.FromString((root/'permanent-observed-colosseum-0-characters.private.pb').read_bytes())
            costumes=pb.CostumeInfoResponse.FromString((root/'permanent-observed-colosseum-0-costumes.private.pb').read_bytes())
            owned={row.inven_index:row.id for row in chars.char_info}
            outfits={row.inven_index:row.id for row in costumes.costume_info}
            final=deepcopy(FINAL);del final.blue_char_info[:]
            final.blue_char_info.extend(pb.BattleCharDBInfo(inven_index=row.char_inven_index,
                id=owned[row.char_inven_index],costume_inven_index=row.costume_inven_index,
                costume_id=outfits[row.costume_inven_index],hp=1)for row in deck.deck_info if row.position>=0)
            case=dict(name='colosseum_battle',evidence=str(root),parameters=context['data']['parameters'],**context['context'])
            def service(job,states):
                result=DirectService(directory/job,states);result.api.client.directory.mkdir();result.tables=tables
                result.api.client.state_context=deepcopy(context['context']);base_read=result.read
                def read(name,**params):
                    if name=='ColosseumUserInfo':
                        value=deepcopy(before);value.base_info.vp+=20*result.settled;value.base_info.win_count+=result.settled;return value
                    if name=='ChargeCostInfo':
                        value=deepcopy(costs)
                        for row in value.cost_time_info:
                            if row.cost_item_info.type==52:row.cost_item_info.item_count-=result.settled
                        return value
                    return base_read(name,**params)
                result.read=read;return result
            with patch('requests.sessions.Session.request',side_effect=AssertionError('No real HTTP in original-evidence replay')):
                first=service('recovery-one',[IDLE,pb.BattleVerifyStateResponse(state=1)]);first.stop=True
                with self.assertRaises(ValueError):resume_permanent(first,case)
                self.assertEqual([n for n,_ in first.sent],['ColosseumBattleStart'])
                self.assertEqual(first.sent[0][1].enemy_owner_index,0)
                second=service('recovery-two',[final,final,IDLE])
                result=resume_permanent(second,case)
                self.assertTrue(result['resumed'])
                self.assertEqual([n for n,_ in second.sent],['ColosseumBattleEnd','BattleExit'])
            self.assertEqual(len(list(root.glob('permanent-*-claim.private.json'))),4)
        self.assertEqual({name:hashlib.sha256((source/name).read_bytes()).hexdigest()for name in names},hashes)


if __name__=='__main__':unittest.main()
