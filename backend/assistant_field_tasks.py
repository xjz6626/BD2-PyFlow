"""Bounded, durable dispatch management with authoritative catalyst checks.

0600D1A2/3FFB selects current talent candidates. 0600D216/D1E3 charges
catalystValue for every selected dispatch; 060193A5 excludes occupied prefab
variants. Completed dispatch rewards must be claimed before that object can
be dispatched again. No timer completion or resource balance is invented.
"""
import base64
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

import protos_pb2 as pb
from dispatch_rules import _character_skill, _candidates
from durable_file import replace_file
from game_workflows import WorkflowFailure, observe_after

JOURNAL = 'field-action.private.json'
RECOVERY = 'field-action-recovery.private.json'
READS = frozenset(('CharInfo','DispatchInfo','ItemInfo','ServerNowTime','PackInfo','PackInGameInfo'))


def normalize(value, integer):
    allowed={'character','ids','restart_completed','max_catalyst','reserve_catalyst'}
    if not isinstance(value,dict) or set(value)-allowed:
        raise ValueError('派遣参数包含不支持的选项。')
    ids=value.get('ids')
    if not isinstance(ids,list) or not 1<=len(ids)<=30:
        raise ValueError('请选择 1 至 30 个派遣对象。')
    ids=[integer(i,1,2**31-1) for i in ids]
    if len(set(ids))!=len(ids):raise ValueError('同一对象不能重复派遣。')
    restart=value.get('restart_completed',False)
    if type(restart) is not bool:raise ValueError('重新派遣选项必须为开关。')
    return dict(character=integer(value.get('character'),1,2**63-1),ids=ids,
        restart_completed=restart,max_catalyst=integer(value.get('max_catalyst',0),0,2**63-1),
        reserve_catalyst=integer(value.get('reserve_catalyst',0),0,2**63-1))


def _identity(service, journal=None, case=None):
    ctx=getattr(service.api.client,'state_context',{})
    if (not isinstance(ctx,dict) or any(not ctx.get(k) for k in ('account','data_version')) or
            journal is not None and any(ctx.get(k)!=journal.get(k) or ctx.get(k)!=(case or {}).get(k)
                                       for k in ('account','data_version'))):
        raise ValueError('缺少相同账号／数据版本的派遣上下文。')
    return {k:ctx[k] for k in ('account','data_version')}


def _encode(message):
    return base64.b64encode(message.SerializeToString(deterministic=True)).decode('ascii')


def _decode(value, name):
    return getattr(pb,name).FromString(base64.b64decode(value,validate=True))


def _save(service, journal, path=None):
    if path is None:
        directory=getattr(service.api.client,'directory',None)
        if not isinstance(directory,(str,Path)):raise ValueError('缺少派遣证据目录。')
        path=Path(directory)/JOURNAL
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.tmp')
    temporary.write_text(json.dumps(journal,ensure_ascii=False,indent=2),encoding='utf-8')
    replace_file(temporary,path)


def _dispatch_map(info):
    result={}
    for row in info.dispatch_info:
        if row.id in result:raise ValueError('服务器返回重复派遣对象。')
        result[row.id]=row
    return result


def _dispatch_values(info):
    # ServerNowTime is a query clock, not a stable property of the dispatch.
    return {i:r.end_time for i,r in _dispatch_map(info).items()}


def _items(info):
    result={}
    for item in info.item_info:
        key=f'{item.type}:{item.item_id}'
        result[key]=result.get(key,0)+item.item_count
    return {k:v for k,v in result.items() if v}


