"""Recheck received event/daily mutations without ever resending a mutation.

Historical preconditions are read from exact protobuf ledger entries. Current
postqueries execute through the existing single account query coordinator.
Unreceived/ambiguous mutation replies remain locked; an RNG result is not guessed.
"""
from pathlib import Path
import re

import protos_pb2 as pb
from captured_api import CapturedAPI
from assistant_recovery import RecoveryCondition, read_rows


COLLECTIONS = {'cafeteria', 'statue', 'tower', 'attendance', 'fishing_claim'}
CAPTURE_WALLET = {'fishing_buy', 'fishing_sell', 'fishing_skin_buy', 'costume_all_rounder'}
CAPTURE_ACTIONS = CAPTURE_WALLET | {'fishing_skin_set', 'fishing_rod_set', 'life_world_choose',
    'pack_jam_claim', 'pack_story_clear', 'event_board_play', 'inventory_use'}
RECOVERABLE = {'event_story', 'event_shop_buy', 'event_mini','event_sweep'} | COLLECTIONS | CAPTURE_ACTIONS


def collection_case(case):
    """Use the durable interrupted step, never infer it from the last URL."""
    if case.get('name') not in ('daily_run', 'daily_resume'):
        return case, read_rows(case)
    if case.get('daily_step') in ('daily_event_battle','daily_event_mini'):
        from assistant_daily_events import bound_daily_action
        _,_,current=bound_daily_action(case)
        if current['name'] not in ('event_mini','event_sweep'):
            raise RecoveryCondition('当前活动原局需要战斗核对入口。')
        child=dict(case,name=current['name'],evidence=current['evidence'],parameters=current['parameters'])
        return child,read_rows(child)
    from assistant_daily import load_daily_checkpoint
    from assistant_recovery import operation_rows
    directory = Path(case.get('evidence', ''))
    checkpoint = load_daily_checkpoint(directory)
    steps = [s for s in checkpoint['steps'] if s['status'] in ('running', 'uncertain')]
    if len(steps) != 1 or steps[0]['name'] not in COLLECTIONS:
        raise RecoveryCondition('没有唯一可核对的日常收菜步骤。')
    rows = operation_rows(case, 'event_collection')
    parameters={'auto_sell':checkpoint['parameters'].get('fishing_auto_sell',False)} if steps[0]['name']=='fishing_claim' else {}
    return dict(case, name=steps[0]['name'], parameters=parameters), rows


