import sys
import unittest
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from startup_module import StartupState, ROUTES


class StartupTests(unittest.TestCase):
    def test_unknown_routes_never_send(self):
        client = Mock()
        with self.assertRaises(ValueError):
            StartupState(client).refresh(['EquipBreak'])
        client.send_request.assert_not_called()

    def test_achievement_flow_requires_equipment_success(self):
        client = Mock(last_result={})
        client.send_request.side_effect = [None]
        self.assertEqual(StartupState(client).refresh(['AchievementInfo']), {'AchievementInfo': None})
        self.assertEqual([c.args[0] for c in client.send_request.call_args_list], ['/EquipInfo'])
        client.reset_mock()
        client.send_request.side_effect = [pb.EquipInfoResponse(), pb.AchievementInfoResponse()]
        StartupState(client).refresh(['AchievementInfo'])
        self.assertEqual([c.args[0] for c in client.send_request.call_args_list], ['/EquipInfo', '/AchievementInfo'])

    def test_auth_loss_stops_remaining_modules(self):
        client = Mock(last_result={'http_status': 401})
        client.send_request.return_value = None
        result = StartupState(client).refresh()
        self.assertEqual(list(result), [next(iter(ROUTES))])
        self.assertEqual(client.send_request.call_count, 1)