def plan(service, value, *, chars=None, dispatches=None, now=None, allow_injured=False):
    chars=service.read('CharInfo') if chars is None else chars
    dispatches=service.read('DispatchInfo') if dispatches is None else dispatches
    now=service.read('ServerNowTime').server_time if now is None else now
    if now<=0:raise ValueError('缺少服务器时间。')
    parsed,failure=_character_skill(service.tables,chars,value['character'],{})
    if failure:raise ValueError(failure['reason'])
    char,talent,skill=parsed
    if char.hp<0 or char.hp==0 and not allow_injured or char.expiry_time>0 and char.expiry_time<=now:
        raise ValueError('派遣角色已倒下或已到期。')
    ids,records,unknown=_candidates(service.tables,dispatches,skill)
    if unknown:raise ValueError('当前设计数据缺少派遣对象定义。')
    wanted=value['ids']
    if any(i not in ids for i in wanted):raise ValueError('所选目标不属于当前天赋候选，或同对象已有其他等级派遣。')
    rows=service.tables.rows('DispatchTable')
    if len({rows[i].prefabName for i in wanted})!=len(wanted):raise ValueError('同一对象不能选择多个等级。')
    running=[i for i in wanted if i in records and records[i].end_time>now]
    claimable=[i for i in wanted if i in records and records[i].end_time<=now]
    if claimable and not value['restart_completed']:
        raise ValueError('已完成目标尚未领取奖励；请启用领取后重新派遣，或先领取。')
    selected=[i for i in wanted if i not in running]
    cost=int(skill.catalystValue)*len(selected)
    if skill.catalystValue<0 or cost>value['max_catalyst']:
        raise ValueError('派遣费用超出本次催化剂预算。')
    return dict(character=str(char.inven_index),talent_group_id=skill.groupId,level=char.talent_level,
        selected_ids=selected,running_ids=running,claimable_ids=claimable,expected_cost=cost,
        catalyst_per_dispatch=int(skill.catalystValue),reserve_catalyst=value['reserve_catalyst'],
        durations={str(i):rows[i].dispatchTime for i in selected},now=now,
        before={str(i):_encode(r) for i,r in _dispatch_map(dispatches).items()})


def _refresh_user(service, phase):
    refresh=getattr(service.api.client,'managed_refresh_wallet',None)
    if not callable(refresh):raise ValueError('当前会话缺少真实催化剂余额刷新入口。')
    user=refresh(phase)
    if not isinstance(user,pb.UserDBInfo):raise ValueError('钱包刷新没有返回真实登录的用户状态。')
    owner=getattr(service.api.client,'owner_index',None)
    if owner is not None and str(user.owner_index)!=str(owner):raise ValueError('派遣钱包账号发生变化。')
    return user


def _refresh(service, phase):
    user=_refresh_user(service,phase)
    return int(user.catalyst)


def _characters(info):
    result={str(c.inven_index):_encode(c)for c in info.char_info}
    if len(result)!=len(info.char_info):raise ValueError('派遣角色列表包含重复库存索引。')
    return result


def _pack_after(service,context,user,marker):
    from assistant_crafting_plan import _pack_context
    original=context.get('pack_context')
    if original is None:return None
    try:current=_pack_context(service,user,marker)
    except ValueError as exc:raise WorkflowFailure('Dispatch postcheck valid current pack',reconciliation_required=True)from exc
    if any(current[k]!=original.get(k)for k in ('schema','pack_id','owner_index','pack_info','position')):
        raise WorkflowFailure('Dispatch unchanged current pack ownership and position',reconciliation_required=True)
    return current


def _send(service,journal,name,params,context):
    from assistant_routine_tasks import _boundary
    _boundary(service)
    rows=getattr(service.api.client,'rows',None)
    if not isinstance(rows,list):raise ValueError('缺少当前单发账本。')
    request=getattr(pb,name+'Request')(**params)
    journal['current']=dict(name=name,params=params,context=context,status='sending',ledger_start=len(rows),
        request_sha256=hashlib.sha256(request.SerializeToString(deterministic=True)).hexdigest())
    _save(service,journal)
    response=service.mutation(name,**params)
    journal['current'].update(status='received',response=_encode(response));_save(service,journal)
    return response


def _verify_claim(service, record):
    before=_decode(record['context']['before'],'DispatchInfoResponse')
    post=service.read('DispatchInfo')
    selected=set(record['params']['dispatch_id'])
    expected={i:r.end_time for i,r in _dispatch_map(before).items() if i not in selected}
    actual=_dispatch_values(post)
    receipt=_decode(record['response'],'DispatchRewardResponse')
    inventory=service.read('ItemInfo')
    rewards=_items(receipt);expected_items=dict(record['context']['items'])
    for key,count in rewards.items():expected_items[key]=expected_items.get(key,0)+count
    if actual!=expected or _items(inventory)!={k:v for k,v in expected_items.items() if v}:
        raise WorkflowFailure('Dispatch reward exact state and inventory',reconciliation_required=True)
    return dict(claimed=sorted(selected),items=rewards)


