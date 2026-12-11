"""Special-effect ordering tests plus installed-client geometry IL vectors."""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from battle_engine.actions import SkillState
from battle_engine.combatant import Combatant
from battle_engine.effects import EffectDefinition, EffectParameters, EffectState
from battle_engine.special_effects import (
    DeathZoneState, apply_special_effect, blocked_slot, clear_dead_summons,
    counts_for_victory, execute_special_effect, finish_deferred_deaths,
    knockback_index, knockback_valid, make_summon, perform_knockback,
    perform_summon, resolve_death, tick_death_zones, validate_special_effect)
from battle_engine.targeting import UnsupportedBattleMechanism


def row(**changes):
    values = dict(id=1, classType='KnockBack', subType=4, statType=3,
        ownerType=0, buffValue=1., magicValue=.5, buffTurn=2,
        buffCountType=0, overLapCount=0, overLapMax=0,
        overLapRedeucePerTurn=0, AddBuffId=0, buffType=0,
        buffMakerType=0, buffGroup=[])
    values.update(changes)
    return NS(**values)


def unit(char_id, team='blue', position=0, hp=100):
    settings = NS(AtkMin=0, AtkMax=100000, DefMin=-1, DefMax=.9,
        CriMin=0, CriMax=1, CriDMin=0, CriDMax=100, CriRatio=2)
    costume = NS(id=char_id * 10, level=0, inven_index=char_id,
                 potential_id=(), burst_level=0)
    source = NS(character=NS(level=30), costume=costume,
                available_costumes=(costume,),
                deck=NS(sequence=char_id, position=position, costume_seq=()))
    return Combatant(identity=char_id, char_id=char_id, team=team,
        position=position, hp=hp, base=(100, 20, 30, .1, .2, .5, 1, .5, .3),
        settings=settings, source=source, sequence=char_id,
        skill_state=SkillState(costume.id))


def effect(actor, **changes):
    r = row(**changes)
    return EffectState(r, EffectParameters.from_table(r), creator=actor,
        definition=EffectDefinition(r, EffectParameters.from_table(r), 0))


class Battle:
    def __init__(self, *units):
        self.turn, self.trace = 3, []
        self.settings = NS(HpMaxLimit=1000)
        self.teams = {team: [u for u in units if u.team == team] for team in ('blue', 'red')}
        self.grids = {team: [None] * 12 for team in self.teams}
        for u in units:
            self.grids[u.team][u.position] = u
        self.damage = Mock(side_effect=lambda actor, target, raw, **kw: (int(raw), False))
        self.special_knockback_chain = Mock(side_effect=lambda a, t: self.trace.append(('chain', t.char_id)))
        self.program = Mock(return_value=(NS(attack_range=0, attack_range_count=1), ()))
        self.apply = Mock(side_effect=lambda a, t, d, count: self.trace.append(('apply', d.row.id, t.char_id)))
        self.tables = NS(get=Mock())

    def event(self, kind, **values):
        self.trace.append((kind, values))

    def hurt(self, actor, target, amount, buff, critical, **kwargs):
        self.trace.append(('hurt', target.char_id, amount))
        target.hp = max(0, target.hp - amount)

    def remove(self, target, effect):
        if effect.row.classType == 'StatBuff' and effect.row.statType == 1:
            target.relative[1] -= effect.value
        target.effects.remove(effect)
        self.trace.append(('remove', effect.row.id))

    def cleanup(self, target):
        for e in list(target.effects):
            self.remove(target, e)


