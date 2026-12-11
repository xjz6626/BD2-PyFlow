"""Offline integration tests using the real PvP runtime and synthetic designs.

These check client-derived phase order, not a captured match or desired winner.
Damage, effect programs, preparation, hits and death settlement all run through
PvpBattle; the only substitute is a small local design-table dictionary.
"""
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from battle_engine.actions import SkillState, TeamSP
from battle_engine.combatant import Combatant
from battle_engine.effects import EffectDefinition, EffectParameters
from battle_engine.random import BattleRandom
from battle_engine.runtime import PvpBattle
from battle_engine.special_effects import clear_dead_summons
from battle_engine.targeting import next_actor


def buff(buff_id, kind, **changes):
    fields = dict(id=buff_id, classType=kind, subType=0, statType=3,
        buffApplyType=0, ownerType=0, AddBuffId=0, conditionAddBuffId=0,
        buffConditionId=0, buffCountType=0, buffTurn=0, buffValue=1.,
        magicValue=0., overLapCount=0, overLapMax=0,
        overLapRedeucePerTurn=0, buffType=0, buffMakerType=0, buffGroup=[])
    fields.update(changes)
    return NS(**fields)


class LocalDesigns:
    def __init__(self):
        self.data = {}

    def get(self, name, key):
        return self.data[name][key]

    def rows(self, name):
        return self.data.get(name, {})

    def add(self, name, key, value):
        self.data.setdefault(name, {})[key] = value
        return value

    def add_buff(self, value):
        self.add('BuffTable', value.id, value)
        return EffectDefinition(value, EffectParameters.from_table(value), 0)

    def character(self, char_id, *, char_type=0, buff_ids=(), shape=0,
                  repeat=1):
        costume_id = char_id * 10 + 1
        self.add('CharTable', char_id, NS(id=char_id, type=char_type,
            defaultCostumeId=costume_id, element=0))
        self.add('CostumeTable', costume_id, NS(id=costume_id,
            skillGroupId=costume_id, attackType=0, attackMoveType=0,
            buffImmuneGroupID=0, attackRange=shape, attackRangeCount=1,
            targetType=0, spAttackAddCount=0))
        self.add('SkillTable', (costume_id, 0), NS(buffId=list(buff_ids),
            cooldown=0, spReqCount=0, skillUseRate=1., repeatCount=repeat,
            attackRange=shape, attackRangeCount=1, targetType=0,
            mainTargetType=0, mainTargetValue=0))
        return NS(id=costume_id, level=0, inven_index=char_id,
                  potential_id=(), potential_lock_id=(), burst_level=0)


def context():
    battle = PvpBattle.__new__(PvpBattle)
    battle.tables = LocalDesigns()
    battle.settings = NS(AtkMin=0., AtkMax=100000., DefMin=-1., DefMax=.9,
        CriMin=0., CriMax=1., CriDMin=0., CriDMax=100., CriRatio=2.,
        HpMaxLimit=100000., chainMaxCount=100, chainDamageValue=0.,
        minAttackDamage=1., strongElementEffect=1., weakElementEffect=0.,
        deathTimeStartTurnPvP=-1, deathTimeBuffId=0, spMaxCount=20)
    battle.turn, battle.trace = 1, []
    battle.rng = BattleRandom(17)
    battle.programs, battle.shared_potential = {}, {}
    battle.teams = {'blue': [], 'red': []}
    battle.grids = {'blue': [None] * 12, 'red': [None] * 12}
    battle.sp = {team: TeamSP(10, 20) for team in battle.teams}
    return battle


def add_unit(battle, char_id, team, position, *, hp=100, char_type=0,
             buff_ids=(), shape=0, repeat=1):
    costume = battle.tables.character(char_id, char_type=char_type,
        buff_ids=buff_ids, shape=shape, repeat=repeat)
    sequence = len(battle.teams[team]) + 1
    source = NS(character=NS(id=char_id, level=30, inven_index=char_id),
        costume=costume, available_costumes=(costume,), equipment=(),
        connected_potential_costume=0,
        deck=NS(position=position, sequence=sequence, costume_seq=()))
    unit = Combatant(identity=char_id, char_id=char_id, hp=hp,
        source=source, team=team, position=position,
        base=(100, 20, 0, 0., 0., 0., 0., 0., 0.),
        settings=battle.settings, skill_state=SkillState(costume.id),
        sequence=sequence, char_type=char_type,
        is_summon=char_type in (4, 5))
    battle.teams[team].append(unit)
    battle.grids[team][position] = unit
    return unit


