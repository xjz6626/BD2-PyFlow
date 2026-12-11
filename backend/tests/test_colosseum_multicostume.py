"""Golden units are selected costumes, including repeated character IDs."""
from copy import deepcopy
import hashlib
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch
from types import SimpleNamespace as NS

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_permanent_combat import _owned_pair,_opponent_pair
from game_workflows import WorkflowPrecondition,WorkflowFailure
from permanent_combat_rules import verified_colosseum,validate_colosseum_deck


class ColosseumMultiCostumeTests(unittest.TestCase):
    def setUp(self):
        self.tables=Mock();self.tables.get.side_effect=lambda name,key:NS(uniqueCharId=1)if name=='CharTable'else NS(useUniqueCharId=1)
        self.tables.rows.side_effect=lambda name:{'ColosseumSeasonTable':{1:NS(ruleGroupId=1)},
            'ColosseumRuleGroupTable':{}}[name]
        self.chars=[pb.CharDBInfo(inven_index=10,id=100)]
        self.costumes=[pb.CostumeDBInfo(inven_index=11,id=101),pb.CostumeDBInfo(inven_index=12,id=102)]
        self.deck=[pb.ColosseumDeckInfo(char_inven_index=10,costume_inven_index=i,position=i-11,sequence=i-10)for i in (11,12)]
        self.expected={(10,100,11,101),(10,100,12,102)}

    def test_own_same_character_distinct_costumes_are_two_real_units(self):
        self.assertEqual(_owned_pair(self.tables,self.deck,self.chars,self.costumes),self.expected)
        self.assertEqual(validate_colosseum_deck(self.tables,self.deck,self.costumes,1)['active_count'],2)

    def test_same_selected_costume_or_position_or_sequence_is_still_rejected(self):
        for key in ('costume_inven_index','position','sequence'):
            deck=deepcopy(self.deck);setattr(deck[1],key,getattr(deck[0],key))
            with self.subTest(key=key),self.assertRaises(WorkflowPrecondition):_owned_pair(self.tables,deck,self.chars,self.costumes)
        deck=deepcopy(self.deck);deck[1].costume_inven_index=11
        with self.assertRaisesRegex(WorkflowPrecondition,'同一件服装'):validate_colosseum_deck(self.tables,deck,self.costumes,1)

    def test_enemy_same_character_different_selected_costumes_are_not_collapsed(self):
        enemy=pb.ColosseumMatchEnemyInfo(enemy_deck_info=self.deck,enemy_char_info=self.chars,enemy_costume_info=self.costumes)
        self.assertEqual(_opponent_pair(enemy),self.expected)
        for key in ('missing_costume','duplicate_costume','missing_character','duplicate_roster'):
            broken=deepcopy(enemy)
            if key=='missing_costume':del broken.enemy_costume_info[-1]
            elif key=='duplicate_costume':broken.enemy_deck_info[1].costume_inven_index=11
            elif key=='missing_character':broken.enemy_deck_info[1].char_inven_index=999
            else:broken.enemy_char_info.add().CopyFrom(broken.enemy_char_info[0])
            with self.subTest(key=key),self.assertRaises(WorkflowFailure):_opponent_pair(broken)

    def test_terminal_must_contain_every_exact_costume_unit_once(self):
        units=[pb.BattleCharDBInfo(inven_index=c,id=i,costume_inven_index=o,costume_id=s,hp=0)for c,i,o,s in sorted(self.expected)]
        terminal=pb.BattleVerifyStateResponse(state=3,team_type=1,blue_char_info=units,red_char_info=units)
        self.assertTrue(verified_colosseum(terminal,self.expected,self.expected))
        for key in ('missing','extra','duplicate','changed_costume','changed_character'):
            value=deepcopy(terminal)
            if key=='missing':del value.red_char_info[-1]
            elif key=='extra':value.red_char_info.add(inven_index=99,id=100,costume_inven_index=111,costume_id=101)
            elif key=='duplicate':value.red_char_info[-1].CopyFrom(value.red_char_info[0])
            elif key=='changed_costume':value.red_char_info[-1].costume_id+=1
            else:value.red_char_info[-1].inven_index+=1
            with self.subTest(key=key):self.assertFalse(verified_colosseum(value,self.expected,self.expected))

    def test_real_original_start_and_terminal_match_all_seven_enemy_costumes(self):
        base=Path(__file__).resolve().parents[2]/'local-validation/2026-11-18/webui/live'
        original=base/'20261118-014456-635207-63de6e0f32caf9d0'
        started=base/'20261118-015118-238204-5773bb313e8bc745'
        checked=base/'20261118-015227-895728-7133a81c1e597849'
        if not all(p.is_dir()for p in(original,started,checked)):self.skipTest('Local frozen real evidence absent')
        from game_catalog import NameCatalog
        def load(directory,name,cls):
            path=next(directory.glob(name));return cls.FromString(path.read_bytes()),path
        paths=[]
        def read(directory,name,cls):
            value,path=load(directory,name,cls);paths.append(path);return value
        with patch('requests.sessions.Session.request',side_effect=AssertionError('No HTTP in frozen original proof')):
            deck=read(original,'004-ColosseumDeckInfo.response.private.pb',pb.ColosseumDeckInfoResponse)
            chars=read(original,'005-CharInfo.response.private.pb',pb.CharInfoResponse)
            costumes=read(original,'006-CostumeInfo.response.private.pb',pb.CostumeInfoResponse)
            start=read(started,'*-ColosseumBattleStart.response.private.pb',pb.ColosseumBattleStartResponse)
            terminal=read(checked,'*-BattleVerifyState.response.private.pb',pb.BattleVerifyStateResponse)
            hashes={str(p):hashlib.sha256(p.read_bytes()).hexdigest()for p in paths}
            blue=_owned_pair(NameCatalog().tables,deck.deck_info,chars.char_info,costumes.costume_info)
            red=_opponent_pair(start.enemy_info)
            self.assertEqual((len(red),len({r[0]for r in red})),(7,6))
            self.assertTrue(verified_colosseum(terminal,blue,red))
            dropped=deepcopy(terminal)
            repeated=next(r for r in red if sum(v[0]==r[0]for v in red)>1)
            index=next(i for i,r in enumerate(dropped.red_char_info)if(r.inven_index,r.id,r.costume_inven_index,r.costume_id)==repeated)
            del dropped.red_char_info[index]
            self.assertFalse(verified_colosseum(dropped,blue,red))
            self.assertEqual({str(p):hashlib.sha256(p.read_bytes()).hexdigest()for p in paths},hashes)


if __name__=='__main__':unittest.main()