class KnockBackTests(unittest.TestCase):
    def test_original_client_geometry_il_vectors(self):
        path = Path(__file__).parent / 'fixtures/special-geometry-vectors.json'
        fixture = json.loads(path.read_text(encoding='utf-8-sig'))
        self.assertTrue(all(fixture['unmodified_method_il'].values()))
        for case in fixture['cases']:
            actual = knockback_index(case['start'], case['direction'], case['distance'])
            self.assertEqual(actual, case['destination'])
            self.assertEqual(knockback_valid(case['start'], actual, case['direction'],
                                            case['distance']), case['valid'])

    def test_moves_after_damage_and_hit(self):
        actor, target = unit(1), unit(2, 'red', 0)
        b = Battle(actor, target)
        perform_knockback(b, target, effect(actor))
        self.assertIs(b.grids['red'][6], target)
        self.assertEqual(target.position, 6)
        self.assertEqual([x[0] for x in b.trace], ['hurt', 'chain', 'knockback_move'])

    def test_collision_damage_uses_pushed_max_hp_after_direct_damage(self):
        actor, target, blocker = unit(1), unit(2, 'red', 0), unit(3, 'red', 6)
        b = Battle(actor, target, blocker)
        perform_knockback(b, target, effect(actor))
        self.assertEqual((target.position, blocker.position), (3, 6))
        self.assertEqual(target.hp, 80)
        self.assertEqual(blocker.hp, 50)
        self.assertEqual(b.damage.call_args.args[2], 50)
        self.assertEqual([x[0] for x in b.trace],
                         ['hurt', 'chain', 'knockback_move', 'hurt', 'knockback_crash'])

    def test_dead_ordinary_fighter_blocks_without_crash_damage(self):
        actor, target, dead = unit(1), unit(2, 'red', 0), unit(3, 'red', 6, 0)
        b = Battle(actor, target, dead)
        perform_knockback(b, target, effect(actor))
        self.assertEqual(target.position, 3)
        self.assertEqual(b.damage.call_count, 1)

    def test_lethal_damage_prevents_move(self):
        actor, target = unit(1), unit(2, 'red', 0, 10)
        b = Battle(actor, target)
        perform_knockback(b, target, effect(actor))
        self.assertEqual(target.position, 0)
        self.assertEqual(b.special_knockback_chain.call_count, 1)

    def test_effect_immunity_blocks_movement_but_preserves_damage(self):
        actor, target = unit(1), unit(2, 'red', 0)
        b, e = Battle(actor, target), effect(actor)
        e.movement_immune = True
        perform_knockback(b, target, e)
        self.assertEqual((target.position, target.hp), (0, 80))
        self.assertEqual(b.special_knockback_chain.call_count, 1)

    def test_explicit_collision_does_not_apply_display_only_child(self):
        actor, target, blocker = unit(1), unit(2, 'red', 0), unit(3, 'red', 6)
        b = Battle(actor, target, blocker)
        perform_knockback(b, target, effect(actor, AddBuffId=9))
        b.apply.assert_not_called()

    def test_zero_distance_has_no_damage_but_wall_does(self):
        actor, target = unit(1), unit(2, 'red', 9)
        b = Battle(actor, target)
        perform_knockback(b, target, effect(actor, buffTurn=0))
        b.damage.assert_not_called()
        perform_knockback(b, target, effect(actor))
        self.assertEqual(target.position, 9)
        self.assertEqual(target.hp, 80)

    def test_blocked_empty_cell_stops_at_previous_slot(self):
        actor, target = unit(1), unit(2, 'red', 0)
        b = Battle(actor, target)
        b.death_zones = {('red', 6): [DeathZoneState(5, True, 0)]}
        perform_knockback(b, target, effect(actor))
        self.assertEqual(target.position, 3)
        self.assertEqual(b.damage.call_count, 1)

    def test_nonstack_base_value_and_all_stat_clamp(self):
        actor, target = unit(1), unit(2, 'red', 0)
        b = Battle(actor, target)
        e = effect(actor, buffTurn=1, overLapCount=3, overLapMax=5, statType=3)
        b.settings.HpMaxLimit = 10
        perform_knockback(b, target, e)
        self.assertEqual(b.damage.call_args.args[2], 10)