def _verify_start(service, record):
    context=record['context'];params=record['params']
    from assistant_crafting_plan import _login_marker
    # The wallet read itself logs in. Read all affected assets afterwards,
    # then re-enter the pack; no postcheck is based on a pre-login snapshot.
    user=_refresh_user(service,'dispatch_postcheck');balance=int(user.catalyst);marker=_login_marker(service)
    post=service.read('DispatchInfo');by_id=_dispatch_map(post)
    receipt=_decode(record['response'],'TalentSkillUseResponse')
    received=_dispatch_map(pb.DispatchInfoResponse(dispatch_info=receipt.dispatch_info))
    selected=set(params['object_id']);before={int(i):_decode(v,'DispatchDBInfo').end_time for i,v in context['before'].items()}
    expected=dict(before)
    for ident in selected:
        row=received.get(ident)
        duration=context['durations'][str(ident)]*1000
        if (row is None or row.server_now_time<context['now'] or row.end_time<=row.server_now_time
                or row.end_time-row.server_now_time>duration
                or ident not in by_id or by_id[ident].end_time!=row.end_time):
            raise WorkflowFailure('Dispatch start exact receipt and duration',reconciliation_required=True)
        expected[ident]=row.end_time
    if set(received)!=selected or _dispatch_values(post)!=expected:
        raise WorkflowFailure('Dispatch unrelated record preservation',reconciliation_required=True)
    if context.get('characters')is not None:
        # Dispatch (class18, food_index=0) has no material cost or item reward;
        # the generic TalentSkillUse result also serves unrelated talent types.
        if any((receipt.item_info,receipt.equip_info,receipt.reward_char_info,receipt.costume_info)):
            raise WorkflowFailure('Dispatch unexpected generic talent inventory side effect',reconciliation_required=True)
        chars=_decode(context['characters'],'CharInfoResponse')
        char=next((c for c in chars.char_info if c.inven_index==params['inven_index']),None)
        if char is None or not 0<=receipt.add_talent_exp<=context['exp_limit']:
            raise WorkflowFailure('Dispatch selected worker and talent receipt bounds',reconciliation_required=True)
        char.talent_exp+=min(receipt.add_talent_exp,max(0,context['exp_cap']-char.talent_exp))
        if _characters(service.read('CharInfo'))!=_characters(chars):
            raise WorkflowFailure('Dispatch exact selected talent experience and all characters',reconciliation_required=True)
        items=service.read('ItemInfo')
        if items!=_decode(context['items_before'],'ItemInfoResponse'):
            raise WorkflowFailure('Dispatch preserves full material inventory',reconciliation_required=True)
    if balance!=context['catalyst_before']-context['expected_cost'] or balance<context['reserve_catalyst']:
        raise WorkflowFailure('Dispatch catalyst exact debit',reconciliation_required=True)
    pack_after=_pack_after(service,context,user,marker)
    return dict(started=sorted(selected),catalyst_before=context['catalyst_before'],
                catalyst_after=balance,cost=context['expected_cost'],pack_after=pack_after)


def _finish(service,journal,result):
    journal['completed'].append(dict(journal['current'],result=result,status='verified'))
    journal['current']=None;_save(service,journal)
    service.verified('dispatch_atomic',{},['original_single_send','exact_dispatch_state','exact_reward_or_catalyst_delta'])


