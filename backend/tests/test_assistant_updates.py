from pathlib import Path
import sys
import unittest
import base64
from unittest.mock import Mock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_updates import assess
from assistant_service import normalize


class UpdateTests(unittest.TestCase):
    def test_scan_maintenance_request_uses_installed_versions_in_body_and_headers(self):
        from get_catalog import get_maintenance_status
        wire=pb.MaintenanceInfoResponse(market_info=pb.MaintenanceInfo(version='2.39.10',bundle_version='20261118162058'))
        response=Mock()
        response.json.return_value=dict(errorType=0,data=base64.b64encode(wire.SerializeToString()).decode())
        with patch('get_catalog.requests.put',return_value=response) as send:
            result=get_maintenance_status(app_version='2.39.10',bundle_version='20261118162058')
        self.assertEqual(result.market_info.version,'2.39.10')
        request=pb.MaintenanceInfoRequest.FromString(base64.b64decode(send.call_args.kwargs['data']))
        self.assertEqual(request.version,'2.39.10')
        self.assertEqual(request.bundle_version,'20261118162058')
        self.assertEqual(send.call_args.kwargs['headers']['b2_app_version'],request.version)
        self.assertEqual(send.call_args.kwargs['headers']['b2_bundle_version'],request.bundle_version)
        self.assertNotIn('verify',send.call_args.kwargs)
        self.assertEqual(send.call_count,1)

    def setUp(self):
        self.local=dict(app_version='2.38.11',bundle_version='101',source_assembly_sha256='abc',installed_assembly_sha256='abc')
        self.remote=pb.MaintenanceInfoResponse(market_info=pb.MaintenanceInfo(version='2.38.11',bundle_version='101'))

    def test_current_versions(self):
        r=assess(self.local,self.remote);self.assertTrue(r['compatible']);self.assertEqual(r['mutation_requests_sent'],0)
        self.assertFalse(r['automatic_install'])

    def test_new_app_and_bundle_are_independent_adaptation_prompts(self):
        self.remote.market_info.version='2.39.0';self.remote.market_info.bundle_version='102'
        r=assess(self.local,self.remote);self.assertFalse(r['compatible']);self.assertEqual(len(r['notices']),2)

    def test_replaced_assembly_requires_native_engine_and_protocol_review(self):
        self.local['installed_assembly_sha256']='def';r=assess(self.local,self.remote)
        self.assertEqual(r['notices'][0]['code'],'assembly_changed')

    def test_missing_official_versions_are_not_current(self):
        self.remote.market_info.Clear();self.assertFalse(assess(self.local,self.remote)['compatible'])

    def test_no_user_supplied_download_or_version_override(self):
        self.assertEqual(normalize('version_check',{}),{})
        with self.assertRaises(ValueError):normalize('version_check',dict(url='https://example.invalid'))


if __name__=='__main__':unittest.main()
