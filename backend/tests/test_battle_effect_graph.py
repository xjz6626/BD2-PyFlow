import copy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as N

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from battle_engine.effects import EffectParameters, EffectState, burst_parameters
from battle_engine.effect_graph import (resolve_effect_graph, modifier_records,
    unit_potential_records, resolve_effect_definition)
from battle_engine.skills import (resolve_skill, with_dynamic_modifiers,
    dynamic_sp_adjustment, dynamic_cooldown_decrease, remember_cooldown_decrease)
from battle_engine.targeting import UnsupportedBattleMechanism


def buff(key, **changes):
    values = dict(id=key, AddBuffId=0, conditionAddBuffId=0, buffConditionId=0,
        buffValue=.5, magicValue=.25, buffTurn=2, overLapCount=1,
        overLapRedeucePerTurn=0, overLapMax=0, classType='StatBuff', subType=0)
    values.update(changes)
    return N(**values)


def burst(**changes):
    values = dict(burstBuff=[], burstBuffTextId=[], buffPriority=[], buffOrder=[],
        modifyValue=[], valueType=[], cooldownDecreaseValue=0, spReqCount=0,
        modifyRepeatCount=0, modifyAttackRange=0, modifyAttackRangeCount=0)
    values.update(changes)
    return N(**values)


def potential(**changes):
    values = dict(nodeType=4, modifyBuffOrder=0, modifyBuffValue=0,
        modifyBuffMagicValue=0, modifyBuffTurn=0, addBuffModifyBuffOrder=0,
        addBuffModifyBuffValue=0, addBuffModifyBuffMagicValue=0,
        addBuffModifyBuffTurn=0, conditionAddBuffModifyBuffOrder=0,
        conditionAddBuffModifyBuffValue=0, conditionAddBuffModifyBuffMagicValue=0,
        conditionAddBuffModifyBuffTurn=0)
    values.update(changes)
    values['DESCRIPTOR'] = N(fields_by_name=dict.fromkeys(values))
    return N(**values)


class Tables:
    def __init__(self):
        self.data = {'CostumeTable': {1: N(skillGroupId=1)},
            'SkillTable': {(1, 5): N(buffId=[10], cooldown=5, spReqCount=2,
                attackRange=0, attackRangeCount=0, repeatCount=1, skillUseRate=1)},
            'BuffTable': {10: buff(10, AddBuffId=20, conditionAddBuffId=30, buffConditionId=1),
                20: buff(20, AddBuffId=40), 30: buff(30, AddBuffId=50), 40: buff(40),
                50: buff(50), 60: buff(60), 70: buff(70), 80: buff(80)},
            'CostumeNodeTable': {}, 'CostumeBurstTable': {},
            'BuffConditionTable': {1: N(logicalType=0)}, 'BattleFieldBuffTable': {1: N(id=1)}}

    def get(self, name, key):
        return copy.deepcopy(self.data[name][key])

    def rows(self, name):
        return self.data[name]


