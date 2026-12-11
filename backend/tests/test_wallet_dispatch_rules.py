"""Offline rules, no game client, session restore or sockets."""
from pathlib import Path
from types import SimpleNamespace as N
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_wallet import login_wallet_snapshot, wallet_cost_gate
from dispatch_rules import dispatch_options, dispatch_plan


NOW = 1_794_805_000_000
CONTEXT = dict(account='account-hash-a', data_version='design-2.38.11', server_time=str(NOW))


def current_wallet(value=20):
    return dict(balances={'12': value}, account=CONTEXT['account'], data_version=CONTEXT['data_version'],
                source='LoginUser.user_info', observed_at='2026-11-16T12:00:00+08:00',
                server_time=NOW, validity='valid')


class Tables:
    def __init__(self):
        self.data = {
            'CharTable': {1: N(talentId=1801), 2: N(talentId=1802), 3: N(talentId=1001)},
            'TalentTable': {1801: N(classType=18, talentSkillGroupId=1801),
                            1802: N(classType=18, talentSkillGroupId=1802),
                            1001: N(classType=9, talentSkillGroupId=1001)},
            'TalentSkillTable': {
                (1801, 1): N(classType=18, groupId=1801, id=1, catalystValue=5, valueList=[1, 0]),
                (1801, 2): N(classType=18, groupId=1801, id=2, catalystValue=5, valueList=[2, 11]),
                (1802, 1): N(classType=18, groupId=1802, id=1, catalystValue=7, valueList=[21]),
            },
            'DispatchTable': {1: N(id=1, prefabName='Cat01', dispatchLevel=1),
                              2: N(id=2, prefabName='Cat01', dispatchLevel=2),
                              11: N(id=11, prefabName='Cat02', dispatchLevel=99),
                              21: N(id=21, prefabName='Glutti01', dispatchLevel=1)},
        }

    def rows(self, name):
        return self.data[name]


class WalletRulesTests(unittest.TestCase):
    def test_login_snapshot_whitelists_values_and_never_copies_credentials(self):
        user=pb.UserDBInfo(user_key='private-test-value', owner_index=999, catalyst=17,
                           bonus_hunting_ap=13, pvp_ticket_stack=11, torch_light_ap=9)
        fact=login_wallet_snapshot(user, '2026-11-16', account='hash', data_version='v')
        self.assertEqual(fact['balances']['12'], 17)
        self.assertEqual(fact['validity'], 'snapshot')
        self.assertNotIn('private-test-value', repr(fact))
        self.assertNotIn('999', repr(fact))
        self.assertNotIn('user_key', repr(fact))

    def test_missing_balance_is_not_insufficient(self):
        for fact in (None, {}, {'balances': {}}, {'balances': {'12': None}}, {'balances': {'12': -1}}):
            with self.subTest(fact=fact):
                gate=wallet_cost_gate(fact, 12, 5, context=CONTEXT)
                self.assertEqual(gate['status'], 'missing_state')
                self.assertIsNone(gate['balance'])

    def test_snapshot_cannot_be_used_even_with_zero_known_balance(self):
        fact=current_wallet(0);fact['validity']='snapshot'
        gate=wallet_cost_gate(fact, 12, 5, context=CONTEXT)
        self.assertEqual(gate['status'], 'missing_state')
        self.assertEqual(gate['balance'], 0)

    def test_authoritative_current_balance_can_show_insufficient(self):
        gate=wallet_cost_gate(current_wallet(0), 12, 5, context=CONTEXT)
        self.assertEqual(gate['status'], 'unavailable')
        self.assertTrue(gate['balance_current'])

    def test_identity_version_age_future_and_unknown_sources_do_not_authorize(self):
        for change in ({'account':'other'}, {'data_version':'other'}, {'server_time':NOW-15_001},
                       {'server_time':NOW+1}, {'server_time':None}, {'source':'estimated-ledger'},
                       {'source':'ChargeCostInfo'}, {'observed_at':None}, {'validity':'projected'}):
            with self.subTest(change=change):
                fact=current_wallet();fact.update(change)
                self.assertEqual(wallet_cost_gate(fact, 12, 5, context=CONTEXT)['status'], 'missing_state')
        self.assertEqual(wallet_cost_gate(current_wallet(),12,5)['status'],'missing_state')

    def test_amount_validation_and_zero_cost(self):
        for kind,amount in [(True,1),(12,True),(12,-1),(12,1.2)]:
            with self.assertRaises(ValueError):wallet_cost_gate(None,kind,amount)
        self.assertTrue(wallet_cost_gate(None,12,0)['available'])


