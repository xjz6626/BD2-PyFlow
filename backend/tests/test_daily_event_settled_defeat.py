"""Offline recovery keeps a settled event loss terminal for the daily plan."""
from copy import deepcopy
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

import protos_pb2 as pb
from assistant_daily import (DailyExecutionFailure,DailyPlanError,load_daily_checkpoint,
    resolve_daily_step,run_daily,validate_daily_resume)
from game_catalog import NameCatalog
from test_daily_events import LocalEvents
from test_daily_resources_v2 import parameters


class SettledDailyEventTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        no_network=patch.object(socket,'socket',side_effect=AssertionError('Offline daily recovery only'))
        no_network.start();self.addCleanup(no_network.stop)

    def interrupted_fifth(self,won):
        service=LocalEvents(self.root/'original',self.catalog,rice=90,torch=60,arena=40)
        service.fill_stages(normal=15,hard=0);service.fail_after=5
        execute=service.run
        def run(name,params):
            if name=='event_battle' and service.actions==4:service.wins=won
            return execute(name,params)
        service.run=run
        selected=parameters('daily_hunt','daily_torch','arena','daily_event_battle','daily')
        with self.assertRaises(DailyExecutionFailure):run_daily(service,selected)
        cp=load_daily_checkpoint(self.root/'original')
        step=next(s for s in cp['steps'] if s['name']=='daily_event_battle')
        self.assertEqual(step['status'],'uncertain')
        self.assertEqual(step['event_ap_spent'],4)
        self.assertEqual(step['event_state']['current']['parameters'],dict(uid=902,id=5))
        self.assertEqual([r['spent']for r in step['event_state']['completed']],[1,1,1,1])
        self.assertEqual((cp['budget']['free_rice_spent'],cp['budget']['free_torch_spent'],
            cp['budget']['free_arena_tickets_spent']),(90,60,40))
        return service,cp,step

    def postcheck(self,source,*,free=None):
        checked=LocalEvents(self.root/'check',self.catalog)
        checked.stage_progress=deepcopy(source.stage_progress)
        checked.balances[30]=source.balances[30] if free is None else free
        checked.emit('BattleVerifyState',pb.BattleVerifyStateResponse(state=3),pb.BattleVerifyStateRequest())
        checked.read('PackEventBattleInfo',event_uid=[902]);checked.wallet('recovery')
        return checked

    def resolve(self,current,checked):
        return resolve_daily_step(self.root/'original',evidence=checked.api.client.directory,
            outcome='completed',result=dict(resolved=True),battle_source=current['evidence'])

    def assert_continuation(self,source,cp,spent):
        validate_daily_resume(cp,cp['parameters'],account='test-a',data_version='v1')
        prior={s['name']:deepcopy(s)for s in cp['steps']if s['name']in('daily_hunt','daily_torch','arena')}
        continued=LocalEvents(self.root/'next',self.catalog,rice=777,torch=777,arena=777)
        continued.stage_progress=deepcopy(source.stage_progress)
        continued.balances[30]=source.balances[30]
        result=run_daily(continued,cp['parameters'],resume_from=self.root/'original')
        self.assertEqual(continued.executed,[('daily',{})])
        self.assertEqual(result['summary']['free_event_ap_spent'],spent)
        self.assertEqual((result['summary']['free_rice_spent'],result['summary']['free_torch_spent'],
            result['summary']['free_arena_tickets_spent']),(90,60,40))
        for name,before in prior.items():
            self.assertEqual(next(s for s in result['steps']if s['name']==name),before)
        return result

    def test_recovered_fifth_loss_finishes_activity_without_retry_or_blocking_claims(self):
        source,_,step=self.interrupted_fifth(False)
        current=step['event_state']['current'];child=Path(current['evidence'])
        frozen={p.name:p.read_bytes()for p in child.iterdir()if p.is_file()}
        self.resolve(current,self.postcheck(source))
        cp=load_daily_checkpoint(self.root/'original')
        step=next(s for s in cp['steps']if s['name']=='daily_event_battle')
        self.assertEqual(step['status'],'completed')
        self.assertTrue(step['result']['stopped_on_defeat'])
        self.assertEqual(step['reason'],step['result']['reason'])
        self.assertEqual(step['finished_at'],step['resolution']['resolved_at'])
        self.assertIsNone(step['event_state']['current'])
        self.assertEqual(step['event_state']['completed'][-1]['spent'],0)
        self.assertEqual(cp['budget']['free_event_ap_spent'],4)
        result=self.assert_continuation(source,cp,4)
        self.assertTrue(next(s for s in result['steps']if s['name']=='daily_event_battle')['result']['stopped_on_defeat'])
        self.assertEqual(frozen,{p.name:p.read_bytes()for p in child.iterdir()if p.is_file()})

    def test_recovered_fifth_victory_accounts_only_one_ap_and_does_not_reopen_battle(self):
        source,_,step=self.interrupted_fifth(True)
        self.resolve(step['event_state']['current'],self.postcheck(source))
        cp=load_daily_checkpoint(self.root/'original')
        step=next(s for s in cp['steps']if s['name']=='daily_event_battle')
        self.assertEqual(step['status'],'partial')
        self.assertNotIn('stopped_on_defeat',step['result'])
        self.assertEqual(step['event_state']['completed'][-1]['spent'],1)
        self.assertEqual(cp['budget']['free_event_ap_spent'],5)
        self.assert_continuation(source,cp,5)

    def test_recovered_defeat_with_payment_mismatch_keeps_original_uncertainty(self):
        source,_,step=self.interrupted_fifth(False)
        path=self.root/'original'/'daily-checkpoint.private.json';before=path.read_bytes()
        with self.assertRaisesRegex(DailyPlanError,'后查未全部通过'):
            self.resolve(step['event_state']['current'],self.postcheck(source,free=0))
        self.assertEqual(path.read_bytes(),before)

    def test_unknown_settlement_result_cannot_finish_or_release_daily_activity(self):
        source,_,step=self.interrupted_fifth(False)
        current=step['event_state']['current'];child=Path(current['evidence'])
        ended=pb.BattleEndResponse.FromString((child/'combat-received-end.private.pb').read_bytes())
        ended.battle_result=0;(child/'combat-received-end.private.pb').write_bytes(ended.SerializeToString())
        path=self.root/'original'/'daily-checkpoint.private.json';before=path.read_bytes()
        with self.assertRaisesRegex(DailyPlanError,'胜负未确认'):
            self.resolve(current,self.postcheck(source))
        self.assertEqual(path.read_bytes(),before)

    def test_settlement_response_disagreeing_with_submitted_result_cannot_end_activity(self):
        source,_,step=self.interrupted_fifth(False)
        current=step['event_state']['current'];child=Path(current['evidence'])
        ended=pb.BattleEndResponse.FromString((child/'combat-received-end.private.pb').read_bytes())
        ended.battle_result=1;(child/'combat-received-end.private.pb').write_bytes(ended.SerializeToString())
        path=self.root/'original'/'daily-checkpoint.private.json';before=path.read_bytes()
        with self.assertRaisesRegex(DailyPlanError,'原提交不一致'):
            self.resolve(current,self.postcheck(source))
        self.assertEqual(path.read_bytes(),before)


if __name__=='__main__':unittest.main()
