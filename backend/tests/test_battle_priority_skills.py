"""Opening-skill regressions: independent configuration, SP and turn history."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import protos_pb2 as pb
from battle_engine.actions import ResolvedSkill, TeamSP
from battle_engine.inputs import ActorSource, BattleInputError, priority_skills
from battle_engine.runtime import PvpBattle
from battle_engine.skills import SkillConfiguration
from battle_engine.effects import EffectDefinition, EffectParameters
from battle_engine.targeting import UnsupportedBattleMechanism
from test_battle_runtime import row, unit
import test_battle_preflight


class PriorityInputTests(unittest.TestCase):
    def setUp(self):
        self.costumes = [pb.CostumeDBInfo(inven_index=20, id=103, level=5, burst_level=2),
                         pb.CostumeDBInfo(inven_index=21, id=104, level=4, burst_level=1)]
        self.actor = ActorSource(pb.CharDBInfo(inven_index=10, id=14), self.costumes[0], (),
            pb.PvpBattleUserDeckInfo(char_inven_index=10, costume_inven_index=20), 0,
            (self.costumes[0],))
        self.data = {'CharTable': {14: NS(uniqueCharId=1)},
            'CostumeTable': {103: NS(useUniqueCharId=1, skillGroupId=503),
                             104: NS(useUniqueCharId=1, skillGroupId=504)},
            'SkillTable': {(503, 5): NS(attackType=0), (504, 4): NS(attackType=0)},
            'CostumeBurstTable': {(104, 1): NS(modifyAttackType=1)}}
        self.tables = NS(get=lambda t, k: self.data[t][k], rows=lambda t: self.data[t])

    def enable(self, index=21, burst=0):
        return self.actor.deck.priority_skill.add(costume_inven_index=index, burst_level=burst)

    def resolve(self):
        return priority_skills(self.tables, self.actor, self.costumes)

    def test_unconfigured_owned_priority_does_not_auto_enable(self):
        self.assertEqual(self.resolve(), ())

    def test_enabled_costume_can_be_outside_normal_queue(self):
        self.enable()
        self.assertEqual(self.resolve(), ((self.costumes[1], 0),))
        self.assertEqual(self.actor.available_costumes, (self.costumes[0],))

    def test_breakthrough_is_explicit_and_capped_by_ownership(self):
        entry = self.enable(burst=9)
        self.assertEqual(self.resolve()[0][1], 1)
        entry.burst_level = 0
        self.assertEqual(self.resolve()[0][1], 0)

    def test_missing_reference_is_rejected(self):
        self.enable(999)
        with self.assertRaisesRegex(BattleInputError, 'Missing priority'):
            self.resolve()

    def test_other_character_costume_is_rejected(self):
        self.enable()
        self.data['CostumeTable'][104].useUniqueCharId = 2
        with self.assertRaisesRegex(BattleInputError, 'ownership'):
            self.resolve()

    def test_duplicate_reference_is_rejected(self):
        self.enable(); self.enable()
        with self.assertRaisesRegex(BattleInputError, 'Duplicate priority'):
            self.resolve()

    def test_normal_skill_needs_configured_conversion(self):
        self.data['SkillTable'][504, 4].attackType = 1
        entry = self.enable()
        with self.assertRaisesRegex(BattleInputError, 'priority-use'):
            self.resolve()
        entry.burst_level = 1
        self.assertEqual(self.resolve()[0][1], 1)


class PriorityPreflightTests(unittest.TestCase):
    def setUp(self):
        self.case = test_battle_preflight.PreflightTests()
        self.case.setUp()
        self.case.add_second_costume()
        self.case.tables.data['SkillTable'][502, 5].attackType = 0
        self.case.deck.priority_skill.add(costume_inven_index=21)

    def test_static_preflight_counts_nonqueued_opening(self):
        report = self.case.capture().preflight
        self.assertEqual(report['priority_skill_count'], 1)
        self.assertEqual(report['queued_costume_count'], 1)
        self.assertEqual(report['program_count'], 2)

    def test_unsupported_nonqueued_priority_is_rejected_before_match(self):
        self.case.unsupported_second_skill()
        with self.assertRaisesRegex(UnsupportedBattleMechanism, 'UnknownEffect'):
            self.case.capture()


class PriorityExecutionTests(unittest.TestCase):
    def battle(self):
        b = PvpBattle.__new__(PvpBattle)
        b.turn, b.trace = 1, []
        b.settings = NS(SpReductionMin=-10, SpReductionMax=10, spMaxCount=20)
        blue, red = unit(1), unit(2, team='red')
        for u in (blue, red):
            u.sequence = 1
            costume = NS(id=u.identity, level=0, inven_index=u.identity)
            u.source = NS(costume=costume, available_costumes=(costume,),
                          deck=NS(costume_seq=()))
        b.teams = {'blue': [blue], 'red': [red]}
        b.grids = {t: [units[0]] + [None] * 11 for t, units in b.teams.items()}
        b.sp = {t: TeamSP(10, 20) for t in b.teams}
        b.priority_initialized = False
        b.priority_choices = {(u.team, u.identity): ((u.source.costume, 0),) for u in (blue, red)}
        b.tables = NS(get=lambda *args: NS(attackType=0, attackMoveType=0))
        self.definitions = ()
        def program(actor, costume, burst):
            action = ResolvedSkill(costume.id, costume.level, 3, 2 + burst, 2 + burst, burst, 1)
            return SkillConfiguration(action, 0, 1, burst, 1), self.definitions
        b.program = program
        return b, blue, red

    def test_both_teams_open_before_ordinary_turn_and_only_once(self):
        b, blue, red = self.battle()
        b.start_priority_skills()
        self.assertEqual([(e['team'], e['char']) for e in b.trace], [('blue', 1), ('red', 2)])
        self.assertEqual([b.sp[t].current for t in ('blue', 'red')], [8, 8])
        self.assertEqual(b.turn, 1)
        self.assertEqual((blue.costume_index, red.costume_index), (0, 0))
        self.assertEqual((blue.last_action_turn, red.last_action_turn), (0, 0))
        b.start_priority_skills()
        self.assertEqual(len(b.trace), 2)
        self.assertEqual(b.sp['blue'].current, 8)

    def test_opening_records_cooldown_so_same_skill_is_not_recast_on_turn_one(self):
        b, blue, red = self.battle()
        b.start_priority_skills()
        self.assertEqual(blue.skill_state.last_used, {1: 1})
        b.prepare('blue')
        self.assertIsNone(blue.selected_skill)
        self.assertEqual(blue.costume_index, 0)
        self.assertEqual(b.sp['blue'].current, 8)

    def test_insufficient_sp_does_not_apply_effect_or_record_cooldown(self):
        b, blue, red = self.battle()
        b.sp['blue'].current = 1
        b.start_priority_skills()
        self.assertEqual(blue.skill_state.last_used, {})
        self.assertEqual(b.sp['blue'].current, 1)
        self.assertEqual(b.trace[0]['kind'], 'priority_unavailable')
        self.assertEqual(red.skill_state.last_used, {2: 1})

    def test_root_is_applied_to_caster_without_normal_target_or_hit_pass(self):
        b, blue, red = self.battle()
        r = row(classType='BuffParent', subType=2, buffApplyType=2, buffTurn=4)
        self.definitions = (EffectDefinition(r, EffectParameters.from_table(r), 0),)
        b.targets = Mock(side_effect=AssertionError('normal target selection'))
        b.start_priority_skills()
        self.assertEqual(blue.effects[0].creator, blue)
        self.assertEqual(red.effects[0].creator, red)
        self.assertEqual((blue.effects[0].elapsed, red.effects[0].elapsed), (0, 0))
        self.assertEqual((blue.chain, red.chain), (0, 0))
        b.targets.assert_not_called()

    def test_breakthrough_cost_and_cooldown_history(self):
        b, blue, red = self.battle()
        b.priority_choices['blue', 1] = ((blue.source.costume, 1),)
        b.start_priority_skills()
        self.assertEqual(b.sp['blue'].current, 7)
        self.assertEqual(blue.costume_burst_levels, {1: 1})
        self.assertEqual(blue.skill_state.last_used, {1: 0})

    def test_candidate_order_keeps_current_then_enhancement_then_id(self):
        b, blue, red = self.battle()
        blue.skill_state.current_costume = 30
        choices = [NS(id=40, level=5), NS(id=10, level=5), NS(id=20, level=4), NS(id=30, level=0)]
        b.priority_choices['blue', 1] = tuple((c, 0) for c in choices)
        b.start_priority_skills()
        self.assertEqual([e['costume'] for e in b.trace if e['team'] == 'blue'], [30, 10, 40, 20])
        self.assertEqual(b.sp['blue'].current, 2)

    def test_units_follow_sequence_with_blue_team_before_red(self):
        b, blue, red = self.battle()
        later = unit(3); later.sequence = 2; blue.sequence = 3
        b.teams['blue'].insert(0, later)
        b.priority_choices['blue', 3] = ((NS(id=3, level=0), 0),)
        b.start_priority_skills()
        self.assertEqual([(e['team'], e['char']) for e in b.trace], [('blue', 3), ('blue', 1), ('red', 2)])

    def test_effect_reconstruction_can_find_nonqueued_priority_costume(self):
        b, blue, red = self.battle()
        c = NS(id=4, level=5)
        b.priority_choices['blue', 1] = ((c, 0),)
        blue.skill_state.current_costume = 4
        self.assertIs(b.current_costume_source(blue), c)


if __name__ == '__main__':
    unittest.main()