class DispatchRulesTests(unittest.TestCase):
    def setUp(self):
        self.tables=Tables()
        self.chars=pb.CharInfoResponse(char_info=[pb.CharDBInfo(inven_index=101,id=1,talent_level=2),
                                                 pb.CharDBInfo(inven_index=102,id=2,talent_level=1),
                                                 pb.CharDBInfo(inven_index=103,id=3,talent_level=1)])
        self.info=pb.DispatchInfoResponse()

    def plan(self,ids=(2,),**kwargs):
        args=dict(now=NOW, context=CONTEXT, wallet=current_wallet())
        args.update(kwargs)
        return dispatch_plan(self.tables,self.chars,self.info,101,list(ids),**args)

    def test_candidates_come_from_current_skill_not_all_dispatch_rows_or_level(self):
        panel=dispatch_options(self.tables,self.chars,self.info,now=NOW,context=CONTEXT)
        self.assertEqual([o['id'] for o in panel['characters'][0]['options']],[2,11])
        self.assertEqual([o['id'] for o in panel['characters'][1]['options']],[21])
        self.assertEqual(len(panel['characters']),2)
        # Dispatch level 99 is not a fabricated talent-level prerequisite.
        self.assertEqual(panel['characters'][0]['options'][1]['eligibility']['status'],'missing_state')

    def test_cost_is_per_selected_object_but_postcheck_gap_still_blocks_send(self):
        gate=self.plan([2,11])
        self.assertFalse(gate['available'])
        self.assertTrue(gate['payment_eligibility']['available'])
        self.assertEqual(gate['expected_cost'],[dict(type=12,count=10,payment_order=1)])
        self.assertEqual(gate['missing_state'],['wallet.12.post_balance_source'])
        self.assertNotIn('request_parameters',gate)
        self.assertEqual(self.plan([21])['status'],'unavailable')

    def test_zero_cost_design_requires_no_wallet_and_builds_exact_request(self):
        self.tables.data['TalentSkillTable'][(1801,2)].catalystValue=0
        gate=self.plan([2,11],wallet=None)
        self.assertTrue(gate['available'])
        self.assertEqual(gate['request_parameters'],dict(inven_index=101,object_id=[2,11],food_index=0))

    def test_stale_wallet_explains_only_actual_remaining_missing_input(self):
        gate=self.plan(wallet=None)
        self.assertEqual(gate['status'],'missing_state')
        self.assertEqual(gate['missing_state'],['wallet.12.current_balance','wallet.12.post_balance_source'])
        self.assertNotIn('scene',repr(gate))
        self.assertNotIn('request_parameters',gate)

    def test_current_insufficient_wallet_does_not_return_request(self):
        gate=self.plan([2,11],wallet=current_wallet(9))
        self.assertEqual(gate['status'],'unavailable')
        self.assertNotIn('request_parameters',gate)

    def test_current_dispatch_prefab_blocks_another_level(self):
        self.info.dispatch_info.add(id=1,end_time=NOW+1000)
        panel=dispatch_options(self.tables,self.chars,self.info,now=NOW,context=CONTEXT)
        options=panel['characters'][0]['options']
        self.assertEqual([o['id'] for o in options],[1,11])
        self.assertEqual(options[0]['state'],'running')
        self.assertEqual(self.plan([2])['status'],'unavailable')
        self.assertEqual(self.plan([1])['occupied_ids'],[1])

    def test_completed_dispatch_remains_occupied_until_claim_refresh(self):
        self.info.dispatch_info.add(id=1,end_time=NOW)
        gate=self.plan([1])
        self.assertEqual(gate['status'],'unavailable')
        self.assertEqual(gate['claimable_ids'],[1])
        panel=dispatch_options(self.tables,self.chars,self.info,now=NOW,context=CONTEXT)
        self.assertEqual(panel['characters'][0]['options'][0]['state'],'claimable')
        del self.info.dispatch_info[:]
        self.assertTrue(self.plan([2])['payment_eligibility']['available'])

    def test_absent_data_is_not_empty_server_state(self):
        for chars,info,now,missing in [(None,self.info,NOW,'CharInfo'),(self.chars,None,NOW,'DispatchInfo'),
                                     (self.chars,self.info,None,'ServerNowTime')]:
            gate=dispatch_plan(self.tables,chars,info,101,[2],now=now,context=CONTEXT)
            self.assertEqual(gate['status'],'missing_state')
            self.assertIn(missing,gate['missing_state'])
        self.assertTrue(self.plan()['payment_eligibility']['available'])

    def test_unknown_design_rows_fail_closed(self):
        self.info.dispatch_info.add(id=999,end_time=NOW+1)
        self.assertEqual(self.plan()['status'],'unsupported')
        self.info.Clear()
        self.tables.data['TalentSkillTable'][(1801,2)].valueList=[777]
        self.assertEqual(self.plan()['status'],'unsupported')

    def test_missing_talent_level_is_unsupported_not_inventory_failure(self):
        self.chars.char_info[0].talent_level=10
        self.assertEqual(self.plan()['status'],'unsupported')

    def test_invalid_or_repeated_ids_never_build_request(self):
        for ids in ([],[2,2],[0],[True],['2']):
            gate=self.plan(ids)
            self.assertEqual(gate['status'],'unavailable')
            self.assertNotIn('request_parameters',gate)

    def test_no_talent_character_is_unavailable(self):
        gate=dispatch_plan(self.tables,self.chars,self.info,103,[2],now=NOW,context=CONTEXT)
        self.assertEqual(gate['status'],'unavailable')


if __name__=='__main__':
    unittest.main()
