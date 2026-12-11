"""Offline typed/wire fixtures for an explicitly rejected first event Start."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_event_start_rejection import (PROOF, STABLE, OBSERVATIONS,
    load_event_start_rejection, event_start_rejection_candidate, event_start_rejection_status,
    recover_event_start_rejection, verify_event_start_rejection)
from battle_engine.inputs import clone
from battle_engine.native_pve import encoded
from event_combat import CombatPlan, EVENT_MODE


OWNER = 12345
CONTEXT = dict(account=hashlib.sha256(str(OWNER).encode()).hexdigest()[:24], data_version='fixture-version')
CLOCKS = [15, 21, 30, 32, 35, 41, 55, 71]


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), 'utf8')


def digest(value):
    return hashlib.sha256(value).hexdigest()


def record(root, rows, route, request, response, *, rejected=False):
    index = len(rows) + 1
    stamp = datetime(2026, 11, 18, tzinfo=timezone.utc) + timedelta(seconds=index)
    if route == 'LoginUser':
        number = sum(r['path'] == '/LoginUser' for r in rows) + 1
        prefix = f'wallet-refresh-{number:04d}/login'
        folder = root / Path(prefix).parent
        folder.mkdir()
        value = pb.LoginUserResponse(user_info=response)
        raw = value.SerializeToString(deterministic=True)
        for name in ('login-response.private.pb', 'login.response.private.pb'):
            (folder / name).write_bytes(raw)
        meta = dict(path='/LoginUser', credential_source='game_client', request_seq=int(stamp.timestamp()),
                    http_status=200, error_type=0)
        save(folder / 'login-result.private.json', meta)
        save(folder / 'session-before.private.json', dict(owner_index=OWNER))
    else:
        prefix = f'{index:03d}-{route}'
        request = clone(request)
        request.seq = 2_000_000_000 + index
        (root / (prefix + '.request.private.pb')).write_bytes(request.SerializeToString(deterministic=True))
        (root / (prefix + '.wire-request.private.txt')).write_text('fixture-encrypted-request', 'utf8')
        if response is not None:
            (root / (prefix + '.response.private.pb')).write_bytes(response.SerializeToString(deterministic=True))
        wire = dict(errorType=2 if rejected else 0 if response is not None else None,
            packetCode=0 if rejected else 1, errorMessage='', length=0 if response is None else response.ByteSize(),
            data='' if response is None else 'fixture-encrypted-response',
            serverNowTime=int(stamp.timestamp() * 1000), notify=None)
        save(root / (prefix + '.wire-response.private.txt'), wire)
        meta = dict(path='/' + route, request_seq=request.seq, http_status=200 if response is not None or rejected else None,
            error_type=wire['errorType'], packet_code=wire['packetCode'], server_now_time=wire['serverNowTime'])
        if response is not None:
            meta['response_bytes'] = response.ByteSize()
    rows.append(dict(path='/' + route, prefix=prefix, status='returned', decoded=response is not None,
                     time=stamp.isoformat(), transport=meta))
    save(root / 'ledger.private.json', rows)


def fixture(root, *, pack_context=False):
    root.mkdir()
    plan = CombatPlan(EVENT_MODE, 7001, 11006, event_uid=1001, group_id=2, stage_id=1)
    baseline = dict(
        BattleVerifyState=pb.BattleVerifyStateResponse(state=3),
        ChargeCostInfo=pb.ChargeCostInfoResponse(cost_time_info=[dict(last_charge_time=1000,
            cost_item_info=dict(type=30, item_count=5))]),
        EventScheduleInfo=pb.EventScheduleInfoResponse(), ServerNowTime=pb.ServerNowTimeResponse(server_time=1000),
        EventHubInfo=pb.EventHubInfoResponse(), PackEventBattleInfo=pb.PackEventBattleInfoResponse(),
        CharInfo=pb.CharInfoResponse(char_info=[dict(id=100, inven_index=10, use_costume=11, hp=100)]),
        CostumeInfo=pb.CostumeInfoResponse(costume_info=[dict(id=1001, inven_index=11)]),
        EquipInfo=pb.EquipInfoResponse(), CharAwakeInfo=pb.CharAwakeInfoResponse(),
        DeckInfo=pb.DeckInfoResponse(deck_info=[dict(char_inven_index=10, sequence=1)]),
        DeckCostumeSettingInfo=pb.DeckCostumeSettingInfoResponse(),
        SupporterBattleInfo=pb.SupporterBattleInfoResponse(),
        PackInfo=pb.PackInfoResponse(pack_info=[dict(id=11006)]),
        FieldObjectInfo=pb.FieldObjectInfoResponse(), FieldTrapInfo=pb.FieldTrapInfoResponse(),
        PackInGameInfo=pb.PackInGameInfoResponse())
    wallet = pb.UserDBInfo(owner_index=OWNER, event_ap_free=5, event_ap_stack=0)
    entered = pb.BattleEnterResponse(battle_deck=7001, engine_type=pb.BATTLE_ENGINE_V2)
    start = pb.BattleStartRequest(battle_index=7001,
        blue_char_info=[dict(unique_index=1, id=100, inven_index=10, hp=100)],
        red_char_info=[dict(unique_index=2, id=20000, hp=100)])
    requests = dict(BattleEnter=pb.BattleEnterRequest(**plan.enter_parameters()), BattleStart=start)
    data = dict(cases=[dict(mode='PackEventBattle')],
        party=dict(raw_messages={n: encoded(baseline[n]) for n in STABLE[:4]}),
        runtime=dict(mode=EVENT_MODE, teams=[encoded(pb.MonsterHuntDeckDBInfo(team=1,
            deck_info=baseline['DeckInfo'].deck_info))]))
    save(root / 'native-input.private.json', data)
    save(root / 'combat-context.private.json', dict(plan=plan.__dict__,
        before=encoded(baseline['PackEventBattleInfo']), wallet=dict(free=5, stack=0),
        charge_initialized=encoded(baseline['ChargeCostInfo']),
        input_sha256=digest(json.dumps(data, separators=(',', ':')).encode())))
    for phase, route in (('enter', 'BattleEnter'), ('turn-1', 'BattleStart')):
        raw = requests[route].SerializeToString(deterministic=True)
        (root / ('combat-request-' + phase + '.private.pb')).write_bytes(raw)
        save(root / ('combat-send-' + phase + '.private.json'),
             dict(context=CONTEXT, phase=phase, plan=plan.__dict__, request_sha256=digest(raw)))
    (root / 'combat-received-enter.private.pb').write_bytes(entered.SerializeToString(deterministic=True))
    (root / 'combat-observed-initial.private.pb').write_bytes(baseline['BattleVerifyState'].SerializeToString())
    (root / 'combat-observed-supporter.private.pb').write_bytes(baseline['SupporterBattleInfo'].SerializeToString())
    rows = []
    context_routes = ['PackInfo', 'FieldObjectInfo', 'FieldTrapInfo', 'PackInGameInfo'] if pack_context else []
    routes = ['BattleVerifyState', 'ChargeCostInfo', 'EventScheduleInfo', 'ServerNowTime',
        'EventHubInfo', 'PackEventBattleInfo', 'LoginUser', *context_routes, *STABLE, 'BattleVerifyState',
        'BattleEnter', 'SupporterBattleInfo', 'BattleStart']
    for route in routes:
        params = dict(element_type=CLOCKS) if route == 'ChargeCostInfo' else (
            dict(event_uid=[1001]) if route == 'PackEventBattleInfo' else
            dict(pack_id=plan.pack_id, map_id=0) if route == 'FieldTrapInfo' else
            dict(pack_id=plan.pack_id) if route in ('FieldObjectInfo', 'PackInGameInfo') else
            dict(battle_mode=EVENT_MODE) if route == 'SupporterBattleInfo' else {})
        response = wallet if route == 'LoginUser' else entered if route == 'BattleEnter' else baseline.get(route)
        record(root, rows, route, requests.get(route, getattr(pb, route + 'Request')(**params)), response,
               rejected=route == 'BattleStart')
    case = dict(name='event_battle', parameters=dict(uid=1001, id=1), evidence=str(root), **CONTEXT)
    return case, baseline, wallet, rows


class Service:
    def __init__(self, root, baseline, wallet, *, active=False, change=None, failure=None):
        root.mkdir()
        self.api = NS(client=NS(directory=root, state_context=CONTEXT, event_refresh_wallet=self.wallet))
        self.baseline, self.user = baseline, clone(wallet)
        self.rows, self.sent = [], []
        self.active, self.change, self.failure = active, change, failure
        self.attempted = False

    def read(self, route, **params):
        if self.attempted and self.failure == 'postcheck' and route == 'CharInfo':
            raise TimeoutError('synthetic postcheck failure')
        value = pb.PackInGameInfoResponse(has_active_battle=self.active) if route == 'PackInGameInfo' else clone(self.baseline[route])
        if route == 'CharInfo' and self.change == 'asset':
            value.char_info[0].hp -= 1
        if route == 'PackEventBattleInfo' and self.change == 'progress':
            value.info.add(event_uid=1001, group_id=2, id=1)
        if route == 'BattleVerifyState' and self.change == 'battle':
            value.team_type = 1
        record(self.api.client.directory, self.rows, route, getattr(pb, route + 'Request')(**params), value)
        return value

    def wallet(self, phase):
        value = clone(self.user)
        if self.change == 'payment':
            value.event_ap_free -= 1
        record(self.api.client.directory, self.rows, 'LoginUser', None, value)
        return value

    def mutation(self, route, *, request):
        self.sent.append((route, clone(request)))
        self.attempted = True
        self.active = False
        response = None if self.failure == 'unknown' else pb.BattleExitResponse()
        record(self.api.client.directory, self.rows, route, request, response)
        if self.failure in ('unknown', 'receipt_copy'):
            raise TimeoutError('synthetic response/copy failure')
        return response

    def stopped(self):
        return False

    def export(self, value):
        return value

    def verified(self, name, result, checks):
        return result


class EventStartRejectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.case, self.baseline, self.wallet, self.rows = fixture(self.root / 'original')

    def service(self, name='recovery', **kwargs):
        return Service(self.root / name, self.baseline, self.wallet, **kwargs)

    def test_inactive_entry_two_frames_prove_zero_effect_without_exit(self):
        before = load_event_start_rejection(self.case['evidence'])['hashes']
        service = self.service()
        result = recover_event_start_rejection(service, self.case)
        checked = verify_event_start_rejection(self.case['evidence'], service.api.client.directory, context=CONTEXT)
        self.assertTrue(result['resolved'])
        self.assertTrue(result['rejected'])
        self.assertFalse(result['cancelled'])
        self.assertFalse(result['battle_completed'])
        self.assertIsNone(result['result'])
        self.assertEqual(result['free_event_ap_spent'], 0)
        self.assertEqual(service.sent, [])
        self.assertEqual(len(service.rows), 2 * len(OBSERVATIONS))
        self.assertTrue(all(checked['checks'].values()))
        self.assertEqual(before, load_event_start_rejection(self.case['evidence'])['hashes'])

    def test_active_entry_check_is_read_only_then_explicit_cancel_sends_once(self):
        service = self.service(active=True)
        result = recover_event_start_rejection(service, self.case)
        self.assertFalse(result['resolved'])
        self.assertTrue(result['cancellation_required'])
        self.assertEqual(service.sent, [])
        cancelled = self.service('cancel', active=True)
        result = recover_event_start_rejection(cancelled, self.case, cancel=True)
        self.assertTrue(result['cancelled'])
        self.assertFalse(result['battle_completed'])
        self.assertEqual(cancelled.sent, [('BattleExit', pb.BattleExitRequest(is_resume_cancel=True))])
        verify_event_start_rejection(self.case['evidence'], cancelled.api.client.directory)
        recheck = self.service('recheck', active=False)
        result = recover_event_start_rejection(recheck, self.case, cancel=True)
        self.assertTrue(result['resolved'])
        self.assertTrue(result['cancelled'])
        self.assertEqual(recheck.sent, [])
        self.assertEqual(len(recheck.rows), len(OBSERVATIONS))

    def test_postcheck_failure_or_lost_local_copy_never_resends_acknowledged_exit(self):
        for failure in ('postcheck', 'receipt_copy'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temporary:
                base = Path(temporary)
                case, baseline, wallet, _ = fixture(base / 'original')
                first = Service(base / 'cancel', baseline, wallet, active=True, failure=failure)
                with self.assertRaises(TimeoutError):
                    recover_event_start_rejection(first, case, cancel=True)
                second = Service(base / 'check', baseline, wallet)
                result = recover_event_start_rejection(second, case, cancel=True)
                self.assertTrue(result['resolved'])
                self.assertEqual(len(first.sent), 1)
                self.assertEqual(second.sent, [])

    def test_unknown_exit_queries_only_and_does_not_invent_receipt(self):
        first = self.service(active=True, failure='unknown')
        with self.assertRaises(TimeoutError):
            recover_event_start_rejection(first, self.case, cancel=True)
        second = self.service('check')
        result = recover_event_start_rejection(second, self.case, cancel=True)
        self.assertFalse(result['resolved'])
        self.assertFalse(result['cancelled'])
        self.assertEqual(second.sent, [])
        self.assertEqual(len(second.rows), len(OBSERVATIONS))

    def test_pack_reputation_allows_only_passive_time_within_server_interval(self):
        from game_workflows import WorkflowFailure
        for delta,state,expected in ((8,1,True),(9999,1,False),(-1,1,False),(8,2,False)):
            with self.subTest(delta=delta,state=state),tempfile.TemporaryDirectory() as temporary:
                base=Path(temporary)
                case,baseline,wallet,_=fixture(base/'original')
                class TimedService(Service):
                    pack_reads=0
                    def read(self,route,**params):
                        if route!='PackInGameInfo':return super().read(route,**params)
                        self.pack_reads+=1
                        value=pb.PackInGameInfoResponse(reputation_info=[dict(group_id=1,
                            state=1 if self.pack_reads==1 else state,
                            elapsed_seconds=100 if self.pack_reads==1 else 100+delta)])
                        record(self.api.client.directory,self.rows,route,getattr(pb,route+'Request')(**params),value)
                        return value
                service=TimedService(base/'check',baseline,wallet)
                if expected:
                    result=recover_event_start_rejection(service,case)
                    self.assertTrue(result['checks']['reputation_passive_elapsed_within_server_interval'])
                    self.assertTrue(verify_event_start_rejection(case['evidence'],service.api.client.directory)['resolved'])
                else:
                    with self.assertRaises((ValueError,WorkflowFailure)):
                        recover_event_start_rejection(service,case)
                self.assertEqual(service.sent,[])

    def test_drift_in_payment_assets_progress_or_battle_cannot_send_exit(self):
        for change in ('payment', 'asset', 'progress', 'battle'):
            with self.subTest(change=change):
                service = self.service(change, active=True, change=change)
                with self.assertRaises(ValueError):
                    recover_event_start_rejection(service, self.case, cancel=True)
                self.assertEqual(service.sent, [])

    def test_status_does_not_require_external_context_but_loader_rejects_wrong_context(self):
        self.assertTrue(event_start_rejection_status(dict(name='event_battle', evidence=self.case['evidence']))['can_resume'])
        with self.assertRaises(ValueError):
            load_event_start_rejection(self.case['evidence'], dict(CONTEXT, account='other'))

    def test_candidate_and_status_include_rejected_battles_from_resumed_daily(self):
        for name in ('event_battle', 'daily_run', 'daily_resume'):
            with self.subTest(name=name):
                case = dict(self.case, name=name)
                self.assertTrue(event_start_rejection_candidate(case))
                self.assertTrue(event_start_rejection_status(case)['can_resume'])
        self.assertFalse(event_start_rejection_candidate(dict(self.case, name='arena_battle')))

    def test_new_pack_context_reads_bind_exact_pack_and_zero_trap_map(self):
        case, _, _, rows = fixture(self.root / 'with-context', pack_context=True)
        bundle = load_event_start_rejection(case['evidence'])
        self.assertEqual(len(bundle['packets']), 21)
        root = Path(case['evidence'])
        for route, changes in (('FieldObjectInfo', dict(pack_id=999)),
                               ('FieldTrapInfo', dict(pack_id=11006, map_id=1))):
            with self.subTest(route=route):
                row = next(r for r in rows if r['path'] == '/' + route)
                path = root / (row['prefix'] + '.request.private.pb')
                original = path.read_bytes()
                request = getattr(pb, route + 'Request')(**changes, seq=row['transport']['request_seq'])
                path.write_bytes(request.SerializeToString(deterministic=True))
                with self.assertRaises(ValueError):
                    load_event_start_rejection(root)
                path.write_bytes(original)

    def test_unknown_error_packet_or_success_file_is_not_a_rejected_first_start(self):
        path = Path(self.case['evidence']) / '017-BattleStart.wire-response.private.txt'
        original = path.read_bytes()
        for changes in (dict(errorType=10), dict(packetCode=14), dict(data='not-empty'), dict(notify='not-null')):
            with self.subTest(changes=changes):
                wire = json.loads(original)
                wire.update(changes)
                save(path, wire)
                with self.assertRaises(ValueError):
                    load_event_start_rejection(self.case['evidence'])
        path.write_bytes(original)
        (Path(self.case['evidence']) / 'combat-received-turn-1.private.pb').write_bytes(b'')
        with self.assertRaises(ValueError):
            load_event_start_rejection(self.case['evidence'])

    def test_proof_booleans_cannot_replace_raw_progress_or_no_victory_checks(self):
        service = self.service()
        recover_event_start_rejection(service, self.case)
        path = service.api.client.directory / PROOF
        proof = json.loads(path.read_text('utf8'))
        proof['battle_completed'] = True
        save(path, proof)
        with self.assertRaises(ValueError):
            verify_event_start_rejection(self.case['evidence'], service.api.client.directory)
        proof['battle_completed'] = False
        save(path, proof)
        route = next(r for r in service.rows if r['path'] == '/PackEventBattleInfo')
        (service.api.client.directory / (route['prefix'] + '.response.private.pb')).write_bytes(
            pb.PackEventBattleInfoResponse(info=[dict(event_uid=1001, group_id=2, id=1)]).SerializeToString())
        with self.assertRaises(ValueError):
            verify_event_start_rejection(self.case['evidence'], service.api.client.directory)

    def test_orphan_phase_and_raw_request_drift_are_rejected(self):
        root = Path(self.case['evidence'])
        path = root / 'combat-request-turn-2.private.pb'
        path.write_bytes(b'')
        with self.assertRaises(ValueError):
            load_event_start_rejection(root)
        path.unlink()
        request = pb.BattleStartRequest(battle_index=999, seq=2_000_000_017)
        (root / '017-BattleStart.request.private.pb').write_bytes(request.SerializeToString())
        with self.assertRaises(ValueError):
            load_event_start_rejection(root)


if __name__ == '__main__':
    unittest.main()