class EffectGraphTests(unittest.TestCase):
    def setUp(self):
        self.tables = Tables()
        self.costume = N(id=1, level=5)

    def graph(self, **kwargs):
        return resolve_effect_graph(self.tables, self.costume,
            active_node_ids=kwargs.get('nodes', []), burst_level=kwargs.get('burst', 0))

    def test_nested_edges_are_present_without_becoming_root_effects(self):
        graph = self.graph()
        self.assertEqual([x.row.id for x in graph.roots], [10])
        self.assertEqual(graph.roots[0].additional.additional.row.id, 40)
        self.assertEqual(graph.roots[0].conditional.additional.row.id, 50)
        self.assertEqual([x.row.id for x in graph.walk()], [10, 20, 40, 30, 50])
        self.assertTrue(all((d.source_costume_id, d.source_burst_level) == (1, 0)
                            for d in graph.walk()))

    def test_child_reconstruction_uses_new_creator_records_and_selected_burst(self):
        self.tables.data['CostumeTable'][2] = N(skillGroupId=2)
        self.tables.data['SkillTable'][(2, 5)] = N(buffId=[20])
        self.tables.data['CostumeNodeTable'][(2, 1)] = potential(modifyBuffValue=1.0)
        self.tables.data['CostumeBurstTable'][(2, 1)] = burst(
            buffOrder=[0], valueType=[10], modifyValue=[.75])
        creator_costume = N(id=2, level=5, potential_id=[1])
        original = self.graph().by_id[20]
        rebound = resolve_effect_definition(self.tables, 20,
            costume=creator_costume, burst_level=1)
        self.assertEqual(original.parameters.value, .5)
        self.assertEqual(rebound.parameters.value, 2.25)
        self.assertEqual((rebound.source_costume_id, rebound.source_burst_level), (2, 1))
        self.assertEqual(rebound.additional.parameters.value, .5)
        self.assertEqual(rebound.additional.source_costume_id, 2)

    def test_child_reconstruction_preserves_first_id_shared_inventory_precedence(self):
        self.tables.data['CostumeTable'][2] = N(skillGroupId=2)
        self.tables.data['SkillTable'][(2, 5)] = N(buffId=[20])
        self.tables.data['CostumeNodeTable'][(2, 1)] = potential(modifyBuffValue=1.0)
        first = N(id=1, level=5, potential_id=[])
        second = N(id=2, level=5, potential_id=[1])
        shared = unit_potential_records(self.tables, [first, second])
        rebound = resolve_effect_definition(self.tables, 20, costume=second,
            burst_level=0, shared_potential=shared)
        self.assertEqual(rebound.parameters.value, .5)

    def test_burst_inserts_wrap_potential_inserts_and_keep_source_order(self):
        self.tables.data['CostumeNodeTable'][(1, 1)] = N(nodeType=3, addBuffId=60, addBuffOrder=0)
        self.tables.data['CostumeBurstTable'][(1, 1)] = burst(
            burstBuff=[70, 80, 999], burstBuffTextId=[1, 2, 0], buffPriority=[1, 0, 1])
        graph = self.graph(nodes=[1], burst=1)
        self.assertEqual([x.row.id for x in graph.roots], [70, 60, 10, 80])

    def test_duplicate_ids_take_first_modifier_record_and_deep_child_has_no_delta(self):
        self.tables.data['SkillTable'][(1, 5)].buffId.append(20)
        self.tables.data['CostumeBurstTable'][(1, 1)] = burst(
            buffOrder=[0, 1], valueType=[20, 10], modifyValue=[.75, 10.0])
        graph = self.graph(burst=1)
        self.assertIs(graph.roots[0].additional, graph.roots[1])
        self.assertEqual(graph.by_id[20].parameters.value, 1.25)
        self.assertEqual(graph.by_id[40].parameters.value, .5)

    def test_cycle_rejected_with_path(self):
        self.tables.data['BuffTable'][40].AddBuffId = 10
        with self.assertRaisesRegex(UnsupportedBattleMechanism, '10 -> 20 -> 40 -> 10'):
            self.graph()

    def test_each_potential_channel_uses_original_index_despite_inserted_root(self):
        self.tables.data['CostumeNodeTable'][(1, 1)] = N(nodeType=3, addBuffId=60, addBuffOrder=0)
        self.tables.data['CostumeNodeTable'][(1, 2)] = potential(
            modifyBuffValue=.125, addBuffModifyBuffValue=.25,
            conditionAddBuffModifyBuffMagicValue=.5)
        graph = self.graph(nodes=[1, 2])
        self.assertEqual([d.row.id for d in graph.roots], [60, 10])
        self.assertEqual(graph.by_id[10].parameters.value, .625)
        self.assertEqual(graph.by_id[20].parameters.value, .75)
        self.assertEqual(graph.by_id[30].parameters.magic, .75)
        self.assertEqual(graph.by_id[60].parameters.value, .5)

    def test_shared_inventory_potential_uses_first_id_record_across_costumes(self):
        self.tables.data['CostumeTable'][2] = N(skillGroupId=2)
        self.tables.data['SkillTable'][(2, 5)] = N(buffId=[20])
        self.tables.data['CostumeNodeTable'][(2, 1)] = potential(modifyBuffValue=1.0)
        first = N(id=2, level=5, potential_id=[1])
        second = N(id=1, level=5, potential_id=[])
        records = unit_potential_records(self.tables, [first, second])
        graph = resolve_effect_graph(self.tables, second, active_node_ids=[],
            burst_level=0, shared_potential=records)
        self.assertEqual(graph.by_id[20].parameters.value, 1.5)
        reverse = unit_potential_records(self.tables, [second, first])
        self.assertEqual(reverse[20].value, .5)

    def test_burst_insert_priority_and_order_span_levels_and_skip_missing_level(self):
        self.tables.data['CostumeBurstTable'][(1, 1)] = burst(
            burstBuff=[60, 70], burstBuffTextId=[1, 1], buffPriority=[0, 1])
        self.tables.data['CostumeBurstTable'][(1, 3)] = burst(
            burstBuff=[80, 60], burstBuffTextId=[1, 1], buffPriority=[1, 2])
        self.assertEqual([d.row.id for d in self.graph(burst=3).roots], [70, 80, 10, 60, 60])

    def test_unknown_burst_enum_is_ignored_and_integer_delta_truncates_each_slot(self):
        self.tables.data['CostumeBurstTable'][(1, 1)] = burst(
            buffOrder=[0, 0, 0], valueType=[12, 12, 99], modifyValue=[1.9, -.9, 500])
        self.assertEqual(burst_parameters(self.tables, self.costume, 0, 1).turns, 1)

    def test_battle_area_range_override_precedes_nodes_and_bursts(self):
        self.tables.data['BuffTable'][10].classType = 'BattleAreaBuff'
        self.tables.data['BuffTable'][10].buffValue = 1
        self.tables.data['CostumeNodeTable'][(1, 1)] = N(nodeType=7, attackRange=4, attackRangeCount=2)
        self.tables.data['CostumeBurstTable'][(1, 1)] = burst(modifyAttackRange=25, modifyAttackRangeCount=1)
        config = resolve_skill(self.tables, self.costume, active_node_ids=[1], burst_level=1,
            dynamic_sp_adjustment=0, dynamic_cooldown_decrease=0)
        self.assertEqual((config.attack_range, config.attack_range_count), (6, 1))


