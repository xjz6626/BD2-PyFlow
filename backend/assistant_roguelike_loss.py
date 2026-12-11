"""Read-only closure of an acknowledged choice whose unfinished run vanished.

This is a local incomplete-operation classification. It sends neither Select,
DeckSave, GiveUp, Exit nor Enter, and it never proves a completed tower run.
"""
import hashlib
import json
from pathlib import Path
import re
from datetime import datetime

import protos_pb2 as pb
from arena_rules import arena_idle
from battle_engine.inputs import clone
from permanent_combat_rules import signature


STABLE=('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo','ItemInfo',
        'DeckInfo','DeckCostumeSettingInfo','ChargeCostInfo')
CHAIN=('EvilCastleRogueLikeInfo','EvilCastleRogueLikeSelectReward','EvilCastleRogueLikeInfo')


def _empty_run(info):
    if not isinstance(info,pb.EvilCastleRogueLikeInfoResponse):return False
    value=clone(info)
    # These are account/season progression, not an active temporary run.
    for name in ('state_info','max_try_level','max_reward_level','season','regular_season',
                 'highest_crystal_damage','season_reward','obsidian','growth_info'):
        value.ClearField(name)
    return not value.ListFields()and not any((info.state_info.floor,info.state_info.room,info.state_info.state))


def lost_initial_selection_candidate(root,before,receipt,after):
    """Only the precise old missing-initial-party boundary can be closed here."""
    return (isinstance(receipt,pb.EvilCastleRogueLikeSelectRewardResponse)
        and before.level>0 and before.state_info.state==8 and before.state_info.floor==0
        and receipt.HasField('state_info')and receipt.state_info.floor==1
        and receipt.state_info.state==0 and not receipt.HasField('choice_info')
        and receipt.HasField('costume_info')and receipt.costume_info.inven_index>0
        and _empty_run(after)and before.season==after.season
        and before.regular_season==after.regular_season
        and (Path(root)/'003-EvilCastleRogueLikeInfo.response.private.pb').is_file())