def run(service,value):
    from assistant_healing import heal_if_needed
    identity=_identity(service)
    preview=plan(service,value,allow_injured=True)
    if not preview['selected_ids']:
        return dict(skipped=True,running=preview['running_ids'],reason='所选目标仍在派遣中。')
    wallet=_refresh(service,'dispatch_precheck')
    chars=service.read('CharInfo')
    preview=plan(service,value,chars=chars,allow_injured=True)
    if wallet-preview['expected_cost']<value['reserve_catalyst']:
        raise ValueError('催化剂不足或会侵占保留数量。')
    heal_if_needed(service,chars,[value['character']],reserve=preview['expected_cost']+value['reserve_catalyst'],
                   limit=value['max_catalyst']-preview['expected_cost'])
    journal=dict(schema=1,kind='dispatch_manage',**identity,parameters=deepcopy(value),
                 frozen_ids=preview['selected_ids'],completed=[],current=None,status='running')
    _save(service,journal)
    if preview['claimable_ids']:
        before=service.read('DispatchInfo');items=service.read('ItemInfo')
        current=plan(service,value,dispatches=before)
        if current['selected_ids']!=journal['frozen_ids'] or current['claimable_ids']!=preview['claimable_ids']:
            raise ValueError('派遣状态已变化，请重新预览。')
        _send(service,journal,'DispatchReward',dict(dispatch_id=preview['claimable_ids']),
              dict(before=_encode(before),items=_items(items)))
        _finish(service,journal,_verify_claim(service,journal['current']))
    if callable(getattr(service,'stopped',None)) and service.stopped():
        journal['status']='paused';_save(service,journal)
        return dict(partial=True,completed=[r['result'] for r in journal['completed']],reason='用户停止，已领取目标尚未重新派遣。')
    before=service.read('DispatchInfo');now=service.read('ServerNowTime').server_time
    ready=plan(service,value,dispatches=before,now=now)
    if ready['selected_ids']!=journal['frozen_ids'] or ready['claimable_ids']:
        raise ValueError('重新派遣前的目标已变化，请重新预览。')
    from assistant_crafting_plan import _login_marker,_pack_context
    user=_refresh_user(service,'dispatch_start_precheck');wallet=int(user.catalyst);marker=_login_marker(service)
    # Refreshing a session cannot authorize more targets or a larger budget.
    chars=service.read('CharInfo');before=service.read('DispatchInfo');now=service.read('ServerNowTime').server_time
    ready=plan(service,value,chars=chars,dispatches=before,now=now)
    if ready['selected_ids']!=journal['frozen_ids'] or ready['claimable_ids'] or wallet-ready['expected_cost']<value['reserve_catalyst']:
        raise ValueError('刷新后的派遣资格或预算已变化。')
    parsed,failure=_character_skill(service.tables,chars,value['character'],{})
    if failure:raise ValueError(failure['reason'])
    char,talent,skill=parsed
    context=dict(ready,catalyst_before=wallet,characters=_encode(chars),items_before=_encode(service.read('ItemInfo')),
        exp_cap=sum(g.needExp for g in service.tables.rows('TalentGrowthTable').values()if g.groupId==talent.growthGroupId and g.id<=char.talent_level),
        exp_limit=max((s.getExp for s in service.tables.rows('TalentSkillTable').values()if s.groupId==skill.groupId),default=0)*len(ready['selected_ids']))
    context['pack_context']=_pack_context(service,user,marker)
    _send(service,journal,'TalentSkillUse',dict(inven_index=value['character'],object_id=journal['frozen_ids'],food_index=0),context)
    _finish(service,journal,_verify_start(service,journal['current']))
    journal['status']='completed';_save(service,journal)
    return dict(completed=[r['result'] for r in journal['completed']],running=ready['running_ids'],
                cost=ready['expected_cost'],resolved=True,rewards_deferred=False)


