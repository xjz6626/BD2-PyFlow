"""Exact clock-rejected manual hunt: local raw transport and zero sockets."""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
import assistant_exploration_clock_rejection as adapter
from battle_engine.permanent import FieldPlan
from game_workflows import WorkflowFailure
from shop_reward_audit import USER_WALLET_FIELDS

ORIGINAL_BINDER = adapter.original_clock_rejection
LIVE = Path(__file__).resolve().parents[2]/'local-validation/2026-11-18/webui/live/20261118-054421-421947-6f78e9417596f8fa'


class LocalService:
    def __init__(self, directory, bundle):
        directory.mkdir(parents=True)
        self.bundle = bundle; self.active = True; self.busy = False
        self.seq = 2000000000; self.logins = 0; self.calls = []; self.writes = []
        self.changed_quest = False; self.changed_hunt = False; self.changed_party = False
        self.lost_exit = False; self.exit_stays_active = False; self.owner = 1
        self.clock_duplicates = False; self.stop = False
        self.wallet_values = dict(bundle['wallet']); self.wallet_values['30'] = 5
        self.api = NS(client=NS(directory=directory, rows=[], owner_index=1,
            state_context=bundle['context'], managed_refresh_wallet=self.wallet))
        self.tables = NS()
        self.save()
    def save(self):
        (self.api.client.directory/'ledger.private.json').write_text(json.dumps(self.api.client.rows), 'utf8')
    def record(self, name, params, response):
        self.seq += 1; self.calls.append(name)
        root = self.api.client.directory; prefix = f'{len(self.api.client.rows)+1:03d}-{name}'
        request = getattr(pb, name+'Request')(**params); request.seq = self.seq
        (root/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
        (root/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
        self.api.client.rows.append(dict(path='/'+name, prefix=prefix, time=datetime.now().astimezone().isoformat(),
            status='returned', decoded=True, transport=dict(path='/'+name, request_seq=self.seq,
                http_status=200, error_type=0)))
        self.save(); return response
    def read(self, name, **params):
        if name == 'BattleVerifyState':
            value = pb.BattleVerifyStateResponse(state=1 if self.busy else 3)
        elif name == 'PackInfo': value = pb.PackInfoResponse(pack_info=[dict(id=1, is_buy=True)])
        elif name == 'PackInGameInfo':
            value = pb.PackInGameInfoResponse(position=json.dumps(self.bundle['state']['source']['position']), has_active_battle=self.active)
        elif name == 'TodayQuestInfo':
            value = deepcopy(self.bundle['baselines'][name])
            if self.changed_quest: value.quest_info[0].value += 1
        elif name == 'MissionInfo':
            value = pb.MissionInfoResponse(daily_mission_reset_time=100000, weekly_mission_reset_time=100000)
        elif name == 'HuntingGroundInfo':
            value = deepcopy(self.bundle['hunting'])
            if self.changed_hunt: value.hunting_ground_info.monster_info[0].active_flag = False
        elif name == 'ChargeCostInfo':
            values = [dict(cost_item_info=dict(type=k, item_count=int(self.wallet_values[str(k)]))) for k in adapter.CLOCKS]
            if self.clock_duplicates:
                values.insert(0, dict(cost_item_info=dict(type=30, item_count=1)))
                values.append(dict(cost_item_info=dict(type=999, item_count=7)))
            value = pb.ChargeCostInfoResponse(cost_time_info=values)
        else:
            value = deepcopy(self.bundle['baselines'][name])
            if self.changed_party and name == 'CharInfo': value.char_info.add(id=1, inven_index=10)
        return self.record(name, params, value)
    def wallet(self, phase):
        self.logins += 1; root = self.api.client.directory
        folder = root/f'wallet-refresh-{self.logins:04d}'; folder.mkdir()
        user = pb.UserDBInfo(owner_index=self.owner, **{field:int(self.wallet_values[str(k)]) for k,field in USER_WALLET_FIELDS.items()})
        response = pb.LoginUserResponse(user_info=user)
        result = dict(path='/LoginUser', request_seq=int(time.time()), credential_source='game_client', http_status=200, error_type=0)
        (folder/'login-result.private.json').write_text(json.dumps(result), 'utf8')
        (folder/'session-before.private.json').write_text(json.dumps(dict(owner_index=1)), 'utf8')
        for name in ('login-response.private.pb', 'login.response.private.pb'):
            (folder/name).write_bytes(response.SerializeToString())
        self.api.client.rows.append(dict(path='/LoginUser', prefix=folder.name+'/login',
            time=datetime.now().astimezone().isoformat(), status='returned', decoded=True, transport=result))
        self.calls.append('LoginUser'); self.save(); return user
    def mutation(self, name, *, request):
        self.writes.append(name)
        if name != 'BattleExit' or request != pb.BattleExitRequest(is_resume_cancel=True):
            raise AssertionError('Only the sole source Exit(true) is allowed')
        if self.lost_exit: raise WorkflowFailure('Lost local Exit response', reconciliation_required=True)
        if not self.exit_stays_active: self.active = False
        return self.record(name, dict(is_resume_cancel=True), pb.BattleExitResponse())
    def stopped(self): return self.stop
    def export(self, value): return value
    def verified(self, name, value, checks=None): return value


class ExplorationClockRejectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        live = Path(self.temp.name)/'live'; self.original = live/'original'; self.original.mkdir(parents=True)
        context = dict(account='clock-offline', data_version='current-offline')
        source = dict(parameters=dict(quest_id=100041, pack_id=1), **context)
        path = self.original/'exploration-action.private.json'; path.write_text(json.dumps(source), 'utf8')
        wallet = {str(k):0 for k in USER_WALLET_FIELDS}; wallet.update({'4':1000, '23':3, '55':10})
        position = dict(MapId=13, PlayerPosition=dict(x=3.57, y=.100013, z=2.03))
        baselines = {n:getattr(pb,n+'Response')() for n in adapter.STABLE}
        baselines['TodayQuestInfo'] = pb.TodayQuestInfoResponse(today_end_time=50000, quest_info=[dict(id=100042)], clear_quest_ids=[100041])
        self.bundle = dict(root=self.original, child=self.original/'exploration-battle-0001', context=context,
            plan=FieldPlan(mode=5, battle_deck=204, pack_id=1, group_id=0, monster_id=204),
            journal=dict(period=[100000,100000]), state=dict(source=dict(position=position, rice_wallet=dict(owner_index='1'))),
            wallet=wallet, baselines=baselines, hashes={path.name:hashlib.sha256(path.read_bytes()).hexdigest()},
            hunting=pb.HuntingGroundInfoResponse(hunting_ground_info=dict(pack_id=1, current_id=1,
                monster_info=[dict(monster_id=204, battle_deck=204, active_flag=True)])))
        self.s = LocalService(live/'recovery', self.bundle)
        self.case = dict(name='exploration_quest', evidence=str(self.original), **source)
        for guard in (patch('socket.socket', side_effect=AssertionError('Offline only')),
                      patch.object(adapter, 'original_clock_rejection', return_value=self.bundle)):
            guard.start(); self.addCleanup(guard.stop)
    def test_active_original_uses_one_exit_and_raw_audit_proves_zero_rice(self):
        result = adapter.recover_clock_rejection(self.s, self.case, cancel=True)
        self.assertEqual(self.s.writes, ['BattleExit']); self.assertFalse(self.s.active)
        self.assertEqual(result['mutation_requests_sent'], 1)
        proof = adapter.audit_clock_recovery(self.s.api.client.directory)
        self.assertTrue(proof['validation_passed']); self.assertEqual(proof['actual_stacked_rice'], 0)
        self.assertEqual(proof['actual_free_rice'], 0); self.assertFalse(proof['battle_completed'])
    def test_inactive_original_resolves_read_only(self):
        self.s.active = False
        result = adapter.recover_clock_rejection(self.s, self.case)
        self.assertEqual(result['status'], 'rejected_no_effect'); self.assertEqual(self.s.writes, [])
    def test_check_never_cancels_active_enter(self):
        result = adapter.recover_clock_rejection(self.s, self.case)
        self.assertFalse(result['resolved']); self.assertTrue(result['can_cancel']); self.assertEqual(self.s.writes, [])
    def test_unknown_exit_outcome_retains_claim_without_resend(self):
        self.s.lost_exit = True
        with self.assertRaises(WorkflowFailure): adapter.recover_clock_rejection(self.s, self.case, cancel=True)
        with self.assertRaisesRegex(ValueError, '绝不重发'):
            adapter.recover_clock_rejection(self.s, self.case, cancel=True)
        self.assertEqual(self.s.writes, ['BattleExit'])
    def test_busy_blocks_login_and_cancel(self):
        self.s.busy = True
        with self.assertRaisesRegex(ValueError, '不是空闲'): adapter.recover_clock_rejection(self.s, self.case, cancel=True)
        self.assertEqual(self.s.logins, 0); self.assertEqual(self.s.writes, [])
    def test_stacked_debit_blocks_cancel(self):
        self.s.wallet_values['23'] -= 1
        with self.assertRaisesRegex(ValueError, '已扣费'): adapter.recover_clock_rejection(self.s, self.case, cancel=True)
        self.assertEqual(self.s.writes, [])
    def test_free_rice_credit_or_unrelated_gold_change_blocks_cancel(self):
        for kind in ('21','4'):
            with self.subTest(kind=kind):
                self.s.wallet_values[kind] += 1
                with self.assertRaisesRegex(ValueError, '已扣费'): adapter.recover_clock_rejection(self.s, self.case, cancel=True)
                self.s.wallet_values[kind] -= 1
        self.assertEqual(self.s.writes, [])
    def test_changed_quest_monster_or_party_blocks_cancel(self):
        for field in ('changed_quest','changed_hunt','changed_party'):
            with self.subTest(field=field):
                setattr(self.s,field,True)
                with self.assertRaises(ValueError): adapter.recover_clock_rejection(self.s, self.case, cancel=True)
                setattr(self.s,field,False)
        self.assertEqual(self.s.writes, [])
    def test_source_duplicate_clock_last_wins_and_extra_types_do_not_authorize_rice(self):
        self.s.clock_duplicates = True; self.s.active = False
        result = adapter.recover_clock_rejection(self.s, self.case)
        self.assertTrue(result['resolved']); self.assertEqual(self.s.writes, [])
    def test_raw_post_wallet_tamper_is_rejected_by_independent_audit(self):
        self.s.active = False; adapter.recover_clock_rejection(self.s, self.case)
        path = self.s.api.client.directory/'wallet-refresh-0001/login.response.private.pb'
        value = pb.LoginUserResponse.FromString(path.read_bytes()); value.user_info.bonus_hunting_ap -= 1
        path.write_bytes(value.SerializeToString())
        with self.assertRaises(ValueError): adapter.audit_clock_recovery(self.s.api.client.directory)
    def test_successful_exit_without_idle_postcondition_stays_locked_and_is_not_resent(self):
        self.s.exit_stays_active = True
        with self.assertRaisesRegex(ValueError, '仍有活动'): adapter.recover_clock_rejection(self.s, self.case, cancel=True)
        with self.assertRaisesRegex(ValueError, '绝不重发'): adapter.recover_clock_rejection(self.s, self.case, cancel=True)
        self.assertEqual(self.s.writes, ['BattleExit'])
    def test_stopped_before_only_exit_does_not_claim_or_send(self):
        self.s.stop = True
        with self.assertRaisesRegex(ValueError, '唯一发送前停止'): adapter.recover_clock_rejection(self.s, self.case, cancel=True)
        self.assertEqual(self.s.writes, []); self.assertEqual(list(self.original.parent.glob('exploration-clock-cancel-*')), [])
    def test_wrong_owner_cannot_cancel(self):
        self.s.owner = 2
        with self.assertRaises(ValueError): adapter.recover_clock_rejection(self.s, self.case, cancel=True)
        self.assertEqual(self.s.writes, [])


@unittest.skipUnless((LIVE/'exploration-action.private.json').is_file(), 'Optional immutable real rejection fixture')
class OriginalExplorationClockReceiptTests(unittest.TestCase):
    def setUp(self):
        source = json.loads((LIVE/'exploration-action.private.json').read_text('utf8'))
        self.case = dict(name='exploration_quest', evidence=str(LIVE), parameters=source['parameters'],
                         **{k:source[k] for k in ('account','data_version')})
        guard = patch('socket.socket', side_effect=AssertionError('Offline only'))
        guard.start(); self.addCleanup(guard.stop)
    def replace_text(self, target, mutate):
        original = Path.read_text; target = target.resolve()
        def read(path, *args, **kwargs):
            value = original(path, *args, **kwargs)
            return mutate(value) if path.resolve() == target else value
        guard = patch.object(Path, 'read_text', read); guard.start(); self.addCleanup(guard.stop)
    def test_actual_full_53_row_source_and_raw_login_bind_without_changes(self):
        before = {str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in LIVE.rglob('*') if p.is_file()}
        result = ORIGINAL_BINDER(self.case)
        self.assertEqual(result['plan'].mode, 5); self.assertEqual(len(result['hashes']), 230)
        self.assertEqual(before, {str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in LIVE.rglob('*') if p.is_file()})
    def test_tampered_original_raw_error_packet_cannot_cancel(self):
        target = LIVE/'exploration-battle-0001/014-BattleStart.wire-response.private.txt'
        def mutate(value):
            row = json.loads(value); row['errorType'] = -19; return json.dumps(row)
        self.replace_text(target, mutate)
        with self.assertRaisesRegex(ValueError, '明确的type30'): ORIGINAL_BINDER(self.case)
    def test_managed_login_result_must_match_original_transport(self):
        target = LIVE/'wallet-refresh-0001/login-result.private.json'
        def mutate(value):
            row = json.loads(value); row['credential_source'] = 'other'; return json.dumps(row)
        self.replace_text(target, mutate)
        with self.assertRaisesRegex(ValueError, '受管Login'): ORIGINAL_BINDER(self.case)
    def test_original_rejected_start_cannot_use_resume_entry(self):
        from exploration_battle_recovery import resume_exploration_battle
        with self.assertRaisesRegex(ValueError, '不能重发Start'):
            resume_exploration_battle(NS(), self.case)


if __name__ == '__main__': unittest.main()
