"""Loss settlement and daily recovery regressions; no network transport."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from arena_rules import arena_postcheck
from assistant_daily import (DailyExecutionFailure, load_daily_checkpoint,
                             run_daily, validate_daily_resume)
from battle_engine.resume import resume_pvp
from game_workflows import WorkflowFailure
from game_catalog import NameCatalog
from test_arena_recovery import append, tickets, user, active, JournalAPI
from test_daily_resources_v2 import LocalDailyV2, parameters
from webui import AssistantCondition, WebController


class ArenaLossRuleTests(unittest.TestCase):
    def test_server_change_vp_is_an_outcome_dependent_magnitude(self):
        for outcome, magnitude, multiplier, vp in [(1, 16, 1, 116), (2, 7, 1, 93),
                                                   (1, 48, 3, 148), (2, 21, 3, 79),
                                                   (1, 0, 1, 100), (2, 0, 1, 100)]:
            with self.subTest(outcome=outcome, magnitude=magnitude, multiplier=multiplier):
                checked = arena_postcheck(user(), 3, multiplier,
                    pb.PvpBattleEndResponse(battle_result=outcome, change_vp=magnitude),
                    pb.BattleVerifyStateResponse(state=3),
                    user(vp, int(outcome == 1), int(outcome == 2)), tickets(3-multiplier))
                self.assertTrue(checked['verified'], checked)
                change = next(c for c in checked['resource_changes'] if c.get('name') == '竞技场 VP')
                self.assertEqual(change['delta'], vp-100)

    def test_loss_cannot_accept_an_increase_or_negative_magnitude(self):
        for magnitude, vp in [(7, 107), (-7, 107), (-7, 93)]:
            with self.subTest(magnitude=magnitude, vp=vp):
                checked = arena_postcheck(user(), 3, 1,
                    pb.PvpBattleEndResponse(battle_result=2, change_vp=magnitude),
                    pb.BattleVerifyStateResponse(state=3), user(vp, 0, 1), tickets(2))
                self.assertFalse(checked['verified'])
                self.assertFalse(checked['checks']['vp'])

    def test_correct_loss_vp_still_requires_ticket_and_loss_count(self):
        for after, free in [(user(93), 2), (user(93, 0, 1), 3)]:
            checked = arena_postcheck(user(), 3, 1,
                pb.PvpBattleEndResponse(battle_result=2, change_vp=7),
                pb.BattleVerifyStateResponse(state=3), after, tickets(free))
            self.assertFalse(checked['verified'])


def settled_loss(root, *, exit_sent=True, settled=True, persistent=False):
    source = root/'original'; source.mkdir()
    destination = root/'check'; destination.mkdir()
    if persistent:
        append(source, 'LoginUser', pb.LoginUserResponse(user_info=dict(pvp_ticket_stack=10)))
    append(source, 'PvpBattleUserInfo', user(1862, 19, 6))
    append(source, 'ChargeCostInfo', tickets(36))
    append(source, 'PvpBattleMatching', pb.PvpBattleMatchingResponse(),
           pb.PvpBattleMatchingRequest(boost_pvp_ticket=37 if persistent else 1))
    if settled:
        append(source, 'PvpBattleEnd', pb.PvpBattleEndResponse(battle_result=2, change_vp=7),
               pb.PvpBattleEndRequest(battle_result=2))
        if exit_sent:
            append(source, 'BattleExit', pb.BattleExitResponse(), pb.BattleExitRequest())
    return source, destination


def loss_checks(*, vp=1855, free=35):
    return [('BattleVerifyState', pb.BattleVerifyStateResponse(state=3)),
            ('PvpBattleUserInfo', user(vp, 19, 7)), ('ChargeCostInfo', tickets(free))]


def controller_for(root, source, **extra):
    controller = WebController.__new__(WebController)
    controller.cache = NS(account='test-a', invalidate=Mock())
    controller.data_version = 'v1'; controller.catalog = NS(tables=None)
    controller.panels = {}; controller.reconciliation_required = True
    controller.pending_path = root/'pending.private.json'
    controller.persist_pending(dict(name='arena', evidence=str(source), account='test-a', data_version='v1', **extra))
    return controller


class ArenaLossRecoveryTests(unittest.TestCase):
    def test_read_only_action_recovers_settled_loss_with_exactly_three_queries(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); source, destination = settled_loss(root)
            controller = controller_for(root, source)
            api = JournalAPI(destination, loss_checks())
            with patch('battle_engine.resume.PythonPvpResultProvider', side_effect=AssertionError('must not recalculate')):
                result = controller.reconcile_arena(api)
            self.assertEqual(result['recovery_mode'], 'postcheck_only')
            self.assertTrue(all(result['checks'].values()))
            self.assertEqual([n for n, _ in api.calls], ['BattleVerifyState', 'PvpBattleUserInfo', 'ChargeCostInfo'])
            self.assertIsNone(controller.pending_case)
            self.assertFalse(controller.reconciliation_required)

    def test_read_only_mode_rejects_unsettled_missing_exit_and_paid_wallet(self):
        for options in [dict(settled=False), dict(exit_sent=False), dict(persistent=True)]:
            with self.subTest(options=options), tempfile.TemporaryDirectory() as d:
                source, destination = settled_loss(Path(d), **options)
                api = JournalAPI(destination, [])
                api.client.arena_refresh_wallet = Mock()
                with self.assertRaises(WorkflowFailure):
                    resume_pvp(api, None, source, postcheck_only=True)
                self.assertEqual(api.calls, [])
                api.client.arena_refresh_wallet.assert_not_called()

    def test_server_drift_keeps_pending_and_never_resends(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); source, destination = settled_loss(root)
            controller = controller_for(root, source)
            api = JournalAPI(destination, loss_checks(vp=1900))
            with self.assertRaises(WorkflowFailure):controller.reconcile_arena(api)
            self.assertTrue(controller.reconciliation_required)
            self.assertIsNotNone(controller.pending_case)
            self.assertEqual(len(api.calls), 3)

    def test_wrong_identity_keeps_pending_without_querying(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); source, destination = settled_loss(root)
            controller = controller_for(root, source); controller.data_version = 'other'
            api = JournalAPI(destination, [])
            with self.assertRaises(AssistantCondition):controller.reconcile_arena(api)
            self.assertEqual(api.calls, [])
            self.assertTrue(controller.reconciliation_required)


class LosingDaily(LocalDailyV2):
    """First match succeeds; second is lost and interrupted after its exit."""
    def run(self, name, params):
        if name != 'arena' or self.arena_count != 1:
            return super().run(name, params)
        self.arena_count += 1; self.executed.append((name, dict(params)))
        self.read('PvpBattleUserInfo'); self.read('ChargeCostInfo', element_type=[15])
        self.emit('PvpBattleMatching', pb.PvpBattleMatchingResponse(), pb.PvpBattleMatchingRequest(boost_pvp_ticket=1))
        self.user.base_info.vp -= 7; self.user.base_info.lose_count += 1; self.balances[15] -= 1
        self.emit('PvpBattleEnd', pb.PvpBattleEndResponse(battle_result=2, change_vp=7), pb.PvpBattleEndRequest(battle_result=2))
        self.emit('BattleVerifyState', active())
        self.emit('BattleExit', pb.BattleExitResponse(), pb.BattleExitRequest())
        self.emit('BattleVerifyState', pb.BattleVerifyStateResponse(state=3))
        self.read('PvpBattleUserInfo'); self.read('ChargeCostInfo', element_type=[15])
        self.pending = True
        raise WorkflowFailure('Injected old loss postcheck failure', reconciliation_required=True)


class DailyLossRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog = NameCatalog()

    def test_recovered_loss_is_counted_once_and_only_remaining_daily_runs(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); original = root/'original'
            first = LosingDaily(original, self.catalog, arena=3)
            p = parameters('arena', 'daily')
            with self.assertRaises(DailyExecutionFailure):run_daily(first, p)
            checkpoint = load_daily_checkpoint(original)
            child = Path(checkpoint['steps'][0]['arena_state']['current']['evidence'])
            controller = controller_for(root, child)
            controller.pending_case.update(name='daily_run', daily_evidence=str(original), daily_step='arena')
            destination = root/'check'; destination.mkdir()
            api = JournalAPI(destination, [('BattleVerifyState', pb.BattleVerifyStateResponse(state=3)),
                ('PvpBattleUserInfo', first.user), ('ChargeCostInfo', tickets(1))])
            controller.reconcile_arena(api)
            checkpoint = load_daily_checkpoint(original); step = checkpoint['steps'][0]
            self.assertEqual(checkpoint['budget']['free_arena_tickets_spent'], 2)
            self.assertEqual(len(step['arena_state']['completed']), 2)
            self.assertIsNone(step['arena_state']['current'])
            self.assertEqual(step['status'], 'partial')
            validate_daily_resume(checkpoint, p, account='test-a', data_version='v1')
            second = LocalDailyV2(root/'continue', self.catalog, arena=1)
            second.user.CopyFrom(first.user)
            result = run_daily(second, p, resume_from=original)
            self.assertEqual(second.executed, [('arena', dict(tickets=1)), ('daily', {})])
            self.assertEqual(result['summary']['free_arena_tickets_spent'], 3)
            self.assertEqual(len(result['steps'][0]['arena_state']['completed']), 3)


if __name__ == '__main__':unittest.main()
