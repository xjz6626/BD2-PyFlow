"""Machine preparation regressions backed by whole original11EB/12C7 vectors.

The native evidence is special/reservation-native/retained-reservations.private.json.
Explicit retained reservations are inputs here. Automatic queue selection must
still apply only to the active team; charging and final flush apply to both.
No battle methods are replaced and no game API is constructed.
"""
import unittest
from copy import copy
from types import SimpleNamespace as NS

from backend.tests.test_arena_special_integration import add_unit, buff, context


class RetainedReservationRuntimeTests(unittest.TestCase):
    def scenario(self, retained_team='red', *, status=None, dead=False,
                 balance=10, dynamic=False):
        battle = context()
        battle.settings.SpReductionMin = -5
        battle.settings.SpReductionMax = 5
        retained = add_unit(battle, 1, retained_team, 0,
                            hp=0 if dead else 100)
        active_team = battle.enemy(retained_team)
        add_unit(battle, 2, active_team, 0)
        costume = retained.source.available_costumes[0]
        battle.tables.get('SkillTable', (costume.id, costume.level)).spReqCount = 3
        if status is not None:
            marker = battle.tables.add_buff(buff(501, 'BuffParent',
                subType=status, buffTurn=10))
            # Supply an existing state, rather than triggering live reserve
            # cancellation while constructing this preparation-stage fixture.
            battle.apply(retained, retained, marker)
        config, definitions = battle.program(retained, costume, 0)
        retained.selected_skill = (costume, config, definitions)
        battle.sp[retained_team].current = balance
        if dynamic:
            adjustment = battle.tables.add_buff(buff(601, 'SpReduction',
                buffTurn=10, buffValue=2.))
            battle.apply(retained, retained, adjustment)
            battle.turn = 2  # The real effect activates the following turn.
        return battle, retained, active_team

    def test_inactive_retained_reservation_is_charged(self):
        for team in ('red', 'blue'):
            with self.subTest(team=team):
                battle, retained, active = self.scenario(team)
                battle.prepare(active)
                self.assertEqual(battle.sp[team].current, 7)
                self.assertIsNotNone(retained.selected_skill)

    def test_inactive_stunned_or_dead_reservation_is_kept_without_charge(self):
        for team in ('red', 'blue'):
            for status, dead in ((1, False), (None, True)):
                with self.subTest(team=team, status=status, dead=dead):
                    battle, retained, active = self.scenario(team,
                        status=status, dead=dead)
                    battle.prepare(active)
                    self.assertEqual(battle.sp[team].current, 10)
                    self.assertIsNotNone(retained.selected_skill)

    def test_inactive_silence_rechecks_only_blue(self):
        for team in ('red', 'blue'):
            with self.subTest(team=team):
                battle, retained, active = self.scenario(team, status=4)
                battle.prepare(active)
                self.assertEqual(battle.sp[team].current,
                                 10 if team == 'blue' else 7)
                self.assertEqual(retained.selected_skill is None,
                                 team == 'blue')

    def test_inactive_insufficient_sp_rechecks_only_blue(self):
        for team in ('red', 'blue'):
            with self.subTest(team=team):
                battle, retained, active = self.scenario(team, balance=0)
                battle.prepare(active)
                self.assertEqual(battle.sp[team].current, 0)
                self.assertEqual(retained.selected_skill is None,
                                 team == 'blue')

    def test_inactive_charge_recomputes_dynamic_cost(self):
        for team in ('red', 'blue'):
            with self.subTest(team=team):
                battle, retained, active = self.scenario(team, dynamic=True)
                self.assertEqual(retained.selected_skill[1].action.charged_sp, 3)
                battle.prepare(active)
                self.assertEqual(battle.sp[team].current, 5)
                self.assertEqual(retained.selected_skill[1].action.charged_sp, 5)

    def test_inactive_team_without_reservation_does_not_auto_select(self):
        battle, retained, active = self.scenario()
        retained.selected_skill = None
        before_index = retained.costume_index
        battle.prepare(active)
        self.assertIsNone(retained.selected_skill)
        self.assertEqual(retained.costume_index, before_index)
        self.assertEqual(battle.sp[retained.team].current, 10)

    def test_final_empty_flush_resets_both_last_burst_values(self):
        battle, retained, active = self.scenario()
        for resource in battle.sp.values():
            resource.last_burst = 7
        battle.prepare(active)
        self.assertEqual({team: resource.last_burst
                          for team, resource in battle.sp.items()},
                         {'blue': 0, 'red': 0})

    def test_inactive_remaining_sp_uses_first_reserved_action_recipient(self):
        for team in ('red', 'blue'):
            for dead in (False, True):
                with self.subTest(team=team, dead=dead):
                    battle, retained, active = self.scenario(team, dead=dead)
                    remaining = battle.tables.add_buff(buff(701, 'DotDamage',
                        subType=40, buffValue=1., magicValue=1.))
                    costume, config, _ = retained.selected_skill
                    retained.selected_skill = (costume, config, (remaining,))
                    retained.remaining_sp = 9
                    second = add_unit(battle, 3, team, 1)
                    second_costume = second.source.available_costumes[0]
                    second_config, _ = battle.program(second, second_costume, 0)
                    second.selected_skill = (second_costume, second_config,
                                             (remaining,))
                    second.remaining_sp = 8

                    battle.prepare(active)

                    self.assertEqual(battle.sp[team].current, 0)
                    self.assertEqual(retained.remaining_sp, 10 if dead else 7)
                    self.assertEqual(second.remaining_sp, 8)

    def test_inactive_remaining_sp_assigns_zero_after_regular_charge(self):
        for team in ('red', 'blue'):
            with self.subTest(team=team):
                battle, retained, active = self.scenario(team, balance=3)
                remaining = battle.tables.add_buff(buff(701, 'DotDamage',
                    subType=40, buffValue=1., magicValue=1.))
                costume, config, _ = retained.selected_skill
                retained.selected_skill = (costume, config, (remaining,))
                retained.remaining_sp = 9

                battle.prepare(active)

                self.assertEqual(battle.sp[team].current, 0)
                self.assertEqual(retained.remaining_sp, 0)

    def test_burst_qualification_and_payment_have_separate_clamps(self):
        for team in ('blue', 'red'):
            for balance in (0, 2, 3, 20):
                with self.subTest(team=team, balance=balance):
                    battle, retained, active = self.scenario(team, balance=balance)
                    costume = retained.source.available_costumes[0]
                    costume.burst_level = 3
                    retained.costume_burst_levels[costume.id] = 3
                    battle.tables.get('SkillTable', (costume.id, costume.level)).spReqCount = 2
                    for level in (1, 2, 3):
                        battle.tables.add('CostumeBurstTable', (costume.id, level),
                            NS(spReqCount=1, cooldownDecreaseValue=0,
                               modifyAttackRange=0, modifyRepeatCount=0,
                               burstBuff=[]))
                    config, definitions = battle.program(retained, costume, 3)
                    retained.selected_skill = (costume, config, definitions)
                    reduction = battle.tables.add_buff(buff(801, 'SpReduction',
                        buffTurn=10, buffValue=-3.))
                    battle.apply(retained, retained, reduction)
                    battle.turn = 2

                    battle.prepare(active)

                    allowed = team == 'red' or balance >= 3
                    self.assertEqual(retained.selected_skill is not None, allowed)
                    # E65 yields2; eligibility and effective independent
                    # regular/burst payment both require3 in this vector.
                    self.assertEqual(battle.sp[team].current,
                                     max(0, balance - 3) if allowed else balance)
                    if allowed:
                        self.assertEqual(retained.selected_skill[1].action.charged_sp, 2)
                        self.assertEqual(retained.selected_skill[1].action.eligibility_sp, 3)
                    self.assertEqual(battle.sp[team].last_burst, 0)

    def test_active_existing_reservation_does_not_reselect_next_queue_entry(self):
        for team in ('blue', 'red'):
            for condition in ('alive', 'stunned', 'dead', 'silenced', 'insufficient_sp'):
                with self.subTest(team=team, condition=condition):
                    battle, retained, _ = self.scenario(team,
                        status={'stunned': 1, 'silenced': 4}.get(condition),
                        dead=condition == 'dead',
                        balance=0 if condition == 'insufficient_sp' else 10)
                    original = retained.source.available_costumes[0]
                    queued = copy(original)
                    queued.id, queued.inven_index = original.id + 1, original.inven_index + 100
                    costume_row = copy(battle.tables.get('CostumeTable', original.id))
                    costume_row.id = costume_row.skillGroupId = queued.id
                    skill_row = copy(battle.tables.get('SkillTable', (original.id, original.level)))
                    battle.tables.add('CostumeTable', queued.id, costume_row)
                    battle.tables.add('SkillTable', (queued.id, queued.level), skill_row)
                    retained.source.available_costumes = (original, queued)
                    retained.source.deck.costume_seq = (NS(burst_level=0), NS(burst_level=0))
                    retained.costume_index = 1

                    battle.prepare(team)

                    # Original1046 leaves the previous reserve/current/queue
                    # unchanged. Only the later12C7 BLUE recheck can cancel it.
                    cancelled = team == 'blue' and condition in ('silenced', 'insufficient_sp')
                    self.assertEqual(retained.selected_skill is None, cancelled)
                    if not cancelled:
                        self.assertEqual(retained.selected_skill[0].id, original.id)
                    self.assertEqual(retained.skill_state.current_costume, original.id)
                    self.assertEqual(retained.costume_index, 1)
                    should_charge = condition not in ('stunned', 'dead') and not cancelled
                    balance = 0 if condition == 'insufficient_sp' else 10
                    self.assertEqual(battle.sp[team].current,
                                     max(0, balance - 3) if should_charge else balance)


if __name__ == '__main__':
    unittest.main()
