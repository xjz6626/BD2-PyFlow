"""Offline event/MH rules and transport coordination; no game connections."""
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from battle_engine.inputs import clone
from battle_engine.monster_hunt import HuntSkill, MonsterHuntChange, MonsterHuntMechanics
from battle_engine.pve_rules import (RuleUnit, challenge_indices, challenge_passed, clear_result,
    enemy_stats, mh_condition, mh_skill_ready, monster_hunt_stats, survives, three_significant_hp, validate_deck)
from battle_engine.targeting import UnsupportedBattleMechanism
from event_combat import (CombatJournal, CombatPlan, EventCombatFlow, EVENT_MODE, HUNT_MODE,
                         PRACTICE_MODE, event_plan, hunt_plan, validate_hunt_teams)
from game_catalog import DATA, NameCatalog
from game_workflows import WorkflowFailure, WorkflowPrecondition


def unit(**kwargs):
    return RuleUnit(**(dict(char_id=1, unique_char_id=101, element=2, hp=100, max_hp=100) | kwargs))


class PureRules(unittest.TestCase):
    def facts(self, **kwargs):
        return dict(units=(unit(),), turn=4, blue_win=True, records={90}) | kwargs

    def test_hp_keeps_three_decimal_digits_by_truncation(self):
        for old, expected in ((0, 0), (1, 1), (999, 999), (1000, 1000), (12349, 12300),
                              (1999999999999999999, 1990000000000000000)):
            with self.subTest(old=old): self.assertEqual(three_significant_hp(old), expected)

    def test_hp_rejects_negative_float_and_bool(self):
        for value in (-1, 1.2, True):
            with self.assertRaises(ValueError): three_significant_hp(value)

    def test_death_protection_and_empty_slots(self):
        self.assertFalse(unit(hp=0, protected_from_death=True).dead)
        self.assertTrue(unit(char_id=0, protected_from_death=True).dead)

    def test_survival_limit_is_exclusive_and_ignores_summons(self):
        values = [unit(hp=0), unit(char_id=2, hp=100), unit(char_id=3, hp=0, is_summon=True)]
        self.assertFalse(survives(values, 1)); self.assertTrue(survives(values, 2))
        self.assertTrue(survives([], 0)); self.assertFalse(survives([unit()], 0))
        self.assertFalse(survives(values, 0, 1)); self.assertTrue(survives(values, 0, 2))

    def test_party_conditions_include_dead_but_alive_condition_does_not(self):
        facts = self.facts(units=[unit(hp=0)])
        self.assertTrue(challenge_passed(1, 101, 0, **facts))
        self.assertFalse(challenge_passed(3, 101, 0, **facts))
        self.assertTrue(challenge_passed(4, 2, 1, **facts))
        self.assertTrue(challenge_passed(5, 2, 1, **facts))
        self.assertFalse(challenge_passed(4, 2, 1, **self.facts(units=[unit(is_summon=True)])))

    def test_turn_record_and_win_challenges(self):
        for kind, first, expected in [(2, 4, True), (2, 3, False), (6, 90, True),
                                      (6, 91, False), (8, 0, True)]:
            with self.subTest(kind=kind, first=first):
                self.assertEqual(challenge_passed(kind, first, 0, **self.facts()), expected)
        with self.assertRaises(UnsupportedBattleMechanism):challenge_passed(99, 0, 0, **self.facts())

    def test_reward_indices_preserve_original_holes(self):
        deck = NS(bonusPointType=[8, 2, 7], bonusPointValue1=[0, 1, 1], bonusPointValue2=[0, 0, 0])
        self.assertEqual(challenge_indices(deck, **self.facts()), [0, 2])
        deck.bonusPointValue2.pop()
        with self.assertRaises(ValueError): challenge_indices(deck, **self.facts())

    def test_annihilation_precedes_clear_conditions_and_blue_death_wins_tie(self):
        deck = NS(clearType=1, clearTypeValue=1)
        self.assertEqual(clear_result(deck, [unit(hp=0)], [unit(hp=0)], turn=2), 2)
        self.assertEqual(clear_result(deck, [unit()], [unit(hp=0)], turn=2), 1)

    def test_clear_death_specific_character_and_target_kill(self):
        dead = unit(char_id=2, hp=0)
        blue = [unit(), dead]; red = [unit()]
        self.assertEqual(clear_result(NS(clearType=1, clearTypeValue=1), blue, red, turn=1), 3)
        self.assertEqual(clear_result(NS(clearType=2, clearTypeValue=2), blue, red, turn=1), 3)
        self.assertEqual(clear_result(NS(clearType=4, clearTypeValue=2), [unit()], [unit(), dead], turn=1), 1)

    def test_clear_turn_limit_only_at_original_turn_end(self):
        deck = NS(clearType=5, clearTypeValue=3)
        self.assertEqual(clear_result(deck, [unit()], [unit()], turn=4), 0)
        self.assertEqual(clear_result(deck, [unit()], [unit()], turn=3, turn_end=True), 0)
        self.assertEqual(clear_result(deck, [unit()], [unit()], turn=4, turn_end=True), 3)
        with self.assertRaises(UnsupportedBattleMechanism):
            clear_result(NS(clearType=99, clearTypeValue=0), [unit()], [unit()], turn=1)

    def test_mh_condition_all_nine_kinds_and_empty_targets(self):
        values = [unit(accumulated_chain=5, buff_groups=(1004,), previous_skill=7, hp=50, is_body=True)]
        cases = [(1, 5, True), (1, 6, False), (2, 1004, True), (3, .5, True), (3, .49, False),
                 (4, 1, True), (4, 0, False), (5, 4, True), (5, 5, False), (6, 7, True),
                 (7, 1004, False), (7, 90, True), (8, 10, True), (8, 11, False), (9, 10, True)]
        for kind, value, expected in cases:
            with self.subTest(kind=kind, value=value):
                self.assertEqual(mh_condition(kind, value, values, turn=4, blue_sp=10), expected)
                self.assertFalse(mh_condition(kind, value, [], turn=4, blue_sp=10))

    def test_mh_health_searches_for_body_among_parts(self):
        self.assertTrue(mh_condition(3, .5, [unit(), unit(hp=50, is_body=True)], turn=1, blue_sp=0))
        self.assertFalse(mh_condition(3, 1, [unit()], turn=1, blue_sp=0))

    def test_mh_alive_count_requires_native_display_presence(self):
        self.assertTrue(mh_condition(4, 0, [unit(has_battle_character=False)], turn=1, blue_sp=0))

    def test_mh_limits_and_and_or_short_circuit(self):
        row = NS(id=5, limitType=1, limitValue=1, conditionListType=0,
                 conditionTarget=[3, 3], conditionType=[8, 9], conditionValue=[10, 5])
        resolve = lambda *args: [unit()]
        self.assertFalse(mh_skill_ready(row, resolve, used_count=1, turn=1, blue_sp=10))
        self.assertFalse(mh_skill_ready(row, resolve, used_count=0, turn=1, blue_sp=10))
        row.conditionListType = 1
        self.assertTrue(mh_skill_ready(row, resolve, used_count=0, turn=1, blue_sp=10))
        row.conditionListType = 2
        with self.assertRaises(UnsupportedBattleMechanism):mh_skill_ready(row, resolve, used_count=0, turn=1, blue_sp=10)


