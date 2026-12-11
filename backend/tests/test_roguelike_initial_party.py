"""Source final-choice callback ordering, ownership and single-send recovery."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_permanent_combat import _roguelike,roguelike_source_default_deck
from assistant_permanent_recovery import reconcile_permanent
from battle_engine.inputs import clone
from game_workflows import WorkflowFailure,WorkflowPrecondition


CONTEXT=dict(account='offline-account',data_version='offline-version')
VALUE=dict(type=1,id=101)


def states():
    before=pb.EvilCastleRogueLikeInfoResponse(season=32,regular_season=5,level=1,
        rogue_like_gold=30000,re_roll=1,state_info=dict(state=8),
        choice_info=dict(type=1,id=[101,104]),
        char_info=[dict(inven_index=i,id=10+i)for i in (4,2,9,7)],
        costume_info=[dict(inven_index=10+i,id=ident,use_char=i)
            for i,ident in zip((4,2,9,7),(104,304,20501,60502))])
    receipt=pb.EvilCastleRogueLikeSelectRewardResponse(state_info=dict(floor=1),
        costume_info=dict(inven_index=100,id=101,level=2),re_roll=1)
    after=clone(before);after.ClearField('choice_info');after.state_info.CopyFrom(receipt.state_info)
    after.costume_info.add().CopyFrom(receipt.costume_info)
    deck=[pb.DeckDBInfo(char_inven_index=index,position=i,sequence=i+1)
        for i,index in enumerate((4,2,9,7))]
    after.deck_info.extend(deck)
    return before,receipt,after,deck


class InitialPartyTests(unittest.TestCase):
    def service(self,directory,before,receipt,after,deck):
        s=Mock();s.api.client=NS(directory=Path(directory),state_context=dict(CONTEXT))
        s.tables.rows.return_value={0:NS()};s.export.side_effect=lambda x:x
        s.verified.side_effect=lambda name,value,checks:dict(value,checks=checks)
        events=[]
        reads=iter((before,after))
        def read(name,**params):events.append(name);return next(reads)
        def mutation(name,**params):
            events.append(name)
            return receipt if name=='EvilCastleRogueLikeSelectReward'else pb.EvilCastleRogueLikeDeckSaveResponse(deck_info=deck)
        s.read.side_effect=read;s.mutation.side_effect=mutation
        return s,events

    def test_four_characters_five_outfits_are_legal_and_deck_is_saved_before_info(self):
        before,receipt,after,deck=states()
        with tempfile.TemporaryDirectory()as d:
            s,events=self.service(d,before,receipt,after,deck)
            result=_roguelike(s,'roguelike_select',dict(VALUE))
            self.assertEqual(events,['EvilCastleRogueLikeInfo','EvilCastleRogueLikeSelectReward',
                'EvilCastleRogueLikeDeckSave','EvilCastleRogueLikeInfo'])
            self.assertEqual(list(s.mutation.call_args.kwargs['request'].deck_info),deck)
            self.assertEqual(len(list(Path(d).glob('permanent-*-claim.private.json'))),2)
            self.assertEqual(result['after'],after)
            self.assertIn('source_default_deck',result['checks'])
            self.assertEqual(len(before.costume_info),4)

    def test_default_party_merges_new_character_in_source_order_and_respects_relic_limit(self):
        before,receipt,_,_=states()
        receipt.char_info.add(inven_index=99,id=123)
        before.relic_info.add(inven_index=20,id=200)
        tables=Mock();tables.get.side_effect=lambda name,key:NS(relicBuff=[300])if name=='RLRelicTable'else NS(effectType=9,effectValue=2.8)
        deck=roguelike_source_default_deck(tables,before,receipt)
        self.assertEqual([r.char_inven_index for r in deck],[4,2,9])
        self.assertEqual([r.sequence for r in deck],[1,2,3])

    def test_only_choice_closed_on_floor_one_triggers_default_party(self):
        before,receipt,_,_=states();tables=Mock()
        for change in ('choice','floor'):
            current=clone(receipt)
            if change=='choice':current.choice_info.type=1
            else:current.state_info.floor=2
            with self.subTest(change=change):self.assertIsNone(roguelike_source_default_deck(tables,before,current))

    def test_duplicate_outfit_is_blocked_before_claim_but_same_character_is_not(self):
        before,receipt,after,deck=states()
        with tempfile.TemporaryDirectory()as d:
            s,_=self.service(d,before,receipt,after,deck)
            with self.assertRaisesRegex(WorkflowPrecondition,'已持有'):
                _roguelike(s,'roguelike_select',dict(type=1,id=104))
            s.mutation.assert_not_called();self.assertFalse(list(Path(d).glob('*claim*')))

    def test_unknown_decksave_is_not_retried_or_postqueried(self):
        before,receipt,after,deck=states()
        with tempfile.TemporaryDirectory()as d:
            s,events=self.service(d,before,receipt,after,deck)
            s.mutation.side_effect=[receipt,None]
            with self.assertRaises(WorkflowFailure):_roguelike(s,'roguelike_select',dict(VALUE))
            self.assertEqual(s.mutation.call_count,2)
            s.read.assert_called_once_with('EvilCastleRogueLikeInfo')
            self.assertEqual(len(list(Path(d).glob('permanent-*-claim.private.json'))),2)
            case=dict(name='roguelike_select',parameters=dict(VALUE),evidence=d,**CONTEXT)
            s.mutation.reset_mock()
            with self.assertRaisesRegex(ValueError,'未收到回执'):reconcile_permanent(s,case)
            s.mutation.assert_not_called()

    def test_acknowledged_two_packet_recovery_only_queries_and_checks_both_receipts(self):
        before,receipt,after,deck=states()
        with tempfile.TemporaryDirectory()as d:
            s,_=self.service(d,before,receipt,after,deck)
            _roguelike(s,'roguelike_select',dict(VALUE));s.mutation.reset_mock()
            s.read.side_effect=None;s.read.return_value=after;s.read.reset_mock()
            case=dict(name='roguelike_select',parameters=dict(VALUE),evidence=d,**CONTEXT)
            original={p.name:p.read_bytes()for p in Path(d).iterdir()}
            result=reconcile_permanent(s,case)
            self.assertTrue(result['resolved']);self.assertIn('source_default_deck_receipt',result['checks'])
            s.mutation.assert_not_called();s.read.assert_called_once_with('EvilCastleRogueLikeInfo')
            self.assertEqual(original,{p.name:p.read_bytes()for p in Path(d).iterdir()})

    def test_deck_receipt_or_full_snapshot_mismatch_keeps_recovery_unresolved(self):
        for changed in ('receipt','snapshot'):
            before,receipt,after,deck=states()
            with self.subTest(changed=changed),tempfile.TemporaryDirectory()as d:
                s,_=self.service(d,before,receipt,after,deck)
                _roguelike(s,'roguelike_select',dict(VALUE));s.mutation.reset_mock()
                if changed=='receipt':
                    p=Path(d)/'permanent-002-EvilCastleRogueLikeDeckSave-response.private.pb'
                    bad=pb.EvilCastleRogueLikeDeckSaveResponse(deck_info=deck);bad.deck_info[0].sequence=9
                    p.write_bytes(bad.SerializeToString())
                else:after.deck_info[0].sequence=9
                s.read.side_effect=None;s.read.return_value=after
                with self.assertRaisesRegex(ValueError,'尚未一致'):
                    reconcile_permanent(s,dict(name='roguelike_select',parameters=dict(VALUE),evidence=d,**CONTEXT))
                s.mutation.assert_not_called()


if __name__=='__main__':unittest.main()