def reconcile_received(api, case, catalog, readonly, *, rows=None):
    from assistant_service import AssistantService
    if rows is None and case.get('name') in ('daily_run','daily_resume'):
        from assistant_daily_events import canonical_event_case,bound_daily_action,verify_accounted_step
        case=canonical_event_case(case)
        if case.get('daily_step') in ('daily_event_battle','daily_event_mini'):
            cp,step,current=bound_daily_action(case,allow_accounted=True)
            child_rows=read_rows(dict(evidence=current['evidence'])) if current else None
            from assistant_event_presets import preparation_only,reconcile_preparation
            if current and current['name']=='event_battle' and preparation_only(current['evidence'],child_rows,readonly):
                return reconcile_preparation(api,dict(case,evidence=current['evidence'],parameters=current['parameters']),readonly)
            if current is None or not [r for r in child_rows if r.get('path','').lstrip('/') not in readonly and r.get('path')!='/LoginUser']:
                if current is None:verify_accounted_step(cp,step)
                save=getattr(api.client,'save',None)
                if callable(save):save()
                return dict(resolved=True,not_started=current is not None,accounted=current is None,mutation_requests_sent=0)
    if case.get('name')=='event_battle':
        from assistant_event_presets import preparation_only,reconcile_preparation
        candidate_rows=read_rows(case) if rows is None else rows
        if preparation_only(case['evidence'],candidate_rows,readonly):
            return reconcile_preparation(api,case,readonly)
    if rows is None:
        case, rows = collection_case(case)
    if case.get('name') not in RECOVERABLE:
        raise RecoveryCondition('该操作不属于本核对流程。')
    if case['name']=='event_sweep':
        from assistant_daily_events import reconcile_sweep
        return reconcile_sweep(api,case,catalog)
    if not [r for r in rows if r.get('path','').lstrip('/') not in readonly and r.get('path')!='/LoginUser']:
        return dict(resolved=True,not_started=True,mutation_requests_sent=0,validation='原活动操作只做过查询，未发送游戏变更。')
    mutations = [(i, r) for i, r in enumerate(rows) if r.get('path', '').lstrip('/') not in readonly
                 and r.get('path') != '/LoginUser']
    if not mutations:
        raise RecoveryCondition('没有可核对的已发送变更记录。')
    if case['name']=='fishing_claim' and any(not (
            r.get('status')=='returned' and r.get('decoded') is True
            and r.get('transport',{}).get('http_status')==200
            and r.get('transport',{}).get('error_type')==0) for _,r in mutations):
        from assistant_fishing import reconcile_fishing_refresh
        return reconcile_fishing_refresh(api,case,rows,catalog,readonly)
    if case['name'] == 'attendance' and any(r.get('path') == '/EventReward' for r in rows):
        from assistant_attendance_recovery import reconcile_attendance_acknowledgements
        return reconcile_attendance_acknowledgements(api, case, rows, catalog)
    for _, row in mutations:
        transport = row.get('transport', {})
        if not (row.get('status') == 'returned' and row.get('decoded') is True
                and transport.get('http_status') == 200 and transport.get('error_type') == 0):
            raise RecoveryCondition('原变更缺少已解码的成功回执，不能猜测随机奖励或重发；继续保留记录。')
    if case['name'] in CAPTURE_ACTIONS and len(mutations) != 1:
        raise RecoveryCondition('原操作没有唯一的变更回执。')
    if case['name'] not in CAPTURE_WALLET and any(r.get('path') == '/LoginUser' for r in rows):
        raise RecoveryCondition('该操作包含钱包会话刷新，需要核对完整钱包凭证；当前保留锁。')
    directory = Path(case['evidence'])
    last = mutations[-1][0]

    class EvidenceClient:
        def __init__(self):
            self.index = 0
            self.state_context = getattr(api.client, 'state_context', {})
            self.login_context = getattr(api.client, 'login_context', {})
            self.fishing_capacity = getattr(api.client, 'fishing_capacity', None)
            self._statue_mission_tracking = any(r.get('path') == '/MissionInfo' for r in rows[:last])

        def managed_refresh_wallet(self, phase):
            if case['name'] not in CAPTURE_WALLET:
                raise RecoveryCondition('原操作没有钱包核对权限。')
            if self.index > last:
                refresh = getattr(api.client, 'managed_refresh_wallet', None)
                if not callable(refresh):
                    raise RecoveryCondition('当前钱包无法重新核对。')
                return refresh(phase)
            row = rows[self.index]
            prefix = row.get('prefix', '')
            if (row.get('path') != '/LoginUser' or row.get('arena_wallet_phase') != phase
                    or row.get('status') != 'returned' or row.get('decoded') is not True
                    or not re.fullmatch(r'wallet-refresh-\d{4}/login', prefix)):
                raise RecoveryCondition('原钱包查询与原账本时序不一致。')
            login = pb.LoginUserResponse.FromString((directory/(prefix+'.response.private.pb')).read_bytes())
            if not login.user_info.owner_index or str(login.user_info.owner_index) != str(getattr(api.client, 'owner_index', '')):
                raise RecoveryCondition('钱包回执所属账号与当前会话不一致。')
            self.index += 1
            return login.user_info

        def send_request(self, path, request, response_type, **kwargs):
            if self.index <= last:
                row = rows[self.index]
                if row.get('path') != path:
                    raise RecoveryCondition('原账本时序与当前工作流不匹配，未发送变更。')
                original = type(request).FromString((directory / (row['prefix'] + '.request.private.pb')).read_bytes())
                expected = type(request).FromString(request.SerializeToString())
                original.ClearField('seq'); expected.ClearField('seq')
                if original.SerializeToString(deterministic=True) != expected.SerializeToString(deterministic=True):
                    raise RecoveryCondition('核对参数与原始请求不一致。')
                transport = row.get('transport', {})
                if not (row.get('decoded') is True and transport.get('error_type') == 0):
                    raise RecoveryCondition('缺少原始前查／变更成功证据。')
                self.index += 1
                return response_type.FromString((directory / (row['prefix'] + '.response.private.pb')).read_bytes())
            if path.lstrip('/') not in readonly:
                raise RecoveryCondition('核对阶段发现新的变更需求，已阻止发送；请核对后另行操作。')
            return api.call(path.lstrip('/'), request=request)

        def record_verified(self, value):
            recorder = getattr(api.client, 'record_verified', None)
            if callable(recorder):
                recorder(dict(value, recovery_source=str(directory)))

    client = EvidenceClient()
    service = AssistantService(CapturedAPI(client), catalog)
    if case['name'] == 'cafeteria':
        from assistant_daily_rewards import claim_cafeteria
        result = claim_cafeteria(service, received_rewards={r['path'].lstrip('/') for _, r in mutations})
    else:
        result = service.run(case['name'], case.get('parameters', {}))
    if client.index != last + 1 or service.pending or not service.completed:
        raise RecoveryCondition('原变更尚未通过全部当前业务后查，继续保留锁。')
    return dict(resolved=True, name=case['name'], completed=service.completed, result=result,
                mutation_requests_sent=0, validation='原始单发回执和当前后查一致；未重发任何变更')


def verify_collection_proof(original, rows, recovery, recovered, name, *, parameters=None):
    """Re-evaluate raw current postchecks offline before updating a daily checkpoint."""
    from game_catalog import NameCatalog
    from assistant_daily import DAILY_READS, _protobuf
    index = 0

    class PostClient:
        state_context = {}
        login_context = {}

        def send_request(self, path, request, response_type, **kwargs):
            nonlocal index
            if path.lstrip('/') not in DAILY_READS or index >= len(recovered):
                raise RecoveryCondition('缺少收菜恢复后查证据。')
            row = recovered[index]
            if row.get('path') != path:
                raise RecoveryCondition('收菜后查时序不匹配。')
            saved = _protobuf(recovery, row, request=True)
            expected = type(request).FromString(request.SerializeToString())
            saved.ClearField('seq'); expected.ClearField('seq')
            if saved.SerializeToString(deterministic=True) != expected.SerializeToString(deterministic=True):
                raise RecoveryCondition('收菜后查参数不匹配。')
            index += 1
            return _protobuf(recovery, row)

    value = reconcile_received(CapturedAPI(PostClient()), dict(name=name,parameters=parameters or {},evidence=str(original)),
                               NameCatalog(), DAILY_READS, rows=rows)
    if index != len(recovered) or not value['resolved']:
        raise RecoveryCondition('恢复账本包含未验证的额外操作。')
    if value.get('display_acknowledgements_separated'):
        return dict(original_attendance_receipt_confirmed=True, display_acknowledgements_separated=True,
                    current_business_postchecks=True, no_mutations_replayed=True)
    return dict(original_receipts_confirmed=True, current_business_postchecks=True, no_mutations_replayed=True)
