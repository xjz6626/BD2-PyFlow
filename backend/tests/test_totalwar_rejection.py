"""Exact abnormal-route rejection recovery; synthetic IO, no game network."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_permanent_combat import ModeLedger
from assistant_permanent_recovery import reconcile_permanent, permanent_recovery_status
from battle_engine.inputs import clone
from battle_engine.native_pve import encoded
from permanent_combat_rules import signature

CONTEXT = dict(account='offline-owner', data_version='offline-tables')
READS = ('BattleVerifyState', 'TotalWarInfo', 'TotalWarDeckInfo',
         'CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')


class Service:
    def __init__(self, directory, baselines):
        self.api = NS(client=NS(directory=Path(directory), state_context=dict(CONTEXT)))
        self.baselines = baselines
        self.reads = []
        self.mutations = []
    def read(self, name):
        self.reads.append(name)
        return clone(self.baselines[name])
    def mutation(self, name, **params):
        self.mutations.append(name)
        raise AssertionError('Recovery must send no mutation')


class TotalWarRejectionTests(unittest.TestCase):
    def create(self, root):
        root = Path(root)
        baseline = {name: getattr(pb, name+'Response')() for name in READS}
        baseline['BattleVerifyState'].state = 3
        baseline['TotalWarInfo'].engine_type = pb.BATTLE_ENGINE_V2
        baseline['TotalWarInfo'].score_info.add(value=1234)
        rows = []
        for index, name in enumerate((*READS, 'BattleEnter'), 1):
            reject = name == 'BattleEnter'
            prefix = f'{index:03d}-{name}'
            params = dict(battle_mode=18, battle_deck=1) if reject else {}
            request = getattr(pb, name+'Request')(seq=100+index, **params)
            (root/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
            response = b'' if reject else baseline[name].SerializeToString()
            if not reject:
                (root/(prefix+'.response.private.pb')).write_bytes(response)
            transport = dict(path='/'+name, request_seq=100+index, http_status=200,
                error_type=3 if reject else 0, packet_code=52 if reject else 0,
                server_now_time=12345678, response_bytes=len(response))
            rows.append(dict(path='/'+name, prefix=prefix, status='returned', decoded=not reject, transport=transport))
        (root/'ledger.private.json').write_text(json.dumps(rows), 'utf8')
        (root/'008-BattleEnter.wire-response.private.txt').write_text(json.dumps(dict(
            errorType=3, packetCode=52, errorMessage='', length=0, data='', serverNowTime=12345678, notify=None)), 'utf8')
        service = Service(root, baseline)
        ledger = ModeLedger(service, 'totalwar_battle')
        ledger.context_file(dict(parameters={}))
        ledger.observe('totalwar-before', baseline['TotalWarInfo'])
        ledger.observe('totalwar-deck', baseline['TotalWarDeckInfo'])
        with self.assertRaises(AssertionError):
            ledger.send('BattleEnter', battle_mode=18, battle_deck=1)
        data = dict(runtime=dict(mode=18, pack_id=3005, totalwar_deck=encoded(baseline['TotalWarDeckInfo'])),
                    party=dict(raw_messages={name: encoded(baseline[name]) for name in READS[3:]}))
        (root/'native-input.private.json').write_text(json.dumps(data), 'utf8')
        (root/'permanent-totalwar-context.private.json').write_text(json.dumps(dict(
            context=CONTEXT, native_input_sha256=signature(data))), 'utf8')
        return baseline, dict(name='totalwar_battle', evidence=str(root), parameters={}, **CONTEXT)

    def hashes(self, root):
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(root).iterdir() if p.is_file()}

    def test_exact_rejection_has_zero_mutations_preserves_source_and_writes_separate_proof(self):
        with tempfile.TemporaryDirectory() as original, tempfile.TemporaryDirectory() as recovery:
            before, case = self.create(original)
            hashes = self.hashes(original)
            service = Service(recovery, before)
            result = reconcile_permanent(service, case)
            self.assertTrue(result['resolved'])
            self.assertEqual(result['status'], 'rejected_no_effect')
            self.assertTrue(result['battle_not_started'])
            self.assertEqual(service.mutations, [])
            self.assertEqual(len(service.reads), 7)
            self.assertEqual(hashes, self.hashes(original))
            self.assertTrue((Path(recovery)/'permanent-totalwar-entry-recovery.private.json').is_file())
            self.assertFalse(permanent_recovery_status(case)['can_resume'])

    def test_each_current_effect_surface_change_retains_lock(self):
        for name in READS:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as original, tempfile.TemporaryDirectory() as recovery:
                before, case = self.create(original)
                if name == 'BattleVerifyState': before[name].state = 1
                elif name == 'TotalWarInfo': before[name].score_info[0].value += 1
                elif name == 'TotalWarDeckInfo': before[name].deck_info.add(inven_index=2)
                elif name == 'CharInfo': before[name].char_info.add(inven_index=2)
                elif name == 'CostumeInfo': before[name].costume_info.add(inven_index=2)
                elif name == 'EquipInfo': before[name].equip_info.add(inven_index=2)
                else: before[name].char_awake_info.add(unique_char_id=2)
                service = Service(recovery, before)
                with self.assertRaises(ValueError): reconcile_permanent(service, case)
                self.assertEqual(service.mutations, [])
                self.assertFalse((Path(recovery)/'permanent-totalwar-entry-recovery.private.json').exists())

    def test_only_external_ranking_fields_may_advance(self):
        with tempfile.TemporaryDirectory() as original, tempfile.TemporaryDirectory() as recovery:
            before, case = self.create(original)
            before['TotalWarInfo'].top_percent = 12.25
            before['TotalWarInfo'].top_ranker_score = 9999999
            result = reconcile_permanent(Service(recovery, before), case)
            self.assertTrue(result['resolved'])
            proof = json.loads((Path(recovery)/'permanent-totalwar-entry-recovery.private.json').read_text('utf8'))
            self.assertEqual(proof['external_ranking']['after']['top_percent'], 12.25)
        for invalid in (-1, 101, float('nan')):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as original, tempfile.TemporaryDirectory() as recovery:
                before, case = self.create(original)
                before['TotalWarInfo'].top_percent = invalid
                with self.assertRaises(ValueError): reconcile_permanent(Service(recovery, before), case)

    def test_ambiguous_or_tampered_originals_cannot_unlock(self):
        for change in ('wire_error', 'wire_data', 'wire_packet', 'missing_wire', 'success_receipt',
                       'seq', 'claim', 'extra_ledger_row', 'native_input', 'account', 'version', 'same_directory'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as original, tempfile.TemporaryDirectory() as recovery:
                before, case = self.create(original)
                root = Path(original)
                wire_path = root/'008-BattleEnter.wire-response.private.txt'
                wire = json.loads(wire_path.read_text('utf8'))
                if change.startswith('wire_'):
                    wire[{'wire_error':'errorType', 'wire_data':'data', 'wire_packet':'packetCode'}[change]] = 0 if change != 'wire_data' else 'AA=='
                    wire_path.write_text(json.dumps(wire), 'utf8')
                elif change == 'missing_wire': wire_path.unlink()
                elif change == 'success_receipt': (root/'008-BattleEnter.response.private.pb').write_bytes(b'')
                elif change == 'seq': (root/'008-BattleEnter.request.private.pb').write_bytes(pb.BattleEnterRequest(seq=999,battle_mode=18,battle_deck=1).SerializeToString())
                elif change == 'claim': (root/'permanent-001-BattleEnter-request.private.pb').write_bytes(pb.BattleEnterRequest(battle_mode=18,battle_deck=2).SerializeToString())
                elif change == 'extra_ledger_row':
                    p = root/'ledger.private.json'; rows = json.loads(p.read_text('utf8')); rows.append(rows[-1]); p.write_text(json.dumps(rows), 'utf8')
                elif change == 'native_input': (root/'native-input.private.json').write_text('{}', 'utf8')
                elif change == 'account': case['account'] = 'different'
                elif change == 'version': case['data_version'] = 'different'
                service = Service(original if change == 'same_directory' else recovery, before)
                with self.assertRaises((ValueError, OSError)): reconcile_permanent(service, case)
                self.assertEqual(service.mutations, [])


if __name__ == '__main__': unittest.main()