class DeathTests(unittest.TestCase):
    def test_object_death_program_is_buff_outer_loop_then_releases_slot(self):
        obj, first, second = unit(1, hp=0), unit(2, position=1), unit(3, position=2)
        obj.char_type = 3
        b = Battle(obj, first, second)
        b.program.return_value = (NS(attack_range=6, attack_range_count=1),
                                  [effect(obj, id=i).definition for i in (11, 12)])
        self.assertFalse(resolve_death(b, obj))
        self.assertEqual([(args.args[2].row.id, args.args[1].char_id)
                          for args in b.apply.call_args_list],
                         [(11, 2), (11, 3), (12, 2), (12, 3)])
        self.assertTrue(all(args.args[3] is None for args in b.apply.call_args_list))
        self.assertIsNone(b.grids['blue'][0])
        self.assertEqual(obj.char_id, 0)

    def test_deferred_object_remains_blocker_until_program_and_clear(self):
        obj, recipient = unit(1, hp=0), unit(2, position=1)
        obj.char_type, obj.chain = 3, 4
        b = Battle(obj, recipient)
        b.defer_special_deaths = True
        resolve_death(b, obj)
        self.assertEqual(obj.chain, 0)
        self.assertIs(b.grids['blue'][0], obj)
        b.program.assert_not_called()
        finish_deferred_deaths(b)
        self.assertIsNone(b.grids['blue'][0])
        b.program.assert_called_once()

    def test_revival_clears_all_effects_before_max_hp_and_uses_table_ratio(self):
        target = unit(1, hp=0)
        e = effect(target, classType='Revival', buffValue=.25, AddBuffId=9)
        e.parameters = EffectParameters(.9, 0, 2, 0, 0, 0)
        bonus = effect(target, classType='StatBuff', statType=1, buffValue=1)
        target.relative[1] = 1
        target.effects = [bonus, e, effect(target, id=3)]
        b = Battle(target)
        b.tables.get.return_value = row(id=9, classType='StatBuff')
        self.assertTrue(resolve_death(b, target))
        self.assertEqual(target.hp, 25)
        self.assertEqual(target.effects, [])
        args = b.apply.call_args.args
        self.assertIs(args[0], target)
        self.assertIs(args[1], target)
        self.assertEqual(args[2].row.id, 9)
        self.assertIsNone(args[3])
        self.assertTrue(target.revival_interrupted)

    def test_first_revival_wins_and_hp_is_capped(self):
        target = unit(1, hp=0)
        target.effects = [effect(target, classType='Revival', buffValue=2),
                          effect(target, classType='Revival', buffValue=.1)]
        self.assertTrue(resolve_death(Battle(target), target))
        self.assertEqual(target.hp, 100)

    def test_instant_death_cancels_only_cancellable_positive_buffs(self):
        target, actor = unit(1), unit(2, 'red')
        b = Battle(target, actor)
        effects = [effect(target, id=i, classType='BuffParent', **kw) for i, kw in enumerate([
            {}, {'buffType': 1}, {'buffCountType': 2}, {'buffCountType': 3}, {'buffMakerType': 5}], 10)]
        target.effects = effects.copy()
        self.assertTrue(apply_special_effect(b, target, effect(actor, classType='InstantDeath', subType=1)))
        self.assertEqual(target.hp, 0)
        self.assertEqual(target.effects, effects[1:])

    def test_self_destruct_damages_recipient_before_killing_creator(self):
        actor, target = unit(1), unit(2, 'red')
        b = Battle(actor, target)
        self.assertTrue(execute_special_effect(b, target, effect(actor, classType='SelfDestruction')))
        self.assertEqual((target.hp, actor.hp), (80, 0))
        self.assertTrue(actor.self_destructing)
        self.assertEqual([x[0] for x in b.trace][:2], ['hurt', 'self_destruct'])

    def test_deferred_caster_death_removes_matching_summons(self):
        actor, summon, other = unit(1, hp=0), unit(10, position=1), unit(11, position=2)
        summon.is_summon = other.is_summon = True
        b = Battle(actor, summon, other)
        def get(table, key):
            return {'CostumeTable': NS(skillGroupId=1), 'SkillTable': NS(buffId=[55]),
                    'BuffTable': row(classType='Summon', buffValue=10)}[table]
        b.tables.get.side_effect = get
        b.defer_special_deaths = True
        self.assertFalse(resolve_death(b, actor))
        self.assertEqual(summon.hp, 100)
        finish_deferred_deaths(b)
        self.assertEqual(summon.hp, 0)
        self.assertIsNone(b.grids['blue'][1])
        self.assertEqual(other.hp, 100)

    def test_victory_excludes_objects_and_both_summon_types(self):
        for char_type in range(6):
            u = unit(1)
            u.char_type = char_type
            self.assertEqual(counts_for_victory(u), char_type not in (3, 4, 5))


