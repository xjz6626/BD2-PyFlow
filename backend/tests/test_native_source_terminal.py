"""The display boundary is one audited source state, never server HP import."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import protos_pb2 as pb
from battle_engine.native_pve import NativePveDriver
from battle_engine.pve_resume import boundary_matches
from battle_engine.source_terminal import (CONTRACT, FILES, validate_source_terminal,
                                          valid_terminal_action, valid_terminal_witness)
from test_event_combat import FakeAPI
from test_event_combat_runtime import server_state

ROOT = Path(__file__).resolve().parents[2]


def terminal_action():
    snapshot = dict(turn=15, result=1, teams=dict(
        blue=dict(units=[dict(unique_index=9, char=114, inventory=9007199254740993, position=4, hp=12913)]),
        red=dict(units=[dict(unique_index=1, char=20, inventory=0, position=8, hp=0)])))
    machine = deepcopy(snapshot)
    machine['turn'] = 16
    machine['teams']['blue']['units'][0]['hp'] = 15688
    witness = dict(schema=1, contract=CONTRACT, turn=15, result=1, snapshot=deepcopy(snapshot),
                   source_mode=17, observer='0x060011EF@0x0034', source_check='0x06000AB9 unchanged',
                   isolated_source_check=True, authoritative_state_unchanged=True,
                   external_state_unchanged=True)
    return dict(kind='terminal', state=snapshot, machine_state=machine, source_terminal=witness)


class SourceTerminalTests(unittest.TestCase):
    def test_one_complete_display_snapshot_matches_without_rewriting_machine(self):
        action = terminal_action()
        original = deepcopy(action)
        self.assertTrue(valid_terminal_action(action, mode=pb.PACK_EVENT_BATTLE))
        driver = NativePveDriver(SimpleNamespace(mode=pb.PACK_EVENT_BATTLE), {}, '.')
        driver.action = action
        self.assertTrue(driver.verify_server_state(server_state(action['state'])))
        self.assertFalse(driver.verify_server_state(server_state(action['machine_state'])))
        self.assertEqual(action, original)

    def test_other_modes_keep_machine_boundary_and_reject_this_witness(self):
        for mode in (pb.MONSTER_HUNT_PRACTICE, pb.MONSTER_HUNT, 1):
            with self.subTest(mode=mode):
                self.assertFalse(valid_terminal_action(terminal_action(), mode=mode))
                self.assertTrue(valid_terminal_action(dict(kind='terminal', state={}), mode=mode))

    def test_missing_isolation_or_contract_proof_is_rejected(self):
        for key in ('schema', 'contract', 'isolated_source_check', 'authoritative_state_unchanged',
                    'external_state_unchanged', 'snapshot', 'turn', 'result', 'source_mode', 'observer', 'source_check'):
            action = terminal_action()
            action['source_terminal'].pop(key)
            with self.subTest(key=key):
                self.assertFalse(valid_terminal_action(action, mode=pb.PACK_EVENT_BATTLE))

    def test_no_mixed_snapshot_identity_duplicate_or_other_turn_can_pass(self):
        mutations = [
            lambda a: a['state']['teams']['blue']['units'][0].update(hp=13000),
            lambda a: a['machine_state']['teams']['blue']['units'][0].update(position=3),
            lambda a: a['machine_state']['teams']['red']['units'].clear(),
            lambda a: a['machine_state'].update(turn=17),
            lambda a: a['machine_state'].update(result=2),
            lambda a: a['source_terminal'].update(result=2),
            lambda a: a['state']['teams']['red']['units'].append(deepcopy(a['state']['teams']['red']['units'][0])),
        ]
        for index, mutate in enumerate(mutations):
            action = terminal_action()
            mutate(action)
            with self.subTest(index=index):
                self.assertFalse(valid_terminal_action(action, mode=pb.PACK_EVENT_BATTLE))

    def test_server_hp_and_every_identity_field_are_still_exact(self):
        action = terminal_action()
        driver = NativePveDriver(SimpleNamespace(mode=pb.PACK_EVENT_BATTLE), {}, '.')
        driver.action = action
        for field in ('unique_index', 'id', 'inven_index', 'grid_index', 'hp'):
            state = server_state(action['state'])
            setattr(state.blue_char_info[0], field, getattr(state.blue_char_info[0], field) + 1)
            with self.subTest(field=field):
                self.assertFalse(driver.verify_server_state(state))
        self.assertFalse(driver.verify_server_state(pb.BattleVerifyStateResponse(state=3)))

    def test_witness_is_not_accepted_for_incomplete_or_nonterminal_action(self):
        for mutation in (lambda a: a.update(kind='round'), lambda a: a.pop('machine_state'),
                         lambda a: a.pop('source_terminal')):
            action = terminal_action()
            mutation(action)
            self.assertFalse(valid_terminal_action(action, mode=pb.PACK_EVENT_BATTLE))

    def test_resume_uses_full_display_boundary_and_rejects_drifted_witness(self):
        action = terminal_action()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            req = pb.BattleStartRequest(battle_index=99).SerializeToString(deterministic=True)
            resp = pb.BattleStartResponse(battle_random_seed=11).SerializeToString(deterministic=True)
            (root/'combat-request-turn-15.private.pb').write_bytes(req)
            (root/'combat-received-turn-15.private.pb').write_bytes(resp)
            proof = dict(request_sha256=hashlib.sha256(req).hexdigest(), response_sha256=hashlib.sha256(resp).hexdigest(),
                         snapshot=action['state'], machine_snapshot=action['machine_state'],
                         source_terminal=action['source_terminal'])
            target = root/'native-boundary.private.json'
            target.write_text(json.dumps(proof), 'utf8')
            api = FakeAPI([('BattleVerifyState', server_state(action['state']))])
            self.assertTrue(boundary_matches(api, root, {'turn-15': {}}))
            proof['source_terminal']['external_state_unchanged'] = False
            target.write_text(json.dumps(proof), 'utf8')
            api = FakeAPI([('BattleVerifyState', server_state(action['state']))])
            self.assertFalse(boundary_matches(api, root, {'turn-15': {}}))

    def fixture(self, root):
        (root/'tools').mkdir()
        value = dict(schema=1, contract=CONTRACT, observer='0x060011EF@0x0034', source_check='0x06000AB9 unchanged',
                     source_mode=17, original_red_passes=['0x06001279', '0x0600127A'])
        for key, name in FILES.items():
            shutil.copyfile(ROOT/'tools'/name, root/'tools'/name)
            value[key] = hashlib.sha256((root/'tools'/name).read_bytes()).hexdigest()
        return dict(source_terminal=value)

    def test_build_pins_all_helper_files_and_rejects_each_drift(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            audit = self.fixture(root)
            self.assertEqual(validate_source_terminal(root, audit), audit['source_terminal'])
            for name in FILES.values():
                path = root/'tools'/name
                original = path.read_bytes()
                path.write_bytes(original + b'\n// drift\n')
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'helper changed'):
                    validate_source_terminal(root, audit)
                path.write_bytes(original)

    def test_missing_build_audit_or_changed_source_boundary_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            audit = self.fixture(root)
            for key in ('schema', 'contract', 'observer', 'source_check'):
                wrong = deepcopy(audit)
                wrong['source_terminal'][key] = None
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'absent or changed'):
                    validate_source_terminal(root, wrong)
            with self.assertRaisesRegex(ValueError, 'absent or changed'):
                validate_source_terminal(root, {})


if __name__ == '__main__':
    unittest.main()
