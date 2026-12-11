import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from battle_engine.actions import ResolvedSkill, SkillState, TeamSP, ordered_skills, record_skill_use, skill_ready
from battle_engine.targeting import ActionUnit, UnsupportedBattleMechanism


def skill(costume=1, level=0, cooldown=5, eligibility=2, rate=1):
    return ResolvedSkill(costume, level, cooldown, eligibility, 2, 0, rate)


class ActionTests(unittest.TestCase):
    def test_cooldown_uses_global_turn_and_strict_boundary(self):
        state = SkillState(1, last_used={1: 3})
        self.assertFalse(skill_ready(state, skill(), 7, 10))
        self.assertTrue(skill_ready(state, skill(), 8, 10))
        self.assertTrue(skill_ready(state, skill(cooldown=0), 3, 10))

    def test_burst_changes_stored_turn_and_skip_does_not_overwrite(self):
        state = SkillState(1)
        record_skill_use(state, skill(), 5, burst_cooldown_decrease=2,
                         skip_once=False, cooldown_buff_consumed=False)
        self.assertEqual(state.last_used, {1: 3})
        record_skill_use(state, skill(), 9, burst_cooldown_decrease=0,
                         skip_once=True, cooldown_buff_consumed=False)
        self.assertEqual(state.last_used, {1: 3})

    def test_sp_and_status_gate(self):
        state = SkillState(1)
        self.assertFalse(skill_ready(state, skill(), 1, 1))
        self.assertTrue(skill_ready(state, skill(), 1, 2))
        state.buff_parent_subtypes.add(4)
        self.assertFalse(skill_ready(state, skill(), 1, 10))

    def test_special_skill_bypasses_cooldown_and_sp_but_not_status(self):
        state = SkillState(1, last_used={1: 10}, special_skills={1})
        self.assertTrue(skill_ready(state, skill(), 1, 0))
        state.disabled = True
        self.assertFalse(skill_ready(state, skill(), 1, 0))

    def test_non_guaranteed_rate_requires_separate_unity_stream(self):
        state = SkillState(1)
        with self.assertRaises(UnsupportedBattleMechanism):
            skill_ready(state, skill(rate=.5), 1, 10)
        self.assertTrue(skill_ready(state, skill(rate=.5), 1, 10, unity_roll=lambda: 50))
        self.assertFalse(skill_ready(state, skill(rate=.5), 1, 10, unity_roll=lambda: 51))

    def test_order_current_then_level_then_id_and_stable_ties(self):
        state = SkillState(3)
        choices = [skill(8, 5), skill(2, 5), skill(3, 0), skill(1, 1)]
        self.assertEqual([s.costume_id for s in ordered_skills(state, choices)], [3, 2, 8, 1])

    def test_sp_reservations_clamp_separately_then_flush(self):
        sp = TeamSP(8, 10)
        sp.reserve(2, 1)
        sp.flush()
        self.assertEqual((sp.current, sp.reserved, sp.reserved_burst, sp.last_burst), (5, 0, 0, 1))
        sp.reserve(20, -3)
        self.assertEqual((sp.reserved, sp.reserved_burst), (10, 0))
        sp.flush()
        self.assertEqual(sp.current, 0)

    def test_death_protection_and_empty_slot(self):
        self.assertFalse(ActionUnit(1, 0, death_protected=True).is_dead())
        self.assertFalse(ActionUnit(1, 0, linked_death_protected=True).is_dead())
        self.assertTrue(ActionUnit(1, 100, char_id=0).is_dead())
        self.assertTrue(ActionUnit(1, 0).is_dead())