class DynamicSkillTests(unittest.TestCase):
    def effect(self, kind, value, *, subtype=0, maximum=0, activation=0):
        row = buff(1, classType=kind, subType=subtype, buffValue=value, overLapMax=maximum, overLapCount=3)
        return EffectState(row, EffectParameters.from_table(row), activation_turn=activation)

    def test_sp_activation_and_raw_value_use(self):
        effects = [self.effect('SpReduction', -2.9, maximum=10, activation=4),
                   self.effect('SpReduction', 1.9, activation=1)]
        limits = N(SpReductionMin=-10, SpReductionMax=10)
        self.assertEqual(dynamic_sp_adjustment(effects, 3, limits), 1)
        self.assertEqual(dynamic_sp_adjustment(effects, 4, limits), -1)

    def test_cooldown_peak_only_applies_to_skills_with_history(self):
        effects = [self.effect('CoolTimeChange', 2.9, subtype=2, maximum=10)]
        history, peaks = {1: 3}, {1: 10, 2: 20}
        self.assertEqual(dynamic_cooldown_decrease(effects, 1, history, peaks), 10)
        self.assertEqual(dynamic_cooldown_decrease(effects, 2, history, peaks), 8)
        remember_cooldown_decrease(effects, history, peaks)
        self.assertEqual(peaks, {1: 10, 2: 20})

    def test_dynamic_resolution_matches_uncached_action_formula(self):
        tables = Tables()
        tables.data['CostumeBurstTable'][(1, 1)] = burst(spReqCount=2)
        tables.data['CostumeNodeTable'][(1, 1)] = N(nodeType=5, spDecreaseValue=5)
        for sp in range(-5, 6):
            for cd in (0, 3, 100):
                kwargs = dict(active_node_ids=[1], burst_level=1)
                static = resolve_skill(tables, N(id=1, level=5), **kwargs,
                    dynamic_sp_adjustment=0, dynamic_cooldown_decrease=0)
                expected = resolve_skill(tables, N(id=1, level=5), **kwargs,
                    dynamic_sp_adjustment=sp, dynamic_cooldown_decrease=cd)
                self.assertEqual(with_dynamic_modifiers(static, sp_adjustment=sp,
                    cooldown_decrease=cd), expected)


if __name__ == '__main__':
    unittest.main()
