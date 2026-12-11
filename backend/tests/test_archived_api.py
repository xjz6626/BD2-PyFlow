"""New SAZ-only bindings; mocked HTTP only, never resource consumption."""
import base64
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from api_client import APIClient
from captured_api import ARCHIVE_MANIFEST,CapturedAPI


class ArchivedAPITests(unittest.TestCase):
    def setUp(self):
        self.client=Mock()
        self.api=CapturedAPI(self.client)

    def test_all_seven_keep_old_versions_and_current_compatibility(self):
        self.assertEqual(len(ARCHIVE_MANIFEST['routes']),7)
        for row in ARCHIVE_MANIFEST['routes']:
            self.assertTrue(row['captured_versions'])
            self.assertNotIn('2.38.11',row['captured_versions'])
            self.assertTrue(row['current_wire_compatible'])
            self.assertFalse(row['observed_in_batch'])

    def test_alchemy_and_equipment_bindings_preserve_explicit_materials(self):
        self.client.send_request.side_effect=[pb.AlchemyBatchResponse(),pb.EquipMakingResponse()]
        material=[{'type':8,'id':301,'inven_index':'9007199254740993','count':5}]
        self.api.crafting.alchemy_batch(inven_index=123,alchemy_id=101,alchemy_count=1,item_info=material)
        self.api.equipment.equip_making(inven_index=456,making_id=1,making_count=1,item_info=material)
        self.assertEqual([c.args[0] for c in self.client.send_request.call_args_list],['/AlchemyBatch','/EquipMaking'])
        self.assertEqual(self.client.send_request.call_args_list[0].args[1].item_info[0].item_unique_id,9007199254740993)
        self.assertTrue(all(c.kwargs['retries']==1 for c in self.client.send_request.call_args_list))

    def test_crafting_rejects_missing_selection_and_negative_materials(self):
        for name,params in [('AlchemyBatch',{}),('EquipMaking',{'inven_index':1,'making_id':1,'making_count':1}),
            ('AlchemyBatch',{'inven_index':1,'alchemy_id':101,'alchemy_count':1,
                             'item_info':[{'type':8,'id':301,'count':-1}]})]:
            with self.assertRaises(ValueError):self.api.call(name,**params)
        self.client.send_request.assert_not_called()

    def test_bingo_requires_explicit_current_event_schedule(self):
        for ids in ([],[0],[1,1]):
            with self.assertRaises(ValueError):self.api.minigames.mini_game_bingo_info(event_schedule_id=ids)
        self.client.send_request.return_value=pb.MiniGameBingoInfoResponse()
        self.api.minigames.mini_game_bingo_info(event_schedule_id=[100])
        self.assertEqual(self.client.send_request.call_count,1)

    def test_talent_optional_object_and_food_do_not_default_to_capture(self):
        call=self.api.build('TalentSkillUse',inven_index=123)
        self.assertEqual(list(call.request.object_id),[])
        self.assertEqual(call.request.food_index,0)
        for params in ({},{'inven_index':123,'object_id':[0]},{'inven_index':123,'food_index':-1}):
            with self.assertRaises(ValueError):self.api.call('TalentSkillUse',**params)
        self.client.send_request.assert_not_called()

    def test_only_observed_pause_actions_are_accepted(self):
        for value in (0,1):self.assertEqual(self.api.build('TimePause',action_type=value).request.action_type,value)
        with self.assertRaises(ValueError):self.api.call('TimePause',action_type=2)
        self.client.send_request.assert_not_called()

    def test_public_config_uses_maintenance_host_without_account_cookie(self):
        with tempfile.TemporaryDirectory() as directory:
            api=CapturedAPI(APIClient('D'*32,'private-account-cookie',sequence_store=Path(directory)/'seq.db'))
            reply=Mock(status_code=200,headers={})
            reply.json.return_value={'errorType':0,'data':base64.b64encode(pb.ServerInfoResponse().SerializeToString()).decode()}
            with patch('api_client.requests.put',return_value=reply) as put:
                api.session.server_info()
            self.assertEqual(put.call_args.args[0],'https://mt.bd2.pmang.cloud/ServerInfo')
            self.assertNotIn('cookie',{k.lower() for k in put.call_args.kwargs['headers']})
            pb.ServerInfoRequest.FromString(base64.b64decode(put.call_args.kwargs['data'],validate=True))

    def test_base64_server_time_keeps_current_account_cookie(self):
        with tempfile.TemporaryDirectory() as directory:
            api=CapturedAPI(APIClient('D'*32,'current-account-cookie',sequence_store=Path(directory)/'seq.db'))
            reply=Mock(status_code=200,headers={})
            reply.json.return_value={'errorType':0,'data':base64.b64encode(pb.ServerNowTimeResponse(server_time=123).SerializeToString()).decode()}
            with patch('api_client.requests.put',return_value=reply) as put:
                self.assertEqual(api.session.server_now_time().server_time,123)
            self.assertEqual(put.call_args.kwargs['headers']['cookie'],'current-account-cookie')
            pb.ServerNowTimeRequest.FromString(base64.b64decode(put.call_args.kwargs['data'],validate=True))


if __name__=='__main__':unittest.main()