def original_lost_initial_selection(root,saved,actions):
    """Rebind immutable claims to all three actual successful raw packets."""
    from assistant_daily import _certain,_protobuf
    root=Path(root).resolve()
    if (saved.get('operation')!='roguelike_select'or len(actions)!=1
            or actions[0]['route']!='EvilCastleRogueLikeSelectReward'
            or actions[0]['response']is None):
        raise ValueError('原消失轮次没有唯一已确认选择，不能结清。')
    ledger=json.loads((root/'ledger.private.json').read_text('utf8'))
    if not isinstance(ledger,list)or len(ledger)!=3:raise ValueError('原选择三条传输链不完整。')
    previous=0;messages=[];times=[]
    for index,(route,row)in enumerate(zip(CHAIN,ledger),1):
        transport=row.get('transport')or{};seq=transport.get('request_seq')
        if (row.get('path')!='/'+route or row.get('prefix')!=f'{index:03d}-{route}'
                or not _certain(row)or type(seq)is not int or seq<=previous
                or type(transport.get('server_now_time'))is not int
                or transport['server_now_time']<=0):
            raise ValueError('原选择HTTP、业务码、时间或单发序号不一致。')
        request=_protobuf(root,row,request=True);response=_protobuf(root,row)
        wire=json.loads((root/(row['prefix']+'.wire-response.private.txt')).read_text('utf8'))
        if (wire.get('errorType')!=0 or wire.get('packetCode')!=transport.get('packet_code')
                or wire.get('serverNowTime')!=transport['server_now_time']
                or wire.get('errorMessage')!=''or not isinstance(wire.get('data'),str)
                or not wire['data']or type(wire.get('length'))is not int or wire['length']<=0
                or len(response.SerializeToString(deterministic=True))!=transport.get('response_bytes')
                or not(root/(row['prefix']+'.wire-request.private.txt')).read_text('utf8').strip()):
            raise ValueError('原选择原始传输包与typed账本不一致。')
        if request.seq!=seq:raise ValueError('原选择typed序号不一致。')
        request.ClearField('seq')
        expected=actions[0]['request']if index==2 else pb.EvilCastleRogueLikeInfoRequest()
        if request!=expected:raise ValueError('原选择原始请求与单发claim不一致。')
        if index==2 and response!=actions[0]['response']:
            raise ValueError('原选择原始回执与单发typed回执不一致。')
        messages.append(response);previous=seq;times.append(transport['server_now_time'])
    before,receipt,after=messages
    observed=pb.EvilCastleRogueLikeInfoResponse.FromString(
        (root/'permanent-observed-roguelike-before.private.pb').read_bytes())
    request=actions[0]['request'];params=saved.get('data',{}).get('parameters')
    from game_catalog import default_tables
    starts=next(iter(default_tables().rows('RLDefaultTable').values())).startCostumeCount
    if (before!=observed or params!=dict(type=request.type,id=request.id)
            or request.number!=0 or request.type!=1 or before.choice_info.type!=1
            or request.id not in before.choice_info.id
            or any(row.id==request.id for row in before.costume_info)
            or len(before.costume_info)+1!=starts
            or any(row.inven_index==receipt.costume_info.inven_index for row in before.costume_info)
            or receipt.costume_info.id!=request.id
            or not lost_initial_selection_candidate(root,before,receipt,after)
            or times!=sorted(times)):
        raise ValueError('原最终选择候选、回执或消失快照不满足精确边界。')
    result=json.loads((root/'web-result.private.json').read_text('utf8'))
    if result.get('state')!='failed'or result.get('network_requests_sent')!=3 or result.get('mutation_requests_sent')!=1:
        raise ValueError('原消失轮次失败记录与实际传输链不一致。')
    public=result.get('requests')
    if (not isinstance(public,list)or len(public)!=3 or result.get('completed_mutations')!=[]
            or any(any(out.get(key)!=expected for key,expected in dict(path=row['path'],prefix=row['prefix'],
                decoded=True,http_status=200,error_type=0,request_seq=row['transport']['request_seq']).items())
                for out,row in zip(public,ledger))):
        raise ValueError('原消失轮次公开任务与原始请求链不一致。')
    hashes={str(path.resolve()):hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob('*')if path.is_file()}
    return dict(root=root,before=before,receipt=receipt,after=after,
        last_server_time=times[-1],original_sha256=hashes,
        binding=dict(route=CHAIN[1],request_sha256=signature(request),response_sha256=signature(receipt),
            before_sha256=signature(before),original_empty_after_sha256=signature(after)))


def _observe(service,target,phase):
    from assistant_daily import _certain,_protobuf,_digest
    from assistant_permanent_combat import _save_once
    from shop_reward_audit import USER_WALLET_FIELDS
    client=service.api.client;rows=client.rows;start=len(rows)
    if not arena_idle(service.read('BattleVerifyState')):raise ValueError('当前有活动战斗，未刷新登录或改变上下文。')
    login_at=len(rows)
    refresh=getattr(client,'managed_refresh_wallet',None)
    if not callable(refresh):raise ValueError('原消失轮次核对需要当前完整账号钱包刷新入口。')
    user=refresh('roguelike-missing-run-'+phase)
    if (not isinstance(user,pb.UserDBInfo)or len(rows)!=login_at+1
            or rows[login_at].get('path')!='/LoginUser'or not _certain(rows[login_at])):
        raise ValueError('原消失轮次未取得唯一真实钱包回执。')
    login=_protobuf(target,rows[login_at])
    if (not login.HasField('user_info')or login.user_info!=user or user.owner_index<=0
            or str(user.owner_index)!=str(client.owner_index)):
        raise ValueError('原消失轮次钱包账号与原始响应不一致。')
    wallet={str(kind):int(getattr(user,field))for kind,field in USER_WALLET_FIELDS.items()}
    if any(value<0 for value in wallet.values()):raise ValueError('原消失轮次钱包资源无效。')
    if not arena_idle(service.read('BattleVerifyState')):raise ValueError('当前有活动战斗，保留原选择锁。')
    observed={route:service.read(route)for route in STABLE}
    observed['ScheduleInfo']=service.read('ScheduleInfo')
    observed['ServerNowTime']=service.read('ServerNowTime')
    observed['EvilCastleRogueLikeInfo']=service.read('EvilCastleRogueLikeInfo')
    if not arena_idle(service.read('BattleVerifyState')):raise ValueError('核对期间出现活动战斗，保留原选择锁。')
    for route,message in observed.items():
        _save_once(target/f'permanent-lost-run-{phase}-{route}.private.pb',
            message.SerializeToString(deterministic=True),binary=True)
    return dict(owner_index=str(user.owner_index),wallet=wallet,messages=observed,
        transport=dict(start=start,end=len(rows),ledger_sha256=_digest(rows[start:]),
            login_sha256=signature(login)))


