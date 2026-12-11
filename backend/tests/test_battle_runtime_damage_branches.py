"""Runtime regressions for branches checked against installed-client IL.

The arithmetic oracle in tools/native_battle_damage.ps1 retains 108E/108F/1090
and 1094. These cases separately exercise the actual Python runtime dispatch.
"""
import unittest
from unittest.mock import Mock

from backend.tests import test_battle_runtime_client_order as helpers

effect = helpers.effect


class RuntimeDamageBranchTests(unittest.TestCase):
    def battle(self):
        battle = helpers.RuntimeClientOrderTests().battle()
        battle.settings.minAttackDamage = 1
        battle.settings.chainDamageValue = .1
        return battle

    def test_true_damage_ignores_vulnerable_but_keeps_enhanced(self):
        """108F passes true to 1094, skipping the entire Vulnerable lookup."""
        for dtype, expected in (('true', 125), ('pure', 200)):
            with self.subTest(dtype=dtype):
                battle = self.battle()
                actor, target = battle.teams['blue'][0], battle.teams['red'][0]
                actor.effects.append(effect(actor, classType='EnhancedDamage',
                                            subType=0, buffValue=.25))
                target.effects.extend((
                    effect(actor, classType='Vulnerable', subType=0, buffValue=.5),
                    effect(actor, classType='Vulnerable', subType=1, buffValue=.25),
                ))
                amount, critical = battle.damage(actor, target, 100, dtype=dtype,
                                                  forced_critical=False)
                self.assertEqual((amount, critical), (expected, False))

    def test_attack_override_to_true_also_skips_vulnerable(self):
        battle = self.battle()
        actor, target = battle.teams['blue'][0], battle.teams['red'][0]
        actor.attack_override = effect(actor, classType='AttackTypeChange', subType=1)
        target.effects.append(effect(actor, classType='Vulnerable', subType=0,
                                     buffValue=2))
        self.assertEqual(battle.damage(actor, target, 100,
                                      forced_critical=False), (100, False))

    def test_dot_remaining_sp_formula_only_applies_to_subtype_40(self):
        """13D9 uses beq for 40; 41/42 fall through to raw * value."""
        for subtype, raw in ((40, 70), (41, 10), (42, 10)):
            with self.subTest(subtype=subtype):
                battle = self.battle()
                actor, target = battle.teams['blue'][0], battle.teams['red'][0]
                actor.remaining_sp = 6
                dot = effect(actor, classType='DotDamage', subType=subtype,
                             buffValue=.5, magicValue=.5)
                battle.damage = Mock(return_value=(0, False))
                battle.hurt = Mock()
                battle.execute(target, dot)
                self.assertEqual(battle.damage.call_args.args[2], raw)
                self.assertEqual(battle.damage.call_args.kwargs['dtype'], 'normal')

    def test_dot_damage_types_follow_explicit_native_case_labels(self):
        true_types = {1, 11, 21, 31, 52, 61, 81}
        pure_types = {2, 12, 22, 32, 53, 62, 82}
        for subtype in (0, 1, 2, 10, 11, 12, 20, 21, 22, 30, 31, 32,
                        40, 41, 42, 51, 52, 53, 60, 61, 62, 70,
                        80, 81, 82, 90, 91, 92):
            with self.subTest(subtype=subtype):
                battle = self.battle()
                actor, target = battle.teams['blue'][0], battle.teams['red'][0]
                dot = effect(actor, classType='DotDamage', subType=subtype,
                             buffValue=.5, magicValue=0)
                battle.damage = Mock(return_value=(0, False))
                battle.hurt = Mock()
                battle.current_sp_cost = Mock(return_value=6)
                battle.execute(target, dot)
                expected = ('true' if subtype in true_types else
                            'pure' if subtype in pure_types else 'normal')
                self.assertEqual(battle.damage.call_args.kwargs['dtype'], expected)
                self.assertEqual(battle.hurt.call_args.kwargs['bypass_energy'],
                                 expected == 'pure')


if __name__ == '__main__':
    unittest.main()
