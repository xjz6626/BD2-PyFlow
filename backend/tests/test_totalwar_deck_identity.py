"""Only the server's outer character-loadout row order is immaterial."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from battle_engine.inputs import clone
from permanent_combat_rules import totalwar_contents_equal,totalwar_deck_equal


class TotalWarDeckIdentityTests(unittest.TestCase):
    def setUp(self):
        self.expected=pb.TotalWarDeckInfoResponse(
            deck_info=[dict(inven_index=101,char_inven_index=10),dict(inven_index=201,char_inven_index=20,play_type=1)],
            contents_item_info=[dict(char_inven_index=10,connect_potential_costume=102,
                equip_info=[dict(equip_type=0,equip_inven_index=500),dict(equip_type=1,equip_inven_index=501)]),
                dict(char_inven_index=20,connect_potential_costume=202)])
        self.observed=clone(self.expected)
        rows=list(self.observed.contents_item_info);del self.observed.contents_item_info[:]
        self.observed.contents_item_info.extend(reversed(rows))

    def test_reordered_character_rows_preserve_exact_identity(self):
        self.assertNotEqual(self.expected,self.observed)
        self.assertTrue(totalwar_deck_equal(self.expected,self.observed))

    def test_deck_order_remains_strict(self):
        rows=list(self.observed.deck_info);del self.observed.deck_info[:];self.observed.deck_info.extend(reversed(rows))
        self.assertFalse(totalwar_deck_equal(self.expected,self.observed))

    def test_equipment_order_connection_and_unknown_fields_remain_strict(self):
        for change in ('equipment_order','equipment_value','connection','unknown_row','unknown_root'):
            with self.subTest(change=change):
                observed=clone(self.observed);row=observed.contents_item_info[1]
                if change=='equipment_order':
                    rows=list(row.equip_info);del row.equip_info[:];row.equip_info.extend(reversed(rows))
                elif change=='equipment_value':row.equip_info[0].equip_inven_index+=1
                elif change=='connection':row.connect_potential_costume+=1
                elif change=='unknown_row':row.MergeFromString(b'\xa0\x06\x01')
                else:observed.MergeFromString(b'\xa0\x06\x01')
                self.assertFalse(totalwar_deck_equal(self.expected,observed))

    def test_missing_extra_and_duplicate_identities_are_rejected(self):
        for change in ('missing','extra','duplicate','duplicate_both'):
            with self.subTest(change=change):
                expected=clone(self.expected);observed=clone(self.observed)
                if change=='missing':del observed.contents_item_info[0]
                elif change=='extra':observed.contents_item_info.add(char_inven_index=30)
                else:
                    observed.contents_item_info.append(observed.contents_item_info[0])
                    if change=='duplicate_both':expected.contents_item_info.append(expected.contents_item_info[1])
                self.assertFalse(totalwar_deck_equal(expected,observed))

    def test_equal_unknown_fields_are_preserved_rather_than_discarded(self):
        self.expected.contents_item_info[0].MergeFromString(b'\xa0\x06\x01')
        self.observed.contents_item_info[1].MergeFromString(b'\xa0\x06\x01')
        self.expected.MergeFromString(b'\xa0\x06\x01');self.observed.MergeFromString(b'\xa0\x06\x01')
        self.assertTrue(totalwar_deck_equal(self.expected,self.observed))
        self.assertTrue(totalwar_contents_equal([],[]))


if __name__=='__main__':unittest.main()
