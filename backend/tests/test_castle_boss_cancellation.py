"""Source MoveLobby cancellation never fabricates a castle floor result."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
import assistant_castle_cancellation as module
from assistant_permanent_recovery import cancel_permanent, reconcile_permanent
from battle_engine.inputs import clone
from battle_engine.permanent import FieldPlan

CONTEXT = dict(account='offline-account', data_version='offline-version')


def fixture(base):
    root = base/'original';root.mkdir()
    journal = base/'journal';journal.mkdir()
    baselines = {name: getattr(pb, name+'Response')() for name in (*module.STABLE, 'ItemInfo', 'EvilCastleInfo')}
    baselines['CharInfo'].char_info.add(inven_index=10, id=100)
    baselines['EquipInfo'].equip_info.add(inven_index=50, use_char=10)
    baselines['ItemInfo'].item_info.add(item_id=4, item_count=100)
    baselines['EvilCastleInfo'].evil_castle_info.add(stage_index=1, point=100)
    descriptor = dict(submission='offline', source_sha256={'original': 'bound'})
    bundle = dict(root=root, boss=root/'event-battle-0005', journal=journal,
        saved=dict(context=CONTEXT, data=dict(parameters=dict(pack_id=3003, stage_index=1))),
        plan=FieldPlan(7, 105, 3003, 0, 210, 1), baselines=baselines, descriptor=descriptor)
    case = dict(name='castle_battle', evidence=str(root), parameters=dict(pack_id=3003, stage_index=1), **CONTEXT)
    return case, bundle


class Service:
    def __init__(self, directory, baselines, *, lost=None, invalid=None, changed=None):
        directory.mkdir()
        self.api = NS(client=NS(directory=directory, state_context=dict(CONTEXT)))
        self.baselines = baselines;self.lost = lost;self.invalid = invalid;self.changed = changed
        self.sent = [];self.calls = []
    def read(self, name, **params):
        self.calls.append((name, params))
        if name == 'BattleVerifyState':return pb.BattleVerifyStateResponse(state=3)
        value = clone(self.baselines[name])
        if self.sent and name == self.changed:
            value.Clear()
        return value
    def mutation(self, name, *, request):
        self.sent.append((name, clone(request)))
        if name == self.lost:raise TimeoutError('synthetic lost receipt')
        if name == 'EvilCastleEnter':
            response = pb.EvilCastleEnterResponse()
            if self.invalid == 'monster':response.monster_info.add(monster_id=201)
            elif self.invalid == 'character':response.char_info.add(inven_index=99, id=999)
            return response
        return pb.EvilCastleGiveUpResponse()
    def stopped(self):return False
    def export(self, value):return value
    def verified(self, name, value, checks):return dict(value, workflow=name)


class CastleBossCancellationTests(unittest.TestCase):
    def contexts(self, bundle):
        return (patch.object(module, 'castle_boss_rejection', return_value=bundle),
                patch.object(module, '_bundle', return_value=bundle))

    def test_two_source_packets_once_no_battle_exit_start_end_or_rewards(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp);case, bundle = fixture(base)
            service = Service(base/'cancel', bundle['baselines'])
            first, second = self.contexts(bundle)
            with first, second:result = cancel_permanent(service, case)
            self.assertEqual(service.sent, [('EvilCastleEnter', pb.EvilCastleEnterRequest(pack_id=3003)),
                                            ('EvilCastleGiveUp', pb.EvilCastleGiveUpRequest())])
            self.assertTrue(result['resolved']);self.assertTrue(result['cancelled'])
            self.assertFalse(result['stage_completed']);self.assertFalse(result['battle_completed'])
            self.assertIsNone(result['battle_result']);self.assertEqual(result['accepted_encounters'], 4)
            self.assertEqual(result['mutation_requests_sent'], 2)
            self.assertNotIn('PackInfo', [n for n,_ in service.calls])
            self.assertNotIn('PackInGameInfo', [n for n,_ in service.calls])
            check = Service(base/'check', bundle['baselines'])
            first, second = self.contexts(bundle)
            with first, second, patch.object(module, 'castle_cancel_candidate', return_value=True):
                result = reconcile_permanent(check, case)
            self.assertTrue(result['resolved']);self.assertEqual(check.sent, [])

    def test_lost_either_packet_keeps_lock_and_never_repeats_or_advances(self):
        for route, count in [('EvilCastleEnter', 1), ('EvilCastleGiveUp', 2)]:
            with self.subTest(route=route), tempfile.TemporaryDirectory() as temp:
                base = Path(temp);case, bundle = fixture(base)
                service = Service(base/'cancel', bundle['baselines'], lost=route)
                first, second = self.contexts(bundle)
                with first, second, self.assertRaises(TimeoutError):cancel_permanent(service, case)
                self.assertEqual(len(service.sent), count)
                for index in range(2):
                    check = Service(base/('check'+str(index)), bundle['baselines'])
                    first, second = self.contexts(bundle)
                    with first, second:result = module.recover_castle_boss_rejection(check, case, cancel=True)
                    self.assertFalse(result['resolved']);self.assertFalse(result['can_cancel'])
                    self.assertEqual(check.sent, [])

    def test_postcheck_never_sends_a_remaining_unclaimed_packet(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp);case, bundle = fixture(base)
            service = Service(base/'check', bundle['baselines'])
            first, second = self.contexts(bundle)
            with first, second:result = module.recover_castle_boss_rejection(service, case)
            self.assertFalse(result['resolved']);self.assertTrue(result['can_cancel'])
            self.assertEqual(service.sent, [])

    def test_invalid_stage0_response_cannot_advance_to_giveup(self):
        for invalid in ('monster', 'character'):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as temp:
                base = Path(temp);case, bundle = fixture(base)
                service = Service(base/'cancel', bundle['baselines'], invalid=invalid)
                first, second = self.contexts(bundle)
                with first, second, self.assertRaises(ValueError):cancel_permanent(service, case)
                self.assertEqual(len(service.sent), 1)

    def test_inventory_or_progress_change_after_stage0_keeps_giveup_unsent(self):
        for changed in ('CharInfo', 'EquipInfo', 'ItemInfo', 'EvilCastleInfo'):
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as temp:
                base = Path(temp);case, bundle = fixture(base)
                service = Service(base/'cancel', bundle['baselines'], changed=changed)
                first, second = self.contexts(bundle)
                with first, second, self.assertRaises(ValueError):cancel_permanent(service, case)
                self.assertEqual(len(service.sent), 1)

    def test_claim_payload_drift_and_wrong_account_cannot_send(self):
        for change in ('claim', 'account'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temp:
                base = Path(temp);case, bundle = fixture(base)
                service = Service(base/'cancel', bundle['baselines'], lost='EvilCastleEnter')
                if change == 'claim':
                    first, second = self.contexts(bundle)
                    with first, second, self.assertRaises(TimeoutError):cancel_permanent(service, case)
                    (bundle['journal']/'cancel-move-lobby-request.private.pb').write_bytes(b'')
                else:service.api.client.state_context['account'] = 'other'
                before = len(service.sent)
                first, second = self.contexts(bundle)
                with first, second, self.assertRaises(ValueError):cancel_permanent(service, case)
                self.assertEqual(len(service.sent), before)


class ActualCastleBossEvidenceTests(unittest.TestCase):
    """Optional source fixture audit uses original evidence read-only."""
    def setUp(self):
        workspace = Path(__file__).resolve().parents[2]
        self.root = workspace/'local-validation/2026-11-18/webui/live/20261118-035922-509784-f6e1c34a05099191'
        self.submission = workspace/'local-validation/2026-11-17/todo-completion/authorized-real-acceptance/castle-source-local-state-resume-once-submission.private.json'
        if not self.submission.is_file() or not self.root.is_dir():self.skipTest('Private source fixture is local-only')
        saved = json.loads((self.root/'permanent-context.private.json').read_text('utf8'))
        self.case = dict(name='castle_battle', evidence=str(self.root), parameters=saved['data']['parameters'], **saved['context'])

    def test_actual_complete_rejection_bound_without_network_or_file_write(self):
        with patch('requests.sessions.Session.request', side_effect=AssertionError('No HTTP')):
            bundle = module._bundle(self.case, self.submission)
        self.assertEqual(bundle['descriptor']['accepted_encounters'], 4)
        self.assertEqual(bundle['descriptor']['acknowledged_boss_rounds'], 3)
        self.assertGreater(len(bundle['descriptor']['source_sha256']), 600)

    def test_different_error_packet_or_nonempty_data_is_not_this_rejection(self):
        attempt = self.root.parent/'20261118-045642-169040-1602a69bdd0a3a5a'
        wire = attempt/'012-BattleStart.wire-response.private.txt'
        original = Path.read_bytes
        for key, value in [('errorType', 1), ('packetCode', 15), ('data', 'unexpected')]:
            def altered(path, *, _key=key, _value=value):
                raw = original(path)
                if path == wire:
                    data = json.loads(raw);data[_key] = _value
                    return json.dumps(data).encode()
                return raw
            with self.subTest(key=key), patch.object(Path, 'read_bytes', altered), self.assertRaises(ValueError):
                module._bundle(self.case, self.submission)


if __name__ == '__main__':unittest.main()
