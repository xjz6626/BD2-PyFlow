"""Source-backed RogueLike deck save boundaries; no game IO or host required."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_permanent_combat import _configuration
from game_workflows import WorkflowPrecondition
from permanent_combat_rules import signature,validate_roguelike_deck


class RogueLikeConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.characters=[pb.CharDBInfo(inven_index=i,id=100+i)for i in range(1,7)]
        self.deck=[pb.DeckDBInfo(char_inven_index=i,position=position,sequence=i)
                   for i,position in enumerate((0,3,6,9,11),1)]

    def test_full_party_uses_all_four_rows_and_row_order_is_not_sequence(self):
        self.assertEqual(len(validate_roguelike_deck(list(reversed(self.deck)),self.characters)),5)

    def test_invalid_sequence_zero_negative_duplicate_and_gap_are_rejected(self):
        for sequence in (0,-1,4,6):
            self.deck[-1].sequence=sequence
            with self.subTest(sequence=sequence),self.assertRaisesRegex(WorkflowPrecondition,'出手顺序'):
                validate_roguelike_deck(self.deck,self.characters)

    def test_geometry_rejects_duplicate_or_out_of_bounds_but_keeps_reserves(self):
        for position in (0,12,99):
            self.deck[-1].position=position
            with self.subTest(position=position),self.assertRaisesRegex(WorkflowPrecondition,'0–11'):
                validate_roguelike_deck(self.deck,self.characters)
        self.deck[-1].position=11
        self.deck.append(pb.DeckDBInfo(char_inven_index=6,position=-1,sequence=0))
        self.assertEqual(len(validate_roguelike_deck(self.deck,self.characters)),5)

    def test_ownership_and_character_count_remain_restricted_to_current_run(self):
        for deck in ([],self.deck+[pb.DeckDBInfo(char_inven_index=6,position=10,sequence=6)]):
            with self.assertRaises(WorkflowPrecondition):validate_roguelike_deck(deck,self.characters)
        self.deck[0].char_inven_index=99
        with self.assertRaises(WorkflowPrecondition):validate_roguelike_deck(self.deck,self.characters)
        self.deck[0].char_inven_index=2
        with self.assertRaises(WorkflowPrecondition):validate_roguelike_deck(self.deck,self.characters)

    def service(self,directory,deck):
        before=pb.EvilCastleRogueLikeInfoResponse(char_info=self.characters)
        after=pb.EvilCastleRogueLikeInfoResponse(char_info=self.characters,deck_info=deck)
        service=Mock();service.api.client=NS(directory=directory,state_context={})
        service.read.side_effect=[before,after]
        service.mutation.return_value=pb.EvilCastleRogueLikeDeckSaveResponse()
        service.export.side_effect=lambda value:value
        service.verified.side_effect=lambda name,value,checks:dict(value,checks=list(checks))
        configuration=dict(deck_info=[dict(char_inven_index=str(row.char_inven_index),
            position=row.position,sequence=row.sequence)for row in deck])
        return service,dict(expected=signature(before),configuration=configuration)

    def test_legal_twelfth_cell_and_contiguous_order_save_once_and_postcheck(self):
        with tempfile.TemporaryDirectory()as directory:
            service,value=self.service(directory,self.deck)
            result=_configuration(service,'roguelike_team',value)
            self.assertEqual(result['checks'],['deck'])
            service.mutation.assert_called_once()
            self.assertEqual(service.mutation.call_args.args,('EvilCastleRogueLikeDeckSave',))
            self.assertEqual(list(service.mutation.call_args.kwargs['request'].deck_info),self.deck)

    def test_bad_position_or_sequence_never_creates_a_send_claim(self):
        for position,sequence in ((12,5),(11,0),(11,6),(11,4)):
            self.deck[-1].position=position;self.deck[-1].sequence=sequence
            with self.subTest(position=position,sequence=sequence),tempfile.TemporaryDirectory()as directory:
                service,value=self.service(directory,self.deck)
                with self.assertRaises(WorkflowPrecondition):_configuration(service,'roguelike_team',value)
                service.mutation.assert_not_called()
                self.assertEqual(list(Path(directory).glob('*claim*')),[])


if __name__=='__main__':unittest.main()
