"""Exercise daily equipment actions, their ledger and existing resume entry."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from google.protobuf.json_format import MessageToDict

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import protos_pb2 as pb
from assistant_daily import DailyExecutionFailure, build_daily_plan, resolve_daily_step, run_daily
from assistant_daily_equipment import pending_equipment_step, reconcile_daily_equipment
from assistant_recovery import recovery_descriptor
from assistant_service import AssistantService, DAILY_DEFAULTS, settings
from captured_api import CapturedAPI
from webui import READ_ONLY


def gear(index, item_id, level=0, **attributes):
    return pb.EquipDBInfo(inven_index=index, base_info=dict(id=item_id, level=level,
                         rank=[1, 1, 1] if level else []), **attributes)


class Tables:
    def rows(self, name):
        return {
            'EquipmentTable': {
                id: NS(maxLevel=9, grade=grade, rankGroupId=10, privateUniqueCharId=exclusive)
                for id, grade, exclusive in ((10, 1, 0), (11, 2, 0), (12, 4, 0), (13, 1, 411))
            },
            'EquipmentGradeTable': {
                grade: NS(rankSmeltItemType=[4, 8], rankSmeltItemId=[0, 10], rankSmeltItemCount=[gold, cost])
                for grade, gold, cost in ((1, 20, 1), (2, 40, 5), (4, 80, 30))
            },
            'EquipmentRankTable': {(10, i): NS(rankValue=[1, 2, 4, 8]) for i in (1, 2, 3)},
        }[name]


class JournalClient:
    def __init__(self, root, state, fail=None):
        self.state, self.fail = state, fail
        self.directory = Path(root)
        self.directory.mkdir()
        self.rows, self.mutations = [], []
        self.state_context = dict(account='test-account', data_version='test-version')
        self._save()

    def _save(self):
        (self.directory/'ledger.private.json').write_text(json.dumps(self.rows), encoding='utf8')

    def record(self, path, request, response, prefix=None, **fields):
        prefix = prefix or str(len(self.rows)+1)
        (self.directory/prefix).parent.mkdir(parents=True, exist_ok=True)
        if request is not None:
            (self.directory/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
        if response is not None:
            (self.directory/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
        self.rows.append(dict(path=path, prefix=prefix, decoded=response is not None,
                              status='returned', transport=dict(http_status=200,error_type=0), **fields))
        self._save()

    def managed_refresh_wallet(self, phase):
        serial = len([r for r in self.rows if r['path']=='/LoginUser'])+1
        user = deepcopy(self.state.user)
        self.record('/LoginUser', None, pb.LoginUserResponse(user_info=user),
                    prefix=f'wallet-refresh-{serial:04d}/login', arena_wallet_phase=phase)
        return user

    def send_request(self, path, request, response_type, **_):
        s = self.state
        if path == '/EquipSmelting':
            self.mutations.append((path, deepcopy(request)))
            target = next(g for g in s.gear if g.inven_index == request.inven_index)
            s.user.gold -= request.item_info[0].item_count
            s.items.item_info[0].item_count -= request.item_info[1].item_count
            result = response_type(equip_info=target,result_grade=[1,1,1],result_type=pb.UPGRADE_FAIL)
        elif path == '/EquipBreak':
            self.mutations.append((path, deepcopy(request)))
            s.gear = [g for g in s.gear if g.inven_index not in request.inven_index]
            result = response_type()
        elif path == '/EquipInfo':
            triggered = self.mutations and self.mutations[-1][0] == self.fail
            result = None if triggered else response_type(equip_info=s.gear)
        elif path == '/ItemInfo':
            result = deepcopy(s.items)
        elif path == '/ServerNowTime':
            result = response_type(server_time=1000)
        elif path in ('/CharInfo', '/CostumeInfo'):
            result = response_type()
        else:
            raise AssertionError(path)
        self.record(path, request, result)
        return result


class DailyEquipmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.tables = Tables()
        self.state = NS(user=pb.UserDBInfo(owner_index=42, gold=100),
            items=pb.ItemInfoResponse(item_info=[dict(type=8,item_id=10,item_unique_id=22,item_count=50)]),
            gear=[gear(10,11,9),gear(9,10,9,lock_flag=1),gear(8,13,9),gear(11,10,9),
                  gear(15,10,keep_flag=1),gear(16,10,use_char=600),gear(17,10,mark='保存'),
                  gear(18,13),gear(19,12),gear(20,11),gear(21,10)])
        self.params = dict(DAILY_DEFAULTS, steps=['daily_dismantle','daily_smelt'])

    def service(self, job, fail=None):
        client = JournalClient(self.root/job, self.state, fail=fail)
        catalog = NS(tables=self.tables,annotate=lambda m: MessageToDict(m,preserving_proto_field_name=True))
        service = AssistantService(CapturedAPI(client), catalog)
        service.panel = lambda feature: dict(checklist={})
        return service, client

    def test_settings_migrate_once_and_keep_equipment_before_claims(self):
        old = dict(DAILY_DEFAULTS,steps=['daily'])
        saved = settings(dict(routine_steps=[],daily=old,daily_events_version=1,daily_fishing_version=1))
        self.assertEqual(saved['daily']['steps'],['daily_smelt','daily_dismantle','daily'])
        plan = build_daily_plan(saved['daily'])
        self.assertEqual(plan['steps'][-1]['after'],['daily_smelt','daily_dismantle'])
        saved['daily']['steps'] = ['daily']
        self.assertEqual(settings(saved)['daily']['steps'],['daily'])
        self.assertEqual(build_daily_plan(old)['steps'][0]['after'],[])

    def test_daily_sends_once_of_each_and_preserves_all_other_gear(self):
        service, client = self.service('daily')
        result = run_daily(service,self.params)
        self.assertEqual([step['status'] for step in result['steps']],['completed','completed'])
        [(smelt,request),(dismantle,other)] = client.mutations
        self.assertEqual((smelt,request.inven_index),('/EquipSmelting',11))
        self.assertEqual([i.item_count for i in request.item_info],[20,1])
        self.assertEqual((dismantle,list(other.inven_index)),('/EquipBreak',[21]))
        self.assertEqual(self.state.user.gold,80)
        self.assertEqual({g.inven_index for g in self.state.gear},{8,9,10,11,15,16,17,18,19,20})

    def test_no_candidates_or_usable_materials_are_clean_skips(self):
        self.state.gear = [gear(11,10,9),gear(21,10,mark='保存')]
        self.state.items.item_info[0].keep_flag = 1
        service, client = self.service('skip')
        result = run_daily(service,self.params)
        self.assertEqual([step['status'] for step in result['steps']],['skipped','skipped'])
        self.assertEqual(client.mutations,[])

    def check_recovery(self, route, name):
        source, client = self.service('interrupted',fail=route)
        with self.assertRaises(DailyExecutionFailure) as caught:
            run_daily(source,self.params)
        self.assertTrue(caught.exception.reconciliation_required)
        case = dict(name='daily_run',evidence=str(client.directory),**client.state_context)
        self.assertEqual(recovery_descriptor(case,READ_ONLY)['action'],'events_check')
        step = pending_equipment_step(case)
        self.assertEqual(step['name'],name)
        recovery, fresh = self.service('recovery')
        result = reconcile_daily_equipment(recovery,case,step,READ_ONLY)
        self.assertTrue(result['resolved'])
        self.assertEqual(fresh.mutations,[])
        with patch('game_catalog.default_tables',return_value=self.tables):
            resolved = resolve_daily_step(client.directory,evidence=fresh.directory,outcome='completed',result=result)
        self.assertEqual(resolved['step'],name)
        resumed, latest = self.service('resumed')
        after = run_daily(resumed,self.params,resume_from=client.directory)
        self.assertEqual([s['status'] for s in after['steps']],['completed','completed'])
        self.assertNotIn(route,[path for path,_ in latest.mutations])

    def test_interrupted_smelt_reconciles_and_never_resends(self):
        self.check_recovery('/EquipSmelting','daily_smelt')

    def test_interrupted_dismantle_reconciles_and_never_resends(self):
        self.check_recovery('/EquipBreak','daily_dismantle')


if __name__ == '__main__':
    unittest.main()
