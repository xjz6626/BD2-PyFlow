"""Offline permanent-content identities, payment and typed workflow checks."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from game_workflows import WorkflowPrecondition,WorkflowFailure
from permanent_combat_rules import (colosseum_postcheck,verified_colosseum,normalize_permanent,
    permanent_character,validate_totalwar_deck,validate_connections)
from assistant_permanent_combat import run_colosseum,_opponent_pair,_configuration


def user(vp=100,wins=0,losses=0):
    return pb.ColosseumUserInfoResponse(season=4,base_info=dict(vp=vp,win_count=wins,lose_count=losses))


def charge(n):
    return pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=52,item_count=n))])


def final():
    return pb.BattleVerifyStateResponse(state=3,team_type=1,
        blue_char_info=[dict(inven_index=10,id=100,costume_inven_index=11,costume_id=101,hp=1)],
        red_char_info=[dict(inven_index=20,id=200,costume_inven_index=21,costume_id=201,hp=0)])


class PermanentContentTests(unittest.TestCase):
    def test_negative_expiry_sentinel_keeps_permanent_characters(self):
        row=NS(type=0,usePackTemporary=0)
        for expiry in (-32400000,0):self.assertTrue(permanent_character(row,pb.CharDBInfo(expiry_time=expiry)))
        self.assertFalse(permanent_character(row,pb.CharDBInfo(expiry_time=1)))
        self.assertFalse(permanent_character(NS(type=0,usePackTemporary=1),pb.CharDBInfo(expiry_time=-32400000)))

    def test_totalwar_support_has_no_invented_hundred_costume_limit(self):
        tables=Mock();tables.get.side_effect=lambda name,key:NS(uniqueCharId=1)if name=='CharTable'else NS(useUniqueCharId=1)
        characters=pb.CharInfoResponse(char_info=[dict(inven_index=10,id=100)])
        costumes=pb.CostumeInfoResponse(costume_info=[dict(inven_index=i,id=i+1000)for i in range(1,158)])
        rows=[pb.TotalWarDeckDBInfo(play_type=0 if i<=20 else 1,inven_index=i,char_inven_index=10)for i in range(1,158)]
        self.assertEqual(len(validate_totalwar_deck(tables,rows,characters,costumes)),157)

    def test_connect_potential_must_be_owned_and_same_character(self):
        tables=Mock();tables.get.return_value=NS(uniqueCharId=1)
        tables.rows.return_value={101:NS(useUniqueCharId=1,connectedCostumeDesignId=[101]),201:NS(useUniqueCharId=2,connectedCostumeDesignId=[201])}
        characters=pb.CharInfoResponse(char_info=[dict(inven_index=10,id=100)])
        costumes=pb.CostumeInfoResponse(costume_info=[dict(inven_index=11,id=101),dict(inven_index=21,id=201)])
        row=pb.ContentsCharItemInfo(char_inven_index=10,connect_potential_costume=101)
        validate_connections(tables,[row],characters,costumes)
        for ident in (102,201):
            row.connect_potential_costume=ident
            with self.assertRaises(WorkflowPrecondition):validate_connections(tables,[row],characters,costumes)

    def test_colosseum_actual_client_clamp_then_continue_bonus(self):
        r=pb.ColosseumBattleEndResponse(battle_result=2,change_vp=20,continue_win_vp=3)
        self.assertTrue(colosseum_postcheck(user(5),user(3,losses=1),r,2,1,0)['verified'])
        self.assertFalse(colosseum_postcheck(user(5),user(0,losses=1),r,2,1,0)['verified'])

    def test_verified_state_must_match_this_exact_deck(self):
        self.assertTrue(verified_colosseum(final(),{(10,100,11,101)},{(20,200,21,201)}))
        self.assertFalse(verified_colosseum(final(),{(11,100,11,101)},{(20,200,21,201)}))
        stale=final();stale.state=2
        self.assertFalse(verified_colosseum(stale,{(10,100,11,101)},{(20,200,21,201)}))

    def test_opponent_reserve_roster_is_not_expected_on_field(self):
        enemy=pb.ColosseumMatchEnemyInfo(enemy_deck_info=[dict(char_inven_index=20,costume_inven_index=30,position=0)],
            enemy_char_info=[dict(inven_index=20,id=200),dict(inven_index=21,id=201)],enemy_costume_info=[dict(inven_index=30,id=301)])
        self.assertEqual(_opponent_pair(enemy),{(20,200,30,301)})
        enemy.enemy_deck_info[0].char_inven_index=22
        with self.assertRaises(WorkflowFailure):_opponent_pair(enemy)

    def test_free_match_typed_send_and_full_postcheck(self):
        with tempfile.TemporaryDirectory()as directory:
            service=Mock()
            service.api.client=NS(directory=Path(directory),state_context={'owner':'opaque'})
            service.stopped.return_value=False
            service.tables.rows.side_effect=lambda name:{
                'ColosseumDefaultTable':{0:NS(VP_Min=0,costDefault=30)},
                'ColosseumSeasonTable':{4:NS(ruleGroupId=1)},
                'ColosseumRuleGroupTable':{},
            }[name]
            service.tables.get.side_effect=lambda name,key:NS(uniqueCharId=1)if name=='CharTable'else NS(useUniqueCharId=1)
            enemy=pb.ColosseumMatchEnemyInfo(enemy_owner_index=77,
                enemy_deck_info=[dict(char_inven_index=20,costume_inven_index=21,position=0)],enemy_char_info=[dict(inven_index=20,id=200)],
                enemy_costume_info=[dict(inven_index=21,id=201)])
            reads={
                'BattleVerifyState':iter([pb.BattleVerifyStateResponse(state=3),final(),final(),final(),pb.BattleVerifyStateResponse(state=3)]),
                'ChargeCostInfo':iter([pb.ChargeCostInfoResponse(),charge(1),charge(0)]),'ColosseumUserInfo':iter([user(),user(120,1)]),
                'ColosseumDeckInfo':iter([pb.ColosseumDeckInfoResponse(deck_info=[dict(char_inven_index=10,costume_inven_index=11,position=0,sequence=1)])]),
                'CharInfo':iter([pb.CharInfoResponse(char_info=[dict(inven_index=10,id=100)])]),
                'CostumeInfo':iter([pb.CostumeInfoResponse(costume_info=[dict(inven_index=11,id=101)])]),
                'ColosseumBlessInfo':iter([pb.ColosseumBlessInfoResponse()]),
            }
            service.read.side_effect=lambda name,**kw:next(reads[name])
            response={'ColosseumBattleMatching':pb.ColosseumBattleMatchingResponse(enemyInfo=[enemy]),
                'ColosseumBattleStart':pb.ColosseumBattleStartResponse(enemy_info=enemy),
                'ColosseumBattleEnd':pb.ColosseumBattleEndResponse(battle_result=1,change_vp=20),
                'BattleExit':pb.BattleExitResponse()}
            service.mutation.side_effect=lambda name,**kw:response[name]
            service.export.side_effect=lambda x:x
            result=run_colosseum(service,{'count':1})
            self.assertEqual(result['completed'],1)
            self.assertEqual([x.args[0]for x in service.mutation.call_args_list],list(response))
            for call in service.mutation.call_args_list:
                self.assertIsInstance(call.kwargs['request'],getattr(pb,call.args[0]+'Request'))
            self.assertEqual(len(list(Path(directory).glob('*-claim.private.json'))),4)
            self.assertTrue(all(result['matches'][0]['checks'].values()))

    def test_empty_free_balance_never_matches_or_spends(self):
        with tempfile.TemporaryDirectory()as directory:
            service=Mock();service.api.client=NS(directory=directory,state_context={})
            service.stopped.return_value=False;service.tables.rows.return_value={1:NS(VP_Min=0)}
            service.read.side_effect=[pb.BattleVerifyStateResponse(state=3),pb.ChargeCostInfoResponse(),charge(0)]
            service.export.side_effect=lambda x:x
            self.assertEqual(run_colosseum(service,{'count':4})['completed'],0)
            service.mutation.assert_not_called()


if __name__=='__main__':unittest.main()