def reconcile_lost_initial_selection(service,case,root,saved,actions,first_after):
    from assistant_permanent_combat import _save_once
    original=original_lost_initial_selection(root,saved,actions)
    if first_after!=original['after']:raise ValueError('当前消失轮次状态已变化，保留原选择锁。')
    context=dict(getattr(service.api.client,'state_context',{})or{})
    if context!=saved['context']:raise ValueError('原消失轮次账号或数据版本已变化。')
    target=Path(service.api.client.directory).resolve();root=original['root']
    if target==root or target.is_relative_to(root):raise ValueError('消失轮次只读核对必须使用独立证据目录。')
    observations=[_observe(service,target,phase)for phase in ('before','after')]
    checks=dict(original_single_selection_acknowledged=True,original_empty_postquery_bound=True,
        current_empty_state_stable=all(o['messages']['EvilCastleRogueLikeInfo']==original['after']for o in observations),
        same_owner=observations[0]['owner_index']==observations[1]['owner_index'],
        complete_wallet_stable=observations[0]['wallet']==observations[1]['wallet'],
        complete_inventories_and_configuration_stable=all(observations[0]['messages'][route]==observations[1]['messages'][route]for route in STABLE),
        account_and_design_preserved=dict(getattr(service.api.client,'state_context',{})or{})==context,
        original_evidence_unchanged=all(Path(path).is_file()and hashlib.sha256(Path(path).read_bytes()).hexdigest()==digest
            for path,digest in original['original_sha256'].items()))
    for index,observation in enumerate(observations,1):
        messages=observation['messages'];now=messages['ServerNowTime'].server_time
        seasons=[row.current_season for row in messages['ScheduleInfo'].schedule_info
            if row.content_id==5 and row.HasField('current_season')]
        regular=[row.regular_season for row in messages['ScheduleInfo'].regular_season_info if row.content_id==5]
        checks[f'open_same_season_{index}']=(len(seasons)==1 and regular==[original['before'].regular_season]
            and seasons[0].season==original['before'].season and now>=original['last_server_time']
            and seasons[0].start_time<=now<seasons[0].end_time)
    if not all(checks.values()):
        raise ValueError('原消失轮次只读核对未闭合：'+','.join(k for k,v in checks.items()if not v))
    result=dict(resolved=True,cancelled=True,status='cancelled_missing_initial_run',
        stage_completed=False,battle_completed=False,battle_result=None,run_completed=False,
        selected_receipt_acknowledged=True,run_missing_confirmed=True,server_cancellation_sent=False,
        completed_goals=['original_selection_acknowledged'],goals_incomplete=['initial_party','tower_run'],
        operation='roguelike_select',original_evidence=str(root),mutation_requests_sent=0,
        game_mutations_in_reconciliation=0,checks=checks,receipt_binding=original['binding'],
        validation='已成功选择，但原轮次已消失，未完成救赎之塔；本次仅核对后结束本地未完成操作，没有发送放弃、退出、重选、建队或重新进入。')
    descriptor=dict(schema=1,context=context,source='13436_7E8D_7E8A_missing_initial_party_audit',
        original_sha256=original['original_sha256'],observations=[dict(owner_index=o['owner_index'],
            wallet=o['wallet'],transport=o['transport'],messages={n:signature(m)for n,m in o['messages'].items()})for o in observations],
        **result)
    _save_once(target/'permanent-roguelike-missing-run.private.json',descriptor)
    return result