@unittest.skipUnless((DATA / 'current-design-protocol.pb').exists(), 'Current extracted design rows required')
class ChangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.row = NameCatalog().tables.get('MonsterHuntChangeTable', 76)

    def test_exact_chain_threshold_and_once_per_throttle(self):
        change = MonsterHuntChange(self.row)
        self.assertFalse(change.try_trigger([unit(accumulated_chain=24)], [], turn=1, blue_sp=0, action_index=0))
        self.assertTrue(change.try_trigger([unit(accumulated_chain=25)], [], turn=1, blue_sp=0, action_index=1))
        self.assertFalse(change.try_trigger([unit(accumulated_chain=26)], [], turn=1, blue_sp=0, action_index=2))
        self.assertEqual(change.action_indices, [1])
        change.finish_turn(1)
        self.assertFalse(change.armed)
        change.finish_turn(2)
        self.assertTrue(change.armed)

    def test_final_break_changes_on_following_turn_only(self):
        change = MonsterHuntChange(self.row)
        for turn in (1, 3):
            self.assertFalse(change.begin_turn())
            self.assertTrue(change.try_trigger([unit(accumulated_chain=25)], [], turn=turn, blue_sp=0, action_index=2))
            change.finish_turn(turn + 1)
        self.assertTrue(change.pending); self.assertFalse(change.changed)
        self.assertEqual(change.damage_multiplier, 1)
        self.assertTrue(change.begin_turn())
        self.assertTrue(change.changed); self.assertFalse(change.pending)
        self.assertEqual(change.damage_multiplier, 1.1)
        self.assertEqual(change.action_indices, [])
        self.assertFalse(change.begin_turn())
        self.assertFalse(change.try_trigger([unit(accumulated_chain=25)], [], turn=5, blue_sp=0, action_index=0))

    def test_display_projection_cannot_consume_break(self):
        change = MonsterHuntChange(self.row)
        before = change.snapshot()
        self.assertFalse(change.try_trigger([unit(accumulated_chain=25)], [], turn=1, blue_sp=0, action_index=0, display=True))
        self.assertEqual(change.snapshot(), before)

    def test_change_conditions_use_or_and_original_target_selection(self):
        row = clone(self.row)
        row.conditionTarget[:] = [2, 3]
        row.conditionType[:] = [1, 8]
        row.conditionValue[:] = [25, 10]
        change = MonsterHuntChange(row)
        self.assertFalse(change.matches([unit(accumulated_chain=24)], [], turn=1, blue_sp=10))
        self.assertTrue(change.matches([unit(accumulated_chain=24)], [unit()], turn=1, blue_sp=10))
        self.assertFalse(change.matches([unit(accumulated_chain=25, hp=0)], [], turn=1, blue_sp=10))

    def test_change_state_restores_atomically_and_rejects_different_monster(self):
        change = MonsterHuntChange(self.row)
        change.try_trigger([unit(accumulated_chain=25)], [], turn=1, blue_sp=0, action_index=1)
        saved = change.snapshot(); restored = MonsterHuntChange(self.row)
        restored.restore(saved)
        self.assertEqual(restored.snapshot(), saved)
        for bad in (dict(saved, monster_id=77), dict(saved, count=4), dict(saved, armed=1),
                    dict(saved, count=True), dict(saved, action_indices=[-1]), dict(saved, action_indices=[False])):
            with self.assertRaises(ValueError):restored.restore(bad)
            self.assertEqual(restored.snapshot(), saved)

    def test_invalid_future_change_data_is_not_silently_ignored(self):
        for field, value in [('changeCount', 0), ('changeDamageTakenRate', float('nan'))]:
            row = clone(self.row); setattr(row, field, value)
            with self.assertRaises(ValueError):MonsterHuntChange(row)
        row = clone(self.row); row.conditionType[:] = []
        with self.assertRaises(ValueError):MonsterHuntChange(row)
        row = clone(self.row); row.conditionTarget[:] = [1]
        with self.assertRaises(UnsupportedBattleMechanism):MonsterHuntChange(row)


