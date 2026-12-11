"""Source-parity verification timing without skipping terminal HP checks."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import protos_pb2 as pb
from battle_engine.native_pve import NativePveDriver, encoded
from battle_engine.pve_resume import boundary_matches
from event_combat import (CombatPlan, EventCombatFlow, EVENT_MODE, HUNT_MODE,
                         PRACTICE_MODE)
from game_workflows import WorkflowFailure
from test_event_combat import FakeAPI, ContractDriver
from test_event_combat_runtime import snapshot, server_state


class ScriptedNativeDriver(NativePveDriver):
    """Local worker output fixture; uses production terminal verification."""
    def __init__(self, plan, rounds=3):
        self.plan, self.rounds, self.count = plan, rounds, 0
        self.seeds = []
        self.action = None
        self.closed = False

    def preflight(self, plan):
        return dict(mode=plan.mode, verified=plan == self.plan)

    def begin(self, entered, supporter):
        self.advance()

    def advance(self):
        if self.count == self.rounds:
            request = pb.BattleEndRequest(pack_id=self.plan.pack_id, battle_result=1)
            self.action = dict(kind='terminal', request=encoded(request), state=snapshot())
        else:
            request = pb.BattleStartRequest(battle_index=self.plan.battle_deck,
                blue_char_info=[dict(unique_index=1, id=10, inven_index=9007199254740993,
                                     grid_index=0, hp=100-self.count)],
                red_char_info=[dict(unique_index=2, id=20, grid_index=8, hp=100-self.count)])
            self.action = dict(kind='round', turn=self.count+1,
                               request=encoded(request), state=snapshot())

    def accept_round(self, started):
        self.seeds.append(started.battle_random_seed)
        self.count += 1
        self.advance()

    def close(self):
        self.closed = True


class NativePveVerificationPolicyTests(unittest.TestCase):
    def plan(self, mode=EVENT_MODE):
        return CombatPlan(mode, 99, 100, event_uid=200, group_id=1, stage_id=1) if mode == EVENT_MODE else \
            CombatPlan(mode, 99, 100, season=1, monster_hunt_id=77)

    def prefix(self):
        return [('BattleVerifyState', pb.BattleVerifyStateResponse(state=3)),
                ('BattleEnter', pb.BattleEnterResponse(battle_deck=99, engine_type=pb.BATTLE_ENGINE_V2)),
                ('SupporterBattleInfo', pb.SupporterBattleInfoResponse())]

    def starts(self):
        return [('BattleStart', pb.BattleStartResponse(battle_random_seed=n)) for n in (11, 22, 33)]

    def tail(self, state=None):
        return [('BattleVerifyState', state if state is not None else server_state()),
                ('BattleEnd', pb.BattleEndResponse(battle_result=1)),
                ('BattleExit', pb.BattleExitResponse()),
                ('BattleVerifyState', pb.BattleVerifyStateResponse(state=3))]

    def test_event_and_both_mh_modes_verify_only_after_three_starts_at_terminal(self):
        self.assertIs(NativePveDriver.requires_round_verification, False)
        for mode in (EVENT_MODE, HUNT_MODE, PRACTICE_MODE):
            with self.subTest(mode=mode):
                plan = self.plan(mode)
                driver = ScriptedNativeDriver(plan)
                api = FakeAPI(self.prefix()+self.starts()+self.tail())
                result = EventCombatFlow(api, plan, driver).run(lambda _: dict(verified=True))
                self.assertEqual([n for n, _ in api.calls], ['BattleVerifyState', 'BattleEnter',
                    'SupporterBattleInfo', 'BattleStart', 'BattleStart', 'BattleStart',
                    'BattleVerifyState', 'BattleEnd', 'BattleExit', 'BattleVerifyState'])
                self.assertEqual([r['turn'] for r in result['rounds']], [1, 2, 3])
                self.assertEqual(driver.seeds, [11, 22, 33])
                self.assertTrue(driver.closed)

    def test_terminal_full_hp_and_identity_mismatch_still_prevents_end(self):
        for field in ('unique_index', 'id', 'inven_index', 'grid_index', 'hp'):
            with self.subTest(field=field):
                bad = server_state()
                setattr(bad.blue_char_info[0], field, getattr(bad.blue_char_info[0], field)+1)
                plan = self.plan()
                api = FakeAPI(self.prefix()+self.starts()+[('BattleVerifyState', bad)])
                with self.assertRaises(WorkflowFailure):
                    EventCombatFlow(api, plan, ScriptedNativeDriver(plan)).run(lambda _: dict(verified=True))
                self.assertEqual(sum(n == 'BattleStart' for n, _ in api.calls), 3)
                self.assertNotIn('BattleEnd', [n for n, _ in api.calls])

    def test_empty_idle_bvs_never_counts_as_native_terminal_result(self):
        plan = self.plan()
        api = FakeAPI(self.prefix()+self.starts()+[('BattleVerifyState', pb.BattleVerifyStateResponse(state=3))])
        with self.assertRaises(WorkflowFailure):
            EventCombatFlow(api, plan, ScriptedNativeDriver(plan)).run(lambda _: dict(verified=True))
        self.assertNotIn('BattleEnd', [n for n, _ in api.calls])

    def test_other_typed_drivers_keep_default_per_round_verification(self):
        plan = self.plan()
        driver = ContractDriver(plan, rounds=2)
        checks = []
        driver.verify_round_state = lambda state: checks.append(state.state) or True
        self.assertFalse(hasattr(driver, 'requires_round_verification'))
        replies = self.prefix()
        for n in (11, 22):
            replies += [('BattleStart', pb.BattleStartResponse(battle_random_seed=n)),
                        ('BattleVerifyState', server_state())]
        api = FakeAPI(replies+self.tail())
        EventCombatFlow(api, plan, driver).run(lambda _: dict(verified=True))
        self.assertEqual(checks, [3, 3])
        self.assertEqual(sum(n == 'BattleVerifyState' for n, _ in api.calls), 5)

    def test_empty_bvs_does_not_authorize_sending_next_round_during_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request = pb.BattleStartRequest(battle_index=99)
            response = pb.BattleStartResponse(battle_random_seed=11)
            raw_request = request.SerializeToString(deterministic=True)
            raw_response = response.SerializeToString(deterministic=True)
            (root/'combat-request-turn-1.private.pb').write_bytes(raw_request)
            (root/'combat-received-turn-1.private.pb').write_bytes(raw_response)
            proof = dict(request_sha256=hashlib.sha256(raw_request).hexdigest(),
                         response_sha256=hashlib.sha256(raw_response).hexdigest(), snapshot=snapshot())
            (root/'native-boundary.private.json').write_text(json.dumps(proof), 'utf8')
            api = FakeAPI([('BattleVerifyState', pb.BattleVerifyStateResponse(state=3))])
            self.assertFalse(boundary_matches(api, root, {'turn-1': {}}))
            self.assertEqual([n for n, _ in api.calls], ['BattleVerifyState'])


if __name__ == '__main__':
    unittest.main()
