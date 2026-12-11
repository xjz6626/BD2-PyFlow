import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import base64
import requests
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from api_client import APIClient
from account_inventory_module import (AccountInventory, InventorySnapshot,
    InventoryRefreshError, prepare_equipment_break, equipment_lock_request, item_lock_request)


class InventoryTests(unittest.TestCase):
    def snapshot(self, count=1):
        return InventorySnapshot(pb.ItemInfoResponse(item_info=[pb.ItemDBInfo(item_unique_id=5)]),
            pb.CharInfoResponse(), pb.CostumeInfoResponse(),
            pb.EquipInfoResponse(equip_info=[pb.EquipDBInfo(inven_index=i + 1) for i in range(count)]))

    def test_refresh_uses_existing_transport_and_stops_on_failure(self):
        client = Mock()
        client.send_request.side_effect = [pb.ItemInfoResponse(), None]
        with self.assertRaises(InventoryRefreshError) as caught:
            AccountInventory(client).refresh()
        self.assertEqual(caught.exception.completed, ('items',))
        self.assertEqual([c.args[0] for c in client.send_request.call_args_list], ['/ItemInfo', '/CharInfo'])

    def test_complete_refresh_keeps_typed_empty_responses(self):
        client = Mock()
        client.send_request.side_effect = [pb.ItemInfoResponse(), pb.CharInfoResponse(),
                                            pb.CostumeInfoResponse(), pb.EquipInfoResponse()]
        result = AccountInventory(client).refresh()
        self.assertIsInstance(result.equipment, pb.EquipInfoResponse)
        self.assertEqual([c.args[0] for c in client.send_request.call_args_list],
                         ['/ItemInfo', '/CharInfo', '/CostumeInfo', '/EquipInfo'])

    def test_client_subset_batches_before_equipment_and_rejects_partial_batch(self):
        client = Mock()
        client.send_batch_request.return_value = {'/ItemInfo': pb.ItemInfoResponse(),
            '/CostumeInfo': pb.CostumeInfoResponse(), '/CharInfo': pb.CharInfoResponse()}
        client.send_request.return_value = pb.EquipInfoResponse()
        self.assertIsInstance(AccountInventory(client).refresh_client_subset(), InventorySnapshot)
        self.assertEqual([v['path'] for v in client.send_batch_request.call_args.args[0]],
                         ['/ItemInfo', '/CostumeInfo', '/CharInfo'])
        self.assertEqual(client.send_request.call_args.args[0], '/EquipInfo')
        client.reset_mock()
        del client.send_batch_request.return_value['/CharInfo']
        with self.assertRaises(InventoryRefreshError):
            AccountInventory(client).refresh_client_subset()
        client.send_request.assert_not_called()

    def test_break_plan_client_chunk_boundary_and_ownership(self):
        snapshot = self.snapshot(201)
        plan = prepare_equipment_break(snapshot, range(1, 202))
        self.assertEqual([len(r.inven_index) for r in plan.requests()], [100, 100, 1])
        self.assertEqual([i for r in plan.requests() for i in r.inven_index], list(range(1, 202)))
        for invalid in ([], [1, 1], [0], [999], [True]):
            with self.assertRaises(ValueError):
                prepare_equipment_break(snapshot, invalid)
        for field in ('use_char', 'lock_flag', 'keep_flag'):
            setattr(snapshot.equipment.equip_info[0], field, 1)
            with self.assertRaises(ValueError):
                prepare_equipment_break(snapshot, [1])
            setattr(snapshot.equipment.equip_info[0], field, 0)

    def test_lock_builders_match_client_semantics(self):
        snapshot = self.snapshot()
        self.assertEqual(equipment_lock_request(snapshot, 1, True).lock_flag, 1)
        self.assertEqual(equipment_lock_request(snapshot, 1, False).lock_flag, 0)
        self.assertEqual(item_lock_request(snapshot, [5]).item_lock_info[0].keep_flag, 1)
        snapshot.items.item_info[0].keep_flag = 1
        self.assertEqual(item_lock_request(snapshot, [5]).item_lock_info[0].keep_flag, 0)

    def test_live_lock_wrappers_use_selected_inventory_and_never_retry(self):
        client = Mock()
        inventory = AccountInventory(client)
        inventory.set_equipment_locked(self.snapshot(), 1, True)
        self.assertEqual(client.send_request.call_args.args[0], '/EquipLock')
        self.assertEqual(client.send_request.call_args.args[1].inven_index, 1)
        self.assertEqual(client.send_request.call_args.kwargs['retries'], 1)
        inventory.toggle_item_keep(self.snapshot(), [5])
        self.assertEqual(client.send_request.call_args.args[0], '/ItemLock')
        self.assertEqual(client.send_request.call_args.args[1].item_lock_info[0].inven_index, 5)
        self.assertEqual(client.send_request.call_args.kwargs['retries'], 1)

    def test_mutating_batch_timeout_is_not_retried(self):
        client = APIClient('0' * 32, 'test-only-cookie')
        batch = [{'path': '/EquipBreak', 'requestData': base64.b64encode(
            pb.EquipBreakRequest(inven_index=[1]).SerializeToString()).decode('ascii')}]
        with patch('api_client.requests.put', side_effect=requests.Timeout('offline timeout')) as put:
            self.assertIsNone(client.send_batch_request(batch))
        self.assertEqual(put.call_count, 1)

    def test_new_wire_types_against_independently_extracted_client_descriptors(self):
        source = Path(__file__).parent / 'fixtures/client-2.38.11-inventory.pb'
        schema = descriptor_pb2.FileDescriptorSet.FromString(source.read_bytes())
        pool = descriptor_pool.DescriptorPool()
        pending = list(schema.file)
        while pending:
            progressed = False
            for file in list(pending):
                try:
                    pool.Add(file)
                except Exception:
                    continue
                pending.remove(file)
                progressed = True
            if not progressed:
                self.fail('Unresolved independent descriptor dependencies')
        names = ['ItemInfo', 'CharInfo', 'CostumeInfo', 'EquipInfo', 'EquipLock', 'ItemLock', 'EquipBreak']
        for name in names:
            for suffix in ('Request', 'Response'):
                independent = pool.FindMessageTypeByName('proto.net.' + name + suffix)
                local = getattr(pb, name + suffix).DESCRIPTOR
                self.assertEqual([(f.number, f.type, f.is_repeated) for f in local.fields],
                                 [(f.number, f.type, f.is_repeated) for f in independent.fields])
        independent = message_factory.GetMessageClass(pool.FindMessageTypeByName('proto.net.EquipBreakRequest'))
        plan = prepare_equipment_break(self.snapshot(), [1])
        request = plan.requests()[0]
        self.assertEqual(list(independent.FromString(request.SerializeToString()).inven_index), [1])
        response_type = message_factory.GetMessageClass(pool.FindMessageTypeByName('proto.net.EquipBreakResponse'))
        response = response_type()
        # Synthetic wire fixture only; no claim about actual dismantling rewards.
        response.reward_info_bundle.item_info.add(inven_index=123, id=456, type=8, count=7)
        decoded = plan.parse_response(response.SerializeToString())
        self.assertEqual(decoded.reward_info_bundle.item_info[0].item_count, 7)


if __name__ == '__main__':
    unittest.main()