class FakeAPI:
    def __init__(self, replies, directory=None):
        self.client = NS(state_context={'account_hash': 'synthetic', 'data_version': 'synthetic'}, directory=directory)
        self.replies = iter(replies)
        self.calls = []

    def call(self, name, request=None, **params):
        self.calls.append((name, clone(request) if request is not None else params))
        expected, result = next(self.replies)
        if expected != name: raise AssertionError((expected, name))
        if isinstance(result, Exception): raise result
        return result


class ContractDriver:
    """Synthetic protocol fixture ONLY; never used by production code."""
    def __init__(self, plan, rounds=2):
        self.plan, self.count, self.expected = plan, 0, rounds
        self.seeds = []
        self.verified = True

    @property
    def terminal(self):return self.count >= self.expected
    def preflight(self, plan):return dict(mode=plan.mode, verified=True)
    def begin(self, entered, supporter):pass
    def next_round(self):
        return self.count * 2 + 1, pb.BattleStartRequest(battle_index=self.plan.battle_deck,
            red_char_info=[dict(unique_index=1, id=2, hp=100)], blue_char_info=[dict(unique_index=2, id=1, hp=100)])
    def accept_round(self, started):self.count += 1; self.seeds.append(started.battle_random_seed)
    def settlement(self):return pb.BattleEndRequest(battle_result=1, pack_id=self.plan.pack_id)
    def verify_server_state(self, state):return self.verified