def audit_missing_run_proof(directory):
    """Independent raw-file check used before authorizing one distinct new run."""
    from assistant_daily import _certain,_protobuf,_digest
    from assistant_permanent_recovery import _load
    from shop_reward_audit import USER_WALLET_FIELDS
    target=Path(directory).resolve()
    proof=json.loads((target/'permanent-roguelike-missing-run.private.json').read_text('utf8'))
    context=proof['context'];case=dict(name='roguelike_select',parameters={},
        evidence=proof['original_evidence'],**context)
    saved=json.loads((Path(case['evidence'])/'permanent-context.private.json').read_text('utf8'))
    case['parameters']=saved['data']['parameters']
    root,saved,actions=_load(None,case);original=original_lost_initial_selection(root,saved,actions)
    if proof['original_sha256']!=original['original_sha256']or proof['receipt_binding']!=original['binding']:
        raise ValueError('消失轮次证明的原始文件或回执绑定已变化。')
    checks=proof.get('checks')
    if (proof.get('resolved')is not True or proof.get('cancelled')is not True
            or proof.get('status')!='cancelled_missing_initial_run'
            or proof.get('stage_completed')is not False or proof.get('battle_completed')is not False
            or proof.get('run_completed')is not False or proof.get('battle_result','missing')is not None
            or proof.get('server_cancellation_sent')is not False
            or proof.get('selected_receipt_acknowledged')is not True
            or proof.get('run_missing_confirmed')is not True
            or proof.get('mutation_requests_sent')!=0 or proof.get('game_mutations_in_reconciliation')!=0
            or not isinstance(checks,dict)or not checks or any(v is not True for v in checks.values())):
        raise ValueError('消失轮次证明并非严格的本地未完成分类。')
    rows=json.loads((target/'ledger.private.json').read_text('utf8'))
    if not isinstance(rows,list)or not rows:raise ValueError('消失轮次核对账本缺失。')
    reads={'LoginUser','BattleVerifyState',*STABLE,'ScheduleInfo','ServerNowTime','EvilCastleRogueLikeInfo'}
    previous=0;login_sequence=0
    for index,row in enumerate(rows):
        route=row.get('path','').lstrip('/');seq=(row.get('transport')or{}).get('request_seq')
        if(route not in reads or not _certain(row)or type(seq)is not int or seq<=0):
            raise ValueError('消失轮次核对包含变更、失败或非单调序号。')
        if route=='LoginUser':
            # managed_refresh_wallet runs the maintained login connector. Its
            # sequence is int(time.time()) (login_module.py), not the live
            # game client's monotonically incremented sequence. It stores no
            # LoginUserRequest; bind its actual dedicated evidence instead.
            prefix=row.get('prefix','')
            if re.fullmatch(r'wallet-refresh-[0-9]{4}/login',prefix)is None or index+1>=len(rows):
                raise ValueError('消失轮次Login不属于原受管登录前缀。')
            folder=(target/prefix).parent.resolve()
            if folder.parent!=target:raise ValueError('消失轮次Login证据越界。')
            login_result=json.loads((folder/'login-result.private.json').read_text('utf8'))
            session=json.loads((folder/'session-before.private.json').read_text('utf8'))
            login=_protobuf(target,row)
            lower=int(datetime.fromisoformat(row['time']).timestamp())
            upper=int(datetime.fromisoformat(rows[index+1]['time']).timestamp())
            if (login_result!=row['transport']or login_result.get('path')!='/LoginUser'
                    or login_result.get('credential_source')!='game_client'
                    or not lower<=seq<=upper or seq<login_sequence
                    or not login.HasField('user_info')or login.user_info.owner_index<=0
                    or str(session.get('owner_index'))!=str(login.user_info.owner_index)
                    or pb.LoginUserResponse.FromString((folder/'login-response.private.pb').read_bytes())!=login):
                raise ValueError('消失轮次Login原结果、时间序号、账号或双响应不一致。')
            login_sequence=seq
        else:
            if seq<=previous or _protobuf(target,row,request=True).seq!=seq:
                raise ValueError('消失轮次普通请求typed序号不一致或未严格递增。')
            _protobuf(target,row);previous=seq
    expected=['BattleVerifyState','LoginUser','BattleVerifyState',*STABLE,'ScheduleInfo','ServerNowTime',
        'EvilCastleRogueLikeInfo','BattleVerifyState']
    observations=proof.get('observations')
    if not isinstance(observations,list)or len(observations)!=2:raise ValueError('消失轮次两轮后查不完整。')
    baseline=None;last_end=1
    if rows[0].get('path')!='/EvilCastleRogueLikeInfo'or _protobuf(target,rows[0])!=original['after']:
        raise ValueError('消失轮次入口首次后查与原空状态不一致。')
    for index,observation in enumerate(observations):
        transport=observation['transport'];start,end=transport['start'],transport['end'];segment=rows[start:end]
        if (type(start)is not int or type(end)is not int or start!=last_end
                or [r['path'].lstrip('/')for r in segment]!=expected
                or _digest(segment)!=transport['ledger_sha256']):
            raise ValueError('消失轮次两轮只读后查区间不连续。')
        login=_protobuf(target,segment[1]);user=login.user_info
        wallet={str(kind):int(getattr(user,field))for kind,field in USER_WALLET_FIELDS.items()}
        if (not login.HasField('user_info')or user.owner_index<=0
                or str(user.owner_index)!=observation['owner_index']or wallet!=observation['wallet']
                or any(value<0 for value in wallet.values())or signature(login)!=transport['login_sha256']
                or not arena_idle(_protobuf(target,segment[0]))or not arena_idle(_protobuf(target,segment[2]))
                or not arena_idle(_protobuf(target,segment[-1]))):
            raise ValueError('消失轮次钱包账号、完整资源或空闲状态不一致。')
        messages={row['path'].lstrip('/'):_protobuf(target,row)for row in segment[3:-1]}
        if {name:signature(message)for name,message in messages.items()}!=observation['messages']:
            raise ValueError('消失轮次存储的原始后查响应指纹已变化。')
        phase=('before','after')[index]
        for name,message in messages.items():
            cls=getattr(pb,name+'Response')
            if cls.FromString((target/f'permanent-lost-run-{phase}-{name}.private.pb').read_bytes())!=message:
                raise ValueError('消失轮次独立后查快照与原始响应不一致。')
        info=messages['EvilCastleRogueLikeInfo'];clock=messages['ServerNowTime'].server_time
        seasons=[r.current_season for r in messages['ScheduleInfo'].schedule_info if r.content_id==5 and r.HasField('current_season')]
        regular=[r.regular_season for r in messages['ScheduleInfo'].regular_season_info if r.content_id==5]
        if (info!=original['after']or not _empty_run(info)or len(seasons)!=1
                or seasons[0].season!=original['before'].season or regular!=[original['before'].regular_season]
                or clock<original['last_server_time']or not seasons[0].start_time<=clock<seasons[0].end_time):
            raise ValueError('消失轮次当前空状态或开放赛季不能由原始后查证明。')
        current=(observation['owner_index'],wallet,[messages[name]for name in STABLE])
        if baseline is not None and current!=baseline:raise ValueError('消失轮次核对期间完整账号资源或配置发生变化。')
        baseline=current;last_end=end
    if last_end!=len(rows):raise ValueError('消失轮次最后一次后查之后还有额外请求。')
    return dict(valid=True,run_completed=False,battle_completed=False,mutation_requests_sent=0,
        original_evidence=str(root.resolve()),evidence=str(target),original_sha256=original['original_sha256'],
        receipt_binding=original['binding'],proof_sha256=hashlib.sha256(
            (target/'permanent-roguelike-missing-run.private.json').read_bytes()).hexdigest(),
        current_empty_sha256=signature(original['after']),checks=checks)