def _original_pack(service,directory,rows,index,context,user,login_at):
    from assistant_crafting_plan import _pack_value
    from assistant_refinement import _source_read,_evidence_file
    original=context.get('pack_context')
    entries=any(r.get('path')in ('/PackInfo','/PackInGameInfo')for r in rows[login_at+1:index])
    if original is None:
        if entries:raise ValueError('原派遣检查点缺失已建立的卡带上下文。')
        return None
    pack_at,packs=_source_read(directory,rows,index,'PackInfo')
    info_at,info=_source_read(directory,rows,index,'PackInGameInfo')
    if not login_at<pack_at<info_at<index:raise ValueError('原派遣卡带前置不在最后登录之后。')
    request=pb.PackInGameInfoRequest.FromString(_evidence_file(directory,rows[info_at]['prefix'],'PackInGameInfo','.request.private.pb').read_bytes())
    rebuilt=_pack_value(service,user,packs,info)
    if request.pack_id!=user.last_play_pack_id or any(original.get(k)!=v for k,v in rebuilt.items()):
        raise ValueError('原派遣卡带typed前置与持久检查点不一致。')
    sources={name:dict(index=at,prefix=rows[at].get('prefix'),request_seq=(rows[at].get('transport')or{}).get('request_seq'))
        for name,at in (('LoginUser',login_at),('PackInfo',pack_at),('PackInGameInfo',info_at))}
    if original.get('sources',sources)!=sources:raise ValueError('原派遣卡带来源引用发生变化。')
    return original