class FlowTests(unittest.TestCase):
    def setUp(self):self.plan = CombatPlan(EVENT_MODE, 99, 100, event_uid=200, group_id=1, stage_id=1)
    def replies(self, count=2):
        return [('BattleVerifyState', pb.BattleVerifyStateResponse(state=3)),
                ('BattleEnter', pb.BattleEnterResponse(battle_deck=99, engine_type=pb.BATTLE_ENGINE_V2)),
                ('SupporterBattleInfo', pb.SupporterBattleInfoResponse())] + [
                ('BattleStart', pb.BattleStartResponse(battle_random_seed=90+i)) for i in range(count)] + [
                ('BattleVerifyState', pb.BattleVerifyStateResponse(state=3, blue_char_info=[dict(id=1, hp=100)])),
                ('BattleEnd', pb.BattleEndResponse(battle_result=1)), ('BattleExit', pb.BattleExitResponse()),
                ('BattleVerifyState', pb.BattleVerifyStateResponse(state=3))]
    def run_flow(self, api, driver=None, **kwargs):
        driver = driver or ContractDriver(self.plan)
        flow = EventCombatFlow(api, self.plan, driver, **kwargs)
        result = flow.run(lambda end: dict(verified=True))
        return flow, result

    def test_two_rounds_use_deck_id_and_independent_server_seeds(self):
        api = FakeAPI(self.replies()); driver = ContractDriver(self.plan)
        flow, result = self.run_flow(api, driver)
        self.assertEqual(driver.seeds, [90, 91]); self.assertEqual([r['turn'] for r in result['rounds']], [1, 3])
        self.assertEqual([r.battle_index for n, r in api.calls if n == 'BattleStart'], [99, 99])
        self.assertTrue(flow.settled)

    def test_missing_driver_and_unverified_preflight_make_no_requests(self):
        for driver in (None, NS(preflight=lambda plan: dict(mode=EVENT_MODE, verified=False))):
            api = FakeAPI([])
            with self.assertRaises(WorkflowPrecondition):EventCombatFlow(api, self.plan, driver).run(lambda end: dict(verified=True))
            self.assertFalse(api.calls)

    def test_existing_pve_state_three_with_units_is_not_idle(self):
        api = FakeAPI([('BattleVerifyState', pb.BattleVerifyStateResponse(state=3, red_char_info=[dict(id=1)]))])
        with self.assertRaises(WorkflowPrecondition): self.run_flow(api)
        self.assertEqual(len(api.calls), 1)

    def test_timeout_sends_enter_once_and_preserves_reconciliation(self):
        with tempfile.TemporaryDirectory() as d:
            api = FakeAPI(self.replies()[:1] + [('BattleEnter', TimeoutError())], d)
            flow = EventCombatFlow(api, self.plan, ContractDriver(self.plan))
            with self.assertRaises(WorkflowFailure) as e:flow.run(lambda end: dict(verified=True))
            self.assertTrue(e.exception.reconciliation_required)
            self.assertEqual([n for n, _ in api.calls], ['BattleVerifyState', 'BattleEnter'])
            self.assertTrue((Path(d) / 'combat-send-enter.private.json').exists())
            self.assertFalse((Path(d) / 'combat-received-enter.private.pb').exists())

    def test_claim_is_exclusive_across_flow_instances(self):
        with tempfile.TemporaryDirectory() as d:
            api = FakeAPI(self.replies(), d); journal = CombatJournal(api.client, self.plan)
            request = pb.BattleEnterRequest(**self.plan.enter_parameters())
            journal.claim('enter', request)
            with self.assertRaises(WorkflowFailure):CombatJournal(api.client, self.plan).claim('enter', request)
            self.assertEqual(json.loads((Path(d) / 'combat-send-enter.private.json').read_text())['plan']['event_uid'], 200)

    def test_receipts_are_persisted_without_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            api = FakeAPI(self.replies(), d); self.run_flow(api)
            self.assertEqual(len(list(Path(d).glob('combat-send-*.json'))), 5)
            receipts = list(Path(d).glob('combat-received-*.pb'))
            self.assertEqual(len(receipts), 5)
            journal = CombatJournal(api.client, self.plan); journal.claimed.add('enter')
            with self.assertRaises(FileExistsError):journal.receive('enter', pb.BattleEnterResponse())

    def test_bad_server_verification_does_not_settle(self):
        api = FakeAPI(self.replies()); driver = ContractDriver(self.plan); driver.verified = False
        with self.assertRaises(WorkflowFailure) as e:self.run_flow(api, driver)
        self.assertTrue(e.exception.reconciliation_required)
        self.assertNotIn('BattleEnd', [n for n, _ in api.calls])

    def test_driver_failure_after_enter_preserves_pending(self):
        api = FakeAPI(self.replies()); driver = ContractDriver(self.plan)
        driver.begin = lambda *args: (_ for _ in ()).throw(ValueError('synthetic runtime failure'))
        with self.assertRaises(WorkflowFailure) as e:self.run_flow(api, driver)
        self.assertTrue(e.exception.reconciliation_required)
        self.assertEqual(api.calls[-1][0], 'SupporterBattleInfo')

    def test_stop_after_first_round_never_restarts_it(self):
        api = FakeAPI(self.replies()); driver = ContractDriver(self.plan)
        with self.assertRaises(WorkflowFailure):self.run_flow(api, driver, stopped=lambda: driver.count >= 1)
        self.assertEqual(sum(n == 'BattleStart' for n, _ in api.calls), 1)

    def test_200th_round_terminal_is_accepted(self):
        api = FakeAPI(self.replies(200)); driver = ContractDriver(self.plan, 200)
        self.run_flow(api, driver)
        self.assertEqual(sum(n == 'BattleEnd' for n, _ in api.calls), 1)

    def test_watchdog_never_invents_a_terminal_result(self):
        api = FakeAPI(self.replies(200)); driver = ContractDriver(self.plan, 201)
        with self.assertRaises(WorkflowFailure):self.run_flow(api, driver)
        self.assertNotIn('BattleEnd', [n for n, _ in api.calls])

    def test_failed_postcheck_keeps_settled_flag_and_reconciliation(self):
        api = FakeAPI(self.replies()); flow = EventCombatFlow(api, self.plan, ContractDriver(self.plan))
        with self.assertRaises(WorkflowFailure) as e:flow.run(lambda end: dict(verified=False))
        self.assertTrue(flow.settled); self.assertTrue(e.exception.reconciliation_required)

    def test_typed_request_and_sequence_are_enforced_before_claim(self):
        flow = EventCombatFlow(FakeAPI([]), self.plan, None)
        for request in (pb.BattleEnterRequest(seq=2), pb.BattleStartRequest()):
            with self.assertRaises(ValueError):flow.send('BattleEnter', request, 'enter')
        self.assertFalse(flow.mutation_started)