class ArenaSpecialIntegrationTests(unittest.TestCase):
    def test_revival_child_captures_revived_recipient_range_count(self):
        b = context()
        b.tables.add_buff(buff(201, 'StatBuff', buffTurn=4, buffValue=.1))
        revival = b.tables.add_buff(buff(101, 'Revival', buffTurn=10,
                                         buffValue=.5, AddBuffId=201))
        target = add_unit(b, 1, 'blue', 0)
        target.range_live_count = 4
        b.apply(target, target, revival)
        target.hp = 0
        self.assertTrue(b.settle_death(target))
        self.assertEqual([(e.row.id, e.target_count) for e in target.effects],
                         [(201, 4)])
        self.assertIs(target.effects[0].creator, target)

    def test_summon_child_captures_caster_range_count(self):
        b = context()
        b.tables.add_buff(buff(201, 'StatBuff', buffTurn=4, buffValue=.1))
        summon = b.tables.add_buff(buff(101, 'Summon', buffApplyType=2,
            buffValue=5000., magicValue=1., AddBuffId=201))
        b.tables.character(5000, char_type=4)
        actor = add_unit(b, 1, 'blue', 3)
        actor.range_live_count = 3
        b.apply(actor, actor, summon)
        self.assertEqual([(e.row.id, e.target_count) for e in actor.effects],
                         [(201, 3)])
        self.assertEqual(len([u for u in b.teams['blue'] if u.is_summon]), 1)

    def test_object_death_uses_each_recipient_range_count(self):
        b = context()
        b.tables.add_buff(buff(201, 'StatBuff', buffTurn=4, buffValue=.1))
        obj = add_unit(b, 1, 'blue', 0, hp=0, char_type=3,
                       buff_ids=[201], shape=6)
        first = add_unit(b, 2, 'blue', 1)
        second = add_unit(b, 3, 'blue', 2)
        first.range_live_count, second.range_live_count = 2, 7
        self.assertFalse(b.settle_death(obj))
        self.assertEqual((first.effects[0].target_count,
                          second.effects[0].target_count), (2, 7))
        self.assertIs(first.effects[0].creator, obj)
        self.assertIs(second.effects[0].creator, obj)

    def test_lethal_knockback_revives_after_movement_was_aborted(self):
        b = context()
        b.tables.add_buff(buff(101, 'KnockBack', subType=4,
                              buffTurn=2, buffValue=10.))
        revival = b.tables.add_buff(buff(102, 'Revival', buffTurn=10,
                                         buffValue=.5))
        actor = add_unit(b, 1, 'blue', 0, buff_ids=[101])
        target = add_unit(b, 2, 'red', 0)
        b.apply(target, target, revival, 0)
        b.prepare('blue')
        b.act(actor)
        self.assertEqual((target.position, target.hp), (0, 50))
        self.assertFalse(any(e['kind'] == 'knockback_move' for e in b.trace))
        self.assertEqual([e['kind'] for e in b.trace if e['kind'] in
                          ('damage', 'revival', 'death')], ['damage', 'revival'])
        self.assertEqual(target.effects, [])

    def test_collision_object_death_runs_after_hit_then_releases_its_cell(self):
        b = context()
        b.tables.add_buff(buff(101, 'KnockBack', subType=4,
                              buffTurn=2, magicValue=.5))
        b.tables.add_buff(buff(201, 'StatBuff', buffTurn=4, buffValue=.5))
        counted = b.tables.add_buff(buff(202, 'BuffParent', subType=3,
            buffCountType=1, buffTurn=1))
        actor = add_unit(b, 1, 'blue', 0, buff_ids=[101])
        target = add_unit(b, 2, 'red', 0)
        obj = add_unit(b, 3, 'red', 6, hp=25, char_type=3,
                       buff_ids=[201], shape=6)
        ally = add_unit(b, 4, 'red', 1)
        b.apply(target, target, counted, 0)
        b.prepare('blue')
        b.act(actor)
        self.assertEqual((target.position, target.hp), (3, 80))
        self.assertIsNone(b.grids['red'][6])
        self.assertEqual(obj.char_id, 0)
        self.assertEqual((target.get_stat(3), ally.get_stat(3)), (30, 30))
        hit_end = next(i for i, e in enumerate(b.trace)
                       if e['kind'] == 'effect_end' and e['buff'] == 202)
        death_program = [i for i, e in enumerate(b.trace)
                         if e['kind'] == 'effect_start' and e['buff'] == 201]
        self.assertEqual(len(death_program), 2)
        self.assertLess(hit_end, min(death_program))
        self.assertEqual(target.chain, 1)

    def test_collision_damage_excludes_hit_reactive_damage(self):
        b = context()
        b.tables.add_buff(buff(101, 'KnockBack', subType=4,
                              buffTurn=2, magicValue=.5))
        reactive = b.tables.add_buff(buff(102, 'HitCountReactiveBuff',
                                          buffTurn=10))
        actor = add_unit(b, 1, 'blue', 0, buff_ids=[101])
        target = add_unit(b, 2, 'red', 0)
        blocker = add_unit(b, 3, 'red', 6)
        b.apply(actor, target, reactive, 0)
        b.apply(actor, blocker, reactive, 0)
        b.prepare('blue')
        b.act(actor)
        self.assertEqual((target.hp, blocker.hp), (60, 50))
        self.assertEqual([e['target'] for e in b.trace if e['kind'] == 'reactive_damage'], [2])

    def test_knockback_deferral_uses_original_repeat_count_before_modifiers(self):
        b = context()
        b.tables.add_buff(buff(101, 'KnockBack', subType=4,
                              buffTurn=2, magicValue=.5))
        b.tables.add_buff(buff(201, 'StatBuff', buffTurn=4, buffValue=.5))
        counted = b.tables.add_buff(buff(202, 'BuffParent', subType=3,
            buffCountType=1, buffTurn=1))
        actor = add_unit(b, 1, 'blue', 0, buff_ids=[101])  # Original RepeatCount=1.
        target = add_unit(b, 2, 'red', 0)
        add_unit(b, 3, 'red', 6, hp=25, char_type=3,
                 buff_ids=[201], shape=6)
        b.apply(target, target, counted, 0)
        b.prepare('blue')
        costume, cfg, definitions = actor.selected_skill
        actor.selected_skill = (costume, replace(cfg, repeat_count=2), definitions)
        b.act(actor)
        hit_end = next(i for i, e in enumerate(b.trace)
                       if e['kind'] == 'effect_end' and e['buff'] == 202)
        death_program = next(i for i, e in enumerate(b.trace)
                             if e['kind'] == 'effect_start' and e['buff'] == 201)
        self.assertLess(hit_end, death_program)

    def test_summon_actions_and_caster_death_cleanup_use_live_sequence(self):
        b = context()
        b.tables.add_buff(buff(101, 'Summon', buffApplyType=2,
                              buffValue=5000., magicValue=2.))
        b.tables.add_buff(buff(201, 'SelfDestruction', buffValue=1.))
        b.tables.character(5000, char_type=4, buff_ids=[201])
        actor = add_unit(b, 1, 'blue', 3, buff_ids=[101])
        ally = add_unit(b, 2, 'blue', 4)
        enemy = add_unit(b, 3, 'red', 0)
        b.prepare('blue')
        b.act(actor)
        spawned = [u for u in b.teams['blue'] if u.is_summon]
        self.assertEqual([u.position for u in spawned], [0, 1])
        self.assertEqual([u.sequence for u in spawned], [3, 4])
        self.assertTrue(all(u.source.deck.sequence == u.sequence for u in spawned))
        self.assertIs(next_actor(b.teams['blue'], b.turn, 0)[0], ally)
        ally.last_action_turn = b.turn
        self.assertIsNone(next_actor(b.teams['blue'], b.turn, 0)[0])
        b.hurt(enemy, spawned[0], 1000, 0, False)
        self.assertEqual(spawned[0].char_id, 5000)
        b.settle_death(spawned[0])
        clear_dead_summons(b)
        self.assertIsNone(b.grids['blue'][0])
        self.assertEqual(spawned[1].sequence, 3)
        b.hurt(enemy, actor, 1000, 0, False)
        self.assertFalse(spawned[1].is_dead())
        b.settle_death(actor)
        self.assertTrue(spawned[1].is_dead())
        b.flush_deferred()
        self.assertIsNone(b.grids['blue'][1])
        self.assertEqual(spawned[1].char_id, 0)
        self.assertEqual(b.winner(), None)

    def test_self_destruction_settles_creator_before_recipient_revival(self):
        b = context()
        b.tables.add_buff(buff(101, 'SelfDestruction', buffValue=10.))
        revival = b.tables.add_buff(buff(102, 'Revival', buffTurn=10,
                                         buffValue=.5))
        actor = add_unit(b, 1, 'blue', 0, buff_ids=[101])
        target = add_unit(b, 2, 'red', 0)
        b.apply(actor, actor, revival, 0)
        b.apply(target, target, revival, 0)
        b.prepare('blue')
        b.act(actor)
        self.assertEqual((actor.hp, target.hp), (50, 50))
        self.assertEqual([e['char'] for e in b.trace if e['kind'] == 'revival'], [1, 2])
        self.assertEqual(len([e for e in b.trace if e['kind'] == 'damage']), 1)

    def test_revival_of_self_destructing_creator_interrupts_skill_repeats(self):
        b = context()
        b.tables.add_buff(buff(101, 'SelfDestruction', buffValue=.5))
        revival = b.tables.add_buff(buff(102, 'Revival', buffTurn=10,
                                         buffValue=.5))
        actor = add_unit(b, 1, 'blue', 0, buff_ids=[101], repeat=2)
        target = add_unit(b, 2, 'red', 0)
        b.apply(actor, actor, revival, 0)
        b.prepare('blue')
        b.act(actor)
        self.assertEqual((actor.hp, target.hp), (50, 90))
        self.assertEqual(len([e for e in b.trace if e['kind'] == 'damage']), 1)

    def test_nonrevived_self_destructing_creator_finishes_its_repeats(self):
        b = context()
        b.tables.add_buff(buff(101, 'SelfDestruction', buffValue=.5))
        actor = add_unit(b, 1, 'blue', 0, buff_ids=[101], repeat=2)
        target = add_unit(b, 2, 'red', 0)
        b.prepare('blue')
        b.act(actor)
        self.assertEqual((actor.hp, target.hp), (0, 80))
        self.assertEqual(len([e for e in b.trace if e['kind'] == 'damage']), 2)
        self.assertFalse(actor.self_destructing)

    def test_knockback_and_later_effect_share_chain_guard_but_not_hit_phase(self):
        b = context()
        b.settings.chainDamageValue = .1
        b.tables.add_buff(buff(101, 'KnockBack', subType=4,
                              buffTurn=1, buffValue=.5))
        b.tables.add_buff(buff(102, 'DotDamage', buffValue=.5))
        counter = b.tables.add_buff(buff(103, 'BuffParent', subType=3,
            buffCountType=1, buffTurn=3))
        actor = add_unit(b, 1, 'blue', 0, buff_ids=[101, 102], repeat=2)
        target = add_unit(b, 2, 'red', 0)
        b.apply(target, target, counter, 0)
        b.prepare('blue')
        b.act(actor)
        self.assertEqual((target.position, target.hp, target.chain), (6, 56, 2))
        self.assertEqual(target.effects[0].elapsed, 2)
        self.assertEqual([e['damage'] for e in b.trace if e['kind'] == 'damage'],
                         [10, 11, 11, 12])


if __name__ == '__main__':
    unittest.main()
