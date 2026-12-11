"""Offline wrong-pack regression: source cancellation is not a completed tower."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_field_rejection import CHAIN, tower_start_rejection, recover_tower_start_rejection
from assistant_permanent_combat import _field_pack_context, _castle
from assistant_permanent_recovery import permanent_recovery_status, reconcile_permanent, resume_permanent
from battle_engine.inputs import clone
from battle_engine.native_pve import encoded
from battle_engine.permanent import FieldPlan
from game_workflows import WorkflowPrecondition
from permanent_combat_rules import signature


CONTEXT = dict(account='offline-account', data_version='offline-version')


def write_json(path, value):
    path.write_text(json.dumps(value, sort_keys=True), encoding='utf8')


def fixture(root):
    root.mkdir()
    plan = FieldPlan(16, 10084, 3003, 0, 0, 84)
    baselines = {name: getattr(pb, name+'Response')() for name in CHAIN if name != 'BattleStart'}
    baselines['BattleVerifyState'].state = 3
    baselines['EvilCastleTowerInfo'].info.add(id=83, battle_mode=16)
    baselines['CharInfo'].char_info.add(inven_index=10, id=100)
    baselines['CostumeInfo'].costume_info.add(inven_index=11, id=101)
    baselines['EquipInfo'].equip_info.add(inven_index=12)
    baselines['BattleEnter'].CopyFrom(pb.BattleEnterResponse(battle_deck=10084, engine_type=pb.BATTLE_ENGINE_V2))
    native = dict(runtime=dict(mode=16, battle_enter_stage_id=84),
                  party=dict(raw_messages={name: encoded(baselines[name]) for name in
                                           ('CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')}))
    write_json(root/'native-input.private.json', native)
    write_json(root/'permanent-field-context.private.json', dict(
        plan=plan.__dict__, context=CONTEXT, native_input_sha256=signature(native),
        before=encoded(baselines['EvilCastleTowerInfo'])))
    entered = pb.BattleEnterRequest(**plan.enter_parameters())
    start = pb.BattleStartRequest(battle_index=10084,
        blue_char_info=[dict(inven_index=10, id=100, hp=100)], red_char_info=[dict(id=200, hp=100)])
    for phase, request in (('enter', entered), ('turn-1', start)):
        payload = request.SerializeToString(deterministic=True)
        (root/('combat-request-'+phase+'.private.pb')).write_bytes(payload)
        write_json(root/('combat-send-'+phase+'.private.json'), dict(
            phase=phase, plan=plan.__dict__, context=CONTEXT, request_sha256=signature(request)))
    (root/'combat-received-enter.private.pb').write_bytes(baselines['BattleEnter'].SerializeToString())
    rows = []
    error = 'Not Found Table Id \\n'+json.dumps(dict(tableName='BattleDeckTable3005', tableId=10084, callFunction='getDesignData'), separators=(',', ':'))
    for index, name in enumerate(CHAIN, 1):
        rejected = name == 'BattleStart'
        prefix = f'{index:03d}-{name}'
        request = clone(entered if name == 'BattleEnter' else start if rejected else
                        pb.SupporterBattleInfoRequest(battle_mode=16) if name == 'SupporterBattleInfo' else
                        getattr(pb, name+'Request')())
        request.seq = 100+index
        (root/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
        transport = dict(path='/'+name, request_seq=request.seq, http_status=200,
                         error_type=-9 if rejected else 0, error_message=error if rejected else '',
                         packet_code=14 if rejected else 1, server_now_time=1000+index)
        rows.append(dict(path='/'+name, prefix=prefix, status='returned', decoded=not rejected, transport=transport))
        if rejected:
            write_json(root/(prefix+'.wire-response.private.txt'), dict(errorType=-9, packetCode=14,
                errorMessage=error, length=0, data='', serverNowTime=1013, notify=None))
        else:
            (root/(prefix+'.response.private.pb')).write_bytes(baselines[name].SerializeToString())
    write_json(root/'ledger.private.json', rows)
    case = dict(name='tower_battle', evidence=str(root), parameters=dict(mode=16, stage_index=84), **CONTEXT)
    return case, baselines


class Service:
    def __init__(self, directory, baselines, *, active=False):
        directory.mkdir()
        self.api = NS(client=NS(directory=directory, state_context=dict(CONTEXT)))
        self.baselines = baselines
        self.active = {3005: active, 3003: active}
        self.calls, self.sent = [], []
        self.lost = False
        self.retain = False
    def read(self, name, **params):
        self.calls.append((name, params))
        if name == 'PackInfo': return pb.PackInfoResponse(pack_info=[dict(id=3003), dict(id=3005)])
        if name == 'PackInGameInfo': return pb.PackInGameInfoResponse(has_active_battle=self.active[params['pack_id']])
        return clone(self.baselines[name])
    def mutation(self, name, *, request):
        self.sent.append((name, clone(request)))
        if name != 'BattleExit': raise AssertionError(name)
        if not self.retain: self.active = {3005: False, 3003: False}
        if self.lost: raise TimeoutError('offline lost cancellation receipt')
        return pb.BattleExitResponse()
    def stopped(self): return False
    def export(self, value): return value
    def verified(self, name, value, checks):
        return dict(value, verification=dict(level='business_postconditions', checks=checks))


def original_hashes(root):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir() if p.is_file()}


class TowerPackRecoveryTests(unittest.TestCase):
    def test_offline_exact_wrong_pack_rejection_is_bound_to_stage_and_native_inputs(self):
        with tempfile.TemporaryDirectory() as temp:
            case, _ = fixture(Path(temp)/'original')
            result = tower_start_rejection(case['evidence'], CONTEXT)
            self.assertEqual((result['plan'].stage_index, result['plan'].battle_deck, result['wrong_pack']), (84, 10084, 3005))
            self.assertTrue(permanent_recovery_status(case)['cancellation_only'])

    def test_read_only_reconcile_resolves_no_active_battle_without_claiming_clear(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)/'original'; case, baselines = fixture(root); before = original_hashes(root)
            service = Service(Path(temp)/'check', baselines)
            result = reconcile_permanent(service, case)
            self.assertTrue(result['resolved']); self.assertEqual(result['status'], 'rejected_no_effect')
            self.assertFalse(result['stage_completed']); self.assertEqual(service.sent, [])
            self.assertEqual(original_hashes(root), before)
            self.assertEqual([p['pack_id'] for n,p in service.calls if n == 'PackInGameInfo'], [3005, 3003])

    def test_check_never_cancels_a_pending_enter(self):
        with tempfile.TemporaryDirectory() as temp:
            case, baselines = fixture(Path(temp)/'original')
            service = Service(Path(temp)/'check', baselines, active=True)
            result = reconcile_permanent(service, case)
            self.assertFalse(result['resolved']); self.assertTrue(result['cancellation_required'])
            self.assertEqual(service.sent, [])

    def test_resume_sends_exactly_one_original_cancel_true_and_preserves_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)/'original'; case, baselines = fixture(root); before = original_hashes(root)
            service = Service(Path(temp)/'cancel', baselines, active=True)
            result = resume_permanent(service, case)
            self.assertEqual(service.sent, [('BattleExit', pb.BattleExitRequest(is_resume_cancel=True))])
            self.assertEqual(result['status'], 'cancelled_not_started')
            self.assertEqual(result['verification']['level'], 'business_postconditions')
            self.assertFalse(result['stage_completed']); self.assertTrue(all(result['checks'].values()))
            self.assertEqual(original_hashes(root), before)
            service.api.client.directory = Path(temp)/'recheck'
            checked = reconcile_permanent(service, case)
            self.assertEqual(checked['status'], 'cancelled_not_started')
            self.assertEqual(checked['mutation_requests_sent'], 0); self.assertEqual(len(service.sent), 1)

    def test_lost_cancel_response_never_resends_even_when_battle_remains_active(self):
        for retain in (False, True):
            with self.subTest(retain=retain), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)/'original'; case, baselines = fixture(root); before = original_hashes(root)
                service = Service(Path(temp)/'cancel', baselines, active=True)
                service.lost = True; service.retain = retain
                with self.assertRaises(TimeoutError): resume_permanent(service, case)
                service.api.client.directory = Path(temp)/'retry'
                result = recover_tower_start_rejection(service, case, cancel=True)
                self.assertEqual(result['resolved'], not retain)
                self.assertEqual(len(service.sent), 1)
                self.assertEqual(original_hashes(root), before)

    def test_changed_roster_or_current_battle_cannot_be_cancelled(self):
        for mode in ('roster', 'battle', 'progress'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                case, baselines = fixture(Path(temp)/'original')
                service = Service(Path(temp)/'cancel', baselines, active=True)
                baselines = {k: clone(v) for k,v in baselines.items()}
                service.baselines = baselines
                if mode == 'roster': baselines['CharInfo'].char_info[0].level = 9
                elif mode == 'battle': baselines['BattleVerifyState'].blue_char_info.add(id=1, hp=1)
                else: baselines['EvilCastleTowerInfo'].info.add(id=84, battle_mode=16)
                with self.assertRaises(ValueError): resume_permanent(service, case)
                self.assertEqual(service.sent, [])

    def test_original_partial_or_tampered_evidence_never_cancels(self):
        for mode in ('wire', 'http', 'seq', 'typed_success', 'missing_wire', 'input'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)/'original'; case, baselines = fixture(root)
                if mode == 'wire':
                    path=root/'013-BattleStart.wire-response.private.txt'; wire=json.loads(path.read_text('utf8'))
                    wire['errorType']=-8; write_json(path, wire)
                elif mode == 'http':
                    path=root/'ledger.private.json'; rows=json.loads(path.read_text('utf8')); rows[-1]['transport']['http_status']=500
                    write_json(path, rows)
                elif mode == 'seq':
                    path=root/'013-BattleStart.request.private.pb'; request=pb.BattleStartRequest.FromString(path.read_bytes()); request.seq+=1
                    path.write_bytes(request.SerializeToString())
                elif mode == 'typed_success': (root/'combat-received-turn-1.private.pb').write_bytes(b'')
                elif mode == 'missing_wire': (root/'013-BattleStart.wire-response.private.txt').unlink()
                else: write_json(root/'native-input.private.json', {})
                service = Service(Path(temp)/'cancel', baselines, active=True)
                with self.assertRaises((ValueError, OSError, KeyError)): resume_permanent(service, case)
                self.assertEqual(service.sent, [])

    def test_wrong_identity_or_original_output_directory_cannot_send(self):
        for mode in ('account', 'params', 'directory'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)/'original'; case, baselines = fixture(root)
                service = Service(Path(temp)/'cancel', baselines, active=True)
                if mode == 'account': service.api.client.state_context['account']='another-account'
                elif mode == 'params': case['parameters']['stage_index']=83
                else: service.api.client.directory=root
                with self.assertRaises(ValueError): resume_permanent(service, case)
                self.assertEqual(service.sent, [])


class FieldPackContextTests(unittest.TestCase):
    def service(self, *, owned=True, retry=False, active=False, idle=True):
        service=Mock()
        values=dict(BattleVerifyState=pb.BattleVerifyStateResponse(state=3 if idle else 1),
                    PackInfo=pb.PackInfoResponse(pack_info=[dict(id=3003, is_retry=retry)] if owned else []),
                    PackInGameInfo=pb.PackInGameInfoResponse(has_active_battle=active))
        service.read.side_effect=lambda name, **params: values[name]
        return service

    def test_pack_selection_is_explicit_and_sends_no_stage_zero_reset(self):
        service=self.service()
        result=_field_pack_context(service, 3003)
        self.assertEqual(result['pack_id'], 3003)
        self.assertEqual([(c.args, c.kwargs) for c in service.read.call_args_list],
            [(('BattleVerifyState',), {}), (('PackInfo',), {}), (('PackInGameInfo',), dict(pack_id=3003))])
        service.mutation.assert_not_called()

    def test_unowned_retry_or_active_pack_blocks_before_any_enter(self):
        for flags in (dict(owned=False), dict(retry=True), dict(active=True), dict(idle=False)):
            with self.subTest(flags=flags):
                service=self.service(**flags)
                with self.assertRaises(WorkflowPrecondition): _field_pack_context(service, 3003)
                service.mutation.assert_not_called()


if __name__ == '__main__': unittest.main()
