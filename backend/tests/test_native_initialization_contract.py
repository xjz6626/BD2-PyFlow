"""Source initialization regressions: no UI input may replace original entry."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from battle_engine.initialization import INITIALIZATION_PROOF,valid_initialization,validate_initialization_scripts
from battle_engine.native_pve import NativePveDriver,ROOT,CLIENT_SHA
from event_combat import EventCombatFlow
from game_workflows import WorkflowFailure
from backend.tests.test_event_combat import FakeAPI,ContractDriver


class NativeInitializationTests(unittest.TestCase):
    def test_source_wrapper_manifest_pins_all_three_actual_entry_scripts(self):
        value=validate_initialization_scripts(ROOT,CLIENT_SHA)
        self.assertEqual(len(value['scripts']),3)
        with tempfile.TemporaryDirectory()as temp:
            root=Path(temp);(root/'tools').mkdir()
            for name in ['native_battle_initialization.json',*value['scripts']]:
                shutil.copyfile(ROOT/'tools'/name,root/'tools'/name)
            validate_initialization_scripts(root,CLIENT_SHA)
            with(root/'tools/native_permanent_rounds.ps1').open('a',encoding='utf8')as stream:stream.write('\n# drift')
            with self.assertRaisesRegex(ValueError,'wrapper changed'):validate_initialization_scripts(root,CLIENT_SHA)

    def test_missing_false_integer_or_changed_il_cannot_claim_true_native_initialization(self):
        self.assertTrue(valid_initialization(dict(INITIALIZATION_PROOF)))
        for change in(None,False,1,'setter','getter','contract'):
            value=dict(INITIALIZATION_PROOF)
            if change is None:value=None
            elif change in('setter','getter'):value[change+'_il']='modified'
            elif change=='contract':value['contract']='user-provided-flag'
            else:value['is_battle_playing']=change
            self.assertFalse(valid_initialization(value))

    def test_worker_ready_requires_actual_entry_readback_and_boundaries_keep_it(self):
        for proven in(False,True):
            with self.subTest(proven=proven),tempfile.TemporaryDirectory()as temp:
                driver=NativePveDriver(NS(mode=24,pack_id=1,battle_deck=1),{},temp)
                value=dict(kind='ready')
                if proven:value['source_initialization']=dict(INITIALIZATION_PROOF)
                driver.inbox.put(value)
                if not proven:
                    with self.assertRaisesRegex(RuntimeError,'initialization'):driver._receive()
                else:
                    driver._receive();driver.last_request=pb.BattleStartRequest(battle_index=1);driver.last_response=pb.BattleStartResponse(battle_random_seed=-7)
                    driver.action=dict(kind='round',state={},source_initialization=dict(INITIALIZATION_PROOF));driver._save_boundary()
                    saved=json.loads((Path(temp)/'native-boundary.private.json').read_text('utf8'))
                    self.assertEqual(saved['source_initialization'],INITIALIZATION_PROOF)

    def test_source_terminal_only_repolls_inprogress_and_never_repeats_start(self):
        for final in(3,4):
            with self.subTest(final=final):
                plan=NS(mode=16,pack_id=3003,battle_deck=99,enter_parameters=lambda:dict(battle_mode=16,battle_deck=99))
                driver=ContractDriver(plan,rounds=1);driver.requires_round_verification=False;driver.terminal_verification_attempts=30
                driver.verify_server_state=lambda state:state.state==3
                replies=[('BattleVerifyState',pb.BattleVerifyStateResponse(state=3)),
                    ('BattleEnter',pb.BattleEnterResponse(battle_deck=99,engine_type=pb.BATTLE_ENGINE_V2)),
                    ('SupporterBattleInfo',pb.SupporterBattleInfoResponse()),('BattleStart',pb.BattleStartResponse(battle_random_seed=-7)),
                    ('BattleVerifyState',pb.BattleVerifyStateResponse(state=1)),('BattleVerifyState',pb.BattleVerifyStateResponse(state=final))]
                if final==3:replies.extend([('BattleEnd',pb.BattleEndResponse(battle_result=1)),('BattleExit',pb.BattleExitResponse()),('BattleVerifyState',pb.BattleVerifyStateResponse(state=3))])
                api=FakeAPI(replies)
                with patch('event_combat.time.sleep'):
                    if final==3:EventCombatFlow(api,plan,driver).run(lambda ended:dict(verified=True))
                    else:
                        with self.assertRaises(WorkflowFailure):EventCombatFlow(api,plan,driver).run(lambda ended:dict(verified=True))
                self.assertEqual(sum(name=='BattleStart'for name,_ in api.calls),1)
                self.assertEqual(sum(name=='BattleEnd'for name,_ in api.calls),int(final==3))


if __name__=='__main__':unittest.main()
