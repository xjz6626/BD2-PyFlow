"""Offline whole-runtime graph regressions against installed design tables.

These synthetic teams are execution tests, not original-client battle parity.
The local design catalog is optional in a fresh checkout.
"""
from dataclasses import replace
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / 'tools')]
from battle_engine.effects import EffectDefinition, EffectParameters
from battle_engine.inputs import PvpInput
from battle_engine.runtime import PvpBattle
from diagnose_battle_watchdogs import mirror_input, ObservedBattle
from game_catalog import default_tables, DATA


@unittest.skipUnless((DATA / 'current-design-protocol.pb').is_file(),
                     'Installed design catalog is not available')
class RuntimeGraphIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = default_tables()

    def battle(self, costume, enhanced=True, *, observed=False):
        factory = ObservedBattle if observed else PvpBattle
        return factory(self.tables, mirror_input(self.tables, costume, enhanced))

    def standalone(self, buff_id):
        row = self.tables.get('BuffTable', buff_id)
        return EffectDefinition(row, EffectParameters.from_table(row), -1)

    @staticmethod
    def raise_hp(battle):
        for units in battle.teams.values():
            for unit in units:
                unit.base = (1_000_000, *unit.base[1:])
                unit.hp = 1_000_000

    def test_support_only_mirrors_have_no_fabricated_winner(self):
        for costume in (61902, 66802):
            for enhanced in (False, True):
                with self.subTest(costume=costume, enhanced=enhanced):
                    battle = self.battle(costume, enhanced, observed=True)
                    with self.assertRaisesRegex(RuntimeError, 'without a computed winner'):
                        battle.run(max_turns=40)
                    self.assertIsNone(battle.winner())
                    self.assertFalse(any(e['costume'] == 0 and e['turn'] > 2
                        for e in battle.action_observations))
                    self.assertFalse(any(e['kind'] == 'damage' and e['turn'] > 2
                        for e in battle.trace))
                    self.assertTrue(all(not u.is_dead() for units in battle.teams.values()
                                        for u in units))

    def test_seven_success_dodge_is_refreshed_before_exhaustion_in_mirror(self):
        battle = self.battle(206, observed=True)
        with self.assertRaisesRegex(RuntimeError, 'without a computed winner'):
            battle.run(max_turns=40)
        self.assertIsNone(battle.winner())
        late = [e for e in battle.dodge_observations if e['turn'] > 10]
        self.assertTrue(late)
        self.assertTrue(all(e['success'] for e in late))
        renewals = [e for e in battle.dodge_renewals if e['previous_elapsed'] is not None]
        self.assertTrue(renewals)
        self.assertEqual(max(e['previous_elapsed'] for e in renewals), 6)
        self.assertTrue(all(e['duration'] == 7 for e in renewals))
        ordinary = self.battle(206, False)
        self.assertEqual(ordinary.run(max_turns=40).winner, 'blue')

    def test_modified_aura_child_uses_skill_geometry_and_deferred_expiry(self):
        battle = self.battle(2406)
        battle.sp['blue'].current = 20
        battle.prepare('blue')
        owner = battle.teams['blue'][0]
        battle.act(owner)
        aura = next(e for e in owner.effects if e.row.classType == 'Aura')
        self.assertEqual(aura.aura_range, (21, 3))
        children = [(unit, next((e for e in unit.effects if e.row.id == 2406505), None))
                    for unit in battle.teams['blue']]
        self.assertEqual([unit.position for unit, e in children if e], [0, 2, 4, 6])
        self.assertTrue(all(e.parameters.value == 11 and e.parameters.magic == 11
                            and e.energy > 0 and e.creator is owner
                            for _, e in children if e))
        battle.execute(owner, aura)
        battle.cleanup(owner)
        self.assertIn(aura, owner.effects)
        battle.execute(owner, aura)
        battle.cleanup(owner)
        self.assertNotIn(aura, owner.effects)
        self.assertTrue(any(e.row.id == 2406505 for e in owner.effects))
        battle.flush_deferred()
        self.assertFalse(any(e.row.id == 2406505 for unit in battle.teams['blue']
                             for e in unit.effects))

    def test_group_child_reloads_actual_creator_potential_and_current_burst(self):
        enhanced = mirror_input(self.tables, 60804, True)
        plain = mirror_input(self.tables, 60804, False)
        battle = PvpBattle(self.tables, PvpInput(enhanced.seed, enhanced.blue, plain.red))
        caster, owner = battle.teams['blue'][0], battle.teams['red'][0]
        # One living unit with two matching effects still contributes one.
        marker = self.standalone(402502)
        battle.apply(caster, caster, marker, 1)
        battle.apply(battle.teams['blue'][1], caster, marker, 1)
        _, roots = battle.program(caster, caster.source.costume, 3)
        parent = next(d for d in roots if d.row.classType == 'BuffGroupCheckAddBuff')
        self.assertEqual(parent.additional.parameters.overlap, 2)
        battle.apply(caster, owner, parent, 1)
        child = next(e for e in owner.effects if e.row.id == 60804507)
        base = self.tables.get('BuffTable', 60804507)
        self.assertIs(child.creator, owner)
        self.assertEqual(child.parameters.value, base.buffValue)
        self.assertEqual(child.parameters.overlap, base.overLapCount)
        self.assertEqual(child.stacks, 1)
        self.assertEqual(child.definition.source_burst_level, 0)

    def test_chain_children_are_per_repeat_maximum_not_target_sum(self):
        battle = self.battle(67504)
        self.raise_hp(battle)
        battle.sp['blue'].current = 20
        battle.prepare('blue')
        actor = battle.teams['blue'][0]
        repeat_count = actor.selected_skill[1].repeat_count
        target_count = len(battle.targets(actor))
        self.assertGreater(target_count, 1)
        battle.act(actor)
        child = next(e for e in actor.effects if e.row.id == 67504506)
        self.assertEqual(child.stacks, repeat_count)
        self.assertAlmostEqual(child.parameters.value, .03)
        self.assertEqual(sum(e['kind'] == 'damage' for e in battle.trace),
                         repeat_count * target_count)

    def test_chain_child_after_costume_change_uses_new_current_context(self):
        inputs = mirror_input(self.tables, 67504, True, count=1)
        alternate = mirror_input(self.tables, 67503, True, count=1).blue.actors[0].costume
        primary = inputs.blue.actors[0]
        alternate.inven_index += 10000
        deck = NS(position=primary.deck.position, sequence=primary.deck.sequence,
            costume_seq=(NS(burst_level=primary.costume.burst_level),
                         NS(burst_level=alternate.burst_level)))
        actor_source = replace(primary, deck=deck,
                               available_costumes=(primary.costume, alternate))
        source = replace(inputs.blue, actors=(actor_source,),
                         inventory_costumes=(primary.costume, alternate))
        battle = PvpBattle(self.tables, replace(inputs, blue=source))
        self.raise_hp(battle)
        battle.sp['blue'].current = 20
        with self.assertRaisesRegex(RuntimeError, 'without a computed winner'):
            battle.run(max_turns=2)
        actor = battle.teams['blue'][0]
        old_child = next(e for e in actor.effects if e.row.id == 67504506)
        self.assertEqual(old_child.definition.source_costume_id, 67504)
        # A dispel before the next attack makes the new construction visible.
        battle.remove(actor, old_child)
        with self.assertRaisesRegex(RuntimeError, 'without a computed winner'):
            battle.run(max_turns=3)
        self.assertEqual(actor.skill_state.current_costume, 67503)
        child = next(e for e in actor.effects if e.row.id == 67504506)
        self.assertEqual(child.definition.source_costume_id, 67503)
        self.assertEqual(child.definition.source_burst_level, actor.current_burst_level)

    def test_conditional_root_replaces_only_main_target_in_actual_skill(self):
        battle = self.battle(67302)
        self.raise_hp(battle)
        battle.sp['blue'].current = 20
        battle.prepare('blue')
        actor = battle.teams['blue'][0]
        count = len(battle.targets(actor))
        repeats = actor.selected_skill[1].repeat_count
        battle.act(actor)
        hits = [e for e in battle.trace if e['kind'] == 'damage']
        self.assertEqual(sum(e['buff'] == 67302510 for e in hits), repeats)
        self.assertEqual(sum(e['buff'] == 67302501 for e in hits), repeats * (count - 1))
        self.assertEqual(sum(e['kind'] == 'conditional_replace' for e in battle.trace), repeats)

    def test_wounded_child_keeps_parent_breakthrough_after_costume_changes(self):
        battle = self.battle(67803)
        owner, attacker = battle.teams['blue'][0], battle.teams['red'][0]
        _, roots = battle.program(owner, owner.source.costume, 3)
        parent = next(d for d in roots if d.row.classType == 'WoundedAddBuff')
        battle.apply(owner, owner, parent, None)
        alternate = mirror_input(self.tables, 67801, False).blue.actors[0].costume
        owner.source = replace(owner.source,
                               available_costumes=(owner.source.costume, alternate))
        owner.skill_state.current_costume = alternate.id
        self.assertEqual(owner.current_burst_level, 0)
        battle.hit(attacker, owner)
        child = next(e for e in attacker.effects if e.row.id == 67803505)
        self.assertEqual(child.parameters, parent.additional.parameters)
        self.assertEqual(child.definition.source_costume_id, 67803)
        self.assertEqual(child.definition.source_burst_level, 3)
        self.assertIs(child.creator, owner)

    def test_aura_child_keeps_parent_breakthrough_after_costume_changes(self):
        battle = self.battle(2401)
        battle.sp['blue'].current = 20
        battle.prepare('blue')
        owner = battle.teams['blue'][0]
        parent = owner.selected_skill[2][0]
        battle.act(owner)
        child = next(e for e in owner.effects if e.row.id == 2401505)
        battle.remove(owner, child)
        alternate = mirror_input(self.tables, 2406, False).blue.actors[0].costume
        owner.source = replace(owner.source,
                               available_costumes=(owner.source.costume, alternate))
        owner.skill_state.current_costume = alternate.id
        self.assertEqual(owner.current_burst_level, 0)
        battle.refresh_auras('blue')
        child = next(e for e in owner.effects if e.row.id == 2401505)
        self.assertEqual(child.parameters, parent.additional.parameters)
        self.assertEqual(child.definition.source_costume_id, 2401)
        self.assertEqual(child.definition.source_burst_level, 3)


if __name__ == '__main__':
    unittest.main()
