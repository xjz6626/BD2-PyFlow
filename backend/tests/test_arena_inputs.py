import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from battle_engine.inputs import BattleInputError, PvpInput, team_source
from battle_engine.runtime import PvpBattle


class ArenaInputTests(unittest.TestCase):
    def setUp(self):
        rows = {
            'CharTable': {114: NS(uniqueCharId=11, defaultCostumeId=1101)},
            'CostumeTable': {1101: NS(useUniqueCharId=11),
                             1107: NS(useUniqueCharId=11),
                             67502: NS(useUniqueCharId=675)},
        }
        self.tables = NS(get=lambda name, key: rows[name][key])
        self.character = pb.CharDBInfo(inven_index=900000101, id=114,
                                      use_costume=900000103, level=100)
        self.costumes = [pb.CostumeDBInfo(inven_index=900000102, id=1101, level=5),
                         pb.CostumeDBInfo(inven_index=900000103, id=1107, level=5)]
        self.entry = pb.PvpBattleUserDeckInfo(char_inven_index=900000101,
            costume_inven_index=900000104, position=7, sequence=3)

    def team(self, *, opponent=True):
        return team_source(self.tables, [self.entry], [self.character],
                           self.costumes, [], [], [], opponent=opponent)

    def test_missing_enemy_costume_uses_client_default_without_inventory_upgrade(self):
        before = [m.SerializeToString() for m in (self.entry, self.character, *self.costumes)]
        team = self.team()
        actor = team.actors[0]
        self.assertEqual(actor.costume, pb.CostumeDBInfo(id=1101))
        self.assertEqual(actor.available_costumes, (pb.CostumeDBInfo(id=1101),))
        self.assertEqual(actor.deck.costume_inven_index, 900000104)
        self.assertEqual(team.inventory_costumes, tuple(self.costumes))
        self.assertEqual(before, [m.SerializeToString()
                                for m in (self.entry, self.character, *self.costumes)])

    def test_present_enemy_costume_keeps_saved_selection(self):
        self.entry.costume_inven_index = 900000102
        self.assertEqual(self.team().actors[0].costume, self.costumes[0])

    def test_missing_own_costume_still_fails(self):
        with self.assertRaisesRegex(BattleInputError, 'absent from its current snapshot'):
            self.team(opponent=False)

    def test_missing_enemy_character_still_fails(self):
        self.entry.char_inven_index = 999
        with self.assertRaisesRegex(BattleInputError, 'absent from its current snapshot'):
            self.team()

    def test_cross_character_enemy_costume_still_fails(self):
        self.costumes.append(pb.CostumeDBInfo(inven_index=900000104, id=67502))
        with self.assertRaisesRegex(BattleInputError, 'does not belong'):
            self.team()

    def test_missing_enemy_queue_and_priority_references_still_fail(self):
        self.entry.costume_seq.add(costume_inven_index=900000104)
        with self.assertRaisesRegex(BattleInputError, 'Missing selected costume sequence entry'):
            self.team()
        self.entry.ClearField('costume_seq')
        self.entry.priority_skill.add(costume_inven_index=900000104)
        with self.assertRaisesRegex(BattleInputError, 'Missing priority skill costume'):
            self.team()

    def test_duplicate_enemy_inventory_and_deck_still_fail(self):
        self.costumes.append(self.costumes[0])
        with self.assertRaisesRegex(BattleInputError, 'Duplicate input inventory index'):
            self.team()
        self.costumes.pop()
        with self.assertRaisesRegex(BattleInputError, 'Duplicated active position or character'):
            team_source(self.tables, [self.entry, self.entry], [self.character],
                        self.costumes, [], [], [], opponent=True)

    def test_matching_applies_default_only_to_opponent(self):
        own = pb.PvpBattleDeckInfoResponse(attack_deck_info=[self.entry])
        own.attack_deck_info[0].costume_inven_index = 900000102
        chars = pb.CharInfoResponse(char_info=[self.character])
        costumes = pb.CostumeInfoResponse(costume_info=self.costumes)
        matching = pb.PvpBattleMatchingResponse(battle_random_seed=123,
            enemy_deck_info=[self.entry], enemy_char_info=[self.character],
            enemy_costume_info=self.costumes)
        result = PvpInput.from_messages(self.tables, matching, own, chars, costumes,
                                       pb.EquipInfoResponse(), pb.CharAwakeInfoResponse())
        self.assertEqual(result.blue.actors[0].costume, self.costumes[0])
        self.assertEqual(result.red.actors[0].costume, pb.CostumeDBInfo(id=1101))
        own.attack_deck_info[0].costume_inven_index = 900000104
        with self.assertRaisesRegex(BattleInputError, 'absent from its current snapshot'):
            PvpInput.from_messages(self.tables, matching, own, chars, costumes,
                                  pb.EquipInfoResponse(), pb.CharAwakeInfoResponse())


    def test_default_costumes_with_zero_inventory_index_have_distinct_programs(self):
        battle = PvpBattle.__new__(PvpBattle)
        battle.tables = self.tables
        battle.programs = {}
        first, second = pb.CostumeDBInfo(id=1101), pb.CostumeDBInfo(id=67501)
        battle.shared_potential = {('red', 0, 1101): {'first': 1},
                                   ('red', 0, 67501): {'second': 2}}
        with patch('battle_engine.runtime.resolve_skill', side_effect=['first', 'second']), \
             patch('battle_engine.runtime.resolve_effect_graph',
                   return_value=NS(roots=(), walk=lambda: ())) as graph:
            self.assertEqual(battle.costume_program('red', first, 0), ('first', ()))
            self.assertEqual(battle.costume_program('red', second, 0), ('second', ()))
            self.assertEqual(battle.costume_program('red', first, 0), ('first', ()))
        self.assertEqual([c.kwargs['shared_potential'] for c in graph.call_args_list],
                         [{'first': 1}, {'second': 2}])


if __name__ == '__main__':
    unittest.main()