def _reconcile_rejected(service,case,journal,path,record,rows):
    """Prove an explicit failed class18 start changed none of its effect surface.

    06008048 exits on error before all generic talent result application.
    Dispatch class18 (06005E5E case18; 06008044) only starts dispatches,
    grants selected talent exp and consumes catalyst. It neither pays nor
    awards ItemInfo; DispatchReward is a separate explicit mutation. New
    checkpoints additionally freeze the full item inventory defensively.
    """
    from assistant_refinement import _source_read,_evidence_file
    from assistant_crafting_plan import _login_marker
    if (record.get('name')!='TalentSkillUse' or record.get('status')!='sending' or 'response'in record or
            case.get('parameters')!=journal.get('parameters')):
        raise ValueError('原派遣明确拒绝的身份或参数不完整。')
    start=record.get('ledger_start');context=record.get('context',{})
    if type(start)is not int or not 0<=start<len(rows):raise ValueError('原派遣单发边界无效。')
    from assistant_healing import verified_healing_indices
    healed=verified_healing_indices(path.parent,rows)
    writes=[(i,r)for i,r in enumerate(rows)if r.get('path','').lstrip('/')not in READS|{'LoginUser'} and i not in healed]
    completed=journal.get('completed',[])
    if (not isinstance(completed,list)or len(writes)!=len(completed)+1 or
            [r.get('path')for _,r in writes]!=['/'+r.get('name','')for r in completed]+['/TalentSkillUse']):
        raise ValueError('原派遣完整变更链不匹配。')
    index,row=writes[-1];transport=row.get('transport')or{}
    if (index!=start or row.get('status')!='returned' or row.get('decoded')is not False or
            transport.get('path')!='/TalentSkillUse' or transport.get('http_status')!=200 or
            type(transport.get('error_type'))is not int or transport['error_type']<=0 or
            type(transport.get('request_seq'))is not int or transport['request_seq']<=0):
        raise ValueError('原派遣没有唯一明确的HTTP200非零业务拒绝。')
    for _,earlier in writes[:-1]:
        t=earlier.get('transport')or{}
        if earlier.get('status')!='returned'or earlier.get('decoded')is not True or t.get('http_status')!=200 or t.get('error_type')!=0:
            raise ValueError('原派遣前序变更未确认。')
    prefix=row.get('prefix');directory=path.parent
    response_path=_evidence_file(directory,prefix,'TalentSkillUse','.response.private.pb')
    if response_path.exists():raise ValueError('原派遣拒绝同时存在成功回执，继续保留锁。')
    wire_path=_evidence_file(directory,prefix,'TalentSkillUse','.wire-response.private.txt')
    outer=json.loads(wire_path.read_text('utf-8'))
    if (outer.get('errorType')!=transport['error_type'] or outer.get('packetCode')!=transport.get('packet_code')or
            outer.get('length')!=0 or outer.get('data')!=''):
        raise ValueError('原派遣原始非零拒绝与账本不一致。')
    raw=_evidence_file(directory,prefix,'TalentSkillUse','.request.private.pb').read_bytes()
    request=pb.TalentSkillUseRequest.FromString(raw)
    if request.seq!=transport['request_seq']:raise ValueError('原派遣typed序号不匹配。')
    request.ClearField('seq');expected=pb.TalentSkillUseRequest(**record['params'])
    if (request!=expected or hashlib.sha256(request.SerializeToString(deterministic=True)).hexdigest()!=record.get('request_sha256')or
            request.inven_index!=journal['parameters'].get('character')or request.food_index or
            list(request.object_id)!=journal.get('frozen_ids')):
        raise ValueError('原派遣完整typed请求或冻结目标不匹配。')
    previous=writes[-2][0]if len(writes)>1 else -1
    logins=[(i,r)for i,r in enumerate(rows[:index])if r.get('path')=='/LoginUser']
    if not logins:raise ValueError('缺少原派遣最后一次真实钱包登录。')
    login_at,login=logins[-1];lt=login.get('transport')or{};lp=login.get('prefix','')
    if (login_at<=previous or login.get('status')!='returned'or login.get('decoded')is not True or
            lt.get('path')!='/LoginUser'or lt.get('http_status')!=200 or lt.get('error_type')!=0 or
            re.fullmatch(r'wallet-refresh-[0-9]{4}/login',lp)is None):
        raise ValueError('原派遣钱包登录证据不完整。')
    login_file=(directory/(lp+'.response.private.pb')).resolve()
    if login_file.parent.parent!=directory.resolve():raise ValueError('原派遣钱包证据越界。')
    user=pb.LoginUserResponse.FromString(login_file.read_bytes()).user_info
    if str(user.owner_index)!=str(getattr(service.api.client,'owner_index',''))or user.catalyst!=context.get('catalyst_before'):
        raise ValueError('原派遣账号或原催化剂余额不匹配。')
    baselines={}
    for name in ('CharInfo','DispatchInfo','ServerNowTime'):
        at,message=_source_read(directory,rows,index,name)
        if at<=login_at:raise ValueError('原派遣基线不是最后登录后的真实读取。')
        baselines[name]=message
    before_chars=baselines['CharInfo'];before_dispatch=baselines['DispatchInfo']
    original=plan(service,journal['parameters'],chars=before_chars,dispatches=before_dispatch,now=baselines['ServerNowTime'].server_time)
    if (any(context.get(k)!=v for k,v in original.items())or original['selected_ids']!=journal['frozen_ids']or original['claimable_ids']):
        raise ValueError('原派遣候选／费用／完整派遣基线与当前设计表不一致。')
    if context.get('characters')is not None and _characters(_decode(context['characters'],'CharInfoResponse'))!=_characters(before_chars):
        raise ValueError('原派遣冻结角色与原始typed读取不一致。')
    before_items=None
    if context.get('items_before')is not None:
        at,before_items=_source_read(directory,rows,index,'ItemInfo')
        if at<=login_at or before_items!=_decode(context['items_before'],'ItemInfoResponse'):
            raise ValueError('原派遣冻结材料库存与原始typed读取不一致。')
    _original_pack(service,directory,rows,index,context,user,login_at)
    current_user=_refresh_user(service,'dispatch_rejected_postcheck');marker=_login_marker(service)
    after_dispatch=service.read('DispatchInfo');after_chars=service.read('CharInfo')
    if (current_user.catalyst!=user.catalyst or _dispatch_values(after_dispatch)!=_dispatch_values(before_dispatch)or
            _characters(after_chars)!=_characters(before_chars)):
        raise WorkflowFailure('Rejected dispatch exact zero effect on dispatch worker and catalyst',reconciliation_required=True)
    if before_items is not None and service.read('ItemInfo')!=before_items:
        raise WorkflowFailure('Rejected dispatch full frozen inventory unchanged',reconciliation_required=True)
    pack_after=_pack_after(service,context,current_user,marker)
    proof=dict(schema=1,status='rejected_no_effect',account=journal['account'],data_version=journal['data_version'],
        source_evidence=str(directory),source_request_sha256=hashlib.sha256(raw).hexdigest(),request_seq=transport['request_seq'],
        error_type=transport['error_type'],packet_code=outer['packetCode'],mutation_requests_sent=0,
        dispatch_before={str(k):v for k,v in _dispatch_values(before_dispatch).items()},dispatch_after={str(k):v for k,v in _dispatch_values(after_dispatch).items()},
        characters_before=_characters(before_chars),characters_after=_characters(after_chars),catalyst_before=user.catalyst,catalyst_after=current_user.catalyst,
        item_inventory='full_original_snapshot_unchanged'if before_items is not None else'not_a_dispatch_start_input_or_output_class18',pack_after=pack_after)
    _save(service,proof,Path(service.api.client.directory)/RECOVERY)
    result=dict(resolved=True,status='rejected_no_effect',mutation_requests_sent=0,remaining_not_resumed=True,
        validation='原派遣被服务器明确拒绝；原请求、账号版本、全部派遣、完整角色及催化剂均已核对为零影响，没有重发或继续派遣。',
        item_inventory_scope=proof['item_inventory'])
    return service.verified('dispatch_recovery',result,['original_typed_request_and_explicit_rejection','exact_dispatch_characters_catalyst_zero_effect','original_journal_preserved','no_mutation_resend'])


