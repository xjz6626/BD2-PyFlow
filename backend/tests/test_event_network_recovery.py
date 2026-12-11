"""A missing round reply must refresh server state instead of deadlocking daily."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

import protos_pb2 as pb
from google.protobuf.message import DecodeError
from test_event_round_cancellation import round_fixture
from test_event_start_rejection import Service,record,save,CONTEXT
from assistant_event_round_cancellation import (
    load_event_network_recovery,recover_event_network_recovery,
    verify_event_network_recovery,event_network_recovery_status,NETWORK_PROOF,
    load_event_worker_recovery,recover_event_worker_recovery,verify_event_worker_recovery)
from battle_engine.pve_resume import recovery_status,event_entry_recovery


def network_fixture(root):
    case,baseline,wallet,rows=round_fixture(root,polls=0)
    request=pb.BattleStartRequest(battle_index=7001)
    raw=request.SerializeToString(deterministic=True)
    (root/'combat-request-turn-2.private.pb').write_bytes(raw)
    plan=json.loads((root/'combat-context.private.json').read_text())['plan']
    save(root/'combat-send-turn-2.private.json',dict(context=CONTEXT,phase='turn-2',plan=plan,
        request_sha256=hashlib.sha256(raw).hexdigest()))
    record(root,rows,'BattleStart',request,None)
    (root/(rows[-1]['prefix']+'.wire-response.private.txt')).unlink()
    rows[-1]['transport']={'path':'/BattleStart','request_seq':2_000_000_000+len(rows),'transport_error':'ProxyError'}
    save(root/'ledger.private.json',rows)
    return case,baseline,wallet,rows


class NetworkRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.case,self.baseline,self.wallet,self.rows=network_fixture(self.root/'original')

    def service(self,name='refresh',**kw):return Service(self.root/name,self.baseline,self.wallet,**kw)

    def test_unknown_second_round_is_refreshable_without_replaying_it(self):
        before=load_event_network_recovery(self.case['evidence'])['hashes']
        self.assertTrue(recovery_status(self.case['evidence'])['can_resume'])
        self.assertTrue(event_network_recovery_status(self.case)['network_refresh'])
        self.assertIs(event_entry_recovery(self.case),recover_event_network_recovery)
        service=self.service(active=True)
        result=recover_event_network_recovery(service,self.case)
        self.assertTrue(result['resolved']);self.assertFalse(result['battle_completed'])
        self.assertEqual(service.sent,[('BattleExit',pb.BattleExitRequest(is_resume_cancel=True))])
        self.assertEqual(result['free_event_ap_spent'],0)
        self.assertTrue(verify_event_network_recovery(self.case['evidence'],service.api.client.directory)['resolved'])
        self.assertEqual(before,load_event_network_recovery(self.case['evidence'])['hashes'])

    def test_lost_first_start_reply_also_refreshes_without_a_local_boundary(self):
        source=self.root/'first-start'
        case,baseline,wallet,rows=round_fixture(source,polls=0)
        last=rows[-1];last.update(decoded=False)
        last['transport']={'path':'/BattleStart','request_seq':2_000_000_000+len(rows),'transport_error':'ProxyError'}
        for name in (last['prefix']+'.response.private.pb',last['prefix']+'.wire-response.private.txt',
                     'combat-received-turn-1.private.pb','native-boundary.private.json'):
            (source/name).unlink()
        save(source/'ledger.private.json',rows)
        service=Service(self.root/'first-refresh',baseline,wallet,active=True)
        result=recover_event_network_recovery(service,case)
        self.assertTrue(result['resolved'])
        self.assertEqual([n for n,p in service.sent],['BattleExit'])

    def test_server_already_inactive_refreshes_without_any_mutation(self):
        service=self.service()
        result=recover_event_network_recovery(service,self.case)
        self.assertTrue(result['resolved']);self.assertEqual(service.sent,[])
        self.assertFalse(result['cancelled']);self.assertFalse(result['cleanup_receipt_available'])
        self.assertTrue((service.api.client.directory/NETWORK_PROOF).is_file())
        self.assertEqual(len(service.rows),24)

    def test_lost_cleanup_response_refreshes_current_inactive_state_without_resend(self):
        first=self.service(active=True,failure='unknown')
        with self.assertRaises(TimeoutError):recover_event_network_recovery(first,self.case)
        second=self.service('recheck')
        result=recover_event_network_recovery(second,self.case)
        self.assertTrue(result['resolved']);self.assertEqual(second.sent,[])
        self.assertFalse(result['cleanup_receipt_available']);self.assertFalse(result['cancelled'])
        self.assertEqual(len(first.sent),1)

    def test_progress_payment_or_active_verifier_drift_never_cleans_another_battle(self):
        for change in ('payment','progress','battle','asset'):
            with self.subTest(change=change):
                service=self.service(change,active=True,change=change)
                with self.assertRaises(ValueError):recover_event_network_recovery(service,self.case)
                self.assertEqual(service.sent,[])

    def test_changed_unknown_request_or_source_version_is_rejected(self):
        with self.assertRaises(ValueError):load_event_network_recovery(self.case['evidence'],dict(CONTEXT,data_version='other'))
        (Path(self.case['evidence'])/'combat-request-turn-2.private.pb').write_bytes(b'changed')
        with self.assertRaises((ValueError,DecodeError)):load_event_network_recovery(self.case['evidence'])


class WorkerRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name)
        self.original=self.root/'original'
        self.case,self.baseline,self.wallet,rows=network_fixture(self.original)
        rows.pop()
        phase='turn-2'
        request=pb.BattleStartRequest.FromString((self.original/f'combat-request-{phase}.private.pb').read_bytes())
        response=pb.BattleStartResponse(battle_random_seed=42)
        record(self.original,rows,'BattleStart',request,response)
        (self.original/f'combat-received-{phase}.private.pb').write_bytes(response.SerializeToString())
        save(self.original/'pve-rounds-failure.private.json',dict(exception='Headless Unity presentation failure'))
        login=next(row for row in rows if row['path']=='/LoginUser')
        login.update(transport={},wallet_purpose='event_shop',arena_wallet_phase='combat-before')
        wallet=self.original/Path(login['prefix']).parent
        (wallet/'session-before.private.json').unlink()
        (wallet/'login-result.private.json').unlink()
        save(self.original/'ledger.private.json',rows)

    def test_acknowledged_round_is_refreshed_once_without_replay_or_payment(self):
        self.assertIs(event_entry_recovery(self.case),recover_event_worker_recovery)
        self.assertTrue(recovery_status(self.original)['worker_refresh'])
        before=load_event_worker_recovery(self.original)['hashes']
        recovery=Service(self.root/'recovery',self.baseline,self.wallet,active=True)
        value=recover_event_worker_recovery(recovery,self.case)
        self.assertTrue(value['worker_refresh'])
        self.assertFalse(value['battle_completed'])
        self.assertEqual(value['free_event_ap_spent'],0)
        self.assertEqual(recovery.sent,[('BattleExit',pb.BattleExitRequest(is_resume_cancel=True))])
        verified=verify_event_worker_recovery(self.original,recovery.api.client.directory)
        self.assertEqual(verified['source_sha256'],before)

    def test_never_cancels_when_verifier_still_has_a_result(self):
        recovery=Service(self.root/'recovery',self.baseline,self.wallet,active=True,change='battle')
        with self.assertRaises(ValueError):recover_event_worker_recovery(recovery,self.case)
        self.assertEqual(recovery.sent,[])

    def test_missing_last_receipt_does_not_become_zero_effect_proof(self):
        (self.original/'combat-received-turn-2.private.pb').unlink()
        recovery=Service(self.root/'recovery',self.baseline,self.wallet,active=True)
        with self.assertRaises(ValueError):recover_event_worker_recovery(recovery,self.case)
        self.assertEqual(recovery.sent,[])


if __name__=='__main__':unittest.main()