@unittest.skipUnless((DATA / 'current-design-protocol.pb').exists(), 'Current extracted design rows required')
class CurrentDesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.tables = NameCatalog().tables
    def event_schedule(self):return pb.EventScheduleDBInfo(id=900001, event_type=pb.EVENT_BATTLE, event_id=1,
                                                          is_active=True, start_date=1, end_date=2000)
    def hub(self):return pb.EventHubDBInfo(hub_id=1, start_time=1, play_end_time=1500,
                                         setting_info=[dict(event_uid=[900001])])
    def test_common_deck_namespace_and_fresh_copy(self):
        row = self.tables.pack_row('BattleDeckTable', 10077, pack_id='common')
        self.assertEqual(row.id, 10077); row.charId[:] = []
        self.assertTrue(self.tables.pack_row('BattleDeckTable', 10077, pack_id='common').charId)
        with self.assertRaises(ValueError):self.tables.rows('BattleDeckTable')

    def test_event_plan_uses_current_uid_and_design_pack(self):
        plan, stage, deck = event_plan(self.tables, self.event_schedule(), 11, self.hub(), now=1000)
        current=self.tables.get('PackEventBattleTable',(1,11))
        self.assertEqual((plan.event_uid, plan.battle_deck, plan.pack_id), (900001, current.battleDeckId, 10001))
        self.assertEqual(deck.id,current.battleDeckId)
        self.assertEqual(plan.enter_parameters()['stage_magic_id'], 11)

    def test_event_plan_excludes_expired_or_unlinked_hubs(self):
        for now in (0, 1500, 2000):
            with self.assertRaises(WorkflowPrecondition):event_plan(self.tables, self.event_schedule(), 11, self.hub(), now=now)
        hub = self.hub(); hub.setting_info[0].event_uid[:] = [900002]
        with self.assertRaises(WorkflowPrecondition):event_plan(self.tables, self.event_schedule(), 11, hub, now=1000)

    def test_enemy_rates_and_percentage_rounding(self):
        stage=self.tables.get('PackEventBattleTable',(1,11))
        deck = self.tables.pack_row('BattleDeckTable', stage.battleDeckId, pack_id='common')
        self.assertIs(validate_deck(deck), deck)
        stats = enemy_stats(self.tables, deck, 0)
        self.assertGreater(stats[0],0); self.assertEqual(stats[3], round(stats[3], 4))
        self.assertEqual((deck.healthRate, deck.damageRate), (10, 5))
        deck.position[1] = deck.position[0]
        with self.assertRaises(ValueError):validate_deck(deck)

    def test_mh_schedule_and_progress_match(self):
        schedule = pb.MonsterHuntScheduleInfo(monster_hunt_id=77, seasonInfo=dict(season=20, start_time=1, end_time=2000))
        user = pb.MonsterHuntUserDBInfo(monster_hunt_id=77, season=20, level=1)
        plan, hunt, deck = hunt_plan(self.tables, schedule, user, now=1000, practice=True)
        self.assertEqual((plan.mode, plan.monster_hunt_id, plan.battle_deck), (PRACTICE_MODE, 77, 10077))
        user.season += 1
        with self.assertRaises(WorkflowPrecondition):hunt_plan(self.tables, schedule, user, now=1000)

    def mechanics(self, ident=77, level=1):
        hunt = self.tables.get('MonsterHuntTable', ident)
        return MonsterHuntMechanics(self.tables, hunt, self.tables.pack_row('BattleDeckTable', hunt.battleDeckId, pack_id='common'), level)

    def test_mh_body_parts_share_projected_health(self):
        model = self.mechanics(); model.set_current_hp(model.max_hp // 2)
        red = model.project_health([unit(position=p.bossBodyPosition) for p in model.linked])
        self.assertEqual(len(red), 8); self.assertEqual(sum(u.is_body for u in red), 1)
        self.assertTrue(all(u.hp == model.hp and u.max_hp == model.max_hp for u in red))

    def test_mh_special_skill_conditions_and_team_limits(self):
        model = self.mechanics(); red = [unit(position=p.bossBodyPosition) for p in model.linked]
        low = model.select_special_skill(red, [unit()], turn=1, blue_sp=5)
        self.assertEqual((low.part_id, low.costume_id), (5, 927700))
        self.assertEqual(sum(model.used.values()), 0)
        model.record_skill_use(low)
        self.assertIsNone(model.select_special_skill(red, [unit()], turn=1, blue_sp=5))
        model.next_team()
        self.assertEqual(model.select_special_skill(red, [unit()], turn=1, blue_sp=5), low)
        high = model.select_special_skill(red, [unit()], turn=1, blue_sp=10)
        self.assertEqual((high.part_id, high.costume_id), (6, 927705))

    def test_mh_normal_skill_round_robin_uses_native_stable_ties(self):
        model = self.mechanics(); seen = []
        for _ in range(5):
            selected = model.normal_skill(); seen.append(selected.part_id); model.record_skill_use(selected)
        self.assertEqual(seen, [1, 2, 3, 4, 1])

    def test_mh_weakness_is_global_and_resets_only_on_controller_boundary(self):
        model = self.mechanics()
        self.assertFalse(model.observe_chain(4, 100)); self.assertFalse(model.critical_active)
        self.assertTrue(model.observe_chain(2, model.hunt.fixCriticalChain)); self.assertTrue(model.critical_active)
        self.assertFalse(model.observe_chain(0, 0)); self.assertTrue(model.critical_active)
        self.assertEqual(model.weak_multiplier(2), 3)
        model.reset_weakness(); self.assertFalse(model.critical_active)

    def test_mh_checkpoint_validates_before_applying(self):
        model = self.mechanics(); before = model.snapshot(); saved = model.snapshot(); saved['hp'] = -1
        with self.assertRaises(ValueError):model.restore(saved)
        self.assertEqual(model.snapshot(), before)
        model.record_skill_use(model.normal_skill()); saved = model.snapshot()
        other = self.mechanics(); other.restore(saved); self.assertEqual(other.snapshot(), saved)

    def test_mh_future_change_mechanism_cannot_be_ignored(self):
        model = self.mechanics(76)
        self.assertIsNotNone(model.change)
        with self.assertRaises(UnsupportedBattleMechanism):model.require_change_executor(None)

    def test_mh_exact_stage_thresholds_and_rounding(self):
        hunt = self.tables.get('MonsterHuntTable', 77)
        base = [1234., 10., 20., .1, .2, .1, .5, 0., 0.]
        hunt.stage2Level = 2; hunt.stage3Level = 4; hunt.stage2Ratio = 2; hunt.stage3Ratio = 3
        for level, stage in ((1, 1), (2, 1), (3, 2), (4, 2), (5, 3)):
            result = monster_hunt_stats(self.tables, hunt, level, base)
            expected = 1 + (level-1) * (hunt.levelUpHealthRate*.01) * level ** hunt.levelUpHealthSlope * stage
            self.assertEqual(result.health_multiplier, expected)

    def test_hunt_team_roster_rejects_cross_team_duplicate(self):
        hunt = self.tables.get('MonsterHuntTable', 77)
        chars = pb.CharInfoResponse(char_info=[dict(inven_index=9007199254740993, use_costume=9)])
        outfits = pb.CostumeInfoResponse(costume_info=[dict(inven_index=9, id=101)])
        decks = pb.MonsterHuntDeckInfoResponse(monster_hunt_deck_info=[dict(team=1, deck_info=[dict(
            char_inven_index=9007199254740993, position=0, sequence=1)])])
        self.assertEqual(validate_hunt_teams(decks, chars, outfits, pb.MonsterHuntScheduleInfo(), hunt, 1)[0].team, 1)
        decks.monster_hunt_deck_info.add(team=2, deck_info=decks.monster_hunt_deck_info[0].deck_info)
        with self.assertRaises(ValueError):validate_hunt_teams(decks, chars, outfits, pb.MonsterHuntScheduleInfo(), hunt, 1)


if __name__ == '__main__':unittest.main()
