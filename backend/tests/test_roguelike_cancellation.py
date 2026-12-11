"""Offline raw-transport tests of one source Exit(true), never a game session."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_roguelike_cancellation import (PROOF, READS, roguelike_cancel_bundle,
    roguelike_cancel_status, cancel_pending_roguelike_battle, audit_roguelike_cancellation)
from assistant_permanent_recovery import (permanent_recovery_status, cancel_permanent,
    reconcile_permanent)
from battle_engine.inputs import clone
from battle_engine.native_pve import encoded
from battle_engine.roguelike import RoguePlan
from permanent_combat_rules import signature
from webui_support import permanent_daily_outcome


CONTEXT = dict(account='offline-account', data_version='offline-version')


def save(path, value):
    path.write_text(json.dumps(value, sort_keys=True), 'utf8')


def hashes(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file()}


def charge(count=8, clock=1000):
    return pb.ChargeCostInfoResponse(cost_time_info=[dict(last_charge_time=clock,
        cost_item_info=dict(type=35, item_count=count, keep_flag=1))])


def record(root, rows, route, request, response, *, failed=False):
    request = clone(request)
    request.seq = 1000 + len(rows) + 1
    prefix = f'{len(rows) + 1:03d}-{route}'
    (root / (prefix + '.request.private.pb')).write_bytes(request.SerializeToString(deterministic=True))
    if response is not None:
        (root / (prefix + '.response.private.pb')).write_bytes(response.SerializeToString(deterministic=True))
    row = dict(path='/' + route, prefix=prefix, status='returned' if not failed else 'failed',
        decoded=not failed, transport=dict(path='/' + route, request_seq=request.seq,
            http_status=200 if not failed else None, error_type=0 if not failed else None))
    rows.append(row)
    save(root / 'ledger.private.json', rows)
    return dict(path='/' + route, prefix=prefix, decoded=not failed,
        http_status=200 if not failed else None, error_type=0 if not failed else None,
        request_seq=request.seq)


def fixture(root, *, mode=21, rounds=2, extra_inventory=False):
    root.mkdir()
    plan = RoguePlan(mode=mode, battle_deck=9001128, stage_index=1)
    info = pb.EvilCastleRogueLikeInfoResponse(level=1, battle_level=1, season=9,
        regular_season=2, rogue_like_gold=10, obsidian=5,
        state_info=dict(state=3 if mode == 21 else 9, floor=1, room=1),
        char_info=[dict(inven_index=10, id=100, level=100, hp=100,
            use_costume=11, connect_potential_costume=101)],
        costume_info=[dict(inven_index=11, id=101, level=1, potential_id=[1])],
        deck_info=[dict(char_inven_index=10, position=0, sequence=1)],
        floor_info=[dict(number=1, room_info=[dict(number=1, group_id=1, id=1)])])
    pack = pb.PackInfoResponse(pack_info=[dict(id=3003)])
    inactive = pb.PackInGameInfoResponse()
    idle = pb.BattleVerifyStateResponse(state=3)
    terminal = pb.BattleVerifyStateResponse(state=3, team_type=pb.TT_BLUE,
        blue_char_info=[dict(unique_index=1, id=100, inven_index=10, hp=11)],
        red_char_info=[dict(unique_index=2, id=20000, grid_index=1, hp=0)])
    entered = pb.BattleEnterResponse(battle_deck=plan.battle_deck, engine_type=pb.BATTLE_ENGINE_V2)
    data = dict(runtime=dict(mode=mode, battle_index=1, roguelike=encoded(info)))
    save(root / 'native-input.private.json', data)
    save(root / 'permanent-field-context.private.json', dict(plan=plan.__dict__, context=CONTEXT,
        native_input_sha256=signature(data), before=encoded(info), charge_initialized=encoded(charge()),
        pack_context=dict(pack_id=3003, owned=encoded(pack), state=encoded(inactive))))
    save(root / 'permanent-context.private.json', dict(operation='roguelike_battle',
        context=CONTEXT, data=dict(parameters={})))
    (root / 'unrelated-original.private.txt').write_text('must stay byte-identical', 'utf8')
    actions = [('BattleEnter', pb.BattleEnterRequest(**plan.enter_parameters()), entered)]
    for turn in range(1, rounds + 1):
        actions.append(('BattleStart', pb.BattleStartRequest(battle_index=plan.battle_deck,
            blue_char_info=[dict(unique_index=1, id=100, inven_index=10, hp=100)],
            red_char_info=[dict(unique_index=2, id=20000, grid_index=1, hp=100)]),
            pb.BattleStartResponse(battle_random_seed=101 + turn)))
    for index, (route, request, response) in enumerate(actions):
        phase = 'enter' if index == 0 else 'turn-' + str(index)
        save(root / ('combat-send-' + phase + '.private.json'), dict(phase=phase,
            plan=plan.__dict__, context=CONTEXT, request_sha256=signature(request)))
        (root / ('combat-request-' + phase + '.private.pb')).write_bytes(request.SerializeToString(deterministic=True))
        (root / ('combat-received-' + phase + '.private.pb')).write_bytes(response.SerializeToString(deterministic=True))
    baseline = dict(BattleVerifyState=idle, ChargeCostInfo=charge(), EvilCastleRogueLikeInfo=info,
        PackInfo=pack, PackInGameInfo=inactive, SupporterBattleInfo=pb.SupporterBattleInfoResponse())
    names = ['BattleVerifyState', 'ChargeCostInfo', 'EvilCastleRogueLikeInfo',
        'BattleVerifyState', 'PackInfo', 'PackInGameInfo', 'BattleVerifyState']
    if extra_inventory:
        names += ['CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo']
        baseline.update({name: getattr(pb, name + 'Response')()
            for name in ('CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')})
    names += ['BattleEnter', 'SupporterBattleInfo'] + ['BattleStart'] * rounds + ['BattleVerifyState']
    rows, public, action_index = [], [], 0
    for index, route in enumerate(names):
        if route in ('BattleEnter', 'BattleStart'):
            _, request, response = actions[action_index]
            action_index += 1
        else:
            params = (dict(pack_id=3003) if route == 'PackInGameInfo' else
                dict(battle_mode=mode) if route == 'SupporterBattleInfo' else {})
            request = getattr(pb, route + 'Request')(**params)
            response = terminal if index == len(names) - 1 else baseline[route]
        public.append(record(root, rows, route, request, response))
    snapshot = dict(result=1, turn=rounds + 1, teams=dict(
        blue=dict(units=[dict(unique_index=1, char=100, inventory=10, position=0, hp=10)]),
        red=dict(units=[dict(unique_index=2, char=20000, inventory=0, position=1, hp=0)])))
    save(root / 'native-boundary.private.json', dict(request_sha256=signature(actions[-1][1]),
        response_sha256=signature(actions[-1][2]), snapshot=snapshot, source_enter=encoded(entered),
        source_entry_world_buff=None, verification_policy='field_terminal_06000AC2_06000AC9'))
    save(root / 'web-result.private.json', dict(state='failed', reconciliation_required=True, requests=public))
    return dict(name='roguelike_battle', parameters={}, evidence=str(root), **CONTEXT), baseline, terminal


class Service:
    """Records real typed wire artifacts while replacing only network I/O."""
    def __init__(self, directory, baseline, terminal, *, active=True, retain=False,
                 failure=None, change=None, free_after=8):
        directory.mkdir()
        self.api = NS(client=NS(directory=directory, state_context=dict(CONTEXT)))
        self.baseline, self.terminal = baseline, terminal
        self.active, self.retain, self.failure, self.change = active, retain, failure, change
        self.free_after, self.sent, self.rows = free_after, [], []
        self.attempted = False

    def read(self, route, **params):
        if self.attempted and self.failure == 'postcheck' and route == 'EvilCastleRogueLikeInfo':
            raise TimeoutError('synthetic read failure after acknowledged cancellation')
        if route == 'BattleVerifyState':
            value = clone(self.terminal if self.active else pb.BattleVerifyStateResponse(state=3))
            if self.change == 'partial' and self.active:
                del value.red_char_info[:]
            if self.change == 'identity' and self.active:
                value.blue_char_info[0].inven_index = 99
        elif route == 'PackInGameInfo':
            assert params == dict(pack_id=3003)
            value = pb.PackInGameInfoResponse(has_active_battle=self.active)
        elif route == 'ChargeCostInfo':
            assert params == dict(element_type=[35])
            value = charge(self.free_after if not self.active else 8, 1001 if not self.active else 1000)
            if self.change == 'charge_metadata' and not self.active:
                value.cost_time_info[0].cost_item_info.keep_flag = 0
        else:
            value = clone(self.baseline[route])
        if route == 'EvilCastleRogueLikeInfo' and self.change:
            if self.change == 'pre_run' or self.change == 'post_run' and not self.active:
                value.rogue_like_gold += 1
            elif self.change == 'season':
                value.regular_season += 1
        record(self.api.client.directory, self.rows, route,
            getattr(pb, route + 'Request')(**params), value)
        return value

    def mutation(self, route, *, request):
        self.sent.append((route, clone(request)))
        self.attempted = True
        if not self.retain:
            self.active = False
        response = None if self.failure == 'unknown_receipt' else pb.BattleExitResponse()
        record(self.api.client.directory, self.rows, route, request, response,
            failed=self.failure == 'unknown_receipt')
        if self.failure in ('unknown_receipt', 'acknowledged_receipt_copy'):
            raise TimeoutError('synthetic response or local receipt-copy failure')
        return response

    def stopped(self):
        return False

    def export(self, value):
        return value

    def verified(self, name, value, checks):
        return dict(value, verification=dict(checks=checks))


class RogueCancellationTests(unittest.TestCase):
    def test_orphan_phase_or_source_change_during_precheck_blocks_sole_send(self):
        for change in ('orphan', 'during_precheck'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temp:
                base=Path(temp)
                case,baseline,terminal=fixture(base/'original')
                service=Service(base/'cancel',baseline,terminal)
                if change=='orphan':
                    (base/'original'/'combat-request-turn-3.private.pb').write_bytes(b'')
                else:
                    original_read=service.read
                    def changed_read(name,**parameters):
                        result=original_read(name,**parameters)
                        if name=='ChargeCostInfo':
                            (base/'original'/'changed-during-precheck.txt').write_text('changed','utf8')
                        return result
                    service.read=changed_read
                with self.assertRaises(ValueError):cancel_permanent(service,case)
                self.assertEqual(service.sent,[])

    def test_source_cancel_preserves_entire_run_and_all_original_files(self):
        for mode in (21, 27):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                base = Path(temp)
                case, baseline, terminal = fixture(base / 'original', mode=mode, extra_inventory=True)
                original_hashes = hashes(base / 'original')
                bundle = roguelike_cancel_bundle(case['evidence'], CONTEXT)
                self.assertEqual(bundle['acknowledged_rounds'], 2)
                self.assertTrue(permanent_recovery_status(case)['can_cancel'])
                service = Service(base / 'cancel', baseline, terminal, free_after=9)
                result = cancel_permanent(service, case)
                self.assertEqual(service.sent, [('BattleExit', pb.BattleExitRequest(is_resume_cancel=True))])
                self.assertEqual(result['status'], 'cancelled_pending_roguelike_battle')
                self.assertTrue(result['run_preserved'])
                self.assertFalse(result['battle_completed'])
                self.assertFalse(result['run_completed'])
                self.assertFalse(result['persistent_balance_current'])
                self.assertEqual(result['natural_free35_increase'], 1)
                self.assertEqual(permanent_daily_outcome('permanent_cancel', result), 'skipped')
                checked = audit_roguelike_cancellation(base / 'original', base / 'cancel', CONTEXT)
                self.assertEqual(checked['before'], checked['after'])
                self.assertEqual(original_hashes, hashes(base / 'original'))
                self.assertEqual(len(service.rows), 13)

    def test_known_cancel_can_be_rechecked_without_any_new_mutation(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            case, baseline, terminal = fixture(base / 'original')
            first = Service(base / 'cancel', baseline, terminal)
            cancel_permanent(first, case)
            self.assertFalse(roguelike_cancel_status(case)['can_cancel'])
            second = Service(base / 'check', baseline, terminal, active=False)
            result = reconcile_permanent(second, case)
            self.assertTrue(result['resolved'])
            self.assertEqual(result['mutation_requests_sent'], 0)
            self.assertEqual(second.sent, [])
            self.assertEqual(len(second.rows), 6)
            audit_roguelike_cancellation(base / 'original', base / 'check', CONTEXT)

    def test_acknowledged_exit_with_postcheck_failure_recovers_only_by_reads(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            case, baseline, terminal = fixture(base / 'original')
            first = Service(base / 'cancel', baseline, terminal, failure='postcheck')
            with self.assertRaises(TimeoutError):
                cancel_permanent(first, case)
            second = Service(base / 'check', baseline, terminal, active=False)
            result = reconcile_permanent(second, case)
            self.assertTrue(result['cancelled'])
            self.assertEqual(second.sent, [])
            self.assertEqual(len(first.sent), 1)
            self.assertEqual(len(second.rows), 6)

    def test_local_receipt_copy_failure_uses_acknowledged_raw_receipt_and_never_resends(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            case, baseline, terminal = fixture(base / 'original')
            first = Service(base / 'cancel', baseline, terminal, failure='acknowledged_receipt_copy')
            with self.assertRaises(TimeoutError):
                cancel_permanent(first, case)
            second = Service(base / 'check', baseline, terminal, active=False)
            result = reconcile_permanent(second, case)
            self.assertTrue(result['typed_cancel_receipt'])
            self.assertEqual(second.sent, [])

    def test_unknown_exit_receipt_is_never_reissued_or_claimed_complete(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            case, baseline, terminal = fixture(base / 'original')
            first = Service(base / 'cancel', baseline, terminal, failure='unknown_receipt')
            with self.assertRaises(TimeoutError):
                cancel_permanent(first, case)
            for active in (False, True):
                second = Service(base / ('check-' + str(active)), baseline, terminal, active=active)
                with self.assertRaises(ValueError):
                    reconcile_permanent(second, case)
                self.assertEqual(second.sent, [])
                self.assertFalse((second.api.client.directory / PROOF).exists())
            self.assertEqual(len(first.sent), 1)

    def test_active_after_acknowledged_exit_never_allows_a_second_exit(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            case, baseline, terminal = fixture(base / 'original')
            first = Service(base / 'cancel', baseline, terminal, retain=True)
            with self.assertRaises(ValueError):
                cancel_permanent(first, case)
            second = Service(base / 'check', baseline, terminal)
            with self.assertRaises(ValueError):
                cancel_permanent(second, case)
            self.assertEqual(second.sent, [])
            self.assertEqual(len(first.sent), 1)

    def test_different_run_missing_pack_or_partial_terminal_sends_nothing(self):
        for change in ('pre_run', 'season', 'partial', 'identity', 'account', 'inactive', 'pack'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temp:
                base = Path(temp)
                case, baseline, terminal = fixture(base / 'original')
                service = Service(base / 'cancel', baseline, terminal,
                    change=change, active=change != 'inactive')
                if change == 'account':
                    service.api.client.state_context['account'] = 'other-account'
                if change == 'pack':
                    baseline['PackInfo'].pack_info[0].is_retry = True
                with self.assertRaises(ValueError):
                    cancel_permanent(service, case)
                self.assertEqual(service.sent, [])

    def test_post_run_change_or_ticket_loss_cannot_resolve(self):
        for change in ('post_run', 'charge_metadata', 'free_loss'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temp:
                base = Path(temp)
                case, baseline, terminal = fixture(base / 'original')
                service = Service(base / 'cancel', baseline, terminal,
                    change=change, free_after=7 if change == 'free_loss' else 8)
                with self.assertRaises(ValueError):
                    cancel_permanent(service, case)
                self.assertEqual(len(service.sent), 1)
                self.assertFalse((base / 'cancel' / PROOF).exists())

    def test_original_claim_seed_sequence_input_or_terminal_tampering_blocks_send(self):
        for change in ('claim', 'receipt', 'sequence', 'input', 'terminal', 'end', 'public'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temp:
                base = Path(temp)
                case, baseline, terminal = fixture(base / 'original')
                root = base / 'original'
                if change == 'claim':
                    path = root / 'combat-send-turn-2.private.json'
                    value = json.loads(path.read_text('utf8'))
                    value['request_sha256'] = 'wrong'
                    save(path, value)
                elif change == 'receipt':
                    (root / 'combat-received-turn-2.private.pb').write_bytes(pb.BattleStartResponse(battle_random_seed=9).SerializeToString())
                elif change == 'sequence':
                    path = root / 'ledger.private.json'
                    value = json.loads(path.read_text('utf8'))
                    value[-1]['transport']['request_seq'] = 1
                    save(path, value)
                elif change == 'input':
                    path = root / 'native-input.private.json'
                    value = json.loads(path.read_text('utf8'))
                    value['runtime']['battle_index'] = 99
                    save(path, value)
                elif change == 'terminal':
                    path = next(root.glob('*-BattleVerifyState.response.private.pb'))
                    path.write_bytes(terminal.SerializeToString())
                elif change == 'end':
                    save(root / 'combat-send-end.private.json', dict(phase='end'))
                elif change == 'public':
                    path = root / 'web-result.private.json'
                    value = json.loads(path.read_text('utf8'))
                    value['requests'][-1]['request_seq'] = 1
                    save(path, value)
                service = Service(base / 'cancel', baseline, terminal)
                with self.assertRaises(ValueError):
                    cancel_pending_roguelike_battle(service, case)
                self.assertEqual(service.sent, [])

    def test_original_all_file_binding_survives_until_postcheck(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            case, baseline, terminal = fixture(base / 'original')
            first = Service(base / 'cancel', baseline, terminal, failure='postcheck')
            with self.assertRaises(TimeoutError):
                cancel_permanent(first, case)
            (base / 'original' / 'unrelated-original.private.txt').write_text('changed', 'utf8')
            second = Service(base / 'check', baseline, terminal, active=False)
            with self.assertRaisesRegex(ValueError, 'binding changed'):
                reconcile_permanent(second, case)
            self.assertEqual(second.sent, [])

    def test_independent_audit_rejects_altered_proof_or_raw_postcheck(self):
        for change in ('result', 'raw', 'original', 'bool_count', 'float_count', 'request_scope',
                       'sequence', 'extra_mutation'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temp:
                base = Path(temp)
                case, baseline, terminal = fixture(base / 'original')
                service = Service(base / 'cancel', baseline, terminal)
                cancel_permanent(service, case)
                if change == 'result':
                    path = base / 'cancel' / PROOF
                    value = json.loads(path.read_text('utf8'))
                    value['battle_completed'] = True
                    save(path, value)
                elif change == 'raw':
                    path = base / 'cancel' / '013-BattleVerifyState.response.private.pb'
                    path.write_bytes(terminal.SerializeToString())
                elif change == 'original':
                    (base / 'original' / 'extra.private.txt').write_text('new file', 'utf8')
                elif change in ('bool_count', 'float_count'):
                    path = base / 'cancel' / PROOF
                    value = json.loads(path.read_text('utf8'))
                    value['mutation_requests_sent'] = True if change == 'bool_count' else 1.0
                    save(path, value)
                elif change == 'request_scope':
                    path = base / 'cancel' / '010-PackInGameInfo.request.private.pb'
                    value = pb.PackInGameInfoRequest.FromString(path.read_bytes())
                    value.pack_id = 1
                    path.write_bytes(value.SerializeToString(deterministic=True))
                elif change == 'sequence':
                    path = base / 'cancel' / '013-BattleVerifyState.request.private.pb'
                    value = pb.BattleVerifyStateRequest.FromString(path.read_bytes())
                    value.seq = 1
                    path.write_bytes(value.SerializeToString(deterministic=True))
                elif change == 'extra_mutation':
                    record(base / 'cancel', service.rows, 'EvilCastleRogueLikeGiveUp',
                        pb.EvilCastleRogueLikeGiveUpRequest(), pb.EvilCastleRogueLikeGiveUpResponse())
                with self.assertRaises(ValueError):
                    audit_roguelike_cancellation(base / 'original', base / 'cancel', CONTEXT)


if __name__ == '__main__':
    unittest.main()
