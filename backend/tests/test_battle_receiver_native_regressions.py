"""Receiver counterexamples established by complete installed EC1/EDA IL."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))

from battle_engine.actions import SkillState
from battle_engine.combatant import Combatant
from battle_engine.effects import EffectParameters, EffectState
from battle_engine.runtime import PvpBattle


def receiver(char_type=0):
    battle = PvpBattle.__new__(PvpBattle)
    battle.turn, battle.trace = 1, []
    actor = Combatant(identity=1, char_id=1, team='blue', hp=100,
        skill_state=SkillState(101))
    target = Combatant(identity=2, char_id=2, team='red', hp=100,
        char_type=char_type, skill_state=SkillState(102))
    row = NS(id=1, classType='EnergyGuard', subType=0, buffCountType=2,
        buffTurn=0, buffValue=1, magicValue=0, overLapCount=1,
        overLapMax=0, overLapRedeucePerTurn=0)
    shield = EffectState(row, EffectParameters.from_table(row), creator=target)
    shield.energy = shield.max_energy = 20
    target.effects.append(shield)
    return battle, actor, target, shield


class NativeReceiverRegressions(unittest.TestCase):
    def test_depleted_skill_shield_is_removed_inside_receiver(self):
        battle, actor, target, shield = receiver()
        battle.hurt(actor, target, 25, 0, False)
        self.assertEqual((target.hp, target.last_damage, shield.energy), (95, 25, 0))
        # EDA removes expired skill shields, then invokes actual stop before
        # returning to EC1. Later callbacks must observe the removed effect.
        self.assertNotIn(shield, target.effects)

    def test_object_protection_accumulates_last_damage_without_hp_or_energy(self):
        for char_type in (8, 9):
            with self.subTest(char_type=char_type):
                battle, actor, target, shield = receiver(char_type)
                target.last_damage = 7
                battle.hurt(actor, target, 25, 0, False)
                self.assertEqual((target.hp, target.last_damage, shield.energy), (100, 32, 20))
                self.assertIn(shield, target.effects)


if __name__ == '__main__':
    unittest.main()
