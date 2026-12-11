"""Current-season golden-arena configuration checks without game IO."""
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from game_workflows import WorkflowPrecondition
from permanent_combat_rules import (colosseum_season_rules,colosseum_costs,
    colosseum_bless_limits,validate_colosseum_deck,validate_colosseum_bless,
    colosseum_bless_options)


class ColosseumSeasonRulesTests(unittest.TestCase):
    def setUp(self):
        self.rules={}
        self.set_rule(1,[5,5]);self.set_rule(2,[7]);self.set_rule(14,[6]);self.set_rule(15,[8])
        self.set_rule(29,[4,6,18,20]);self.set_rule(30,[]);self.set_rule(31,[]);self.set_rule(32,[240])
        self.values={
            'ColosseumSeasonTable':{50:NS(ruleGroupId=26),51:NS(ruleGroupId=27)},
            'ColosseumRuleGroupTable':self.rules,
            'ColosseumDefaultTable':{0:NS(costDefault=30)},
            'ColosseumBlessTable':{1:NS(id=1,relicId=1001,usePoint=2),2:NS(id=2,relicId=1002,usePoint=5)}}
        self.tables=Mock();self.tables.rows.side_effect=lambda name:self.values[name]
        self.costumes=[pb.CostumeDBInfo(inven_index=100+i,id=1000+i)for i in range(1,9)]
        self.decks=[pb.ColosseumDeckInfo(char_inven_index=i,costume_inven_index=100+i,position=pos,sequence=i)
            for i,pos in enumerate([0,1,2,3,5,7,24],1)]
        self.popularity=pb.PopularCostumeInfoResponse()

    def set_rule(self,kind,values,group=26):
        self.rules[(group,kind)]=NS(groupId=group,ruleType=kind,ruleValue=list(values))

    def test_current_group_has_5_by_5_seven_characters_and_240_budget(self):
        self.set_rule(1,[3,4],group=99)
        rules=colosseum_season_rules(self.tables,50)
        self.assertEqual((rules['columns'],rules['rows'],rules['max_characters'],rules['cost_limit']),(5,5,7,240))
        checked=validate_colosseum_deck(self.tables,self.decks,self.costumes,50,self.popularity)
        self.assertEqual((checked['active_count'],checked['total_cost']),(7,210))

    def test_missing_optional_rules_use_original_defaults(self):
        rules=colosseum_season_rules(self.tables,51)
        self.assertEqual((rules['columns'],rules['rows'],rules['max_characters'],rules['cost_limit']),(3,4,5,None))
        self.assertEqual(rules['bless_limits'],dict(attack=0,defense=0))
        self.assertEqual(validate_colosseum_bless(self.tables,{0:[],1:[]},51),dict(attack=0,defense=0))
        with self.assertRaises(WorkflowPrecondition):validate_colosseum_bless(self.tables,{0:[1],1:[]},51)

    def test_missing_season_or_malformed_rule_fails_before_send(self):
        with self.assertRaises(WorkflowPrecondition):colosseum_season_rules(self.tables,999)
        self.set_rule(1,[5])
        with self.assertRaises(WorkflowPrecondition):colosseum_season_rules(self.tables,50)

    def test_eighth_character_is_rejected_for_this_season(self):
        self.decks.append(pb.ColosseumDeckInfo(char_inven_index=8,costume_inven_index=108,position=8,sequence=8))
        with self.assertRaises(WorkflowPrecondition):validate_colosseum_deck(self.tables,self.decks,self.costumes,50,self.popularity)

    def test_grid_uses_current_size_and_rejects_disabled_cells(self):
        for position in (4,6,18,20,25):
            self.decks[-1].position=position
            with self.assertRaises(WorkflowPrecondition):validate_colosseum_deck(self.tables,self.decks,self.costumes,50,self.popularity)
        self.decks[-1].position=24
        self.assertEqual(validate_colosseum_deck(self.tables,self.decks,self.costumes,50,self.popularity)['active_count'],7)

    def test_sequence_is_one_based_contiguous_and_independent_of_row_order(self):
        self.decks.reverse()
        self.assertEqual(validate_colosseum_deck(self.tables,self.decks,self.costumes,50,self.popularity)['active_count'],7)
        for invalid in (0,-1,6,8):
            self.decks[0].sequence=invalid
            with self.subTest(sequence=invalid),self.assertRaisesRegex(WorkflowPrecondition,'出手顺序'):
                validate_colosseum_deck(self.tables,self.decks,self.costumes,50,self.popularity)

    def test_off_grid_reserve_does_not_take_an_active_sequence(self):
        self.decks.append(pb.ColosseumDeckInfo(char_inven_index=8,costume_inven_index=108,position=-1,sequence=0))
        self.assertEqual(validate_colosseum_deck(self.tables,self.decks,self.costumes,50,self.popularity)['active_count'],7)

    def test_server_cost_is_authoritative_and_missing_costume_uses_default(self):
        self.popularity.info.add(id=1001,cost=100,rank=999)
        self.assertEqual(colosseum_costs(self.tables,self.popularity)['by_costume_id'][1001],100)
        with self.assertRaises(WorkflowPrecondition):validate_colosseum_deck(self.tables,self.decks,self.costumes,50,self.popularity)
        self.popularity.info[0].cost=60
        self.assertEqual(validate_colosseum_deck(self.tables,self.decks,self.costumes,50,self.popularity)['total_cost'],240)

    def test_reserve_costume_still_counts_like_original_1932A(self):
        self.popularity.info.add(id=1008,cost=50)
        self.decks.append(pb.ColosseumDeckInfo(char_inven_index=8,costume_inven_index=108,position=-1,sequence=8))
        with self.assertRaises(WorkflowPrecondition):validate_colosseum_deck(self.tables,self.decks,self.costumes,50,self.popularity)

    def test_budget_requires_actual_typed_current_cost_response(self):
        with self.assertRaises(WorkflowPrecondition):validate_colosseum_deck(self.tables,self.decks,self.costumes,50,None)
        for entries in ([dict(id=1,cost=-1)],[dict(id=1,cost=30),dict(id=1,cost=40)]):
            with self.assertRaises(WorkflowPrecondition):colosseum_costs(self.tables,pb.PopularCostumeInfoResponse(info=entries))

    def test_costume_ban_uses_design_id_not_owned_inventory_id(self):
        self.set_rule(30,[1001])
        with self.assertRaises(WorkflowPrecondition):validate_colosseum_deck(self.tables,self.decks,self.costumes,50,self.popularity)
        self.set_rule(30,[101])
        self.assertEqual(validate_colosseum_deck(self.tables,self.decks,self.costumes,50,self.popularity)['total_cost'],210)

    def test_blessing_sides_have_separate_budgets_and_bans(self):
        self.assertEqual(colosseum_bless_limits(self.tables,50),dict(attack=6,defense=8))
        self.assertEqual(validate_colosseum_bless(self.tables,{0:[2],1:[1,2]},50),dict(attack=6,defense=8))
        with self.assertRaises(WorkflowPrecondition):validate_colosseum_bless(self.tables,{0:[1,2],1:[]},50)
        self.set_rule(31,[2])
        for groups in ({0:[2],1:[]},{0:[],1:[2]}):
            with self.assertRaises(WorkflowPrecondition):validate_colosseum_bless(self.tables,groups,50)

    def test_blessing_text_uses_relic_mapping_and_name_text_table(self):
        self.set_rule(31,[2])
        self.tables.get.side_effect=lambda name,ident:NS(relicNameTextId=ident*10,relicDescTextId=ident*10+1,relicIcon='icon')
        catalog=Mock();catalog.text.side_effect=lambda table,ident:(f'name-{ident}','text_cn')if table=='NameTextTable'else(None,None)
        values=colosseum_bless_options(self.tables,catalog,50)
        self.assertEqual(values[0]['name'],'name-10010')
        self.assertEqual(values[0]['description'],'name-10011')
        self.assertEqual([v['banned']for v in values],[False,True])
        self.tables.get.assert_any_call('RLRelicTable',1001)


if __name__=='__main__':unittest.main()
