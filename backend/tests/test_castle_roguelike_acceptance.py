"""Finite castle/rescue acceptance audits real typed shapes, entirely offline."""
from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from battle_engine.native_pve import encoded
from battle_engine.permanent import FieldPlan
from battle_engine.roguelike import RoguePlan
from event_combat import fingerprint
from permanent_combat_rules import signature
from assistant_permanent_recovery import reconcile_permanent

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'local-validation/2026-11-17/todo-completion/accept-permanent.py'


class CastleRescueAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('strict_castle_rescue_acceptance', SCRIPT)
        cls.main = importlib.util.module_from_spec(spec)
        with patch('requests.sessions.Session.request', side_effect=AssertionError('No HTTP')):
            spec.loader.exec_module(cls.main)
        cls.audit = cls.main.P

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(); self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name); self.output = self.root / 'acceptance'; self.output.mkdir()
        self.context = dict(account='offline-account', data_version='offline-version')
        self.stage = NS(id=1, monsterId=[201, 202, 203, 204], bossId=210)
        self.catalog = NS(tables=NS(get=lambda name, key: self.stage if name == 'EvilCastleTable' else NS(battleDeckId=901)))
        self.api = NS(ROOT=self.root, DIRECTORY=self.output,
                      READ_ONLY={'EvilCastleInfo', 'EvilCastleRogueLikeInfo', 'BattleVerifyState'}, save=self.save)

    def save(self, name, value):
        (self.output / name).write_text(json.dumps(value), 'utf8')

    def field(self, root, plan, before, ended):
        root.mkdir(parents=True, exist_ok=True)
        data = dict(runtime=dict(mode=plan.mode, battle_index=plan.stage_index, roguelike=encoded(before))) if plan.mode in (21, 27) else {}
        (root / 'native-input.private.json').write_text(json.dumps(data), 'utf8')
        (root / 'permanent-field-context.private.json').write_text(json.dumps(dict(plan=plan.__dict__,
            before=encoded(before), context=self.context, native_input_sha256=signature(data))), 'utf8')
        actions = []
        def phase(name, request, response):
            route = 'BattleEnter' if name == 'enter' else 'BattleEnd' if name == 'end' else 'BattleExit' if name == 'exit' else 'BattleStart'
            raw = request.SerializeToString(deterministic=True)
            (root / ('combat-request-' + name + '.private.pb')).write_bytes(raw)
            (root / ('combat-received-' + name + '.private.pb')).write_bytes(response.SerializeToString())
            (root / ('combat-send-' + name + '.private.json')).write_text(json.dumps(dict(phase=name,
                plan=plan.__dict__, context=self.context, request_sha256=hashlib.sha256(raw).hexdigest())), 'utf8')
            actions.append(dict(route=route, request=request, response=response))
        phase('enter', pb.BattleEnterRequest(**plan.enter_parameters()), pb.BattleEnterResponse(battle_deck=plan.battle_deck, engine_type=pb.BATTLE_ENGINE_V2))
        start = pb.BattleStartRequest(battle_index=plan.battle_deck); response = pb.BattleStartResponse(battle_random_seed=-7)
        phase('turn-1', start, response)
        phase('end', pb.BattleEndRequest(pack_id=plan.pack_id, battle_result=ended.battle_result), ended)
        phase('exit', pb.BattleExitRequest(), pb.BattleExitResponse())
        snapshot = dict(result=1 if ended.battle_result == 1 else 2, teams=dict(
            blue=dict(units=[dict(unique_index=1, char=100, inventory=10, position=0, hp=10)]),
            red=dict(units=[dict(unique_index=2, char=80060, inventory=0, position=0, hp=0)])))
        (root / 'native-boundary.private.json').write_text(json.dumps(dict(request_sha256=fingerprint(start), response_sha256=fingerprint(response), snapshot=snapshot)), 'utf8')
        verified = pb.BattleVerifyStateResponse(state=3, team_type=1, blue_char_info=[dict(unique_index=1, id=100, inven_index=10, grid_index=0, hp=10)], red_char_info=[dict(unique_index=2, id=80060, grid_index=0, hp=0)])
        (root / 'permanent-final-verified.private.pb').write_bytes(verified.SerializeToString())
        return actions

    def parent(self, root, name, parameters, actions):
        root.mkdir(exist_ok=True)
        (root / 'permanent-context.private.json').write_text(json.dumps(dict(operation=name, context=self.context, data=dict(parameters=parameters))), 'utf8')
        for number, action in enumerate(actions, 1):
            stem = 'permanent-' + str(number).zfill(3) + '-' + action['route']
            (root / (stem + '-claim.private.json')).write_text(json.dumps(dict(operation=name, context=self.context, route=action['route'], request_sha256=signature(action['request']))), 'utf8')
            for kind in ('request', 'response'):
                (root / (stem + '-' + kind + '.private.pb')).write_bytes(action[kind].SerializeToString())

    def record_job(self, label, name, parameters, root, records, result, state='succeeded'):
        ledger = []; rows = []
        for number, record in enumerate(records):
            prefix = str(number).zfill(4) + '-' + record['route']
            for kind in ('request', 'response'):
                (root / (prefix + '.' + kind + '.private.pb')).write_bytes(record[kind].SerializeToString())
            ledger.append(dict(path='/' + record['route'], prefix=prefix, status='returned', decoded=True, transport=dict(http_status=200, error_type=0)))
            rows.append(dict(path='/' + record['route'], http_status=200, error_type=0, decoded=True))
        (root / 'ledger.private.json').write_text(json.dumps(ledger), 'utf8')
        ident = label + '-job'; evidence = str(root.relative_to(self.root))
        self.save(label + '-submission.private.json', dict(name=name, parameters=parameters, job_id=ident))
        self.save(label + '-summary.private.json', dict(name=name, state=state, job_id=ident, evidence=evidence,
            failed_requests=[], recovery=False, reconciliation_required=False))
        self.save(label + '-job.private.json', dict(id=ident, name=name, state=state, evidence=evidence, requests=rows, result=result))

    def verified(self, **values):
        return dict(verification=dict(level='business_postconditions', checks=['source_receipt', 'independent_progress']), **values)

    def castle(self, *, state='succeeded'):
        root = self.root / 'castle'; root.mkdir(); label = 'permanent-castle-one-floor'; params = dict(pack_id=3003, stage_index=1)
        before = pb.EvilCastleInfoResponse(season=3)
        (root / 'permanent-observed-castle-before.private.pb').write_bytes(before.SerializeToString())
        monsters = [pb.MonsterDBInfo(monster_id=ident, group_id=7, battle_deck=100 + i) for i, ident in enumerate(self.stage.monsterId + [self.stage.bossId])]
        actions = [dict(route='EvilCastleEnter', request=pb.EvilCastleEnterRequest(**params), response=pb.EvilCastleEnterResponse(monster_info=monsters))]
        fields = []
        for i, monster in enumerate(monsters, 1):
            child = root / ('event-battle-' + str(i).zfill(4))
            ended = pb.BattleEndResponse(battle_result=1, evil_castle_info=dict(stage_index=1, point=100, season_highest_point=100))
            fields.extend(self.field(child, FieldPlan(7, monster.battle_deck, 3003, 7, monster.monster_id, 1), before, ended))
        self.parent(root, 'castle_battle', params, actions)
        after = pb.EvilCastleInfoResponse(season=3, evil_castle_info=[dict(stage_index=1, point=100, season_highest_point=100)])
        queries = [dict(route='EvilCastleInfo', request=pb.EvilCastleInfoRequest(pack_id=3003), response=after), dict(route='BattleVerifyState', request=pb.BattleVerifyStateRequest(), response=pb.BattleVerifyStateResponse(state=3))]
        result = self.verified(stage_cleared=True, stage_index=1, battles=[{} for _ in monsters])
        self.record_job(label, 'castle_battle', params, root, actions + fields + queries, result, state)
        return label, root, queries, result

    def rescue(self, *, recovered=False):
        root = self.root / 'rogue-battle'; root.mkdir(); label = 'permanent-rogue-001'
        before = pb.EvilCastleRogueLikeInfoResponse(season=3, level=1, battle_level=1,
            state_info=dict(floor=1, room=1, state=3), floor_info=[dict(number=1, room_info=[dict(number=1, group_id=1, id=1)])])
        ended = pb.BattleEndResponse(battle_result=1, evile_castle_rogue_like_state_info=dict(floor=1, room=1, state=2), evile_castle_rogue_like_choice_info=dict(type=2, id=[55]))
        fields = self.field(root, RoguePlan(21, 901, stage_index=1), before, ended)
        self.parent(root, 'roguelike_battle', {}, [])
        (root / 'permanent-observed-roguelike-before.private.pb').write_bytes(before.SerializeToString())
        after = deepcopy(before); after.state_info.CopyFrom(ended.evile_castle_rogue_like_state_info); after.choice_info.CopyFrom(ended.evile_castle_rogue_like_choice_info)
        queries = [dict(route='EvilCastleRogueLikeInfo', request=pb.EvilCastleRogueLikeInfoRequest(), response=after), dict(route='BattleVerifyState', request=pb.BattleVerifyStateRequest(), response=pb.BattleVerifyStateResponse(state=3))]
        result = self.verified(postcheck=dict(verified=True)); self.record_job(label, 'roguelike_battle', {}, root, fields + queries, result, 'failed' if recovered else 'succeeded')
        if recovered:
            proof = self.root / 'rogue-resume'; proof.mkdir()
            self.record_job('rogue-resume', 'permanent_resume', {}, proof, queries, self.verified(verified=True, resolved=True, resumed=True, original_evidence=str(root)))
        return dict(label=label, name='roguelike_battle', parameters={}, kind='battle', finished=False), after

    def reward(self, before, *, explicit=True, state='succeeded', costume=False):
        root = self.root / 'rogue-reward'; root.mkdir(); label = 'permanent-rogue-002'; params = dict(type=2, id=55)
        if costume:
            params = dict(type=1, id=55)
            before = deepcopy(before); before.choice_info.type = 1
        receipt = pb.EvilCastleRogueLikeSelectRewardResponse(state_info=dict(floor=2, state=0))
        if explicit:
            if costume: receipt.costume_info.CopyFrom(pb.CostumeDBInfo(inven_index=31, id=55, level=5))
            else: receipt.relic_info.CopyFrom(pb.RelicDBInfo(inven_index=31, id=55))
        after = deepcopy(before); after.state_info.CopyFrom(receipt.state_info); after.ClearField('choice_info')
        if explicit:
            if costume:
                after.costume_info.add().CopyFrom(receipt.costume_info); after.costume_info[-1].time_value = 1794945132000
            else: after.relic_info.add().CopyFrom(receipt.relic_info)
        action = dict(route='EvilCastleRogueLikeSelectReward', request=pb.EvilCastleRogueLikeSelectRewardRequest(**params), response=receipt)
        self.parent(root, 'roguelike_select', params, [action]); (root / 'permanent-observed-roguelike-before.private.pb').write_bytes(before.SerializeToString())
        queries = [dict(route='EvilCastleRogueLikeInfo', request=pb.EvilCastleRogueLikeInfoRequest(), response=after)]
        prequery = dict(route='EvilCastleRogueLikeInfo', request=pb.EvilCastleRogueLikeInfoRequest(), response=before)
        self.record_job(label, 'roguelike_select', params, root, [prequery, action] + queries, self.verified(), state)
        return dict(label=label, name='roguelike_select', parameters=params, kind='reward', finished=False)

    def recovered_reward(self, before, *, costume=False):
        entry = self.reward(before, state='failed', costume=costume)
        original = self.audit.bundle(self.api, entry['label'])
        records = self.audit.transport(original); after = records[-1]['response']
        service = NS(api=NS(client=NS(state_context=self.context)), read=Mock(return_value=after),
                     mutation=Mock(side_effect=AssertionError('Never resend SelectReward')),
                     export=lambda value: value,
                     verified=lambda name, value, checks: dict(value, verification=dict(level='business_postconditions', checks=list(checks))))
        with patch('requests.sessions.Session.request', side_effect=AssertionError('No HTTP')):
            result = reconcile_permanent(service, self.audit.case_for(original))
        service.read.assert_called_once_with('EvilCastleRogueLikeInfo'); service.mutation.assert_not_called()
        recovery = self.root / 'rogue-select-check'; recovery.mkdir()
        self.record_job('rogue-select-check', 'permanent_check', {}, recovery, [records[-1]], result)
        return entry, original, recovery, result

    def test_castle_requires_every_source_encounter_and_boss_actual_terminal_win(self):
        label, root, _, _ = self.castle()
        self.assertEqual(len(list(root.glob('permanent-*-claim.private.json'))),1)
        proof = self.audit.completed(self.api, label, 'castle_battle', self.catalog)
        self.assertTrue(proof['stage_cleared']); self.assertEqual(proof['actual_wins'], 5); self.assertEqual(proof['encounters'], [201, 202, 203, 204, 210])

    def test_succeeded_defeat_or_missing_boss_is_never_a_floor_completion(self):
        label, root, _, _ = self.castle()
        path = self.output / (label + '-job.private.json'); job = json.loads(path.read_text('utf8')); job['result']['stage_cleared'] = False; self.save(path.name, job)
        with self.assertRaisesRegex(AssertionError, 'Settled defeat'): self.audit.completed(self.api, label, 'castle_battle', self.catalog)
        job['result']['stage_cleared'] = True; self.save(path.name, job)
        (root / 'event-battle-0005').rename(root / 'missing-boss')
        with self.assertRaisesRegex(AssertionError, 'every source encounter'): self.audit.completed(self.api, label, 'castle_battle', self.catalog)

    def test_castle_failed_original_accepts_only_bound_successful_original_resume(self):
        label, root, queries, result = self.castle(state='failed'); original = (self.output / (label + '-summary.private.json')).read_bytes()
        recovery = self.root / 'castle-resume'; recovery.mkdir()
        self.record_job('castle-resume', 'permanent_resume', {}, recovery, queries, dict(result, resolved=True, resumed=True, original_evidence=str(root)))
        self.assertEqual(self.audit.completed(self.api, label, 'castle_battle', self.catalog)['completion_job_id'], 'castle-resume-job')
        self.assertEqual((self.output / (label + '-summary.private.json')).read_bytes(), original)
        job = json.loads((self.output / 'castle-resume-job.private.json').read_text('utf8')); job['result']['original_evidence'] = str(self.root / 'another'); self.save('castle-resume-job.private.json', job)
        with self.assertRaisesRegex(AssertionError, 'no bound'): self.audit.completed(self.api, label, 'castle_battle', self.catalog)

    def test_wrong_boss_progress_or_unconfirmed_transport_rejects_completion(self):
        label, root, _, _ = self.castle()
        ledger = json.loads((root / 'ledger.private.json').read_text('utf8')); ledger[-1]['transport']['error_type'] = 3
        (root / 'ledger.private.json').write_text(json.dumps(ledger), 'utf8')
        with self.assertRaisesRegex(AssertionError, 'Raw transport'): self.audit.completed(self.api, label, 'castle_battle', self.catalog)

    def test_independent_floor_postcheck_must_read_the_original_pack(self):
        label, root, _, _ = self.castle()
        ledger = json.loads((root / 'ledger.private.json').read_text('utf8'))
        row = next(row for row in ledger if row['path'] == '/EvilCastleInfo')
        (root / (row['prefix'] + '.request.private.pb')).write_bytes(pb.EvilCastleInfoRequest(pack_id=3004).SerializeToString())
        with self.assertRaisesRegex(AssertionError, 'different pack'): self.audit.completed(self.api, label, 'castle_battle', self.catalog)

    def test_unrelated_extra_mutation_cannot_complete_the_original_floor(self):
        label, root, _, result = self.castle()
        records = self.audit.transport(self.audit.bundle(self.api, label))
        records.append(dict(route='EvilCastlePing', request=pb.EvilCastlePingRequest(stage_index=1), response=pb.EvilCastlePingResponse()))
        self.record_job(label, 'castle_battle', dict(pack_id=3003, stage_index=1), root, records, result)
        with self.assertRaisesRegex(AssertionError, 'missing, repeated or unrelated'): self.audit.completed(self.api, label, 'castle_battle', self.catalog)

    def test_rescue_requires_actual_battle_and_explicit_contiguous_reward(self):
        battle, after = self.rescue(); reward = self.reward(after)
        progress = self.audit.rescue_progress(self.api, dict(actions=[battle, reward]), self.catalog)
        self.assertTrue(progress['battle_completed']); self.assertTrue(progress['reward_after_battle']); self.assertTrue(progress['complete'])

    def test_rescue_failed_battle_is_recognized_after_bound_successful_resume(self):
        battle, after = self.rescue(recovered=True); reward = self.reward(after)
        self.assertTrue(self.audit.rescue_progress(self.api, dict(actions=[battle, reward]), self.catalog)['complete'])

    def test_nonbattle_select_check_recovers_exact_original_reward_without_resend(self):
        battle, after = self.rescue(); reward, original, _, _ = self.recovered_reward(after)
        paths = list(original['root'].glob('*')) + [self.output / (reward['label'] + '-' + kind + '.private.json') for kind in ('submission', 'summary', 'job')]
        hashes = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
        with patch('socket.socket.connect', side_effect=AssertionError('No network')):
            progress = self.audit.rescue_progress(self.api, dict(actions=[battle, reward]), self.catalog)
        self.assertTrue(progress['complete']); self.assertTrue(progress['actions'][1]['finished'])
        proof = json.loads((self.output / (reward['label'] + '-completed-proof.private.json')).read_text('utf8'))
        self.assertEqual(proof['completion_job_id'], 'rogue-select-check-job')
        self.assertEqual(proof['original_job_id'], original['job']['id']); self.assertEqual(proof['recognition_http_requests'], 0)
        self.assertEqual(hashes, {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths})

    def test_nonbattle_costume_receipt_allows_only_the_production_snapshot_time_completion(self):
        _, before = self.rescue(); reward, _, _, _ = self.recovered_reward(before, costume=True)
        self.assertTrue(self.audit.completed(self.api, reward['label'], reward['name'], self.catalog)['explicit_reward'])

    def test_wrapped_nonbattle_check_is_recognized_with_the_same_receipt_binding(self):
        battle, after = self.rescue(); reward, _, _, _ = self.recovered_reward(after)
        self.wrap_job('rogue-select-check')
        self.assertTrue(self.audit.rescue_progress(self.api, dict(actions=[battle, reward]), self.catalog)['complete'])

    def test_nonbattle_recovery_requires_exact_production_identity_and_zero_mutation_claim(self):
        _, before = self.rescue(); reward, _, _, result = self.recovered_reward(before)
        changes = [dict(operation='roguelike_enter'), dict(original_evidence=str(self.root / 'different')),
                   dict(resolved=False), dict(mutation_requests_sent=1), dict(mutation_requests_sent=False),
                   dict(partial=True), dict(incomplete=True), dict(checks={}), dict(checks={'receipt_present': 1}),
                   dict(verification=dict(level='transport', checks=list(result['checks']))),
                   dict(verification=dict(level='business_postconditions', checks=['receipt_present']))]
        path = self.output / 'rogue-select-check-job.private.json'; job = json.loads(path.read_text('utf8'))
        for change in changes:
            with self.subTest(change=change):
                self.save(path.name, dict(job, result=dict(result, **change)))
                with self.assertRaises(AssertionError): self.audit.completed(self.api, reward['label'], reward['name'], self.catalog)

    def test_nonbattle_recovery_binds_every_original_receipt_hash_and_route(self):
        _, before = self.rescue(); reward, _, _, result = self.recovered_reward(before)
        path = self.output / 'rogue-select-check-job.private.json'; job = json.loads(path.read_text('utf8'))
        bindings = [None, {}, dict(result['receipt_binding'], unknown='extra')]
        bindings.extend(dict(result['receipt_binding'], **{key: 'different'}) for key in result['receipt_binding'])
        for binding in bindings:
            with self.subTest(binding=binding):
                self.save(path.name, dict(job, result=dict(result, receipt_binding=binding)))
                with self.assertRaisesRegex(AssertionError, 'receipt binding'): self.audit.completed(self.api, reward['label'], reward['name'], self.catalog)

    def test_nonbattle_recovery_rejects_any_repeated_select_in_its_typed_transport(self):
        _, before = self.rescue(); reward, original, recovery, result = self.recovered_reward(before)
        records = self.audit.transport(original)
        self.record_job('rogue-select-check', 'permanent_check', {}, recovery, [records[-1], records[1]], result)
        with self.assertRaisesRegex(AssertionError, 'missing, repeated or unrelated'): self.audit.completed(self.api, reward['label'], reward['name'], self.catalog)

    def test_nonbattle_recovery_rejects_repeated_original_select_despite_successful_check(self):
        _, before = self.rescue(); reward, original, _, _ = self.recovered_reward(before)
        records = self.audit.transport(original)
        self.record_job(reward['label'], reward['name'], reward['parameters'], original['root'], records + [records[1]], self.verified(), 'failed')
        with self.assertRaisesRegex(AssertionError, 'missing, repeated or unrelated'): self.audit.completed(self.api, reward['label'], reward['name'], self.catalog)

    def test_nonbattle_recovery_rejects_a_different_original_typed_prequery(self):
        _, before = self.rescue(); reward, original, _, _ = self.recovered_reward(before)
        changed = deepcopy(before); changed.rogue_like_gold += 1
        (original['root'] / '0000-EvilCastleRogueLikeInfo.response.private.pb').write_bytes(changed.SerializeToString())
        with self.assertRaisesRegex(AssertionError, 'typed prequery'): self.audit.completed(self.api, reward['label'], reward['name'], self.catalog)

    def test_nonbattle_recovery_rejects_later_unrelated_state_even_if_receipt_still_matches(self):
        _, before = self.rescue(); reward, original, recovery, result = self.recovered_reward(before)
        record = self.audit.transport(original)[-1]; record['response'].level += 1
        result = deepcopy(result); result['receipt_binding']['after_sha256'] = signature(record['response'])
        self.record_job('rogue-select-check', 'permanent_check', {}, recovery, [record], result)
        with self.assertRaisesRegex(AssertionError, 'intervened'): self.audit.completed(self.api, reward['label'], reward['name'], self.catalog)

    def test_nonbattle_recovery_requires_the_original_independent_postquery(self):
        _, before = self.rescue(); reward, original, _, _ = self.recovered_reward(before)
        records = self.audit.transport(original)
        self.record_job(reward['label'], reward['name'], reward['parameters'], original['root'], records[:-1], self.verified(), 'failed')
        with self.assertRaisesRegex(AssertionError, 'independent'): self.audit.completed(self.api, reward['label'], reward['name'], self.catalog)

    def test_nonbattle_resume_cannot_masquerade_as_the_production_check_contract(self):
        _, before = self.rescue(); reward, _, _, result = self.recovered_reward(before)
        for kind in ('submission', 'summary', 'job'):
            path = self.output / ('rogue-select-check-' + kind + '.private.json'); value = json.loads(path.read_text('utf8'))
            value['name'] = 'permanent_resume'
            if kind == 'job': value['result'] = dict(result, resumed=True)
            self.save(path.name, value)
        with self.assertRaisesRegex(AssertionError, 'read-only receipt-bound check'): self.audit.completed(self.api, reward['label'], reward['name'], self.catalog)

    def test_recovered_final_reward_finishes_existing_acceptance_without_new_action(self):
        battle, after = self.rescue(); reward, _, _, _ = self.recovered_reward(after)
        self.save('permanent-roguelike-progress.private.json', dict(actions=[battle, reward], complete=False))
        with patch.object(self.main, 'A', self.api), patch.object(self.main.C, 'panel', side_effect=AssertionError('No extra sync')), patch.object(self.main.C, 'go', side_effect=AssertionError('No resend')):
            self.main.roguelike(self.catalog, 2)
        self.assertTrue(json.loads((self.output / 'permanent-roguelike-progress.private.json').read_text('utf8'))['complete'])

    def test_legacy_complete_flags_or_reward_state_change_alone_are_not_proof(self):
        self.assertFalse(self.audit.rescue_progress(self.api, dict(actions=[], complete=True, battle_completed=True, reward_after_battle=True), self.catalog)['complete'])
        battle, after = self.rescue(); reward = self.reward(after, explicit=False)
        with self.assertRaisesRegex(AssertionError, 'without an explicit'): self.audit.rescue_progress(self.api, dict(actions=[battle, reward]), self.catalog)

    def test_unrelated_rescue_state_between_battle_and_reward_is_rejected(self):
        battle, after = self.rescue(); after.rogue_like_gold = 1; reward = self.reward(after)
        with self.assertRaisesRegex(AssertionError, 'intervened'): self.audit.rescue_progress(self.api, dict(actions=[battle, reward]), self.catalog)

    def test_fresh_rescue_guard_requires_exact_last_verified_run_before_any_new_action(self):
        battle, after = self.rescue()
        progress = self.audit.rescue_progress(self.api, dict(actions=[battle]), self.catalog)
        self.audit.guard_current_rescue_state(progress, after)
        for field in ('season', 'level', 'rogue_like_gold'):
            changed = deepcopy(after);setattr(changed, field, getattr(changed, field)+1)
            with self.subTest(field=field), self.assertRaisesRegex(AssertionError, 'Current rescue run changed'):
                self.audit.guard_current_rescue_state(progress, changed)

    def test_changed_fresh_rescue_run_stops_before_appending_or_sending_a_new_intent(self):
        battle, after = self.rescue()
        self.save('permanent-roguelike-progress.private.json', dict(actions=[battle], complete=False))
        after.Clear();after.season = 999
        fresh = dict(states=dict(EvilCastleRogueLikeInfo=self.main.payload(after)))
        with patch.object(self.main, 'A', self.api), patch.object(self.main.C, 'panel', return_value=fresh), patch.object(self.main.C, 'go') as send:
            with self.assertRaisesRegex(AssertionError, 'Current rescue run changed'):
                self.main.roguelike(self.catalog, 3)
        send.assert_not_called()
        stored = json.loads((self.output/'permanent-roguelike-progress.private.json').read_text('utf8'))
        self.assertEqual(len(stored['actions']), 1)

    def test_final_allowed_reward_completes_without_extra_sync_or_action(self):
        battle, after = self.rescue(); reward = self.reward(after)
        self.save('permanent-roguelike-progress.private.json', dict(actions=[battle, reward], complete=False))
        with patch.object(self.main, 'A', self.api), patch.object(self.main.C, 'panel', side_effect=AssertionError('No extra sync')), patch.object(self.main.C, 'go', side_effect=AssertionError('No resend')):
            self.main.roguelike(self.catalog, 2)
        self.assertTrue(json.loads((self.output / 'permanent-roguelike-progress.private.json').read_text('utf8'))['complete'])

    def test_action_limit_without_reward_remains_explicitly_incomplete_and_no_send(self):
        battle, _ = self.rescue(); self.save('permanent-roguelike-progress.private.json', dict(actions=[battle], complete=False))
        with patch.object(self.main, 'A', self.api), patch.object(self.main.C, 'panel', side_effect=AssertionError('No extra sync')), patch.object(self.main.C, 'go', side_effect=AssertionError('No extra send')):
            with self.assertRaisesRegex(AssertionError, 'limit reached'): self.main.roguelike(self.catalog, 1)
        result = json.loads((self.output / 'permanent-roguelike-progress.private.json').read_text('utf8'))
        self.assertFalse(result['complete']); self.assertTrue(result['limit_reached'])

    def test_missing_original_submission_never_reselects_or_resends(self):
        progress = dict(actions=[dict(label='permanent-rogue-001', name='roguelike_battle', parameters={})])
        with self.assertRaisesRegex(AssertionError, 'no submission'): self.audit.rescue_progress(self.api, progress, self.catalog)

    def test_stale_complete_flag_stops_before_starting_another_rescue_run(self):
        self.save('permanent-roguelike-progress.private.json', dict(actions=[], complete=True))
        with patch.object(self.main, 'A', self.api), patch.object(self.main.C, 'panel', side_effect=AssertionError('No new sync')), patch.object(self.main.C, 'go', side_effect=AssertionError('No new send')):
            with self.assertRaisesRegex(AssertionError, 'no full original battle/reward proof'): self.main.roguelike(self.catalog, 2)


    def wrapped(self, value, operation):
        return dict(completed_mutations=[operation], data=value, validation='Original direct workflow completion')

    def wrap_job(self, label):
        path=self.output/(label+'-job.private.json');job=json.loads(path.read_text('utf8'))
        job['result']=self.wrapped(job['result'],job['name']);self.save(path.name,job)

    def test_business_result_accepts_only_flat_or_exact_direct_envelope(self):
        value=self.verified(stage_cleared=True)
        self.assertIs(self.audit.business_result(dict(job=dict(result=value))),value)
        self.assertIs(self.audit.business_result(dict(job=dict(result=self.wrapped(value,'castle_battle')))),value)

    def test_wrapped_direct_castle_preserves_all_original_typed_floor_checks(self):
        label,_,_,_=self.castle();self.wrap_job(label)
        proof=self.audit.completed(self.api,label,'castle_battle',self.catalog)
        self.assertTrue(proof['stage_cleared']);self.assertEqual(proof['actual_wins'],5)

    def test_wrapped_direct_rescue_battle_and_reward_rebuild_original_progress(self):
        battle,after=self.rescue();reward=self.reward(after)
        self.wrap_job(battle['label']);self.wrap_job(reward['label'])
        proof=self.audit.rescue_progress(self.api,dict(actions=[battle,reward]),self.catalog)
        self.assertTrue(proof['complete']);self.assertTrue(all(entry['finished']for entry in proof['actions']))

    def test_wrapped_original_rescue_recovery_is_discovered_without_resubmission(self):
        battle,after=self.rescue(recovered=True);self.wrap_job('rogue-resume');reward=self.reward(after)
        self.assertTrue(self.audit.rescue_progress(self.api,dict(actions=[battle,reward]),self.catalog)['complete'])

    def test_malformed_nested_hybrid_and_unknown_completion_envelopes_are_rejected(self):
        valid=self.verified();wrapped=self.wrapped(valid,'roguelike_enter')
        values=[None,[],dict(result=valid),dict(data=valid),dict(wrapped,unknown=True),
            dict(wrapped,completed_mutations='roguelike_enter'),dict(wrapped,data=[]),dict(wrapped,validation=[]),
            dict(wrapped,verification=valid['verification']),self.wrapped(wrapped,'roguelike_enter'),
            dict(valid,data=valid),dict(valid,completed_mutations=[])]
        for value in values:
            with self.subTest(value=value),self.assertRaises(AssertionError):
                self.audit.business_result(dict(job=dict(result=value)))

    def test_wrapper_does_not_bypass_business_or_partial_postconditions(self):
        values=[dict(),dict(verification=dict(level='transport',checks=['http200'])),
            dict(verification=dict(level='business_postconditions',checks=[])),
            dict(verification=dict(level='business_postconditions',checks='unchecked')),
            dict(verification=dict(level='business_postconditions',checks=[False])),
            self.verified(partial=True),self.verified(incomplete=True),self.verified(partial=1)]
        for value in values:
            for result in(value,self.wrapped(value,'roguelike_enter')):
                with self.subTest(result=result),self.assertRaises(AssertionError):
                    self.audit.business_result(dict(job=dict(result=result)))


if __name__ == '__main__': unittest.main()
