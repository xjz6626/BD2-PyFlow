"""State-driven daily plans with bounded budgets and durable step checkpoints.

This module schedules existing workflows. It never constructs a game request,
logs in, retries a mutation, or resolves an uncertain operation by itself.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path

from assistant_resources import free_balances, hunt_currency
from assistant_state import decision
from game_workflows import WorkflowFailure, BattleTeamPrecondition
from battle_engine.inputs import BattleInputError
from daily_resources import (DAILY_V2_DEFAULTS, DAILY_PARAMETER_FIELDS,
    LEGACY_STEP_ORDER, LEGACY_REWARDS, V2_REWARDS, is_legacy_parameters,
    STEP_ORDER, REWARDS, DAILY_EQUIPMENT_STEPS, torch_target,
    normalize_daily_parameters as _normalize_daily_parameters)


SCHEMA = 3
MODERN_SCHEMAS = frozenset((2,3))
TERMINAL = frozenset(('completed', 'skipped'))
RESUMABLE = frozenset(('pending', 'failed_no_mutation', 'blocked', 'partial'))
DAILY_READS = frozenset('''CafeteriaInfo DispatchInfo TotalWarRewardState MissionInfo PassInfo
EventMissionInfo ChargeCostInfo GachaInfo HuntDispatchInfo HuntingGroundInfoList SkyWayInfo
SkyWayScheduleInfo ItemInfo EventScheduleInfo ServerNowTime PackInfo MyRoomUserInfo MailInfo
PvpBattleUserInfo PvpBattleDeckInfo PvpBattleHistory BattleVerifyState CharInfo CostumeInfo
EquipInfo CharAwakeInfo AttendanceInfo ScheduleInfo LoginUser FriendshipInfo DatingInfo
FriendshipSpecialEpisodeInfo CharPartnerInfo CafeteriaRegularCostumeNoteInfo SquareRewardInfo EvilCastleDailyRewardState EventRewardHistory
EventHubInfo PackEventBattleInfo MiniGameRouletteInfo MiniPuzzleInfo MiniGameBingoInfo DeckInfo DeckCostumeSettingInfo
MyRoomSearchRecommend MiniGameHubInfo MiniGameSichuanInfo MiniGameSichuanUserRecordInfo
TodayQuestInfo QuestMaxClearInfo PackPreviewInfo FieldObjectInfo FieldTrapInfo PackInGameInfo
MonsterInfo HuntingGroundInfo WaypointInfo FieldDeckInfo FishingInfo FishingTrapInfo FishingItemInfo'''.split())


class DailyPlanError(ValueError):
    """A checkpoint cannot safely be executed or resumed."""


class DailyExecutionFailure(WorkflowFailure):
    def __init__(self, phase, checkpoint, *, uncertain=False):
        super().__init__(phase, reconciliation_required=uncertain)
        self.step_results = deepcopy(checkpoint['steps'])
        self.summary = summarize_daily(checkpoint)
        self.checkpoint_path = checkpoint.get('_checkpoint_path')


def _now():
    return datetime.now(timezone.utc).isoformat()


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=False).encode('utf-8')).hexdigest()


def _parameters(value, *, schema=None):
    try:return _normalize_daily_parameters(value,schema=schema)
    except ValueError as exc:raise DailyPlanError(str(exc)) from exc


normalize_daily_parameters = _parameters


def build_daily_plan(parameters, *, account=None, data_version=None, schema=None):
    parameters = _parameters(parameters,schema=schema)
    legacy = is_legacy_parameters(parameters)
    schema = 1 if legacy else SCHEMA if schema is None else schema
    rewards = LEGACY_REWARDS if legacy else V2_REWARDS if schema==2 else REWARDS
    activities = [s for s in parameters['steps'] if s not in rewards]
    nodes = [dict(name=s, after=list(activities) if s in rewards else [],
                  dependency_reason='活动结束后重新查询达标奖励' if s in rewards else '',
                   status='pending', attempts=0) for s in parameters['steps']]
    if legacy:
        for node in nodes:
            node['after'] = list(activities) if node['name'] in LEGACY_REWARDS else []
            node['dependency_reason'] = '活动结束后重新查询达标奖励' if node['name'] in LEGACY_REWARDS else ''
    else:
        prior_rewards = []
        for node in nodes:
            if node['name'] in rewards:
                node['after'] = list(activities) + list(prior_rewards)
                prior_rewards.append(node['name'])
    # Topological order is explicit, stable and independent of UI checkbox order.
    ordered, remaining = [], list(nodes)
    while remaining:
        ready = next((n for n in remaining if set(n['after']) <= {s['name'] for s in ordered}), None)
        if ready is None:
            raise DailyPlanError('日常任务依赖存在循环。')
        ordered.append(ready); remaining.remove(ready)
    budget = dict(free_rice_limit=parameters['rice_budget'], free_rice_spent=0)
    if not legacy:budget.update(free_torch_limit=0, free_torch_spent=0,
                               free_arena_ticket_limit=0, free_arena_tickets_spent=0, frozen=False)
    if 'daily_event_battle' in parameters['steps']:
        budget.update(free_event_ap_limit=0,free_event_ap_spent=0)
    return dict(schema=schema, account=account, data_version=data_version,
                parameters=parameters, parameters_hash=_digest(parameters),
                graph_hash=_digest([(n['name'], n['after']) for n in ordered]),
                created_at=_now(), updated_at=_now(), phase='prepared', status='prepared',
                budget=budget, steps=ordered)


def summarize_daily(checkpoint):
    counts = {s: sum(n['status'] == s for n in checkpoint['steps']) for s in
              ('pending', 'running', 'completed', 'skipped', 'blocked', 'failed_no_mutation', 'uncertain', 'partial')}
    status = checkpoint.get('status', 'prepared')
    return dict(status=status, total=len(checkpoint['steps']), **counts,
                free_rice_budget=checkpoint['budget']['free_rice_limit'],
                free_rice_spent=checkpoint['budget']['free_rice_spent'],
                exploration_free_rice_spent=sum(s.get('exploration_rice_spent',0) for s in checkpoint['steps'] if s['name']=='daily_explore'),
                 free_torch_budget=checkpoint['budget'].get('free_torch_limit', 0),
                 free_torch_spent=checkpoint['budget'].get('free_torch_spent', 0),
                 free_arena_ticket_budget=checkpoint['budget'].get('free_arena_ticket_limit', 0),
                 free_arena_tickets_spent=checkpoint['budget'].get('free_arena_tickets_spent', 0),
                  free_event_ap_budget=checkpoint['budget'].get('free_event_ap_limit',0),
                  free_event_ap_spent=checkpoint['budget'].get('free_event_ap_spent',0),
                 **{key:sum(s.get(key,0) for s in checkpoint['steps']) for key in
                    ('actual_free_dating','actual_stacked_dating','actual_free_friendship','actual_stacked_friendship','deco_spent')},
                all_steps_terminal=all(n['status'] in TERMINAL for n in checkpoint['steps']),
                business_goals_confirmed=False,
                reason=checkpoint.get('reason', ''),
                recovery_action='reconcile_actual_step' if counts['uncertain'] or counts['running'] else
                                'resume_remaining' if status not in ('completed', 'completed_with_skips') else None)


def _save(checkpoint):
    checkpoint['updated_at'] = _now()
    path = checkpoint.get('_checkpoint_path')
    if not path:
        return
    path = Path(path)
    temporary = path.with_suffix('.tmp')
    public = {k: v for k, v in checkpoint.items() if not k.startswith('_')}
    with temporary.open('w', encoding='utf-8') as stream:
        json.dump(public, stream, ensure_ascii=False, indent=2)
        stream.flush(); os.fsync(stream.fileno())
    from durable_file import replace_file
    replace_file(temporary,path)


def load_daily_checkpoint(source, *, follow=True):
    """Read-only load of the newest linked continuation; never repairs evidence."""
    path = Path(source).resolve()
    if path.is_dir(): path = path / 'daily-checkpoint.private.json'
    seen = set()
    while True:
        if path in seen or len(seen) >= 32:
            raise DailyPlanError('日常恢复链重复或过长，继续保留记录。')
        seen.add(path)
        if not path.is_file():
            raise DailyPlanError('日常检查点缺失，不能重新执行原计划。')
        checkpoint = json.loads(path.read_text(encoding='utf-8'))
        claim = path.parent / 'daily-resume-claim.private.json'
        if not follow or not claim.exists():
            checkpoint['_checkpoint_path'] = str(path)
            return checkpoint
        link = json.loads(claim.read_text(encoding='utf-8'))
        if Path(link.get('source', '')).resolve() != path:
            raise DailyPlanError('日常续跑记录与原检查点不一致。')
        path = Path(link['destination']).resolve()


def _step_proof(step):
    if step.get('result_hash') != _digest(step.get('result')):
        raise DailyPlanError('已完成步骤结果摘要发生变化，不能据此续跑。')
    _proof_integrity(step.get('proof'))
    for segment in step.get('segments', ()):
        _step_proof(segment)
    for reset in step.get('unstarted_child_resets', ()):
        _proof_integrity(reset.get('proof'))
    if step.get('event_state'):
        from assistant_daily_events import validate_event_state
        validate_event_state(step)
    resolution = step.get('resolution')
    if resolution:
        _proof_integrity(resolution.get('proof'))
        if not resolution.get('checks') or not all(v is True for v in resolution['checks'].values()):
            raise DailyPlanError('步骤恢复缺少完整业务核对。')


def _proof_integrity(proof):
    if not isinstance(proof, dict) or not proof.get('evidence'):
        raise DailyPlanError('已完成步骤缺少持久账本证明，不能自动续跑。')
    ledger = Path(proof['evidence']) / 'ledger.private.json'
    if not ledger.is_file():
        raise DailyPlanError('已完成步骤的请求账本缺失。')
    rows = json.loads(ledger.read_text(encoding='utf-8'))
    start, end = proof.get('start'), proof.get('end')
    if (type(start) is not int or type(end) is not int or start < 0 or end < start or end > len(rows)
            or _digest(rows[start:end]) != proof.get('ledger_hash')):
        raise DailyPlanError('已完成步骤的账本区间不一致，不能自动续跑。')


def _certain(row):
    t = row.get('transport', {})
    return (row.get('status') == 'returned' and row.get('decoded') is True
            and t.get('http_status') == 200 and type(t.get('error_type')) is int and t['error_type'] == 0)


def _rejected(row):
    t = row.get('transport', {})
    return (row.get('status') == 'returned' and t.get('http_status') == 200
            and type(t.get('error_type')) is int and t['error_type'] != 0)


def _confirmed_step_mutation(name,row):
    if _certain(row):return True
    if name!='free_all':return False
    from assistant_gacha import checked_free_gacha_rejection
    return checked_free_gacha_rejection(row)


def _protobuf(directory, row, *, request=False):
    import protos_pb2 as pb
    name = row['path'].lstrip('/')
    if not request and not _certain(row):
        raise DailyPlanError('恢复所需响应尚未确认成功。')
    path = directory / (row['prefix'] + ('.request.private.pb' if request else '.response.private.pb'))
    if not path.is_file(): raise DailyPlanError('恢复所需原始 protobuf 缺失。')
    return getattr(pb, name + ('Request' if request else 'Response')).FromString(path.read_bytes())


def _latest_message(directory, rows, name):
    matching = [r for r in rows if r.get('path') == '/' + name and _certain(r)]
    if not matching: raise DailyPlanError('缺少恢复所需的 ' + name + ' 证据。')
    return _protobuf(directory, matching[-1])


def _equal(left, right):
    return left.SerializeToString(deterministic=True) == right.SerializeToString(deterministic=True)


def resolve_daily_step(source, *, evidence, outcome, result, battle_source=None):
    """Resolve exactly one interrupted step using raw operation-specific proof.

    The original step ledger and prior result are retained. This function only
    reads protobufs and appends a resolution/checkpoint; it makes no API calls.
    """
    if outcome not in ('completed', 'skipped'):
        raise DailyPlanError('恢复结果只允许完成或明确拒绝后跳过。')
    checkpoint = load_daily_checkpoint(source)
    unresolved = [s for s in checkpoint['steps'] if s['status'] in ('running', 'uncertain')]
    if len(unresolved) != 1:
        raise DailyPlanError('只可核对一个明确中断的日常步骤。')
    step = unresolved[0]
    if step['name']=='daily_arcade':
        from assistant_arcade import resolve_arcade_step
        return resolve_arcade_step(checkpoint,evidence=evidence,outcome=outcome,result=result)
    from assistant_routine_tasks import ACTIONS as ROUTINE_ACTIONS, resolve_routine_step
    if step['name'] in ROUTINE_ACTIONS:
        return resolve_routine_step(checkpoint,evidence=evidence,outcome=outcome,result=result)
    if step['name'] in ('daily_event_battle','daily_event_mini'):
        from assistant_daily_events import resolve_event_step
        return resolve_event_step(checkpoint,evidence=evidence,outcome=outcome,result=result,battle_source=battle_source)
    operation = 'daily_equipment' if step['name'] in DAILY_EQUIPMENT_STEPS else \
                'event_collection' if step['name'] in ('cafeteria','statue','tower','attendance','fishing_claim') else \
                'arena' if step['name'] == 'arena' else 'hunt' if step['name'] in ('daily_hunt','daily_torch') else \
                'missions' if step['name'] in REWARDS else None
    if operation is None:
        raise DailyPlanError('该日常步骤尚无满足证据条件的恢复规则。')
    source_path = Path(checkpoint['_checkpoint_path'])
    original = source_path.parent
    before_bytes = source_path.read_bytes()
    original_rows = json.loads((original / 'ledger.private.json').read_text(encoding='utf-8'))
    start = (step.get('proof') or {}).get('start', step.get('ledger_start'))
    end = (step.get('proof') or {}).get('end', len(original_rows))
    if type(start) is not int or type(end) is not int or not 0 <= start <= end <= len(original_rows):
        raise DailyPlanError('中断步骤缺少准确的账本起止位置。')
    rows = original_rows[start:end]
    if step.get('proof'):
        _step_proof(step)
    else:
        step['proof'] = dict(evidence=str(original), start=start, end=end, ledger_hash=_digest(rows))
        step['result'] = dict(error_type='InterruptedProcess')
        step['result_hash'] = _digest(step['result'])
        step['mutation_count'] = len(_mutations(rows))
    arena_original = original
    arena_bound = None
    arena_already_accounted = False
    if checkpoint['schema'] in MODERN_SCHEMAS and operation=='arena':
        state=step.get('arena_state') or {}
        arena_bound=state.get('current')
        if arena_bound is None and state.get('completed'):
            candidate=state['completed'][-1]
            if battle_source and Path(candidate.get('evidence','')).resolve()==Path(battle_source).resolve():
                arena_bound=candidate;arena_already_accounted=True
        if not arena_bound or not battle_source or not arena_bound.get('evidence'):
            raise DailyPlanError('日常竞技场缺少唯一的当前子场记录。')
        arena_original=Path(arena_bound['evidence']).resolve()
        if arena_original!=Path(battle_source).resolve() or not arena_original.is_relative_to(original):
            raise DailyPlanError('子场证据与日常当前场不一致。')
        rows=json.loads((arena_original/'ledger.private.json').read_text(encoding='utf-8'))
        if not arena_already_accounted and arena_bound.get('index')!=len(state.get('completed',[]))+1:
            raise DailyPlanError('竞技场子场序号与已完成场次不一致。')
    elif checkpoint['schema'] in MODERN_SCHEMAS and operation=='hunt':
        operation_start=step.get('operation_start')
        if type(operation_start) is not int or not start<=operation_start<=end:
            raise DailyPlanError('当前扫荡批次缺少独立的账本边界。')
        rows=original_rows[operation_start:end]
    recovery = Path(evidence).resolve()
    if recovery == original:
        raise DailyPlanError('专门恢复必须使用独立的证据目录。')
    recovered = json.loads((recovery / 'ledger.private.json').read_text(encoding='utf-8'))
    mutation_rows = _mutations(rows)
    if not mutation_rows: raise DailyPlanError('该步骤没有可核对的变更发送证据。')
    checks, rice_spent = {}, 0
    if operation == 'arena':
        from arena_rules import arena_postcheck
        from battle_engine.resume import _load_chain
        matches = [r for r in mutation_rows if r.get('path') == '/PvpBattleMatching']
        if len(matches) != 1: raise DailyPlanError('日常竞技场必须对应唯一匹配。')
        match = matches[0]; at = rows.index(match)
        before_user = _latest_message(arena_original, rows[:at], 'PvpBattleUserInfo')
        before_free = free_balances(_latest_message(arena_original, rows[:at], 'ChargeCostInfo')).get(15)
        request = _protobuf(arena_original, match, request=True)
        expected_ticket = arena_bound['tickets'] if arena_bound else 1
        permitted_ticket = (request.boost_pvp_ticket==expected_ticket and
            (checkpoint['schema']==1 or 1<=expected_ticket<=checkpoint['parameters']['arena_tickets']))
        final = _latest_message(recovery, recovered, 'BattleVerifyState')
        info = _latest_message(recovery, recovered, 'PvpBattleUserInfo')
        costs = _latest_message(recovery, recovered, 'ChargeCostInfo')
        if outcome == 'completed':
            chain = _load_chain(arena_original)
            chain_matches = [(d, r) for d, r in chain if r.get('path') == '/PvpBattleMatching']
            ends = [(d, r) for d, r in chain if r.get('path') == '/PvpBattleEnd']
            if (not _certain(match) or len(chain_matches) != 1 or chain_matches[0][0] != arena_original
                    or len(ends) != 1):
                raise DailyPlanError('没有本场唯一且明确成功的竞技场结算。')
            end_dir, end_row = ends[0]
            if not _certain(end_row):
                from battle_engine.recorded_pvp import no_game_receipt
                history = _latest_message(recovery, recovered, 'PvpBattleHistory')
                history_row = next(r for r in reversed(recovered) if r.get('path') == '/PvpBattleHistory' and _certain(r))
                ended, _ = no_game_receipt(chain, history, history_row.get('transport', {}).get('server_now_time'))
                submitted_check = dict(server_receipt_bound=True, original_rejected_request_retained=True)
            else:
                ended = _protobuf(end_dir, end_row); submitted = _protobuf(end_dir, end_row, request=True)
                submitted_check = dict(submitted_result=ended.battle_result == submitted.battle_result)
            check = arena_postcheck(before_user, before_free, request.boost_pvp_ticket, ended, final, info, costs)
            checks = dict(check['checks'], **submitted_check,
                          requested_ticket_limit=permitted_ticket)
            if any(r.get('path') not in ('/PvpBattleEnd', '/BattleExit') for r in _mutations(recovered)):
                raise DailyPlanError('竞技场恢复包含无关变更。')
        else:
            if _mutations(recovered) or len(mutation_rows) != 1 or not _rejected(match):
                raise DailyPlanError('缺少竞技场明确拒绝且仅只读核对的证据。')
            checks = dict(rejected=True, idle=final.state == 3 and not final.blue_char_info and not final.red_char_info,
                          account_unchanged=_equal(before_user, info),
                          free_tickets_unchanged=before_free is not None and free_balances(costs).get(15) == before_free,
                          requested_ticket_limit=permitted_ticket)
    elif operation == 'hunt':
        if len(mutation_rows) != 1 or mutation_rows[0].get('path') != '/HuntDispatch' or _mutations(recovered):
            raise DailyPlanError('扫荡恢复必须只核对本步骤的一次扫荡。')
        mutation = mutation_rows[0]; at = rows.index(mutation)
        request = _protobuf(original, mutation, request=True)
        p = checkpoint['parameters']
        target=step.get('target') if checkpoint['schema'] in MODERN_SCHEMAS else None
        expected_group=target['group_id'] if target else p['hunt_group_id']
        expected_id=target['id'] if target else p['hunt_id']
        resource_type=32 if step['name']=='daily_torch' else 21
        if request.hunt_dispatch_group_id != expected_group or request.hunt_dispatch_id != expected_id:
            raise DailyPlanError('扫荡请求与原日常关卡不一致。')
        old_hunt = _latest_message(original, rows[:at], 'HuntDispatchInfo')
        old_items = _latest_message(original, rows[:at], 'ItemInfo')
        current_hunt = _latest_message(recovery, recovered, 'HuntDispatchInfo')
        current_items = _latest_message(recovery, recovered, 'ItemInfo')
        current_free = free_balances(_latest_message(recovery, recovered, 'ChargeCostInfo')).get(resource_type)
        if outcome == 'skipped':
            import re
            diagnostic = mutation.get('transport', {}).get('error_message', '')
            exact = re.fullmatch(r"User's charge cost time has not yet been reset\.\s*\(elementType: "+str(resource_type)+r", lastChargeTime: ([\d :\-]+)\)", diagnostic)
            checks = dict(explicit_clock_rejection=_rejected(mutation) and mutation['transport']['error_type'] == -18 and bool(exact),
                          hunt_unchanged=_equal(old_hunt, current_hunt), inventory_unchanged=_equal(old_items, current_items),
                          free_rice_observed=current_free is not None)
        else:
            payment = step.get('payment_plan') or {}
            before_free = free_balances(_latest_message(original, rows[:at], 'ChargeCostInfo')).get(resource_type)
            _protobuf(original, mutation)
            rice_spent = payment.get('count', 0)
            checks = dict(accepted=_certain(mutation), payment_frozen=payment.get('type') == resource_type
                and payment.get('runs') == request.count and payment.get('group_id') == request.hunt_dispatch_group_id
                and payment.get('id') == request.hunt_dispatch_id and type(rice_spent) is int and rice_spent > 0,
                resource_delta=before_free is not None and current_free is not None and before_free-current_free == rice_spent,
                hunt_and_inventory_queried=True)
    elif operation == 'daily_equipment':
        if outcome != 'completed':
            raise DailyPlanError('日常装备恢复需要确认原变更完成。')
        from assistant_daily_equipment import verify_daily_equipment_proof
        checks = verify_daily_equipment_proof(original, rows, recovery, recovered, step['name'])
    elif operation == 'event_collection':
        if outcome != 'completed' or _mutations(recovered):
            raise DailyPlanError('收菜恢复只能使用原始成功回执及只读后查。')
        from assistant_event_recovery import verify_collection_proof
        checks = verify_collection_proof(original, rows, recovery, recovered, step['name'],
            parameters={'auto_sell':checkpoint['parameters'].get('fishing_auto_sell',False)} if step['name']=='fishing_claim' else None)
    else:
        if outcome != 'skipped' or _mutations(recovered):
            raise DailyPlanError('任务组合仅支持明确拒绝且状态未变后的跳过恢复。')
        last = mutation_rows[-1]
        if last.get('path') not in ('/MissionClear', '/PassReward') or not _rejected(last) or not all(_certain(r) for r in mutation_rows[:-1]):
            raise DailyPlanError('任务步骤包含未确认变更，不能恢复。')
        at = rows.index(last)
        if last['path'] == '/PassReward': name = 'PassInfo'
        else: name = 'EventMissionInfo' if _protobuf(original, last, request=True).group_type == 2 else 'MissionInfo'
        before = _latest_message(original, rows[:at], name)
        after = _latest_message(original, rows[at+1:], name)
        current = _latest_message(recovery, recovered, name)
        checks = dict(explicit_rejection=True, prior_mutations_confirmed=True,
                      before_after_unchanged=_equal(before, after), current_unchanged=_equal(after, current))
    if not checks or not all(v is True for v in checks.values()):
        raise DailyPlanError('日常步骤的业务恢复证据不充分，继续保留原状态。')
    prior = {k: deepcopy(step.get(k)) for k in ('status', 'result', 'result_hash', 'proof', 'mutation_count')}
    resolution = dict(operation=operation, outcome=outcome, evidence=str(recovery), checks=checks,
                      proof=dict(evidence=str(recovery), start=0, end=len(recovered), ledger_hash=_digest(recovered)),
                      original_state=prior, resolved_at=_now())
    claim_path = original / ('daily-resolution-' + step['name'] + '.private.json')
    claim = dict(source=str(source_path), evidence=str(recovery), outcome=outcome,
                 original_checkpoint_hash=hashlib.sha256(before_bytes).hexdigest())
    try:
        with claim_path.open('x', encoding='utf-8') as stream:
            json.dump(claim, stream, indent=2); stream.flush(); os.fsync(stream.fileno())
    except FileExistsError:
        if json.loads(claim_path.read_text(encoding='utf-8')) != claim:
            raise DailyPlanError('该步骤已有不同的恢复写入，请核对记录。')
    if source_path.read_bytes() != before_bytes:
        raise DailyPlanError('核对期间日常检查点发生变化，未覆盖原记录。')
    if checkpoint['schema'] in MODERN_SCHEMAS and operation=='arena':
        if outcome=='completed' and not arena_already_accounted:
            _record_resource(checkpoint,step,'free_arena_tickets_spent','free_arena_ticket_limit','arena_spent',expected_ticket)
            step['arena_state']['completed'].append(dict(arena_bound,checks=checks,recovered_by=str(recovery)))
        step['arena_state']['current']=None
    if checkpoint['schema'] in MODERN_SCHEMAS and operation=='hunt' and outcome=='completed':
        kind,spent_field,limit_field,step_field=(32,'free_torch_spent','free_torch_limit','torch_spent') if step['name']=='daily_torch' else (21,'free_rice_spent','free_rice_limit','rice_spent')
        _record_resource(checkpoint,step,spent_field,limit_field,step_field,rice_spent)
        step['resource_current']=None
    resolved_status=outcome
    if checkpoint['schema'] in MODERN_SCHEMAS and outcome=='completed':
        if operation=='arena':
            remaining=checkpoint['budget']['free_arena_ticket_limit']-checkpoint['budget']['free_arena_tickets_spent']
            if remaining >= (1 if checkpoint['parameters']['arena_mode']=='all' else checkpoint['parameters']['arena_tickets']):resolved_status='partial'
        elif operation=='hunt':
            payment=step.get('payment_plan') or {}
            unit=payment.get('count',0)//payment.get('runs',1) if payment.get('runs',0)>0 else 0
            if unit>0 and checkpoint['budget'][limit_field]-checkpoint['budget'][spent_field]>=unit:resolved_status='partial'
    step.update(status=resolved_status, resolution=resolution, finished_at=_now(),
                reason='专门恢复已核对；本步骤不再重跑。', result=dict(recovery=result, checks=checks, outcome=outcome))
    if checkpoint['schema']==1:step['rice_spent']=rice_spent
    step['result_hash'] = _digest(step['result'])
    checkpoint.setdefault('resolutions', []).append(resolution)
    if checkpoint['schema']==1:
        checkpoint['budget']['free_rice_spent'] = sum(s.get('rice_spent', 0) for s in checkpoint['steps'] if s['status'] == 'completed')
    if checkpoint['budget']['free_rice_spent'] > checkpoint['budget']['free_rice_limit']:
        raise DailyPlanError('恢复后的实际消耗超出原预算，需进一步核对。')
    checkpoint.update(status='paused', reason='中断步骤已核对，可以继续原计划的未完成部分。')
    _save(checkpoint)
    return dict(operation=operation, outcome=outcome, step=step['name'], checks=checks,
                summary=summarize_daily(checkpoint), checkpoint=str(source_path))


def reset_daily_unstarted_arena(source, battle_source):
    """Release only an evidenced child which never attempted a mutating send."""
    checkpoint=load_daily_checkpoint(source)
    if checkpoint.get('schema') not in MODERN_SCHEMAS:raise DailyPlanError('该旧日常不支持逐场未开始恢复。')
    active=[s for s in checkpoint['steps'] if s['name']=='arena' and s['status'] in ('running','uncertain','partial','failed_no_mutation')]
    if len(active)!=1:raise DailyPlanError('没有唯一的中断日常竞技场步骤。')
    step=active[0]; state=step.get('arena_state') or {}; current=state.get('current') or {}
    original=Path(checkpoint['_checkpoint_path']).parent.resolve(); child=Path(battle_source).resolve()
    if not current.get('evidence') or Path(current['evidence']).resolve()!=child or not child.is_relative_to(original):
        raise DailyPlanError('未开始子场记录与日常当前场不一致。')
    ledger=child/'ledger.private.json'
    if not ledger.is_file():raise DailyPlanError('子场缺少持久账本，不能据此解除核对。')
    rows=json.loads(ledger.read_text(encoding='utf-8'))
    if not isinstance(rows,list) or any(not isinstance(r,dict) for r in rows) or _mutations(rows):
        raise DailyPlanError('子场已尝试匹配或其他变更，不能按未开始处理。')
    if current.get('index')!=len(state.get('completed',[]))+1:
        raise DailyPlanError('未开始子场序号与已完成记录不一致。')
    parent_rows=json.loads((original/'ledger.private.json').read_text(encoding='utf-8'))
    start=step.get('ledger_start')
    if type(start) is not int or not 0<=start<=len(parent_rows):raise DailyPlanError('日常步骤账本范围缺失。')
    proof=dict(evidence=str(child),start=0,end=len(rows),ledger_hash=_digest(rows))
    record=dict(index=current['index'],evidence=str(child),proof=proof,reset_at=_now())
    step.setdefault('unstarted_child_resets',[]).append(record)
    state['current']=None
    step.update(status='partial',finished_at=_now(),operation_start=len(parent_rows),reason='当前子场只做过查询，未发起匹配；已完成场次保留。',
                result=dict(unstarted_child=record),proof=dict(evidence=str(original),start=start,end=len(parent_rows),ledger_hash=_digest(parent_rows[start:])))
    step['mutation_count']=len(_mutations(parent_rows[start:]));step['result_hash']=_digest(step['result'])
    checkpoint.update(status='paused',reason=step['reason'])
    _save(checkpoint)
    return dict(operation='arena',outcome='not_started',step='arena',summary=summarize_daily(checkpoint),checkpoint=checkpoint['_checkpoint_path'])


def validate_daily_resume(checkpoint, parameters, *, account, data_version=None):
    """Validate identity, plan and completion evidence without any game calls."""
    if checkpoint.get('schema') not in {1}|MODERN_SCHEMAS:
        raise DailyPlanError('日常检查点版本尚未支持。')
    if not account or checkpoint.get('account') != account:
        raise DailyPlanError('日常检查点账号未确认或与当前账号不同。')
    if not checkpoint.get('data_version') or data_version != checkpoint['data_version']:
        raise DailyPlanError('客户端或设计数据版本未确认或已变化，不能沿用旧日常计划。')
    normalized = _parameters(parameters,schema=checkpoint['schema'])
    if checkpoint.get('parameters_hash') != _digest(normalized) or checkpoint.get('parameters') != normalized:
        raise DailyPlanError('日常参数或预算与原计划不同，请勿当作原任务恢复。')
    # Do not normalize an old recorded graph to the new reward order: doing so
    # would either strand a valid schema2 continuation or replay prior claims.
    expected = build_daily_plan(normalized, account=account,schema=checkpoint['schema'])
    if checkpoint['schema'] != expected['schema']:
        raise DailyPlanError('日常参数格式与检查点版本不一致。')
    graph = [(n['name'], n['after']) for n in checkpoint.get('steps', [])]
    if checkpoint.get('graph_hash') != _digest(graph) or _digest(graph) != expected['graph_hash']:
        raise DailyPlanError('日常步骤或依赖记录发生变化。')
    for step in checkpoint['steps']:
        if step['status'] in ('running', 'uncertain'):
            raise DailyPlanError('日常有执行中或结果不明的步骤，先核对实际操作，不能整步重跑。')
        if step['status'] not in TERMINAL | RESUMABLE:
            raise DailyPlanError('日常步骤状态未知，不能自动恢复。')
        if step['status'] in TERMINAL:
            _step_proof(step)
        elif step['status'] in ('failed_no_mutation', 'blocked'):
            if not step.get('proof') or step.get('mutation_count') != 0:
                raise DailyPlanError('失败步骤缺少零变更证据，不能重试。')
            _step_proof(step)
        elif step['status']=='partial':
            _step_proof(step)
            proof=step.get('proof') or {}
            rows=json.loads((Path(proof['evidence'])/'ledger.private.json').read_text(encoding='utf-8'))
            if not step.get('resolution') and any(not _confirmed_step_mutation(step['name'],r) for r in _mutations(rows[proof['start']:proof['end']])):
                raise DailyPlanError('暂停步骤包含尚未确认的变更，不能整步重跑。')
    if checkpoint['schema']==1:
        spent = sum(int(n.get('rice_spent', 0)) for n in checkpoint['steps'] if n['status'] == 'completed')
        if (checkpoint.get('budget') != dict(free_rice_limit=normalized['rice_budget'], free_rice_spent=spent)
                or spent < 0 or spent > normalized['rice_budget']):
            raise DailyPlanError('日常预算账与已完成步骤不一致。')
    elif checkpoint['budget'].get('frozen'):
        exploration_rice=_exploration_rice_included(checkpoint)
        exploration_spent=_exploration_rice_spent(checkpoint)
        if not exploration_rice and exploration_spent:
            raise DailyPlanError('旧日常检查点没有授权探索消耗米饭，不能扩大原冻结预算。')
        initial=checkpoint.get('initial_free_resources',{})
        _proof_integrity(checkpoint.get('budget_source'))
        for name,kind,mode,cap,limit_field,spent_field,step_field in (
            ('daily_hunt',21,'rice_mode','rice_budget','free_rice_limit','free_rice_spent','rice_spent'),
            ('daily_torch',32,'torch_mode','torch_budget','free_torch_limit','free_torch_spent','torch_spent'),
            ('arena',15,'arena_mode','arena_ticket_budget','free_arena_ticket_limit','free_arena_tickets_spent','arena_spent')):
            available=initial.get(str(kind),0)
            if type(available) is not int or available<0:raise DailyPlanError('原始免费资源基线无效。')
            selected=name in normalized['steps'] or kind==21 and exploration_rice
            limit=(available if normalized[mode]=='all' else min(available,normalized[cap])) if selected else 0
            spent=sum(n.get(step_field,0) for n in checkpoint['steps'])
            if kind==21:spent+=exploration_spent
            if (type(spent) is not int or not 0<=spent<=limit or checkpoint['budget'].get(limit_field)!=limit
                    or checkpoint['budget'].get(spent_field)!=spent):
                raise DailyPlanError('日常冻结资源预算与逐步消耗账不一致。')
        if 'daily_event_battle' in normalized['steps']:
            available=initial.get('30');spent=sum(n.get('event_ap_spent',0) for n in checkpoint['steps'])
            if (type(available) is not int or available<0 or type(spent) is not int or not 0<=spent<=available
                    or checkpoint['budget'].get('free_event_ap_limit')!=available
                    or checkpoint['budget'].get('free_event_ap_spent')!=spent):
                raise DailyPlanError('活动免费次数的冻结预算与逐场消耗不一致。')
    elif checkpoint['budget'] != expected['budget'] or any(s['status']!='pending' for s in checkpoint['steps']):
        raise DailyPlanError('未完成资源前查的日常检查点包含执行记录。')
    return deepcopy(checkpoint)


def _rows(service):
    rows = getattr(service.api.client, 'rows', None)
    return rows if isinstance(rows, list) else None


def _proof(service, step, start):
    rows = _rows(service)
    directory = getattr(service.api.client, 'directory', None)
    if rows is None or start is None or not isinstance(directory, (str, Path)):
        step['proof'] = None
        return [] if rows is None else rows[start:]
    part = rows[start:]
    step['proof'] = dict(evidence=str(Path(directory).resolve()), start=start, end=len(rows), ledger_hash=_digest(part))
    return part


def _mutations(rows):
    return [r for r in rows if r.get('path', '').lstrip('/') not in DAILY_READS]


def _finish_step(service, checkpoint, step, status, result, start, *, reason=''):
    step.update(status=status, result=service.export(result), finished_at=_now(), reason=reason)
    step['result_hash'] = _digest(step['result'])
    part = _proof(service, step, start)
    step['mutation_count'] = len(_mutations(part))
    service.step_results = deepcopy(checkpoint['steps'])
    _save(checkpoint)


def _freeze_resource_budgets(service, checkpoint):
    if checkpoint['schema'] == 1 or checkpoint['budget'].get('frozen'):
        return
    p = checkpoint['parameters']
    specs = [('daily_hunt', 21, 'rice_mode', 'rice_budget', 'free_rice_limit'),
             ('daily_torch', 32, 'torch_mode', 'torch_budget', 'free_torch_limit'),
             ('arena', 15, 'arena_mode', 'arena_ticket_budget', 'free_arena_ticket_limit')]
    exploration_rice='daily_explore' in p['steps']
    if exploration_rice:checkpoint['budget']['exploration_rice_included']=True
    selected = [spec for spec in specs if spec[0] in p['steps'] or spec[1]==21 and exploration_rice]
    rows = _rows(service); start = len(rows) if rows is not None else None
    kinds=[s[1] for s in selected]+([30] if 'daily_event_battle' in p['steps'] else [])
    balances = free_balances(service.read('ChargeCostInfo', element_type=kinds)) if kinds else {}
    initial = {}
    for name, kind, mode, cap, field in specs:
        if name not in p['steps'] and not(kind==21 and exploration_rice):
            checkpoint['budget'][field] = 0
            continue
        available = balances.get(kind)
        if type(available) is not int or available < 0:
            from assistant_service import AssistantCondition
            gate = decision('missing_state', '日常免费资源前查不完整，未开始消耗。', missing=['ChargeCostInfo.type'+str(kind)])
            raise AssistantCondition(gate['reason'], gate)
        initial[str(kind)] = available
        checkpoint['budget'][field] = available if p[mode] == 'all' else min(available, p[cap])
    if 'daily_event_battle' in p['steps']:
        available=balances.get(30)
        if type(available) is not int or available<0:
            raise DailyPlanError('未取得当前免费活动次数，尚未开始日常。')
        initial['30']=available;checkpoint['budget']['free_event_ap_limit']=available
    checkpoint['budget']['frozen'] = True
    checkpoint['initial_free_resources'] = initial
    proof = {}; _proof(service, proof, start)
    checkpoint['budget_source'] = proof.get('proof')
    _save(checkpoint)


def _current_step(service, name):
    return next(s for s in service.daily_checkpoint['steps'] if s['name'] == name)


def _exploration_rice_included(checkpoint):
    budget=checkpoint['budget']
    if 'exploration_rice_included' not in budget:return False
    if budget['exploration_rice_included'] is not True or not any(s['name']=='daily_explore' for s in checkpoint['steps']):
        raise DailyPlanError('探索米饭冻结预算标记与原步骤不一致。')
    return True


def _exploration_rice_spent(checkpoint):
    total=0
    for step in checkpoint['steps']:
        amount=step.get('exploration_rice_spent',0)
        if type(amount) is not int or amount<0 or amount and step['name']!='daily_explore':
            raise DailyPlanError('探索米饭的逐步消耗记录无效。')
        total+=amount
    return total


def _verify_exploration_rice_result(checkpoint,step,result):
    amount=result.get('actual_free_rice',0) if isinstance(result,dict) else 0
    recorded=_exploration_rice_spent(checkpoint)
    if(type(amount) is not int or amount<0 or amount!=step.get('exploration_rice_spent',0)
        or recorded and not _exploration_rice_included(checkpoint)):
        raise WorkflowFailure('探索米饭结果与已核实的逐战账本不一致。',reconciliation_required=True)
    total=sum(s.get('rice_spent',0) for s in checkpoint['steps'])+recorded
    if(type(total) is not int or total<0 or total!=checkpoint['budget']['free_rice_spent']
        or total>checkpoint['budget']['free_rice_limit']):
        raise WorkflowFailure('探索与扫荡的共享米饭预算未通过核对。',reconciliation_required=True)


def _record_resource(checkpoint, step, spent_field, limit_field, step_field, amount):
    if type(amount) is not int or amount < 0:
        raise WorkflowFailure('Daily resource accounting', reconciliation_required=True)
    if checkpoint['budget'][spent_field] + amount > checkpoint['budget'][limit_field]:
        raise WorkflowFailure('Daily frozen resource budget exceeded', reconciliation_required=True)
    checkpoint['budget'][spent_field] += amount
    step[step_field] = step.get(step_field, 0) + amount


def _execute_hunt_v2(service, name, p):
    checkpoint = service.daily_checkpoint; step = _current_step(service, name)
    torch = name == 'daily_torch'
    kind, spent_field, limit_field, step_field = ((32, 'free_torch_spent', 'free_torch_limit', 'torch_spent') if torch else
        (21, 'free_rice_spent', 'free_rice_limit', 'rice_spent'))
    target = step.get('target')
    if target is None:
        if torch:
            observations = {n: service.read(n) for n in ('ItemInfo', 'PackInfo', 'SkyWayInfo', 'HuntingGroundInfoList')}
            selected = torch_target(service.tables, observations, auto=p['torch_auto'],
                                    group_id=p['torch_group_id'], hunt_id=p['torch_hunt_id'])
            if not selected['available']:
                if selected['status'] == 'missing_state':
                    from assistant_service import AssistantCondition
                    raise AssistantCondition(selected['reason'], selected)
                return dict(skipped=True, eligibility=selected, reason=selected['reason'])
            target = {k: v for k, v in selected.items() if k != 'row'}
        else:
            target = dict(group_id=p['hunt_group_id'], id=p['hunt_id'], automatic=False)
        step['target'] = target; _save(checkpoint)
    row = service.tables.rows('HuntDispatchTable').get((target['group_id'], target['id']))
    if row is None or hunt_currency(row, service.tables) != kind or row.apPerTime <= 0:
        return dict(skipped=True, reason='所选日常副本与免费资源类型不符或费用缺失，未改用其他资源。')
    starting_spent = step.get(step_field, 0)
    reason = ''
    while checkpoint['budget'][limit_field] - checkpoint['budget'][spent_field] >= row.apPerTime:
        if service.stopped():
            return dict(partial=True, target=target, reason='用户在已核实的扫荡批次之间停止。',
                        **{'actual_free_torch' if torch else 'actual_free_rice':step.get(step_field, 0)})
        costs = service.read('ChargeCostInfo', element_type=[kind])
        free = free_balances(costs).get(kind)
        if free is None:
            from assistant_service import AssistantCondition
            gate = decision('missing_state', '当前免费资源数量尚未确认。', missing=['ChargeCostInfo.type'+str(kind)])
            raise AssistantCondition(gate['reason'], gate)
        count = min(100, min(free, checkpoint['budget'][limit_field]-checkpoint['budget'][spent_field]) // row.apPerTime)
        if count < 1:
            reason = '当前免费资源不足一次副本，余量保留；不使用堆叠资源。'
            break
        rows = _rows(service)
        step['operation_start'] = len(rows) if rows is not None else None
        expected = count * row.apPerTime
        step['payment_plan'] = dict(type=kind, count=expected, runs=count,
                                    group_id=target['group_id'], id=target['id'])
        step['resource_current'] = dict(step['payment_plan'], root_ledger_start=step['operation_start'])
        _save(checkpoint)
        try:
            value = service.run('hunt', dict(group_id=target['group_id'], id=target['id'], count=count))
        except Exception as exc:
            current_rows = _rows(service)
            start = step.get('operation_start')
            sent = _mutations(current_rows[start:]) if current_rows is not None and type(start) is int else []
            gate = getattr(exc, 'eligibility', None)
            if not sent and isinstance(gate, dict) and gate.get('status') in ('unavailable', 'unsupported'):
                step['resource_current'] = None; _save(checkpoint)
                return dict(skipped=step.get(step_field, 0)==0, target=target, reason=gate.get('reason','当前副本条件不足。'),
                            **{'actual_free_torch' if torch else 'actual_free_rice':step.get(step_field, 0)})
            raise
        changes = value.get('resource_changes', []) if isinstance(value, dict) else []
        change = next((c for c in changes if c.get('type') == kind), None)
        if change is None or change.get('delta') != -expected:
            raise WorkflowFailure('Daily hunt payment receipt', reconciliation_required=True)
        _record_resource(checkpoint, step, spent_field, limit_field, step_field, expected)
        step.setdefault('resource_batches', []).append(dict(step['payment_plan']))
        step['resource_current'] = None
        rows = _rows(service); step['operation_start'] = len(rows) if rows is not None else None
        _save(checkpoint)
    return dict(skipped=step.get(step_field, 0)==0, target=target, reason=reason,
                batches=deepcopy(step.get('resource_batches', [])),
                **{'actual_free_torch' if torch else 'actual_free_rice':step.get(step_field, 0)},
                consumed_this_attempt=step.get(step_field, 0)-starting_spent)


def _execute_arena_v2(service, p):
    from arena_batch import arena_match_scope
    checkpoint = service.daily_checkpoint; step = _current_step(service, 'arena')
    multiplier = p['arena_tickets']; limit = checkpoint['budget']['free_arena_ticket_limit']
    all_tickets = p['arena_mode']=='all'
    state = step.setdefault('arena_state', dict(multiplier=multiplier,
                                               planned_battles=(limit+multiplier-1)//multiplier if all_tickets else limit//multiplier,
                                               completed=[], current=None))
    if state.get('current'):
        raise DailyPlanError('日常竞技场仍有未核对的同场记录，不能重新匹配。')
    while limit-checkpoint['budget']['free_arena_tickets_spent'] >= (1 if all_tickets else multiplier):
        if service.stopped():
            return dict(partial=True, reason='用户在已核实的竞技场对局之间停止。',
                        arena_state=deepcopy(state), actual_free_arena_tickets=step.get('arena_spent',0))
        free = free_balances(service.read('ChargeCostInfo', element_type=[15])).get(15)
        if free is None:
            from assistant_service import AssistantCondition
            gate = decision('missing_state','免费竞技场券数量尚未确认。',missing=['ChargeCostInfo.type15'])
            raise AssistantCondition(gate['reason'],gate)
        tickets = min(multiplier,limit-checkpoint['budget']['free_arena_tickets_spent'],free) if all_tickets else multiplier
        if free < tickets or tickets < 1:
            return dict(skipped=not state['completed'], reason='当前免费竞技场券不足所选倍率，余票保留；不使用持久券。',
                        arena_state=deepcopy(state), actual_free_arena_tickets=step.get('arena_spent',0))
        index = len(state['completed'])+1
        state['planned_battles'] = max(state['planned_battles'],index)
        rows = _rows(service); step['operation_start'] = len(rows) if rows is not None else None
        with arena_match_scope(service.api, index) as evidence:
            state['current'] = dict(index=index, evidence=str(evidence) if evidence else None, tickets=tickets,
                                    root_ledger_start=step['operation_start'])
            try:
                _save(checkpoint)
                callback = getattr(service.api.client,'arena_match_started',None)
                if callable(callback):callback(index,str(evidence) if evidence else None,
                    dict(tickets=tickets,persistent_tickets=0,batch_index=index,batch_total=state['planned_battles']))
                value = service.run('arena',dict(tickets=tickets))
            except Exception as exc:
                child_rows=_rows(service)
                if child_rows is not None and not _mutations(child_rows):
                    save=getattr(service.api.client,'save',None)
                    if callable(save):save()
                    if evidence:
                        step.setdefault('unstarted_child_resets',[]).append(dict(index=index,evidence=str(evidence),reset_at=_now(),
                            proof=dict(evidence=str(evidence),start=0,end=len(child_rows),ledger_hash=_digest(child_rows))))
                    state['current']=None; _save(checkpoint)
                    gate=getattr(exc,'eligibility',None)
                    if isinstance(gate,dict) and gate.get('status') in ('unavailable','unsupported'):
                        return dict(skipped=not state['completed'],reason=gate.get('reason','当前竞技场条件不足。'),
                                    arena_state=deepcopy(state),actual_free_arena_tickets=step.get('arena_spent',0))
                raise
            changes = value.get('resource_changes',[]) if isinstance(value,dict) else []
            change = next((c for c in changes if c.get('type')==15),None)
            if change is None or change.get('delta')!=-tickets:
                raise WorkflowFailure('Daily arena payment receipt',reconciliation_required=True)
            _record_resource(checkpoint,step,'free_arena_tickets_spent','free_arena_ticket_limit','arena_spent',tickets)
            state['completed'].append(dict(index=index,evidence=str(evidence) if evidence else None,tickets=tickets,
                result_hash=_digest(value),checks=value.get('checks',{})))
            state['current']=None; _save(checkpoint)
            callback=getattr(service.api.client,'arena_match_verified',None)
            if callable(callback):callback(index,str(evidence) if evidence else None,value)
        rows = _rows(service); step['operation_start'] = len(rows) if rows is not None else None
        _save(checkpoint)
    return dict(skipped=not state['completed'],arena_state=deepcopy(state),
                actual_free_arena_tickets=step.get('arena_spent',0),remainder=limit-step.get('arena_spent',0))


def _execute(service, name, parameters, remaining):
    if name=='fishing_claim':
        return service.run(name,dict(auto_sell=parameters.get('fishing_auto_sell',False)))
    if name in DAILY_EQUIPMENT_STEPS:
        from assistant_daily_equipment import run_daily_equipment
        return run_daily_equipment(service,name)
    if service.daily_checkpoint['schema'] in MODERN_SCHEMAS:
        if name in ('daily_event_battle','daily_event_mini'):
            from assistant_daily_events import run_event_daily
            return run_event_daily(service,name)
        if name in ('daily_hunt','daily_torch'):return _execute_hunt_v2(service,name,parameters)
        if name=='arena':return _execute_arena_v2(service,parameters)
        if name in ('daily_dating','daily_friendship'):
            active=_current_step(service,name)
            relationship_state=active.get('relationship_state') or {}
            budget=relationship_state.get('remaining_budget') or (active.get('result') or {}).get('summary',{}).get('remaining_budget')
            values=dict(buy_deco=parameters['dating_buy_deco']) if name=='daily_dating' else {}
            if budget is not None:values['budget_remaining']=deepcopy(budget)
            return service.run(name,values)
    if name == 'daily_hunt':
        row = service.tables.rows('HuntDispatchTable').get((parameters['hunt_group_id'], parameters['hunt_id']))
        if row is None:
            return dict(skipped=True, eligibility=decision('unsupported', '日常扫荡关卡不在当前设计表。'))
        if hunt_currency(row, service.tables) != 21:
            return dict(skipped=True, eligibility=decision('unavailable', '所选关卡消耗火把，当前预算仅允许免费米饭。'))
        costs = service.read('ChargeCostInfo', element_type=[21])
        rice = free_balances(costs).get(21)
        if rice is None:
            from assistant_service import AssistantCondition
            gate = decision('missing_state', '免费米饭数量尚未确认，不能按零余额跳过。', missing=['ChargeCostInfo.type21'])
            raise AssistantCondition(gate['reason'], gate)
        if row.apPerTime <= 0:
            return dict(skipped=True, eligibility=decision('unsupported', '关卡米饭费用尚未确认。'))
        count = min(100, min(rice, remaining) // row.apPerTime)
        if count < 1:
            return dict(skipped=True, eligibility=decision('unavailable', '当前免费米饭或剩余预算不足一次；不会购买或使用堆叠米饭。'))
        expected = count * row.apPerTime
        checkpoint = service.daily_checkpoint
        current_step = next(s for s in checkpoint['steps'] if s['name'] == 'daily_hunt')
        current_step['payment_plan'] = dict(type=21, count=expected, runs=count,
            group_id=parameters['hunt_group_id'], id=parameters['hunt_id'])
        _save(checkpoint)
        value = service.run('hunt', dict(group_id=parameters['hunt_group_id'], id=parameters['hunt_id'], count=count))
        changes = value.get('resource_changes', []) if isinstance(value, dict) else []
        rice_change = next((c for c in changes if c.get('type') == 21), None)
        if rice_change is None or rice_change.get('delta') != -expected:
            raise WorkflowFailure('Daily hunt payment receipt', reconciliation_required=True)
        return dict(value=value, actual_free_rice=-rice_change['delta'])
    if name == 'arena': return service.run('arena', dict(tickets=1))
    if name in ('daily', 'weekly', 'events','daily_event_rewards'):
        return service.claim_ready_missions('events' if name=='daily_event_rewards' else name)
    return service.run(name, {})


def run_daily(service, parameters, *, resume_from=None):
    """Execute/resume selected remaining steps, preserving all prior evidence."""
    context = getattr(service.api.client, 'state_context', {})
    context = context if isinstance(context, dict) else {}
    directory = getattr(service.api.client, 'directory', None)
    directory = Path(directory).resolve() if isinstance(directory, (str, Path)) else None
    if resume_from is not None:
        checkpoint = validate_daily_resume(load_daily_checkpoint(resume_from), parameters, account=context.get('account'),
                                           data_version=context.get('data_version'))
        for step in checkpoint['steps']:
            current=(step.get('arena_state') or {}).get('current')
            if step['name']=='arena' and step['status'] in ('partial','failed_no_mutation') and current:
                # Older startup callbacks ran outside the zero-send guard.
                # Repair only an evidenced, entirely read-only child journal.
                reset_daily_unstarted_arena(Path(checkpoint['_checkpoint_path']).parent,battle_source=current['evidence'])
                checkpoint=validate_daily_resume(load_daily_checkpoint(resume_from),parameters,
                    account=context.get('account'),data_version=context.get('data_version'))
        if directory is None:
            raise DailyPlanError('日常恢复需要新的持久证据目录。')
        source_path = Path(checkpoint['_checkpoint_path'])
        target = directory / 'daily-checkpoint.private.json'
        if source_path == target or target.exists():
            raise DailyPlanError('日常恢复必须使用新的证据目录。')
        try:
            with (source_path.parent / 'daily-resume-claim.private.json').open('x', encoding='utf-8') as stream:
                json.dump(dict(source=str(source_path), destination=str(target)), stream)
                stream.flush(); os.fsync(stream.fileno())
        except FileExistsError as exc:
            raise DailyPlanError('该日常已开始续跑，请先核对其最新记录。') from exc
        checkpoint['source_checkpoint'] = str(source_path)
        checkpoint['_checkpoint_path'] = str(target)
        for step in checkpoint['steps']:
            if step['status'] in RESUMABLE: step['status'] = 'pending'
    else:
        checkpoint = build_daily_plan(parameters, account=context.get('account'), data_version=context.get('data_version'))
        if directory is not None:
            path = directory / 'daily-checkpoint.private.json'
            if path.exists():
                raise DailyPlanError('当前目录已有日常计划，不能重新执行整套。')
            checkpoint['_checkpoint_path'] = str(path)
    service.daily_checkpoint = checkpoint
    service.step_results = deepcopy(checkpoint['steps'])
    checkpoint.update(phase='precheck', status='running')
    _save(checkpoint)
    try:
        before = service.panel('routine')
        _freeze_resource_budgets(service, checkpoint)
    except Exception as exc:
        checkpoint.update(status='precheck_failed', reason='日常前查失败，尚未执行步骤。')
        _save(checkpoint)
        raise DailyExecutionFailure('Daily precheck', checkpoint) from exc
    checkpoint.setdefault('before', before.get('checklist', {}))
    for index, step in enumerate(checkpoint['steps']):
        if step['status'] in TERMINAL:
            continue
        if service.stopped():
            checkpoint.update(status='paused', reason='用户已停止；已完成步骤保留。')
            _save(checkpoint)
            raise DailyExecutionFailure('Daily stopped', checkpoint)
        if any(next(n for n in checkpoint['steps'] if n['name'] == dep)['status'] not in TERMINAL for dep in step['after']):
            raise DailyPlanError('日常依赖尚未结束，禁止提前领奖。')
        rows = _rows(service); start = len(rows) if rows is not None else None
        if checkpoint['schema'] in MODERN_SCHEMAS and step.get('proof'):
            step.setdefault('segments',[]).append({k:deepcopy(step[k]) for k in ('proof','result','result_hash','resolution') if k in step})
        step.update(status='running', attempts=step.get('attempts', 0)+1, started_at=_now(), ledger_start=start)
        checkpoint['phase'] = step['name']; _save(checkpoint)
        service.step_results = deepcopy(checkpoint['steps'])
        service.progress(index, len(checkpoint['steps']), step['name'], 'running')
        try:
            result = _execute(service, step['name'], checkpoint['parameters'],
                              checkpoint['budget']['free_rice_limit'] - checkpoint['budget']['free_rice_spent'])
            if checkpoint['schema'] in MODERN_SCHEMAS and step['name']=='daily_explore':
                _verify_exploration_rice_result(checkpoint,step,result)
            current_rows = _rows(service)
            if current_rows is not None and start is not None and any(not _confirmed_step_mutation(step['name'],r) for r in _mutations(current_rows[start:])):
                raise WorkflowFailure('Daily step mutation confirmation', reconciliation_required=True)
        except Exception as exc:
            rows = _rows(service)
            failure_start=step.get('operation_start',start) if checkpoint['schema'] in MODERN_SCHEMAS else start
            part = rows[failure_start:] if rows is not None and type(failure_start) is int else []
            sent = _mutations(part)
            if step['name'] in ('daily_event_battle','daily_event_mini') and not (step.get('event_state') or {}).get('current'):
                sent=[r for r in sent if r.get('path')!='/LoginUser']
            gate = getattr(exc, 'eligibility', None)
            gate = gate if isinstance(gate, dict) else None
            uncertain = bool(sent or getattr(exc, 'reconciliation_required', False)
                             or (rows is None and service.pending))
            if not uncertain:
                service.pending = False
            relationship_state=step.get('relationship_state')
            if checkpoint['schema'] in MODERN_SCHEMAS and isinstance(relationship_state,dict):
                for key in ('actual_free_dating','actual_stacked_dating','actual_free_friendship','actual_stacked_friendship','deco_spent'):
                    step[key]=relationship_state.get(key,0)
            if not uncertain and gate and gate.get('status') in ('unavailable', 'unsupported'):
                _finish_step(service, checkpoint, step, 'skipped', dict(eligibility=gate, skipped=True), start, reason=gate['reason'])
                service.progress(index+1, len(checkpoint['steps']), step['name'], 'skipped')
                continue
            status = 'uncertain' if uncertain else 'blocked' if gate and gate.get('status') == 'missing_state' else 'failed_no_mutation'
            if checkpoint['schema'] in MODERN_SCHEMAS and not uncertain and (step.get('resource_batches') or (step.get('arena_state') or {}).get('completed') or (step.get('event_state') or {}).get('completed') or
                    (isinstance(relationship_state,dict) and relationship_state.get('completed_actions',0)>0)):
                status='partial'
            reason = gate['reason'] if gate else '步骤执行未完成，已保留账本与此前成功结果。'
            if isinstance(exc, (BattleInputError, BattleTeamPrecondition)): reason = exc.public_message
            _finish_step(service, checkpoint, step, status, dict(eligibility=gate, error_type=type(exc).__name__), start, reason=reason)
            checkpoint.update(status='reconciliation_required' if uncertain else 'blocked', reason=reason)
            _save(checkpoint)
            if uncertain: service.pending = True
            raise DailyExecutionFailure('Daily ' + step['name'], checkpoint, uncertain=uncertain) from exc
        exported = service.export(result)
        if checkpoint['schema'] in MODERN_SCHEMAS and isinstance(result,dict):
            for key in ('actual_free_dating','actual_stacked_dating','actual_free_friendship','actual_stacked_friendship','deco_spent'):
                amount=result.get(key,0)
                if type(amount) is not int or amount<0:raise DailyPlanError('关系活动返回的实际消耗不合法。')
                relationship_state=step.get('relationship_state')
                step[key]=relationship_state.get(key,0) if isinstance(relationship_state,dict) else step.get(key,0)+amount
            partial=result.get('partial') is True or (isinstance(result.get('summary'),dict) and result['summary'].get('stopped') is True)
            if partial:
                _finish_step(service,checkpoint,step,'partial',exported,start,reason=result.get('reason','用户在已核实动作之间停止。'))
                checkpoint.update(status='paused',reason='用户已停止；已完成动作与实际资源消耗保留，后续领取尚未执行。')
                _save(checkpoint)
                return dict(steps=deepcopy(checkpoint['steps']),summary=summarize_daily(checkpoint),before=checkpoint.get('before',{}),
                            after={},checkpoint=checkpoint.get('_checkpoint_path'),validation=checkpoint['reason'])
        skipped = isinstance(exported, dict) and exported.get('skipped') is True
        if isinstance(exported, list) and (not exported or all(isinstance(r, dict) and isinstance(r.get('result'), dict) and r['result'].get('skipped') for r in exported)):
            skipped = True
        rows = _rows(service)
        prior_spending=bool((step.get('event_state') or {}).get('completed')) or any(step.get(k,0)>0 for k in ('rice_spent','exploration_rice_spent','torch_spent','arena_spent','event_ap_spent','actual_free_dating','actual_stacked_dating','actual_free_friendship','actual_stacked_friendship'))
        if rows is not None and start is not None and not _mutations(rows[start:]) and step['name'] != 'home' and not prior_spending and not (isinstance(result,dict) and result.get('changed')):
            skipped = True
        rice_spent = result.get('actual_free_rice', 0) if isinstance(result, dict) and step['name'] == 'daily_hunt' and not skipped else 0
        if checkpoint['schema']==1:
            step['rice_spent'] = rice_spent
            checkpoint['budget']['free_rice_spent'] += rice_spent
        reason = (exported.get('reason') or (exported.get('eligibility') or {}).get('reason', '')) if isinstance(exported, dict) else ''
        if step['name']=='free_all' and isinstance(exported,list):
            busy=sum(r.get('result',{}).get('transaction_busy') is True for r in exported)
            if busy:reason=f'{busy} 个卡池的服务器抽卡事务仍忙，免费次数已保留。'
        if skipped and not reason: reason = '当前没有需要执行的变更，未重复发送。'
        _finish_step(service, checkpoint, step, 'skipped' if skipped else 'completed', exported, start, reason=reason)
        service.progress(index+1, len(checkpoint['steps']), step['name'], step['status'])
    checkpoint['phase'] = 'postcheck'; _save(checkpoint)
    try:
        after = service.panel('routine')
    except Exception as exc:
        checkpoint.update(status='postcheck_failed', reason='步骤已结束，最终任务清单查询失败；恢复仅补查，不重跑步骤。')
        _save(checkpoint)
        raise DailyExecutionFailure('Daily final checklist', checkpoint) from exc
    service.last_daily_panel = after
    checkpoint['after'] = after.get('checklist', {})
    checkpoint.update(phase='complete', status='completed_with_skips' if any(s['status'] == 'skipped' for s in checkpoint['steps']) else 'completed', reason='')
    _save(checkpoint)
    return dict(steps=deepcopy(checkpoint['steps']), summary=summarize_daily(checkpoint), before=checkpoint['before'],
                after=checkpoint['after'], checkpoint=checkpoint.get('_checkpoint_path'),
                validation='所选步骤已结束；已完成、跳过与实际任务进度分别展示，未将手动项目标记完成。')
