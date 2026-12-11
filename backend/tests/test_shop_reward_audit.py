from copy import deepcopy
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from shop_reward_audit import verify
from game_workflows import WorkflowFailure


def state():
    return dict(kinds=[4,8,10,11],wallet={'4:0':100,'22:0':1000},items={'8:1':4},
                char_info={},costume_info={},equip_info={})


class ShopAwardTests(unittest.TestCase):
    def test_all_actual_awards_have_exact_independent_deltas(self):
        before=state();after=deepcopy(before);after['wallet']['22:0']=900
        after['wallet']['4:0']=125;after['items']['8:1']=6
        gear=pb.EquipDBInfo(inven_index=777,base_info=pb.EquipBaseInfo(id=1))
        after['equip_info']['777']=gear.SerializeToString().hex()
        bundle=pb.RewardDBInfoBundle(item_info=[pb.ItemDBInfo(type=4,item_count=25),pb.ItemDBInfo(type=8,item_id=1,item_count=2)],equip_info=[gear])
        report=verify(before,after,bundle,'22:0',100)
        self.assertTrue(report['verified']);self.assertEqual(len(report['changes']),4)

    def test_display_original_and_auto_exchange_not_double_counted(self):
        before=state();after=deepcopy(before);after['wallet']['22:0']=950;after['items']['8:1']=6
        reward=pb.ItemDBInfo(type=8,item_id=1,item_count=2)
        bundle=pb.RewardDBInfoBundle(item_info=[reward],view_item_info=[reward],original_item_info=[reward],
            item_auto_exchange_info=[pb.ItemAutoExchangeInfo(original_item_type=11,original_item_id=123,original_item_count=1,
                exchange_item_type=8,exchange_item_id=1,exchange_item_count=2)])
        self.assertTrue(verify(before,after,bundle,'22:0',50)['verified'])

    def test_missing_non_payment_reward_holds_recovery(self):
        before=state();after=deepcopy(before);after['wallet']['22:0']=950
        with self.assertRaises(WorkflowFailure):verify(before,after,pb.RewardDBInfoBundle(item_info=[pb.ItemDBInfo(type=8,item_id=1,item_count=2)]),'22:0',50)

    def test_duplicate_costume_level_change_is_not_a_second_acquisition(self):
        before=state();old=pb.CostumeDBInfo(inven_index=5,id=10,level=1)
        before['costume_info']['5']=old.SerializeToString().hex();after=deepcopy(before)
        old.level=2;after['costume_info']['5']=old.SerializeToString().hex();after['wallet']['22:0']=900
        bundle=pb.RewardDBInfoBundle(item_auto_upgrade_info=[pb.ItemAutoUpgradeInfo(inven_index=5,item_type=11,item_id=10,before_level=1,after_level=2)])
        report=verify(before,after,bundle,'22:0',100)
        self.assertEqual(report['auto_upgrades'],1);self.assertFalse(report['changes'][-1]['acquired'])

    def test_unrelated_inventory_change_is_not_accepted(self):
        before=state();after=deepcopy(before);after['wallet']['22:0']=900;after['items']['8:1']=3
        with self.assertRaises(WorkflowFailure):verify(before,after,pb.RewardDBInfoBundle(),'22:0',100)

    def test_repaid_currency_is_counted_once_as_actual_gain(self):
        before=state();after=deepcopy(before);after['wallet']['22:0']=910
        bundle=pb.RewardDBInfoBundle(repaid_currency=[pb.RewardDBInfo(reward_type=22,reward_count=10)])
        self.assertTrue(verify(before,after,bundle,'22:0',100)['verified'])


if __name__=='__main__':unittest.main()
