import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from battle_engine.action_extras import assign_remaining_sp, is_remaining_sp_skill


def definition(class_type='DotDamage', subtype=40):
    return NS(row=NS(classType=class_type, subType=subtype))


class RemainingSPTests(unittest.TestCase):
    def test_detects_exact_subtype_among_prepared_roots(self):
        self.assertTrue(is_remaining_sp_skill([definition('StatBuff',0),definition()]))
        self.assertFalse(is_remaining_sp_skill([definition(subtype=41),definition(subtype=42)]))
        self.assertFalse(is_remaining_sp_skill([definition('BuffParent',40)]))
        self.assertFalse(is_remaining_sp_skill([]))

    def test_first_prepared_match_receives_entire_remaining_balance(self):
        normal = NS(selected_skill=None,remaining_sp=7)
        first = NS(selected_skill=(None,None,[definition()]),remaining_sp=9)
        second = NS(selected_skill=(None,None,[definition()]),remaining_sp=8)
        self.assertEqual(assign_remaining_sp([normal,first,second],5),(first,5))
        self.assertEqual((normal.remaining_sp,first.remaining_sp,second.remaining_sp),(7,5,8))

    def test_zero_is_assigned_and_negative_never_charged(self):
        actor = NS(selected_skill=(None,None,[definition()]),remaining_sp=9)
        self.assertEqual(assign_remaining_sp([actor],0),(actor,0))
        self.assertEqual(actor.remaining_sp,0)
        self.assertEqual(assign_remaining_sp([actor],-1),(actor,0))
        self.assertEqual(actor.remaining_sp,-1)
        self.assertEqual(assign_remaining_sp([],5),(None,0))


if __name__ == '__main__':
    unittest.main()