class SummonTests(unittest.TestCase):
    def test_invalid_summon_character_is_unsupported_program(self):
        b = Battle(unit(1))
        for invalid in (0, -1, float('nan')):
            with self.assertRaises(UnsupportedBattleMechanism):
                validate_special_effect(b, row(classType='Summon', subType=0, buffValue=invalid))
        b.tables.get.side_effect = KeyError('missing character')
        with self.assertRaises(UnsupportedBattleMechanism):
            validate_special_effect(b, row(classType='Summon', subType=0, buffValue=5000))

    def battle(self):
        actor = unit(1, position=3)
        b = Battle(actor)
        character = NS(id=5000, type=4, defaultCostumeId=50001, element=2)
        b.tables.get.side_effect = lambda name, key: character if name == 'CharTable' else NS(attackType=1)
        return b, actor

    def test_inherits_base_not_buffs_and_cannot_act_this_turn(self):
        b, actor = self.battle()
        actor.relative[1] = 2
        actor.additive[3] = 999
        summoned = make_summon(b, actor, effect(actor, classType='Summon', buffValue=5000), 0)
        self.assertEqual(summoned.base, actor.base)
        self.assertEqual((summoned.hp, summoned.last_action_turn), (100, 3))
        self.assertEqual(summoned.source.character.level, 30)
        self.assertEqual(summoned.source.costume.level, 0)
        self.assertEqual(summoned.relative, {})
        self.assertEqual(summoned.source.deck.sequence, summoned.sequence)

    def test_sequence_excludes_objects_and_cleared_summon_history(self):
        b, actor = self.battle()
        obj, removed = unit(3, position=1), unit(4, position=2, hp=0)
        obj.char_type = 3
        removed.char_id = 0
        b.teams['blue'].extend((obj, removed))
        summoned = make_summon(b, actor, effect(actor, classType='Summon', buffValue=5000), 0)
        self.assertEqual(summoned.sequence, 2)

    def test_dead_summon_cleanup_renumbers_remaining_action_sequence(self):
        b, actor = self.battle()
        dead, alive = unit(2, position=1, hp=0), unit(3, position=2)
        dead.is_summon = alive.is_summon = True
        b.teams['blue'].extend((dead, alive))
        b.grids['blue'][1:3] = [dead, alive]
        clear_dead_summons(b)
        self.assertEqual((actor.sequence, dead.sequence, alive.sequence), (1, 0, 2))

    def test_ascending_slots_ignore_dead_fighters_and_blocked_slots(self):
        b, actor = self.battle()
        dead = unit(2, position=0, hp=0)
        b.grids['blue'][0] = dead
        b.teams['blue'].append(dead)
        b.death_zones = {('blue', 1): [DeathZoneState(7, True, 0)]}
        result = perform_summon(b, effect(actor, classType='Summon', subType=0, buffValue=5000, magicValue=2))
        self.assertEqual([u.position for u in result], [2, 4])
        self.assertEqual(b.program.call_count, 2)
        self.assertEqual(b.teams['blue'][-2:], result)

    def test_range_blocked_empty_slot_consumes_summon_count(self):
        b, actor = self.battle()
        b.special_summon_slots = lambda a, e: [2, 0, 1]
        b.death_zones = {('blue', 0): [DeathZoneState(7, True, 0)]}
        result = perform_summon(b, effect(actor, classType='Summon', subType=1, buffValue=5000, magicValue=2))
        self.assertEqual([u.position for u in result], [1])

    def test_death_zone_independent_record_expiry(self):
        b, actor = self.battle()
        b.death_zones = {('blue', 0): [DeathZoneState(1, False, 1), DeathZoneState(2, True, 0)]}
        tick_death_zones(b)
        self.assertTrue(blocked_slot(b, 'blue', 0))
        self.assertEqual([x.buff_id for x in b.death_zones['blue', 0]], [2])


if __name__ == '__main__':
    unittest.main()