def reconcile(service,case):
    """Read only the persisted original send and current post-state; no replay."""
    from assistant_recovery import read_rows
    path=Path(case['evidence'])/JOURNAL
    journal=json.loads(path.read_text(encoding='utf-8'))
    _identity(service,journal,case)
    if journal.get('schema')!=1 or journal.get('kind')!='dispatch_manage':raise ValueError('不是派遣管理检查点。')
    record=journal.get('current')
    if record is None:
        return dict(resolved=True,not_started=True,mutation_requests_sent=0,completed=len(journal['completed']))
    rows=read_rows(case)
    if not isinstance(rows,list)or any(not isinstance(r,dict)for r in rows):raise ValueError('原派遣账本不完整。')
    if record.get('status')=='sending'and any(r.get('path')=='/TalentSkillUse'and
            type((r.get('transport')or{}).get('error_type'))is int and r['transport']['error_type']>0 for r in rows):
        return _reconcile_rejected(service,case,journal,path,record,rows)
    if record.get('status')!='received':raise ValueError('原派遣单发回执尚未确认，保留锁。')
    start=record.get('ledger_start')
    if type(start) is not int or not 0<=start<len(rows):raise ValueError('原派遣单发边界无效。')
    mutations=[r for r in rows[start:] if r.get('path','').lstrip('/') not in READS and r.get('path')!='/LoginUser']
    if len(mutations)!=1:raise ValueError('原派遣区间不包含唯一单发。')
    row=mutations[0];transport=row.get('transport',{})
    if row.get('path')!='/'+record['name'] or row.get('status')!='returned' or row.get('decoded') is not True or transport.get('http_status')!=200 or transport.get('error_type')!=0:
        raise ValueError('原派遣回执不明确，不能重复发送。')
    prefix=row.get('prefix','')
    if not prefix or Path(prefix).name!=prefix:raise ValueError('原派遣证据路径无效。')
    raw=(path.parent/(prefix+'.request.private.pb')).read_bytes()
    request=getattr(pb,record['name']+'Request').FromString(raw);request.ClearField('seq')
    expected=getattr(pb,record['name']+'Request')(**record['params'])
    response=(path.parent/(prefix+'.response.private.pb')).read_bytes()
    if request!=expected or hashlib.sha256(request.SerializeToString(deterministic=True)).hexdigest()!=record['request_sha256'] or response!=base64.b64decode(record['response'],validate=True):
        raise ValueError('原派遣请求或回执与持久检查点不一致。')
    result=(_verify_claim if record['name']=='DispatchReward' else _verify_start)(service,record)
    journal['completed'].append(dict(record,status='verified',result=result));journal['current']=None
    journal['status']='reconciled';_save(service,journal,path)
    service.verified('dispatch_recovery',{},['original_single_success_receipt','exact_dispatch_state','exact_reward_or_catalyst_delta','no_mutation_resend'])
    return dict(resolved=True,mutation_requests_sent=0,result=result,remaining=record['name']=='DispatchReward')
