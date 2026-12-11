"""Resume safety tests; mocks only, no live game calls."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from battle_engine.resume import resume_pvp
from game_workflows import WorkflowFailure


class ResumeTests(unittest.TestCase):
    def fixture(self, root):
        source=root/'match';source.mkdir()
        dest=root/'resume';dest.mkdir()
        state=pb.BattleVerifyStateResponse(state=3,team_type=1,blue_char_info=[pb.BattleCharDBInfo()],red_char_info=[pb.BattleCharDBInfo()])
        rows=[]
        names=['PvpBattleUserInfo','ChargeCostInfo','PvpBattleDeckInfo','CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo','PvpBattleMatching','BattleVerifyState']
        for i,name in enumerate(names):
            r=dict(path='/'+name,prefix=str(i)+'-'+name,status='returned',decoded=True,transport=dict(http_status=200,error_type=0))
            rows.append(r)
            msg=state if name=='BattleVerifyState' else getattr(pb,name+'Response')()
            if name=='PvpBattleUserInfo':msg.base_info.vp=100
            if name=='ChargeCostInfo':msg.cost_time_info.add().cost_item_info.CopyFrom(pb.ItemDBInfo(type=15,item_count=2))
            (source/(r['prefix']+'.response.private.pb')).write_bytes(msg.SerializeToString())
            if name=='PvpBattleMatching':
                (source/(r['prefix']+'.request.private.pb')).write_bytes(pb.PvpBattleMatchingRequest(boost_pvp_ticket=1).SerializeToString())
        (source/'ledger.private.json').write_text(json.dumps(rows),encoding='utf-8')
        provider=Mock(return_value=dict(battle_result=1,end_inven_index=[123]))
        provider.report.return_value=dict(finish=dict(battle_result=1),trace=[])
        provider.outcome=NS(final_turn=1);provider.battle=NS(trace=[])
        info=pb.PvpBattleUserInfoResponse();info.base_info.vp=100;info.base_info.win_count=1
        api=Mock();api.client.directory=dest
        costs=pb.ChargeCostInfoResponse();costs.cost_time_info.add().cost_item_info.CopyFrom(pb.ItemDBInfo(type=15,item_count=1))
        api.call.side_effect=[state,pb.PvpBattleEndResponse(battle_result=1),state,pb.BattleExitResponse(),pb.BattleVerifyStateResponse(state=3),info,costs]
        return source,dest,state,api,provider

    def test_resume_computes_then_checks_current_state_and_sends_end_once(self):
        with tempfile.TemporaryDirectory() as d:
            source,dest,state,api,provider=self.fixture(Path(d))
            def call(name,**params):
                self.assertTrue((dest/'calculation.private.json').exists())
                return values.pop(0)
            values=list(api.call.side_effect);api.call.side_effect=call
            with patch('battle_engine.resume.PythonPvpResultProvider',return_value=provider):
                result=resume_pvp(api,object(),source)
            self.assertEqual([c.args[0] for c in api.call.call_args_list],['BattleVerifyState','PvpBattleEnd','BattleVerifyState','BattleExit','BattleVerifyState','PvpBattleUserInfo','ChargeCostInfo'])
            self.assertEqual(result['battle_result'],1)
            self.assertTrue((dest/'completion.private.json').is_file())
            self.assertEqual(result['resource_changes'][0]['delta'],-1)

    def test_post_ticket_mismatch_keeps_lock_and_never_replays_settlement(self):
        with tempfile.TemporaryDirectory() as d:
            source,dest,state,api,provider=self.fixture(Path(d))
            values=list(api.call.side_effect)
            values[-1].cost_time_info[0].cost_item_info.item_count=2
            api.call.side_effect=values
            with patch('battle_engine.resume.PythonPvpResultProvider',return_value=provider),self.assertRaises(WorkflowFailure):
                resume_pvp(api,object(),source)
            self.assertEqual(sum(c.args[0]=='PvpBattleEnd' for c in api.call.call_args_list),1)

    def test_current_state_drift_never_sends_end(self):
        with tempfile.TemporaryDirectory() as d:
            source,dest,state,api,provider=self.fixture(Path(d))
            api.call.side_effect=[pb.BattleVerifyStateResponse(state=3)]
            with patch('battle_engine.resume.PythonPvpResultProvider',return_value=provider),self.assertRaises(WorkflowFailure):
                resume_pvp(api,object(),source)
            self.assertEqual([c.args[0] for c in api.call.call_args_list],['BattleVerifyState'])

    def test_prior_uncertain_end_is_never_resent(self):
        with tempfile.TemporaryDirectory() as d:
            source,dest,state,api,provider=self.fixture(Path(d))
            (source/'resume-attempts.private.json').write_text(json.dumps([dict(evidence=str(dest))]),encoding='utf-8')
            (dest/'ledger.private.json').write_text(json.dumps([dict(path='/PvpBattleEnd',status='pending')]),encoding='utf-8')
            with self.assertRaises(WorkflowFailure):resume_pvp(api,object(),source)
            api.call.assert_not_called()

    def test_missing_attempt_journal_requires_reconciliation(self):
        with tempfile.TemporaryDirectory() as d:
            source,dest,state,api,provider=self.fixture(Path(d))
            (source/'resume-attempts.private.json').write_text(json.dumps([dict(evidence=str(dest))]),encoding='utf-8')
            with self.assertRaises(WorkflowFailure):resume_pvp(api,object(),source)
            api.call.assert_not_called()


if __name__=='__main__':unittest.main()
