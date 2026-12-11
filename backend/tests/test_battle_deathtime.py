"""DeathTime boundary/integration tests and portable original-IL vectors."""
import json
from pathlib import Path
import unittest
from types import SimpleNamespace as NS

from test_battle_runtime import unit, row, effect
from battle_engine.actions import TeamSP
from battle_engine.effects import EffectParameters, EffectState
from battle_engine.random import BattleRandom
from battle_engine.runtime import PvpBattle
from battle_engine.targeting import UnsupportedBattleMechanism


def death_row(**changes):
    values = dict(id=100, classType='DeathTime', buffCountType=2, buffMakerType=3,
                  buffTurn=0, buffValue=1., magicValue=.5, statType=0)
    values.update(changes)
    return row(**values)


def battle():
    value = PvpBattle.__new__(PvpBattle)
    value.turn, value.trace = 10, []
    value.rng = BattleRandom(4372)
    value.settings = NS(deathTimeStartTurnPvP=11, deathTimeBuffId=100,
        minAttackDamage=1, chainDamageValue=.1, spTurnAddPvPCount=0)
    value.teams = {'blue': [unit()], 'red': [unit(2, team='red')]}
    value.grids = {team: units + [None] * 11 for team, units in value.teams.items()}
    value.sp = {team: TeamSP(5, 20) for team in value.teams}
    value.tables = NS(get=lambda table, ident: death_row())
    value.critical = lambda *args: False
    return value


class DeathTimeTests(unittest.TestCase):
    def test_original_il_vectors(self):
        vectors = json.loads((Path(__file__).parent/'fixtures/death-time-vectors.json').read_text())
        for case in vectors['cases']:
            b, target = battle(), unit()
            r = death_row(buffValue=case['value'])
            e = EffectState(r, EffectParameters.from_table(r), target, elapsed=case['initial_elapsed'])
            for step in case['steps']:
                if step['op'] == 'initial':
                    b.change_death_time_stats(target, e, case['initial_level'])
                else:
                    b.execute(target, e)
                actual = dict(elapsed=e.elapsed, attack=target.relative[3], magic=target.relative[4],
                              defense=target.additive[5], magic_defense=target.additive[6])
                with self.subTest(case=case['id'], step=step):
                    self.assertEqual(actual, {k: step[k] for k in actual})

    def test_original_energy_guard_il_absorption_vectors(self):
        vectors = json.loads((Path(__file__).parent/'fixtures/death-time-vectors.json').read_text())
        for case in vectors['shield_cases']:
            b = battle()
            actor, target = b.teams['blue'][0], b.teams['red'][0]
            target.hp = 1000
            e = effect(classType='EnergyGuard', subType=0)
            e.energy = case['energy']
            target.effects.append(e)
            b.hurt(actor, target, case['damage'], 0, False)
            b.cleanup(target)  # E90 runs at the outer hit/effect boundary.
            with self.subTest(case=case):
                self.assertEqual(e.energy, case['remaining'])
                self.assertEqual(1000-target.hp, case['unabsorbed'])
                self.assertEqual(e in target.effects, case['remaining'] > 0)

    def test_turn_10_11_12_13_levels_and_no_duplicate_or_rng(self):
        b = battle()
        b.start_death_time()
        self.assertFalse(b.teams['blue'][0].effects)
        for turn, level, attack_before, attack_after in [(11,1,1.,1.),(12,1,1.,2.),(13,2,2.,2.)]:
            b.turn = turn
            b.start_death_time()
            self.assertEqual(b.death_time_level(), level)
            for target in (b.teams['red'][0], b.teams['blue'][0]):
                self.assertEqual(len(target.effects), 1)
                self.assertEqual(target.relative[3], attack_before)
                self.assertEqual(b.death_time_damage_bonus(target), level * .5)
                b.execute(target, target.effects[0])
                self.assertEqual(target.relative[3], attack_after)
                self.assertEqual(target.additive[5], -attack_after)
        self.assertEqual(b.rng.draws, 0)

    def test_death_time_affects_normal_and_pure_but_not_true_damage(self):
        b = battle()
        b.turn = 11
        b.start_death_time()
        actor, target = b.teams['blue'][0], b.teams['red'][0]
        self.assertEqual(b.damage(actor, target, 100, dtype='pure'), (150, False))
        self.assertEqual(b.damage(actor, target, 100, dtype='true'), (100, False))
        # DEF .1 - 1 = -.9; 100 * 1.9 * DeathTime 1.5 = 285.
        self.assertEqual(b.damage(actor, target, 100, dtype='normal'), (285, False))

    def test_only_living_units_receive_death_time(self):
        b = battle()
        b.turn = 11
        b.teams['red'][0].hp = 0
        b.start_death_time()
        self.assertFalse(b.teams['red'][0].effects)
        self.assertEqual(len(b.teams['blue'][0].effects), 1)

    def test_unknown_death_time_program_remains_blocked(self):
        b = battle()
        for change in (dict(buffCountType=0), dict(buffMakerType=0), dict(buffTurn=2),
                       dict(id=101), dict(AddBuffId=200), dict(overLapMax=2)):
            with self.subTest(change=change), self.assertRaises(UnsupportedBattleMechanism):
                b.check_effect(death_row(**change))

    def test_death_time_pass_follows_both_teams_ordinary_effects(self):
        b = battle()
        b.turn = 11
        b.refresh_area = lambda _: None
        b.prepare = lambda _: None
        b.act = lambda actor: setattr(actor, 'last_action_turn', b.turn)
        for target in (b.teams['red'][0], b.teams['blue'][0]):
            e = effect(id=7, buffCountType=2)
            e.creator = target
            target.effects.append(e)
        calls = []
        execute = b.execute
        def record(target, e):
            calls.append((target.team, e.row.classType))
            execute(target, e)
        b.execute = record
        with self.assertRaisesRegex(RuntimeError, 'watchdog'):
            b.run(max_turns=11)
        self.assertEqual(calls, [('red','BuffParent'),('blue','BuffParent'),
                                 ('red','DeathTime'),('blue','DeathTime')])

    def test_long_battle_computes_terminal_result_after_turn_11(self):
        b = battle()
        b.turn = 1
        b.refresh_area = lambda _: None
        b.prepare = lambda _: None
        def attack(actor):
            actor.last_action_turn = b.turn
            enemy = b.teams[b.enemy(actor.team)][0]
            damage, critical = b.damage(actor, enemy, actor.get_stat(3), dtype='normal')
            b.hurt(actor, enemy, damage, 0, critical)
        b.act = attack
        for units in b.teams.values():
            units[0].base = (500., 20., 30., .1, .2, .5, 1., .5, .3)
            units[0].hp = 500
        result = b.run()
        self.assertGreaterEqual(result.final_turn, 11)
        self.assertIn(result.winner, ('blue','red'))
        self.assertTrue(any(e['kind'] == 'death_time' for e in b.trace))
        self.assertEqual(result.random_draws, 0)


if __name__ == '__main__':
    unittest.main()
