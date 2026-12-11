"""Offline current-source refinement flow, budgets, candidates and recovery."""
from collections import defaultdict, deque
from copy import deepcopy
import base64
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_service import integer
from assistant_refinement import (run, refinement_candidate, reconcile_refinement,
    JOURNAL_NAME, RECOVERY_NAME, _inventory_fingerprint)
from refinement_rules import (normalize_refinement, refinement_options, refinement_cost,
    options_signature, option_rows, validate_candidate, validate_targets)
from equipment_rules import equipment_fingerprint
from captured_api import CapturedAPI
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure


def clone(value):
    copied = type(value)()
    copied.CopyFrom(value)
    return copied


class ScriptService:
    def __init__(self, catalog, directory, reads, gold=(), mutations=()):
        self.catalog, self.tables = catalog, catalog.tables
        self.reads = {k: deque(v) for k, v in reads.items()}
        self.calls, self.sent, self.verified_calls = [], [], []
        self.pending = False
        self.stopped = lambda: False
        self.progress = lambda *a: None
        self.gold = deque(gold)
        owner = self
        class Client:
            state_context = dict(account='test-account', data_version='test-version')
            def managed_refresh_wallet(self, phase):
                owner.calls.append(('wallet', phase))
                return pb.UserDBInfo(gold=owner.gold.popleft())
        self.api = type('API', (), {'client': Client()})()
        self.api.client.directory = directory
        self.mutations = deque(mutations)

    def read(self, name, **kwargs):
        self.calls.append((name, kwargs))
        value = self.reads[name].popleft()
        if isinstance(value, Exception):
            raise value
        return clone(value)

    def mutation(self, name, **kwargs):
        self.pending = True
        self.sent.append((name, kwargs))
        result = self.mutations.popleft()
        if result is None:
            raise WorkflowFailure(name, reconciliation_required=True)
        return clone(result)

    def verified(self, name, result, checks=None):
        self.pending = False
        self.verified_calls.append((name, list(checks or [])))
        return result


class RefinementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = NameCatalog()

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

    def equipment(self, exclusive=False):
        row = next(r for r in self.catalog.tables.rows('EquipmentTable').values() if r.grade == 4 and
                   bool(r.privateUniqueCharId) == exclusive and len(r.mainOptionGroupId) == 2 and
                   all(option_rows(self.catalog.tables, g) for g in r.mainOptionGroupId) and
                   all(any(x.getRatio > 0 for x in option_rows(self.catalog.tables, g)) for g in r.subOptionGroupId))
        gear = pb.EquipDBInfo(inven_index=123456789012345, use_char=99, keep_flag=1, lock_flag=1,
                              mark='保留', base_info=pb.EquipBaseInfo(id=row.id, level=9, rank=[1, 1, 1]))
        for field, groups in [('main_option', row.mainOptionGroupId), ('sub_option', row.subOptionGroupId)]:
            for group in groups:
                r = next(x for x in option_rows(self.catalog.tables, group) if x.getRatio > 0)
                getattr(gear.base_info, field).add(group_id=group, id=r.id)
        if row.privateUniqueOptionGroupId:
            r = option_rows(self.catalog.tables, row.privateUniqueOptionGroupId[0])[0]
            gear.base_info.private_option.CopyFrom(pb.EquipOptionInfo(group_id=r.groupId, id=r.id))
        return gear

    def changed(self, original, slot=0):
        candidate = clone(original)
        old = candidate.base_info.sub_option[slot]
        other = next(x for x in option_rows(self.catalog.tables, old.group_id) if x.getRatio > 0 and x.id != old.id)
        old.id = other.id
        return candidate

    def info(self, gear, candidate=None):
        response = pb.EquipInfoResponse(equip_info=[gear])
        if candidate is not None:
            response.equip_option_re_roll_info.CopyFrom(candidate)
        return response

    def params(self, gear, name='equip_refine', **changes):
        params = dict(equipment=str(gear.inven_index), expected=equipment_fingerprint(gear),
                      main_locks=[False] * len(gear.base_info.main_option),
                      sub_locks=[False] * len(gear.base_info.sub_option), gold_budget=10000000,
                      material_budget={'8:16': 10000, '8:17': 10000})
        if name == 'equip_refine_auto':
            candidate = self.changed(gear)
            params.update(attempts=3, targets=[dict(kind='sub', index=0, ids=[candidate.base_info.sub_option[0].id])])
        params.update(changes)
        return normalize_refinement(name, params, integer)

    def cost(self, gear, params):
        return refinement_cost(gear, self.catalog, params['main_locks'], params['sub_locks'])[0]

    def recovery_case(self, **changes):
        return dict(evidence=self.directory.name, account='test-account', data_version='test-version', **changes)

    def stocks(self, cost, multiplier=1):
        before, after = pb.ItemInfoResponse(), pb.ItemInfoResponse()
        for index, (key, count) in enumerate(cost.items(), 1):
            kind, ident = map(int, key.split(':'))
            if kind != 8:
                continue
            before.item_info.add(item_unique_id=index, type=kind, item_id=ident, item_count=10000)
            after.item_info.add(item_unique_id=index, type=kind, item_id=ident, item_count=10000-count*multiplier)
        return before, after

    def generate_service(self, gear, candidate, params, *, payment_delta=0):
        cost = self.cost(gear, params)
        stock, after = self.stocks(cost)
        response = pb.EquipOptionReRollResponse(main_option=candidate.base_info.main_option, sub_option=candidate.base_info.sub_option)
        service = ScriptService(self.catalog, self.directory.name,
            {'EquipInfo': [self.info(gear)] * 3 + [self.info(gear, candidate)],
             'ServerNowTime': [pb.ServerNowTimeResponse(server_time=100000)], 'ItemInfo': [stock, after]},
            gold=[100000000, 100000000-cost.get('4:0', 0)+payment_delta], mutations=[response])
        return service

    def rejected_source(self, gear=None, *, legacy=False):
        gear = gear if gear is not None else self.equipment()
        params = self.params(gear)
        eligible = clone(gear)
        eligible.base_info.level = self.catalog.tables.rows('EquipmentTable')[gear.base_info.id].maxLevel
        cost = self.cost(eligible, params)
        stock, _ = self.stocks(cost)
        other = clone(gear)
        other.inven_index += 1
        baseline = pb.EquipInfoResponse(equip_info=[gear, other])
        payment = []
        for key, amount in cost.items():
            kind, ident = map(int, key.split(':'))
            stack = next((i for i in stock.item_info if i.type == kind and i.item_id == ident), None)
            payment.append(pb.ItemDBInfo(type=kind, item_id=ident, item_count=amount,
                item_unique_id=stack.item_unique_id if stack else 0))
        request = pb.EquipOptionReRollRequest(seq=104, equip_inven_index=gear.inven_index,
            main_opt_lock=params['main_locks'], sub_opt_lock=params['sub_locks'],
            consume_item=payment, reroll_type=refinement_options(gear, self.catalog)['reroll_type'])
        action = dict(kind='generate', status='sending', original=base64.b64encode(gear.SerializeToString()).decode(),
            cost=cost, before={k: 100000000 if k == '4:0' else 10000 for k in cost},
            main_locks=params['main_locks'], sub_locks=params['sub_locks'])
        if not legacy:
            copy = clone(request)
            copy.seq = 0
            action.update(request=base64.b64encode(copy.SerializeToString()).decode(),
                          inventory_before=_inventory_fingerprint(baseline))
        journal = dict(schema=1, operation='equip_refine', account='test-account', data_version='test-version',
            parameters=params, actions=[action], spent={}, completed_attempts=0, status='generating')
        path = Path(self.directory.name)
        (path/JOURNAL_NAME).write_text(json.dumps(journal), 'utf-8')
        ledger = []
        for number, route, message in [
                (101, 'EquipInfo', baseline),
                (102, 'ServerNowTime', pb.ServerNowTimeResponse(server_time=100000)),
                (103, 'ItemInfo', stock),
                (104, 'EquipOptionReRoll', None)]:
            prefix = f'{number}-{route}'
            body = request if message is None else getattr(pb, route+'Request')(seq=number)
            (path/(prefix+'.request.private.pb')).write_bytes(body.SerializeToString())
            if message is not None:
                (path/(prefix+'.response.private.pb')).write_bytes(message.SerializeToString())
            ledger.append(dict(path='/'+route, prefix=prefix, status='returned', decoded=message is not None,
                transport=dict(path='/'+route, http_status=200, error_type=2 if message is None else 0, request_seq=number)))
        (path/'ledger.private.json').write_text(json.dumps(ledger), 'utf-8')
        service = ScriptService(self.catalog, self.directory.name,
            {'EquipInfo': [baseline, baseline], 'ItemInfo': [stock]}, gold=[100000000])
        return service, ledger, request, baseline, stock

    def save_ledger(self, ledger):
        (Path(self.directory.name)/'ledger.private.json').write_text(json.dumps(ledger), 'utf-8')

    def test_real_protocol_routes_build(self):
        api = CapturedAPI(type('Client', (), {})())
        roll = api.build('EquipOptionReRoll', equip_inven_index=2, main_opt_lock=[False, True],
            sub_opt_lock=[False, False, False], consume_item=[pb.ItemDBInfo(type=4, item_count=1)], reroll_type=0)
        self.assertEqual(roll.request.equip_inven_index, 2)
        confirm = api.build('EquipOptionReRollConfirm', equip_inven_index=2, is_confirm=False)
        self.assertFalse(confirm.request.is_confirm)

    def test_options_and_exact_per_lock_cost_from_current_tables(self):
        gear = self.equipment()
        p = self.params(gear)
        original, info = refinement_cost(gear, self.catalog, p['main_locks'], p['sub_locks'])
        self.assertFalse(info['main'][0]['changeable'])
        self.assertEqual(info['reroll_type'], 0)
        self.assertTrue(info['sub'][0]['changeable'])
        p['sub_locks'][0] = True
        locked, _ = refinement_cost(gear, self.catalog, p['main_locks'], p['sub_locks'])
        for c in info['costs']:
            self.assertEqual(locked.get(f"{c['type']}:{c['id']}", 0), original.get(f"{c['type']}:{c['id']}", 0) + c['lock_count'])

    def test_exclusive_selectable_main_uses_client_reroll_type_one(self):
        gear = self.equipment(exclusive=True)
        self.assertEqual(refinement_options(gear, self.catalog)['reroll_type'], 1)

    def test_refinement_requires_client_max_level_before_wallet_or_mutation(self):
        gear = self.equipment()
        maximum = self.catalog.tables.rows('EquipmentTable')[gear.base_info.id].maxLevel
        gear.base_info.level = maximum-1
        info = refinement_options(gear, self.catalog)
        self.assertFalse(info['available'])
        self.assertIn('满级', info['reason'])
        service = ScriptService(self.catalog, self.directory.name, {'EquipInfo': [self.info(gear)]})
        with self.assertRaisesRegex(ValueError, '满级'):
            run(service, 'equip_refine', self.params(gear))
        self.assertFalse(service.sent)
        self.assertFalse(any(name == 'wallet' for name, _ in service.calls))

    def test_reject_invalid_normalization(self):
        gear = self.equipment()
        for changes in [dict(equipment=True), dict(expected='x'), dict(main_locks=[False, 1]),
                        dict(gold_budget=-1), dict(material_budget={'4:0': 1}), dict(sub_locks=[False] * 4)]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.params(gear, **changes)

    def test_cannot_lock_fixed_main_or_all_changeable_attributes(self):
        gear = self.equipment()
        p = self.params(gear)
        p['main_locks'][0] = True
        with self.assertRaises(ValueError):
            self.cost(gear, p)
        p = self.params(gear)
        p['main_locks'][1] = True
        p['sub_locks'] = [True] * 3
        with self.assertRaises(ValueError):
            self.cost(gear, p)

    def test_single_roll_leaves_paid_candidate_for_review(self):
        gear = self.equipment()
        candidate = self.changed(gear)
        params = self.params(gear)
        service = self.generate_service(gear, candidate, params)
        result = run(service, 'equip_refine', params)
        self.assertEqual(result['attempts'], 1)
        self.assertEqual(result['status'], 'awaiting_choice')
        self.assertEqual(result['spent'], self.cost(gear, params))
        self.assertEqual(result['candidate']['expected'], equipment_fingerprint(gear))
        self.assertEqual(result['candidate']['candidate_expected'], equipment_fingerprint(candidate))
        self.assertEqual(len(service.sent), 1)
        self.assertEqual(service.sent[0][0], 'EquipOptionReRoll')
        self.assertFalse(service.pending)
        journal = json.loads((Path(self.directory.name)/JOURNAL_NAME).read_text('utf-8'))
        self.assertEqual(journal['actions'][0]['status'], 'verified')

    def test_payment_mismatch_keeps_uncertainty_and_does_not_confirm(self):
        gear = self.equipment()
        p = self.params(gear)
        service = self.generate_service(gear, self.changed(gear), p, payment_delta=1)
        with self.assertRaises(WorkflowFailure):
            run(service, 'equip_refine', p)
        self.assertTrue(service.pending)
        self.assertEqual(len(service.sent), 1)

    def test_candidate_cannot_change_locked_suboption(self):
        gear = self.equipment()
        p = self.params(gear)
        p['sub_locks'][0] = True
        service = self.generate_service(gear, self.changed(gear), p)
        with self.assertRaises(WorkflowFailure):
            run(service, 'equip_refine', p)
        self.assertTrue(service.pending)
        self.assertEqual(len(service.sent), 1)

    def test_no_wallet_refresh_or_mutation_if_budget_cannot_fund_one(self):
        gear = self.equipment()
        p = self.params(gear, gold_budget=0)
        service = ScriptService(self.catalog, self.directory.name, {'EquipInfo': [self.info(gear)]})
        result = run(service, 'equip_refine', p)
        self.assertTrue(result['skipped'])
        self.assertFalse(service.sent)
        self.assertFalse(any(n == 'wallet' for n, _ in service.calls))

    def test_existing_candidate_prevents_new_roll(self):
        gear = self.equipment()
        service = ScriptService(self.catalog, self.directory.name, {'EquipInfo': [self.info(gear, self.changed(gear))]})
        with self.assertRaises(ValueError):
            run(service, 'equip_refine', self.params(gear))
        self.assertFalse(service.sent)

    def test_wallet_refresh_rechecks_equipment_before_mutation(self):
        gear = self.equipment()
        changed = clone(gear)
        changed.lock_flag = 0
        service = ScriptService(self.catalog, self.directory.name,
            {'EquipInfo': [self.info(gear), self.info(gear), self.info(changed)]}, gold=[100000000])
        with self.assertRaises(ValueError):
            run(service, 'equip_refine', self.params(gear))
        self.assertFalse(service.sent)

    def test_unknown_roll_is_single_send_and_journal_remains_sending(self):
        gear = self.equipment()
        p = self.params(gear)
        service = self.generate_service(gear, self.changed(gear), p)
        service.mutations = deque([None])
        with self.assertRaises(WorkflowFailure):
            run(service, 'equip_refine', p)
        self.assertTrue(service.pending)
        self.assertEqual(len(service.sent), 1)
        journal = json.loads((Path(self.directory.name)/JOURNAL_NAME).read_text('utf-8'))
        self.assertEqual(journal['actions'][-1]['status'], 'sending')

    def test_protected_and_expired_materials_never_paid(self):
        gear = self.equipment()
        p = self.params(gear)
        service = self.generate_service(gear, self.changed(gear), p)
        stock = service.reads['ItemInfo'][0]
        for stack in stock.item_info:
            stack.keep_flag = 1
        with self.assertRaises(ValueError):
            run(service, 'equip_refine', p)
        self.assertFalse(service.sent)

    def test_manual_adopt_and_keep_original(self):
        for accept in (True, False):
            with self.subTest(accept=accept):
                gear = self.equipment()
                candidate = self.changed(gear)
                post = candidate if accept else gear
                p = normalize_refinement('equip_refine_confirm', dict(equipment=gear.inven_index,
                    expected=equipment_fingerprint(gear), candidate_expected=equipment_fingerprint(candidate), is_confirm=accept), integer)
                service = ScriptService(self.catalog, self.directory.name,
                    {'EquipInfo': [self.info(gear, candidate), self.info(post)]},
                    mutations=[pb.EquipOptionReRollConfirmResponse(equip_info=post)])
                result = run(service, 'equip_refine_confirm', p)
                self.assertEqual(result['status'], 'adopted' if accept else 'kept_original')
                self.assertIsNone(result['candidate'])
                self.assertEqual(service.sent[0][1]['is_confirm'], accept)

    def test_stale_candidate_confirmation_is_rejected(self):
        gear = self.equipment()
        candidate = self.changed(gear)
        p = normalize_refinement('equip_refine_confirm', dict(equipment=gear.inven_index,
            expected=equipment_fingerprint(gear), candidate_expected='a'*64, is_confirm=True), integer)
        service = ScriptService(self.catalog, self.directory.name, {'EquipInfo': [self.info(gear, candidate)]})
        with self.assertRaises(ValueError):
            run(service, 'equip_refine_confirm', p)
        self.assertFalse(service.sent)

    def test_choice_postcheck_does_not_clear_pending_if_candidate_remains(self):
        gear = self.equipment()
        candidate = self.changed(gear)
        p = normalize_refinement('equip_refine_confirm', dict(equipment=gear.inven_index,
            expected=equipment_fingerprint(gear), candidate_expected=equipment_fingerprint(candidate), is_confirm=True), integer)
        service = ScriptService(self.catalog, self.directory.name,
            {'EquipInfo': [self.info(gear, candidate)] * 2}, mutations=[pb.EquipOptionReRollConfirmResponse(equip_info=candidate)])
        with self.assertRaises(WorkflowFailure):
            run(service, 'equip_refine_confirm', p)
        self.assertTrue(service.pending)

    def test_auto_discards_unmatched_then_accepts_target_and_stops(self):
        gear = self.equipment()
        p = self.params(gear, 'equip_refine_auto')
        target = self.changed(gear)
        unmatched = self.changed(gear, 1)
        cost = self.cost(gear, p)
        start, after1 = self.stocks(cost)
        _, after2 = self.stocks(cost, 2)
        response = lambda c: pb.EquipOptionReRollResponse(main_option=c.base_info.main_option, sub_option=c.base_info.sub_option)
        reads = {'EquipInfo': [self.info(gear)] * 3 + [self.info(gear, unmatched), self.info(gear)] +
                                [self.info(gear)] * 2 + [self.info(gear, target), self.info(target)],
                 'ItemInfo': [start, after1, after1, after2],
                 'ServerNowTime': [pb.ServerNowTimeResponse(server_time=100000)] * 2}
        service = ScriptService(self.catalog, self.directory.name, reads,
            gold=[100000000, 100000000-cost['4:0'], 100000000-cost['4:0'], 100000000-2*cost['4:0']],
            mutations=[response(unmatched), pb.EquipOptionReRollConfirmResponse(equip_info=gear),
                       response(target), pb.EquipOptionReRollConfirmResponse(equip_info=target)])
        result = run(service, 'equip_refine_auto', p)
        self.assertTrue(result['target_reached'])
        self.assertEqual(result['attempts'], 2)
        self.assertEqual([v['is_confirm'] for n, v in service.sent if n.endswith('Confirm')], [False, True])
        self.assertEqual(result['spent'], {k: 2*v for k,v in cost.items()})
        self.assertFalse(service.pending)

    def test_auto_returns_without_payment_when_original_already_matches(self):
        gear = self.equipment()
        p = self.params(gear, 'equip_refine_auto', targets=[dict(kind='sub', index=0, ids=[gear.base_info.sub_option[0].id])])
        service = ScriptService(self.catalog, self.directory.name, {'EquipInfo': [self.info(gear)]})
        self.assertTrue(run(service, 'equip_refine_auto', p)['skipped'])
        self.assertFalse(service.sent)

    def test_targets_must_be_real_and_possible_with_fixed_locks(self):
        gear = self.equipment()
        p = self.params(gear, 'equip_refine_auto')
        for target, locks in [([dict(kind='sub', index=0, ids=[999])], [False]*3),
                              (p['targets'], [True, False, False])]:
            with self.subTest(target=target), self.assertRaises(ValueError):
                validate_targets(gear, self.catalog, target, p['main_locks'], locks)

    def test_stop_after_verified_candidate_preserves_manual_choice(self):
        gear = self.equipment()
        p = self.params(gear, 'equip_refine_auto')
        service = self.generate_service(gear, self.changed(gear), p)
        service.stopped = lambda: bool(service.sent)
        result = run(service, 'equip_refine_auto', p)
        self.assertTrue(result['partial'])
        self.assertEqual(result['status'], 'awaiting_choice')
        self.assertFalse(service.pending)
        self.assertEqual(len(service.sent), 1)

    def test_auto_stops_at_budget_without_starting_a_second_roll(self):
        gear = self.equipment()
        p = self.params(gear, 'equip_refine_auto')
        cost = self.cost(gear, p)
        p['gold_budget'] = cost['4:0']
        p['material_budget'] = {key: amount for key, amount in cost.items() if key != '4:0'}
        unmatched = self.changed(gear, 1)
        service = self.generate_service(gear, unmatched, p)
        service.reads['EquipInfo'].append(self.info(gear))
        service.mutations.append(pb.EquipOptionReRollConfirmResponse(equip_info=gear))
        result = run(service, 'equip_refine_auto', p)
        self.assertEqual(result['status'], 'budget_exhausted')
        self.assertEqual(result['attempts'], 1)
        self.assertEqual(len(service.sent), 2)
        self.assertEqual(service.sent[-1][1]['is_confirm'], False)
        self.assertEqual(sum(n == 'wallet' for n, _ in service.calls), 2)

    def test_auto_attempt_limit_keeps_original_for_every_unmatched_candidate(self):
        gear = self.equipment()
        p = self.params(gear, 'equip_refine_auto', attempts=1)
        unmatched = self.changed(gear, 1)
        service = self.generate_service(gear, unmatched, p)
        service.reads['EquipInfo'].append(self.info(gear))
        service.mutations.append(pb.EquipOptionReRollConfirmResponse(equip_info=gear))
        result = run(service, 'equip_refine_auto', p)
        self.assertEqual(result['status'], 'attempt_limit')
        self.assertFalse(result['target_reached'])
        self.assertEqual(result['attempts'], 1)
        self.assertIsNone(result['candidate'])

    def test_material_postbalance_must_match_actual_cost(self):
        gear = self.equipment()
        p = self.params(gear)
        service = self.generate_service(gear, self.changed(gear), p)
        service.reads['ItemInfo'][-1].item_info[0].item_count += 1
        with self.assertRaises(WorkflowFailure):
            run(service, 'equip_refine', p)
        self.assertTrue(service.pending)
        self.assertEqual(len(service.sent), 1)

    def test_roll_receipt_must_match_persisted_server_candidate(self):
        gear = self.equipment()
        p = self.params(gear)
        service = self.generate_service(gear, self.changed(gear), p)
        service.mutations[0].sub_option[0].id = gear.base_info.sub_option[0].id
        with self.assertRaises(WorkflowFailure):
            run(service, 'equip_refine', p)
        self.assertTrue(service.pending)
        self.assertEqual(len(service.sent), 1)

    def test_fixed_main_rank_and_private_attributes_are_preserved(self):
        gear = self.equipment(exclusive=True)
        p = self.params(gear)
        for field in ('main', 'rank', 'private'):
            candidate = clone(gear)
            if field == 'main':
                current = candidate.base_info.main_option[0]
                current.id = next(r.id for r in option_rows(self.catalog.tables, current.group_id) if r.id != current.id)
            elif field == 'rank':
                candidate.base_info.rank[0] += 1
            else:
                candidate.base_info.private_option.id += 1
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_candidate(gear, candidate, self.catalog, p['main_locks'], p['sub_locks'])

    def test_expired_materials_are_excluded_even_with_total_stock(self):
        gear = self.equipment()
        p = self.params(gear)
        service = self.generate_service(gear, self.changed(gear), p)
        for stack in service.reads['ItemInfo'][0].item_info:
            stack.expiry_time = 99999
        with self.assertRaises(ValueError):
            run(service, 'equip_refine', p)
        self.assertFalse(service.sent)

    def test_candidate_display_reads_actual_pending_state(self):
        gear = self.equipment()
        self.assertIsNone(refinement_candidate(self.info(gear), self.catalog))
        candidate = self.changed(gear)
        info = refinement_candidate(self.info(gear, candidate), self.catalog)
        self.assertTrue(info['available'])
        self.assertEqual(info['original']['sub'][0]['id'], gear.base_info.sub_option[0].id)
        self.assertEqual(info['candidate']['sub'][0]['id'], candidate.base_info.sub_option[0].id)

    def test_recover_candidate_checks_real_payment_without_resending(self):
        gear = self.equipment()
        candidate = self.changed(gear)
        p = self.params(gear)
        initial = self.generate_service(gear, candidate, p)
        initial.mutations = deque([None])
        with self.assertRaises(WorkflowFailure):
            run(initial, 'equip_refine', p)
        cost = self.cost(gear, p)
        _, after = self.stocks(cost)
        service = ScriptService(self.catalog, self.directory.name,
            {'EquipInfo': [self.info(gear, candidate)], 'ItemInfo': [after]}, gold=[100000000-cost['4:0']])
        result = reconcile_refinement(service, self.recovery_case())
        self.assertTrue(result['resolved'])
        self.assertEqual(result['status'], 'awaiting_choice')
        self.assertFalse(service.sent)

    def test_recover_choice_checks_final_attributes_without_resending(self):
        gear = self.equipment()
        candidate = self.changed(gear)
        p = normalize_refinement('equip_refine_confirm', dict(equipment=gear.inven_index,
            expected=equipment_fingerprint(gear), candidate_expected=equipment_fingerprint(candidate), is_confirm=True), integer)
        initial = ScriptService(self.catalog, self.directory.name, {'EquipInfo': [self.info(gear, candidate)]}, mutations=[None])
        with self.assertRaises(WorkflowFailure):
            run(initial, 'equip_refine_confirm', p)
        service = ScriptService(self.catalog, self.directory.name, {'EquipInfo': [self.info(candidate)]})
        self.assertTrue(reconcile_refinement(service, self.recovery_case())['resolved'])
        self.assertFalse(service.sent)

    def test_recovery_does_not_clear_unresolved_or_other_account(self):
        gear = self.equipment()
        p = self.params(gear)
        initial = self.generate_service(gear, self.changed(gear), p)
        initial.mutations = deque([None])
        with self.assertRaises(WorkflowFailure):
            run(initial, 'equip_refine', p)
        service = ScriptService(self.catalog, self.directory.name, {'EquipInfo': [self.info(gear)]})
        with self.assertRaises(WorkflowFailure):
            reconcile_refinement(service, self.recovery_case())
        service.api.client.state_context = dict(account='someone-else', data_version='test-version')
        with self.assertRaises(ValueError):
            reconcile_refinement(service, self.recovery_case())

    def test_recovery_requires_pending_case_account_and_version_binding(self):
        gear = self.equipment()
        p = self.params(gear)
        initial = self.generate_service(gear, self.changed(gear), p)
        initial.mutations = deque([None])
        with self.assertRaises(WorkflowFailure):
            run(initial, 'equip_refine', p)
        for key in ('account', 'data_version'):
            for value in (None, '', 'different'):
                case = self.recovery_case()
                if value is None:
                    case.pop(key)
                else:
                    case[key] = value
                with self.subTest(key=key, value=value):
                    service = ScriptService(self.catalog, self.directory.name, {})
                    with self.assertRaises(ValueError):
                        reconcile_refinement(service, case)
                    self.assertFalse(service.calls)
                    self.assertFalse(service.sent)
                    self.assertFalse(service.verified_calls)

    def test_rejected_recovery_binds_typed_request_and_preserves_original_journal(self):
        service, _, _, _, _ = self.rejected_source()
        path = Path(self.directory.name)
        original_journal = (path/JOURNAL_NAME).read_bytes()
        original_ledger = (path/'ledger.private.json').read_bytes()
        result = reconcile_refinement(service, self.recovery_case())
        self.assertEqual(result['status'], 'rejected_no_effect')
        self.assertTrue(result['resolved'])
        self.assertEqual(result['error_type'], 2)
        self.assertFalse(service.sent)
        self.assertEqual((path/JOURNAL_NAME).read_bytes(), original_journal)
        self.assertEqual((path/'ledger.private.json').read_bytes(), original_ledger)
        proof = json.loads((path/RECOVERY_NAME).read_text('utf-8'))
        self.assertEqual(proof['before'], proof['after'])
        self.assertEqual(proof['equipment_count'], 2)
        self.assertEqual(proof['request_seq'], 104)

    def test_legacy_not_max_level_rejection_can_be_reconciled_without_reauthorizing_roll(self):
        gear = self.equipment()
        gear.base_info.level -= 1
        self.assertFalse(refinement_options(gear, self.catalog)['available'])
        service, _, _, _, _ = self.rejected_source(gear, legacy=True)
        result = reconcile_refinement(service, self.recovery_case())
        self.assertEqual(result['status'], 'rejected_no_effect')
        self.assertFalse(service.sent)

    def test_rejected_recovery_accepts_inventory_order_change_only(self):
        service, _, _, baseline, _ = self.rejected_source()
        reordered = pb.EquipInfoResponse(equip_info=list(reversed(baseline.equip_info)))
        service.reads['EquipInfo'] = deque([reordered, reordered])
        self.assertTrue(reconcile_refinement(service, self.recovery_case())['resolved'])

    def test_rejected_recovery_requires_unique_explicit_http_200_error(self):
        for change in ('missing', 'timeout', 'http', 'zero', 'decoded', 'duplicate', 'wrong_path', 'wrong_seq'):
            with self.subTest(change=change):
                service, ledger, _, _, _ = self.rejected_source()
                if change == 'missing':
                    ledger.pop()
                elif change == 'timeout':
                    ledger[-1]['status'] = 'sent'
                elif change == 'http':
                    ledger[-1]['transport']['http_status'] = 500
                elif change == 'zero':
                    ledger[-1]['transport']['error_type'] = 0
                elif change == 'decoded':
                    ledger[-1]['decoded'] = True
                elif change == 'duplicate':
                    ledger.append(deepcopy(ledger[-1]))
                elif change == 'wrong_path':
                    ledger[-1]['transport']['path'] = '/EquipUpgrade'
                elif change == 'wrong_seq':
                    ledger[-1]['transport']['request_seq'] += 1
                self.save_ledger(ledger)
                with self.assertRaises((WorkflowFailure, ValueError)):
                    reconcile_refinement(service, self.recovery_case())
                self.assertFalse(service.sent)
                self.assertFalse(service.verified_calls)

    def test_rejected_recovery_rejects_tampered_target_locks_payment_or_reroll_type(self):
        for field in ('equipment', 'locks', 'count', 'stack', 'type', 'seq', 'prefix', 'path_escape'):
            with self.subTest(field=field):
                service, ledger, request, _, _ = self.rejected_source()
                if field == 'equipment':
                    request.equip_inven_index += 1
                elif field == 'locks':
                    request.sub_opt_lock[0] = True
                elif field == 'count':
                    request.consume_item[-1].item_count += 1
                elif field == 'stack':
                    request.consume_item[-1].item_unique_id += 1
                elif field == 'type':
                    request.reroll_type = 9
                elif field == 'seq':
                    request.seq += 1
                elif field == 'prefix':
                    ledger[-1]['prefix'] = 'other-EquipOptionReRoll'
                elif field == 'path_escape':
                    ledger[-1]['prefix'] = '../104-EquipOptionReRoll'
                (Path(self.directory.name)/'104-EquipOptionReRoll.request.private.pb').write_bytes(request.SerializeToString())
                self.save_ledger(ledger)
                with self.assertRaises((WorkflowFailure, ValueError)):
                    reconcile_refinement(service, self.recovery_case())
                self.assertFalse(service.sent)
                self.assertFalse(service.verified_calls)

    def test_rejected_recovery_requires_absent_normal_response_and_journal_receipt(self):
        for field in ('file', 'receipt', 'candidate', 'empty_receipt', 'empty_candidate'):
            with self.subTest(field=field):
                service, _, _, baseline, _ = self.rejected_source()
                path = Path(self.directory.name)
                if field == 'file':
                    response = path/'104-EquipOptionReRoll.response.private.pb'
                    response.write_bytes(pb.EquipOptionReRollResponse().SerializeToString())
                else:
                    journal = json.loads((path/JOURNAL_NAME).read_text('utf-8'))
                    journal['actions'][-1]['response' if field in ('receipt', 'empty_receipt') else 'candidate'] = '' if field.startswith('empty_') else 'CAI='
                    (path/JOURNAL_NAME).write_text(json.dumps(journal), 'utf-8')
                with self.assertRaises((WorkflowFailure, ValueError)):
                    reconcile_refinement(service, self.recovery_case())
                self.assertFalse(service.verified_calls)
                if field == 'file':
                    response.unlink()

    def test_rejected_recovery_rechecks_entire_inventory_after_wallet_refresh(self):
        for when in (0, 1):
            for change in ('other_equipment', 'missing_equipment', 'new_equipment', 'target', 'candidate'):
                with self.subTest(when=when, change=change):
                    service, _, _, baseline, _ = self.rejected_source()
                    changed = clone(baseline)
                    if change == 'other_equipment':
                        changed.equip_info[1].mark = 'changed'
                    elif change == 'missing_equipment':
                        del changed.equip_info[1]
                    elif change == 'new_equipment':
                        new = changed.equip_info.add()
                        new.CopyFrom(baseline.equip_info[1])
                        new.inven_index += 1
                    elif change == 'target':
                        changed.equip_info[0].lock_flag += 1
                    else:
                        changed.equip_option_re_roll_info.CopyFrom(baseline.equip_info[0])
                    service.reads['EquipInfo'][when] = changed
                    with self.assertRaises((WorkflowFailure, ValueError)):
                        reconcile_refinement(service, self.recovery_case())
                    self.assertFalse(service.sent)
                    self.assertFalse(service.verified_calls)

    def test_rejected_recovery_requires_exact_zero_gold_and_material_cost(self):
        for change in ('gold_decreased', 'gold_increased', 'material_decreased', 'material_increased'):
            with self.subTest(change=change):
                service, _, _, _, _ = self.rejected_source()
                delta = 1 if change.endswith('increased') else -1
                if change.startswith('gold'):
                    service.gold[0] += delta
                else:
                    service.reads['ItemInfo'][0].item_info[0].item_count += delta
                with self.assertRaises(WorkflowFailure):
                    reconcile_refinement(service, self.recovery_case())
                self.assertFalse(service.sent)
                self.assertFalse(service.verified_calls)

    def test_rejected_recovery_rejects_missing_or_failed_full_inventory_baseline(self):
        for change in ('missing', 'failed', 'seq', 'intervening_mutation', 'subsequent_mutation'):
            with self.subTest(change=change):
                service, ledger, _, _, _ = self.rejected_source()
                if change == 'missing':
                    ledger.pop(0)
                elif change == 'failed':
                    ledger[0]['decoded'] = False
                elif change == 'seq':
                    ledger[0]['transport']['request_seq'] += 1
                elif change == 'intervening_mutation':
                    ledger.insert(1, dict(path='/EquipUpgrade'))
                elif change == 'subsequent_mutation':
                    ledger.append(dict(path='/EquipUpgrade'))
                self.save_ledger(ledger)
                with self.assertRaises((WorkflowFailure, ValueError)):
                    reconcile_refinement(service, self.recovery_case())
                self.assertFalse(service.verified_calls)


if __name__ == '__main__':
    unittest.main()
