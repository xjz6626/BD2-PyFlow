"""Focused execution regressions for audited client call ordering.

These tests exercise the Python runtime, not a separate client-IL oracle. The
optional captured-design check explicitly identifies its local data dependency.
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))

from battle_engine.actions import ResolvedSkill, SkillState, TeamSP
from battle_engine.combatant import Combatant
from battle_engine.effects import EffectDefinition, EffectParameters, EffectState
from battle_engine.runtime import PvpBattle
from battle_engine.skills import SkillConfiguration


def row(**overrides):
    values = dict(id=1, classType='BuffParent', subType=1, statType=3,
        buffApplyType=0, ownerType=0, AddBuffId=0, conditionAddBuffId=0,
        buffConditionId=0, buffCountType=0, buffTurn=3, buffValue=.5,
        magicValue=0, overLapCount=1, overLapMax=0, overLapRedeucePerTurn=0,
        buffType=0, buffMakerType=0, buffGroup=[])
    values.update(overrides)
    return NS(**values)


def definition(**overrides):
    table_row = row(**overrides)
    return EffectDefinition(table_row, EffectParameters.from_table(table_row), 0)


def effect(creator=None, **overrides):
    d = definition(**overrides)
    return EffectState(d.row, d.parameters, creator=creator, definition=d)


def unit(identity=1, *, team='blue', hp=100, attack_type=0):
    settings = NS(AtkMin=0, AtkMax=100000, DefMin=-1, DefMax=.9,
        CriMin=0, CriMax=1, CriDMin=0, CriDMax=100, CriRatio=2)
    return Combatant(identity=identity, char_id=identity, hp=hp, team=team,
        base=(100, 20, 30, .1, .2, .5, 1, .5, .3), settings=settings,
        attack_type=attack_type, skill_state=SkillState(identity))


def configure_skill(actor, definitions=(), *, cost=6, repeats=1, burst_cd=1):
    costume = NS(id=actor.skill_state.current_costume, level=1,
        burst_level=0, inven_index=actor.identity, potential_id=())
    config = SkillConfiguration(ResolvedSkill(costume.id, 1, 5, cost, cost, 0, 1),
        0, 3, burst_cd, repeats)
    actor.source = NS(costume=costume, available_costumes=(costume,),
        deck=NS(costume_seq=()))
    actor.selected_skill = (costume, config, tuple(definitions))
    return config


class RuntimeClientOrderTests(unittest.TestCase):
    def battle(self):
        b = PvpBattle.__new__(PvpBattle)
        b.turn, b.trace = 10, []
        b.settings = NS(chainMaxCount=100, SpReductionMin=-10,
            SpReductionMax=10, HpMaxLimit=100000)
        b.teams = {'blue': [unit()], 'red': [unit(2, team='red')]}
        b.sp = {team: TeamSP(5, 20) for team in b.teams}
        b.tables = NS(get=Mock(side_effect=AssertionError('Unexpected design lookup')))
        return b

    def install_targeting(self, b, actor, enemies, allies=None):
        allies = [actor] if allies is None else allies
        b.teams[actor.team] = allies
        b.teams[b.enemy(actor.team)] = enemies
        b.grids = {actor.team: allies + [None] * (12 - len(allies)),
            b.enemy(actor.team): enemies + [None] * (12 - len(enemies))}
        b.tables = NS(get=Mock(side_effect=lambda table, key:
            NS(skillGroupId=100, targetType=0, spAttackAddCount=1)
            if table == 'CostumeTable' else
            NS(targetType=0, mainTargetType=0, mainTargetValue=0)))
        b.flush_deferred = Mock()

    def test_parent_effect_marker_is_not_registered(self):
        b = self.battle()
        actor, target = b.teams['blue'][0], b.teams['red'][0]
        b.apply(actor, target, definition(subType=5, buffGroup=[7]), 1)
        self.assertEqual(target.effects, [])
        self.assertEqual(target.parent_subtypes, set())
        self.assertFalse(any(event['kind'] == 'effect_start' for event in b.trace))

    def test_stun_and_silence_refund_live_cost_and_remaining_charge_once(self):
        for subtype in (1, 4):
            for sp_before, expected in ((5, 12), (19, 20)):
                with self.subTest(subtype=subtype, sp_before=sp_before):
                    b = self.battle()
                    caster, target = b.teams['blue'][0], b.teams['red'][0]
                    target.skill_state.current_costume = 103
                    config = configure_skill(target, cost=6)
                    b.program = Mock(return_value=(config, ()))
                    reduction = effect(target, id=11, classType='SpReduction', buffValue=-2)
                    reduction.activation_turn = 2
                    target.effects.append(reduction)
                    target.spent_sp = 1  # The old reservation is not the refund.
                    target.remaining_sp = 3
                    b.sp['red'].current = sp_before
                    d = definition(id=12, subType=subtype, overLapMax=3)
                    b.apply(caster, target, d, 1)
                    self.assertIsNone(target.selected_skill)
                    self.assertEqual(target.skill_state.current_costume, 103)
                    self.assertEqual(target.remaining_sp, 0)
                    self.assertEqual(b.sp['red'].current, expected)
                    b.apply(caster, target, d, 1)
                    self.assertEqual(b.sp['red'].current, expected)
                    self.assertEqual(len([e for e in target.effects if e.row.id == 12]), 1)

    def test_silence_cancellation_keeps_current_costume_for_normal_attack(self):
        b = self.battle()
        actor, target = b.teams['blue'][0], b.teams['red'][0]
        actor.skill_state.current_costume = 103
        actor.attack_type = 1
        config = configure_skill(actor)
        b.program = Mock(return_value=(config, ()))
        b.apply(target, actor, definition(subType=4), 1)
        b.targets = Mock(return_value=[target])
        b.damage = Mock(return_value=(10, False))
        b.hit = Mock()
        b.tables = NS(get=Mock(return_value=NS(spAttackAddCount=1)))
        b.act(actor)
        self.assertEqual(actor.skill_state.current_costume, 103)
        self.assertEqual(b.damage.call_args.args, (actor, target, 30.0))
        self.assertEqual(target.hp, 90)

    def test_physical_and_magic_immunity_precede_hp_energy_and_last_damage(self):
        for attack_type in (0, 1):
            for event_type in ('damage', 'dot', 'wounded', 'knockback_crash'):
                with self.subTest(attack_type=attack_type, event_type=event_type):
                    b = self.battle()
                    actor, target = b.teams['blue'][0], b.teams['red'][0]
                    actor.attack_type = attack_type
                    target.last_damage = 7
                    shield = effect(target, id=20, classType='EnergyGuard')
                    shield.energy = 50
                    target.effects.extend((effect(subType=7 + attack_type), shield))
                    b.hurt(actor, target, 40, 0, False, event_type=event_type)
                    self.assertEqual((target.hp, target.last_damage, shield.energy), (100, 7, 50))

    def test_primary_immunity_does_not_skip_opposite_type_reactive_calculation(self):
        b = self.battle()
        actor, target = b.teams['blue'][0], b.teams['red'][0]
        reactive_creator = unit(3, attack_type=1)
        target.last_damage = 7
        shield = effect(target, id=20, classType='EnergyGuard')
        shield.energy = 50
        target.effects.extend((effect(subType=7), shield,
            effect(reactive_creator, id=21, classType='HitCountReactiveBuff', statType=4)))
        b.damage = Mock(return_value=(30, False))
        b.hurt(actor, target, 40, 0, False)
        b.damage.assert_called_once_with(reactive_creator, target, 30.0,
            buff_groups=(), raw_result=True)
        self.assertEqual((target.hp, target.last_damage, shield.energy), (100, 7, 50))

    def test_reactive_immunity_uses_its_own_creators_attack_type(self):
        b = self.battle()
        actor, target = b.teams['blue'][0], b.teams['red'][0]
        reactive_creator = unit(3, attack_type=1)
        target.effects.extend((effect(subType=8),
            effect(reactive_creator, id=21, classType='HitCountReactiveBuff', statType=4)))
        b.damage = Mock(return_value=(30, False))
        b.hurt(actor, target, 40, 0, False)
        b.damage.assert_not_called()
        self.assertEqual((target.hp, target.last_damage), (60, 40))

    def test_combined_last_damage_is_recorded_before_combined_shield_absorption(self):
        b = self.battle()
        actor, target = b.teams['blue'][0], b.teams['red'][0]
        reactive_creator = unit(3, attack_type=1)
        target.last_damage = 7

        class ObservedShield:
            row = row(id=20, classType='EnergyGuard')
            _energy = 50

            @property
            def expired(self):
                return self.energy <= 0
            observed_last_damage = None

            @property
            def energy(self):
                return self._energy

            @energy.setter
            def energy(self, value):
                self.observed_last_damage = target.last_damage
                self._energy = value

        shield = ObservedShield()
        target.effects.extend((shield,
            effect(reactive_creator, id=21, classType='HitCountReactiveBuff', statType=4)))
        b.damage = Mock(return_value=(30, False))
        b.hurt(actor, target, 40, 0, False)
        self.assertEqual((target.hp, target.last_damage, shield.energy), (95, 62, 0))
        self.assertEqual(shield.observed_last_damage, 62)

    def test_cooldown_owner_effect_re_records_creator_and_broadcasts_enemy_count(self):
        b = self.battle()
        actor, target = b.teams['blue'][0], b.teams['red'][0]
        ally, corpse = unit(3), unit(4, team='red', hp=0)
        d = definition(classType='CoolTimeChange', subType=0, buffValue=-2,
            buffTurn=0, buffApplyType=2)
        configure_skill(actor, (d,), repeats=4)
        ally.skill_state.last_used[3] = 5
        ally.action_repeat_count = 9
        ally.action_enemy_count = 99
        self.install_targeting(b, actor, [target, corpse], [actor, ally])
        with patch('battle_engine.runtime.select_main_target', return_value=0), \
                patch('battle_engine.runtime.range_indices', return_value=[0, 1]), \
                patch('battle_engine.runtime.owner_target_indices', return_value=[0, 1]):
            b.act(actor)
        # Each 1450 execution records the creator. Applying to the ally after
        # the actor therefore overwrites the earlier self-shift, as the client does.
        self.assertEqual(actor.skill_state.last_used[1], 9)
        self.assertEqual(ally.skill_state.last_used[3], 3)
        self.assertEqual((actor.action_enemy_count, ally.action_enemy_count), (1, 1))
        self.assertIsNone(actor.selected_skill)
        self.assertFalse(actor.cooldown_recorded_early)

    def test_cooldown_self_effect_shift_survives_final_skill_recording(self):
        b = self.battle()
        actor, target = b.teams['blue'][0], b.teams['red'][0]
        corpse = unit(4, team='red', hp=0)
        d = definition(classType='CoolTimeChange', subType=0, buffValue=-2,
            buffTurn=0, buffApplyType=2)
        configure_skill(actor, (d,), repeats=4)
        self.install_targeting(b, actor, [target, corpse])
        with patch('battle_engine.runtime.select_main_target', return_value=0), \
                patch('battle_engine.runtime.range_indices', return_value=[0, 1]), \
                patch('battle_engine.runtime.owner_target_indices', return_value=[0]):
            b.act(actor)
        # EAB stores turn10 - burst1 before the shift by one living enemy.
        self.assertEqual(actor.skill_state.last_used[1], 7)
        self.assertEqual(actor.action_enemy_count, 1)
        self.assertIsNone(actor.selected_skill)
        self.assertFalse(actor.cooldown_recorded_early)

    def test_cooldown_enemy_effect_broadcasts_live_range_count_before_application(self):
        b = self.battle()
        actor, target = b.teams['blue'][0], b.teams['red'][0]
        second, corpse = unit(3, team='red'), unit(4, team='red', hp=0)
        d = definition(classType='CoolTimeChange', subType=0, buffValue=-1, buffTurn=0)
        configure_skill(actor, (d,))
        for recipient in (target, second):
            recipient.skill_state.last_used[recipient.identity] = 10
            recipient.action_enemy_count = 99
            recipient.action_repeat_count = 8
        self.install_targeting(b, actor, [target, second, corpse])
        b.hit = Mock()
        with patch('battle_engine.runtime.select_main_target', return_value=0), \
                patch('battle_engine.runtime.range_indices', return_value=[0, 1, 2]):
            b.act(actor)
        self.assertEqual(target.skill_state.last_used[2], 8)
        self.assertEqual(second.skill_state.last_used[3], 8)
        self.assertEqual((actor.action_enemy_count, target.action_enemy_count,
            second.action_enemy_count, corpse.action_enemy_count), (2, 2, 2, 2))
        self.assertEqual(actor.skill_state.last_used[1], 9)

    def test_range_live_count_counts_duplicate_raw_visits_and_only_broadcasts_to_recipients(self):
        b = self.battle()
        actor, target = b.teams['blue'][0], b.teams['red'][0]
        corpse = unit(3, team='red', hp=0)
        configure_skill(actor)
        actor.range_live_count = 77
        target.range_live_count = corpse.range_live_count = 99
        self.install_targeting(b, actor, [target, corpse])
        with patch('battle_engine.runtime.select_main_target', return_value=0), \
                patch('battle_engine.runtime.range_indices', return_value=[0, 1, 0]):
            recipients = b.targets(actor)
        self.assertEqual([u.identity for u in recipients], [2, 3, 2])
        self.assertEqual((target.range_live_count, corpse.range_live_count), (2, 2))
        self.assertEqual(actor.range_live_count, 77)
        self.assertEqual((actor.action_enemy_count, target.action_enemy_count,
            corpse.action_enemy_count), (2, 2, 2))

    def test_cross_target_child_captures_its_recipients_latest_range_count(self):
        b = self.battle()
        attacker, defender = b.teams['blue'][0], b.teams['red'][0]
        attacker.range_live_count = 2
        defender.range_live_count = 3
        child = definition(id=32, classType='DotDamage', subType=20,
            buffTurn=0, buffValue=1)
        parent_row = row(id=31, classType='WoundedAddBuff', subType=0,
            buffValue=0, AddBuffId=32)
        parent = EffectDefinition(parent_row, EffectParameters.from_table(parent_row),
            0, additional=child)
        reactive = EffectState(parent.row, parent.parameters, creator=defender,
            definition=parent, target_count=3)
        defender.effects.append(reactive)
        b.damage = Mock(return_value=(1, False))
        b.hurt = Mock()
        b.hit(attacker, defender)
        self.assertEqual(b.damage.call_count, 1)
        self.assertEqual(b.damage.call_args.args, (defender, attacker, 40.0))
        child_start = next(event for event in b.trace
            if event['kind'] == 'effect_start' and event['buff'] == 32)
        self.assertEqual((child_start['actor'], child_start['char']), (2, 1))
        self.assertEqual(reactive.target_count, 3)

    def test_cost_scaled_dot_reads_live_design_cost_on_every_execution(self):
        b = self.battle()
        actor, target = b.teams['blue'][0], b.teams['red'][0]
        config = configure_skill(actor, cost=6)
        actor.spent_sp = 99
        b.program = Mock(return_value=(config, ()))
        reduction = effect(actor, id=11, classType='SpReduction', buffValue=-2)
        reduction.activation_turn = 2
        actor.effects.append(reduction)
        dot = effect(actor, classType='DotDamage', subType=61, buffValue=1, magicValue=.1)
        b.damage = Mock(return_value=(0, False))
        b.hurt = Mock()
        b.turn = 1
        b.execute(target, dot)
        b.turn = 2
        b.execute(target, dot)
        self.assertEqual([call.args[2] for call in b.damage.call_args_list], [32, 28])

    def test_live_cost_keeps_last_selected_burst_for_duplicate_costume_queue_entries(self):
        b = self.battle()
        actor = b.teams['blue'][0]
        configure_skill(actor)
        costume = actor.source.costume
        costume.burst_level = 2
        actor.source.available_costumes = (costume, costume)
        actor.source.deck.costume_seq = (NS(burst_level=0), NS(burst_level=2))
        actor.costume_burst_levels[costume.id] = 2
        actor.selected_skill = None
        b.program = Mock(side_effect=lambda _, current, burst:
            (SkillConfiguration(ResolvedSkill(current.id, 1, 5, 6 + burst,
                6 + burst, burst, 1), 0, 1, 0, 1), ()))
        self.assertEqual(b.current_sp_cost(actor), 8)
        b.program.assert_called_once_with(actor, costume, 2)
        # Reading the first same-costume queue entry would incorrectly use0.
        self.assertEqual(actor.source.deck.costume_seq[0].burst_level, 0)

    def test_aura_without_selected_skill_uses_current_costume_and_parent_burst(self):
        for parent_burst, expected_burst in ((3, 3), (-1, 2)):
            with self.subTest(parent_burst=parent_burst):
                b = self.battle()
                actor = b.teams['blue'][0]
                configure_skill(actor)
                original = actor.source.costume
                current = NS(id=103, level=1, burst_level=3, inven_index=103,
                    potential_id=())
                actor.source.available_costumes = (original, current)
                actor.skill_state.current_costume = 103
                actor.costume_burst_levels[103] = 2
                actor.selected_skill = None
                config = SkillConfiguration(ResolvedSkill(103, 1, 5, 6, 6, 0, 1),
                    5, 4, 0, 1)
                b.program = Mock(return_value=(config, ()))
                b.refresh_auras = Mock()
                aura_row = row(classType='Aura', subType=0)
                aura = EffectDefinition(aura_row, EffectParameters.from_table(aura_row),
                    0, source_burst_level=parent_burst)
                b.apply(actor, actor, aura, 1)
                b.program.assert_called_once_with(actor, current, expected_burst)
                self.assertEqual(actor.effects[0].aura_range, (5, 4))

    def test_transformation_preserves_combat_costume_and_dispatches_child_owner_to_owner_once(self):
        b = self.battle()
        caster, target = b.teams['blue'][0], b.teams['red'][0]
        target.skill_state.current_costume = 67801
        configure_skill(target)
        original_selection = target.selected_skill
        child = definition(id=31, classType='SkillPointBuff', subType=1,
            buffTurn=0, buffValue=3)
        parent_row = row(id=30, classType='Transformation', buffTurn=6,
            buffValue=67802, AddBuffId=31, overLapMax=3)
        parent = EffectDefinition(parent_row, EffectParameters.from_table(parent_row),
            0, additional=child, source_costume_id=caster.skill_state.current_costume,
            source_burst_level=3)
        target.costume_burst_levels[67801] = 1
        owner_potential = {31: child.parameters}
        b.shared_potential = {('red', target.source.costume.inven_index, target.source.costume.id): owner_potential}
        with patch('battle_engine.runtime.resolve_effect_definition', return_value=child) as rebuild:
            b.apply(caster, target, parent, 1)
        rebuild.assert_called_once_with(b.tables, 31, costume=target.source.costume,
            burst_level=3, shared_potential=owner_potential)
        transformation = target.effects[0]
        self.assertEqual(target.skill_state.current_costume, 67801)
        self.assertIs(target.selected_skill, original_selection)
        self.assertEqual(transformation.transformation_costume, 67801)
        self.assertIs(transformation.creator, caster)
        child_starts = [event for event in b.trace
            if event['kind'] == 'effect_start' and event['buff'] == 31]
        self.assertEqual([(event['actor'], event['char']) for event in child_starts], [(2, 2)])
        self.assertEqual((b.sp['blue'].current, b.sp['red'].current), (5, 8))
        transformation.elapsed = 2
        b.apply(caster, target, parent, 1)
        b.apply(unit(4), target, parent, 1)
        self.assertEqual(len(target.effects), 1)
        self.assertEqual(transformation.elapsed, 2)
        self.assertEqual(b.sp['red'].current, 8)
        b.tables.get.assert_not_called()


DESIGN_ROOT = ROOT / 'local-validation/2026-11-15/all-interfaces'


@unittest.skipUnless((DESIGN_ROOT / 'current-design-protocol.pb').exists()
    and (DESIGN_ROOT / 'design-db').is_dir(), 'Requires captured offline design tables')
class CapturedTransformationDesignTests(unittest.TestCase):
    def test_actual_67802_is_visual_design_and_not_a_combat_costume(self):
        from battle_engine.tables import DesignTables
        tables = DesignTables(DESIGN_ROOT / 'design-db',
            DESIGN_ROOT / 'current-design-protocol.pb')
        self.assertNotIn(67802, tables.rows('CostumeTable'))
        self.assertEqual(tables.get('CostumeDesignTable', 67802).prefabName, 'Char067802')
        self.assertEqual(tables.get('CostumeTable', 67801).skillGroupId, 67801)
        buffs = [tables.get('BuffTable', buff_id) for buff_id in range(67801002, 67801503, 100)]
        self.assertEqual([(buff.classType, int(buff.buffValue)) for buff in buffs],
            [('Transformation', 67802)] * 6)


if __name__ == '__main__':
    unittest.main()
