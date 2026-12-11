"""Exact Rogue deltas with narrowly bounded Info-only row metadata."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_permanent_combat import ModeLedger,_roguelike,_shared_receipt_checks,roguelike_receipt_checks
from assistant_permanent_recovery import reconcile_permanent
from battle_engine.inputs import clone
from permanent_combat_rules import signature


CONTEXT=dict(account='offline-account',data_version='offline-version')
VALUE=dict(type=1,id=20501)
TIME=1794945132000


def states():
    before=pb.EvilCastleRogueLikeInfoResponse(season=32,level=1,rogue_like_gold=30000,
        state_info=dict(state=1),choice_info=dict(type=1,id=[20501,61002]),re_roll=1)
    receipt=pb.EvilCastleRogueLikeSelectRewardResponse(state_info=dict(state=1),
        choice_info=dict(type=1,id=[104,1006]),re_roll=1,
        char_info=[dict(inven_index=10,id=2054,hp=4243,level=100,use_costume=20,
            expiry_time=-32400000,connect_potential_costume=20501)],
        costume_info=dict(inven_index=20,id=20501,level=5,use_char=10))
    after=clone(before)
    after.choice_info.CopyFrom(receipt.choice_info)
    after.char_info.extend(receipt.char_info)
    after.costume_info.add().CopyFrom(receipt.costume_info)
    after.costume_info[0].time_value=TIME
    return before,receipt,after


def battle_states():
    before,selection,after=states()
    before.char_info.extend(after.char_info)
    before.char_info[0].hp+=35
    receipt=pb.BattleEndResponse(char_info=selection.char_info)
    receipt.char_info[0].ClearField('expiry_time')
    return before,receipt,after


class RogueLikeReceiptMetadataTests(unittest.TestCase):
    def service(self,directory,receipt=None):
        service=Mock()
        service.api.client=NS(directory=Path(directory),state_context=dict(CONTEXT))
        service.tables.rows.return_value={1:NS()}
        service.export.side_effect=lambda value:value
        service.verified.side_effect=lambda name,value,checks:dict(value,
            verification=dict(level='business_postconditions',checks=list(checks)))
        if receipt is not None:service.mutation.return_value=receipt
        return service

    def saved(self,directory,before,receipt):
        service=self.service(directory,receipt)
        ledger=ModeLedger(service,'roguelike_select')
        ledger.context_file(dict(parameters=dict(VALUE)))
        ledger.observe('roguelike-before',before)
        ledger.send('EvilCastleRogueLikeSelectReward',**VALUE)
        service.mutation.reset_mock()
        return service,dict(name='roguelike_select',parameters=dict(VALUE),evidence=str(directory),**CONTEXT)

    def test_snapshot_can_supply_only_missing_acquisition_metadata(self):
        before,receipt,after=states()
        frozen=[signature(value) for value in (before,receipt,after)]
        self.assertTrue(all(roguelike_receipt_checks(before,receipt,after).values()))
        self.assertEqual(frozen,[signature(value) for value in (before,receipt,after)])
        self.assertEqual(receipt.costume_info.time_value,0)
        self.assertEqual(after.costume_info[0].time_value,TIME)

    def test_explicit_receipt_time_must_match(self):
        before,receipt,after=states()
        receipt.costume_info.time_value=TIME
        self.assertTrue(roguelike_receipt_checks(before,receipt,after)['receipt_costume_info'])
        after.costume_info[0].time_value+=1
        self.assertFalse(roguelike_receipt_checks(before,receipt,after)['receipt_costume_info'])

    def test_snapshot_negative_metadata_is_not_accepted(self):
        before,receipt,after=states();after.costume_info[0].time_value=-1
        self.assertFalse(roguelike_receipt_checks(before,receipt,after)['receipt_costume_info'])

    def test_existing_acquisition_time_cannot_drift(self):
        before,receipt,after=states()
        before.costume_info.add().CopyFrom(after.costume_info[0])
        self.assertTrue(roguelike_receipt_checks(before,receipt,after)['receipt_costume_info'])
        after.costume_info[0].time_value+=1000
        self.assertFalse(roguelike_receipt_checks(before,receipt,after)['receipt_costume_info'])

    def test_every_non_time_costume_value_including_omitted_defaults_remains_exact(self):
        for field,value in [('inven_index',21),('id',20502),('level',4),('use_char',11),
                            ('sort_id',1),('design_id',1),('burst_level',1),('use_my_room_count',1)]:
            with self.subTest(field=field):
                before,receipt,after=states();setattr(after.costume_info[0],field,value)
                self.assertFalse(roguelike_receipt_checks(before,receipt,after)['receipt_costume_info'])
        for field in ('potential_id','potential_lock_id'):
            with self.subTest(field=field):
                before,receipt,after=states();getattr(after.costume_info[0],field).append(1)
                self.assertFalse(roguelike_receipt_checks(before,receipt,after)['receipt_costume_info'])

    def test_duplicate_full_snapshot_identity_does_not_mask_conflict(self):
        before,receipt,after=states();after.costume_info.add().CopyFrom(after.costume_info[0])
        self.assertFalse(roguelike_receipt_checks(before,receipt,after)['receipt_costume_info'])

    def test_delta_does_not_require_entire_snapshot_roster_to_equal_received_subset(self):
        before,receipt,after=states()
        after.costume_info.add(inven_index=30,id=1006,time_value=TIME-1000)
        self.assertTrue(roguelike_receipt_checks(before,receipt,after)['receipt_costume_info'])
        after.char_info[0].hp-=1
        self.assertFalse(roguelike_receipt_checks(before,receipt,after)['receipt_char_info'])

    def test_battle_end_accepts_only_stable_no_expiry_metadata_without_mutating_messages(self):
        before,receipt,after=battle_states()
        frozen=[signature(value) for value in (before,receipt,after)]
        self.assertTrue(all(roguelike_receipt_checks(before,receipt,after).values()))
        self.assertEqual(frozen,[signature(value) for value in (before,receipt,after)])
        self.assertEqual(receipt.char_info[0].expiry_time,0)
        self.assertEqual(after.char_info[0].expiry_time,-32400000)
        self.assertNotEqual(before.char_info[0].hp,receipt.char_info[0].hp)

    def test_battle_end_exact_expiry_values_still_match_without_previous_rows(self):
        for expiry in (-32400000,0,123456):
            with self.subTest(expiry=expiry):
                _,receipt,after=battle_states()
                receipt.char_info[0].expiry_time=after.char_info[0].expiry_time=expiry
                self.assertTrue(_shared_receipt_checks(receipt,after)['receipt_char_info'])

    def test_battle_end_omitted_expiry_requires_original_character(self):
        before,receipt,after=battle_states()
        self.assertFalse(_shared_receipt_checks(receipt,after)['receipt_char_info'])
        before.ClearField('char_info')
        self.assertFalse(roguelike_receipt_checks(before,receipt,after)['receipt_char_info'])

    def test_battle_end_does_not_generalize_nonpositive_or_changed_expiry(self):
        for previous,received,current in ((0,0,-32400000),(-1,0,-32400000),
                (123456,0,-32400000),(-32400000,0,-1),(-32400000,0,123456),
                (-32400000,-1,-32400000),(-32400000,123456,-32400000),
                (-32400000,-32400000,0)):
            with self.subTest(previous=previous,received=received,current=current):
                before,receipt,after=battle_states()
                before.char_info[0].expiry_time=previous
                receipt.char_info[0].expiry_time=received
                after.char_info[0].expiry_time=current
                self.assertFalse(roguelike_receipt_checks(before,receipt,after)['receipt_char_info'])

    def test_battle_end_metadata_is_bound_to_original_character_identity(self):
        for field in ('id','inven_index'):
            with self.subTest(field=field):
                before,receipt,after=battle_states()
                setattr(before.char_info[0],field,getattr(before.char_info[0],field)+1)
                self.assertFalse(roguelike_receipt_checks(before,receipt,after)['receipt_char_info'])

    def test_battle_end_every_other_character_value_remains_exact(self):
        for field in ('inven_index','id','hp','level','costume_id','exp','use_costume',
                'talent_level','talent_exp','solidarity_reward','connect_potential_costume'):
            with self.subTest(field=field):
                before,receipt,after=battle_states()
                setattr(after.char_info[0],field,getattr(after.char_info[0],field)+1)
                self.assertFalse(roguelike_receipt_checks(before,receipt,after)['receipt_char_info'])
        before,receipt,after=battle_states()
        after.char_info[0].pictorialbook_info.add()
        self.assertFalse(roguelike_receipt_checks(before,receipt,after)['receipt_char_info'])

    def test_battle_end_unknown_protobuf_fields_are_preserved_and_compared(self):
        before,receipt,after=battle_states()
        for row in (receipt.char_info[0],after.char_info[0]):
            row.MergeFromString(b'\xa0\x06\x01')
        frozen=[signature(value) for value in (before,receipt,after)]
        self.assertTrue(roguelike_receipt_checks(before,receipt,after)['receipt_char_info'])
        self.assertEqual(frozen,[signature(value) for value in (before,receipt,after)])
        after.char_info[0].MergeFromString(b'\xa8\x06\x01')
        self.assertFalse(roguelike_receipt_checks(before,receipt,after)['receipt_char_info'])

    def test_battle_end_duplicate_rows_cannot_hide_metadata_or_identity_conflicts(self):
        for source in ('before','receipt','after'):
            with self.subTest(source=source):
                before,receipt,after=battle_states()
                value=dict(before=before,receipt=receipt,after=after)[source]
                value.char_info.add().CopyFrom(value.char_info[0])
                self.assertFalse(roguelike_receipt_checks(before,receipt,after)['receipt_char_info'])

    def test_battle_end_missing_or_zero_character_index_is_rejected(self):
        before,receipt,after=battle_states();after.ClearField('char_info')
        self.assertFalse(roguelike_receipt_checks(before,receipt,after)['receipt_char_info'])
        before,receipt,after=battle_states()
        for state in (before,receipt,after):state.char_info[0].inven_index=0
        self.assertFalse(roguelike_receipt_checks(before,receipt,after)['receipt_char_info'])

    def test_battle_end_receipt_subset_does_not_require_unchanged_roster_rows(self):
        before,receipt,after=battle_states()
        after.char_info.add(inven_index=50,id=5004,hp=100)
        self.assertTrue(roguelike_receipt_checks(before,receipt,after)['receipt_char_info'])

    def test_selection_receipts_cannot_use_battle_end_expiry_compatibility(self):
        before,receipt,after=states()
        before.char_info.extend(after.char_info)
        receipt.char_info[0].ClearField('expiry_time')
        self.assertFalse(roguelike_receipt_checks(before,receipt,after)['receipt_char_info'])

    def test_regular_selection_succeeds_once_with_metadata_full_postquery(self):
        before,receipt,after=states()
        with tempfile.TemporaryDirectory() as directory:
            service=self.service(directory,receipt);service.read.side_effect=[before,after]
            result=_roguelike(service,'roguelike_select',dict(VALUE))
            service.mutation.assert_called_once()
            self.assertEqual(service.mutation.call_args.args[0],'EvilCastleRogueLikeSelectReward')
            self.assertEqual(result['verification']['level'],'business_postconditions')
            self.assertEqual(result['after'],after)

    def test_original_selection_recovery_is_query_only_and_fingerprint_bound(self):
        before,receipt,after=states()
        with tempfile.TemporaryDirectory() as directory:
            service,case=self.saved(directory,before,receipt);service.read.return_value=after
            original={p.name:p.read_bytes() for p in Path(directory).iterdir()}
            result=reconcile_permanent(service,case)
            service.mutation.assert_not_called();service.read.assert_called_once_with('EvilCastleRogueLikeInfo')
            self.assertTrue(result['resolved']);self.assertEqual(result['operation'],'roguelike_select')
            self.assertEqual(result['mutation_requests_sent'],0)
            self.assertEqual(result['original_evidence'],directory)
            self.assertEqual(result['verification']['level'],'business_postconditions')
            self.assertTrue(all(result['checks'].values()))
            self.assertEqual(result['receipt_binding'],dict(route='EvilCastleRogueLikeSelectReward',
                request_sha256=signature(pb.EvilCastleRogueLikeSelectRewardRequest(**VALUE)),
                response_sha256=signature(receipt),before_sha256=signature(before),after_sha256=signature(after)))
            self.assertEqual(original,{p.name:p.read_bytes() for p in Path(directory).iterdir()})

    def test_recovery_rejects_wrong_selected_costume_or_original_candidate(self):
        for wrong in ('receipt','candidate'):
            with self.subTest(wrong=wrong),tempfile.TemporaryDirectory() as directory:
                before,receipt,after=states()
                if wrong=='receipt':
                    receipt.costume_info.id=999;after.costume_info[0].id=999
                else:before.choice_info.id[:]=[123]
                service,case=self.saved(directory,before,receipt);service.read.return_value=after
                with self.assertRaises(ValueError):reconcile_permanent(service,case)
                service.mutation.assert_not_called();service.verified.assert_not_called()

    def test_recovery_rejects_parameters_not_equal_to_single_claim_request(self):
        before,receipt,after=states()
        with tempfile.TemporaryDirectory() as directory:
            service,case=self.saved(directory,before,receipt)
            path=Path(directory)/'permanent-context.private.json'
            import json
            saved=json.loads(path.read_text('utf8'));saved['data']['parameters']['id']=999
            path.write_text(json.dumps(saved),'utf8');case['parameters']['id']=999
            service.read.return_value=after
            with self.assertRaisesRegex(ValueError,'选择参数不一致'):reconcile_permanent(service,case)
            service.mutation.assert_not_called()


if __name__=='__main__':unittest.main()
