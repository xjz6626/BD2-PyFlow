"""Small, allow-listed public receipts; raw responses stay in private evidence."""
from collections import defaultdict
from pathlib import Path
import re

from google.protobuf.message import Message
import protos_pb2 as pb


def permanent_daily_outcome(action, result):
    """A confirmed original cancellation is skipped even from a check entry.

    Accept only a flat business result or the exact direct-workflow envelope;
    never recursively search arbitrary nested data for cancellation flags.
    """
    if action not in ('permanent_check', 'permanent_resume', 'permanent_cancel'):
        raise ValueError('Unknown permanent recovery action')
    if not isinstance(result, dict):
        raise ValueError('Permanent recovery result must be an object')
    value = result
    if 'data' in result or 'completed_mutations' in result:
        if (set(result) != {'data', 'completed_mutations', 'validation'}
                or not isinstance(result['data'], dict) or not isinstance(result['validation'], str)
                or not isinstance(result['completed_mutations'], list)
                or any(not isinstance(v, str) or not v for v in result['completed_mutations'])):
            raise ValueError('Permanent recovery result envelope changed')
        value = result['data']
        if 'data' in value or 'completed_mutations' in value:
            raise ValueError('Nested permanent recovery result is unsupported')
    if 'cancelled' in value and type(value['cancelled']) is not bool:
        raise ValueError('Permanent cancellation flag must be boolean')
    status = value.get('status')
    cancellation = (action == 'permanent_cancel' or value.get('cancelled') is True
        or value.get('cancellation_only') is True or isinstance(status, str) and status.startswith('cancelled'))
    if not cancellation:
        return 'completed'
    checks = value.get('checks')
    if (value.get('resolved') is not True or value.get('cancelled') is not True
            or value.get('stage_completed') is not False or value.get('battle_completed') is not False
            or 'battle_result' not in value or value['battle_result'] is not None
            or value.get('stage_cleared') is True or value.get('defeated') is True
            or value.get('partial') is True or value.get('incomplete') is True
            or not isinstance(checks, dict) or not checks
            or any(not isinstance(k, str) or not k or v is not True for k, v in checks.items())):
        raise ValueError('Permanent cancellation has no complete non-battle result contract')
    return 'skipped'


def failure_category(rows, read_only, *, local=False, unsupported=False, uncertain=False):
    """Classify the actual send boundary, not an endpoint's spelling."""
    if unsupported:return 'engine_unsupported'
    if local:return 'local_validation'
    mutations=[(i,r) for i,r in enumerate(rows) if r.get('path','').lstrip('/') not in read_only
               and r.get('path') not in ('/LoginUser','/BatchRequest')]
    if mutations:
        at,last=mutations[-1];t=last.get('transport',{})
        if (t.get('http_status')==200 and type(t.get('error_type')) is int and t['error_type']!=0):
            return 'business_rejected'
        if last.get('status')!='returned' or t.get('transport_error') or t.get('error_type') is None:
            return 'network_unknown'
        if uncertain or at<len(rows)-1:return 'post_query_failed'
    if any(r.get('transport',{}).get('error_type') not in (None,0) for r in rows[-1:]):return 'business_rejected'
    return 'network_unknown' if uncertain else 'query_failed'


def public_request(row):
    transport = row.get('transport', {})
    result = {k: row[k] for k in ('path', 'prefix', 'time', 'status', 'elapsed_ms', 'decoded') if k in row}
    result.update({k: transport[k] for k in ('http_status', 'error_type', 'request_seq', 'decoded',
                  'response_bytes', 'transport_error', 'packet_code', 'server_now_time') if k in transport})
    if result.get('error_type') not in (None, 0):
        result['diagnosis'] = '服务器业务拒绝；未自动重发'
        clock=re.fullmatch(r"User's charge cost time has not yet been reset\.\s*\(elementType: (15|21|32), lastChargeTime: ([\d :\-]+)\)",str(transport.get('error_message','')))
        if clock:
            result['diagnosis']={15:'免费竞技场券',21:'免费米饭',32:'免费火炬'}[int(clock[1])]+'恢复时钟尚未刷新；本次请求被服务器拒绝，未重发'
        if row.get('path') == '/PvpBattleMatching':
            result['client_text_id'] = 108900 + int(result['error_type'])
            if re.fullmatch(r"User's charge cost time has not yet been reset\.\s*\(elementType: 15, lastChargeTime: [\d :\-]+\)",str(transport.get('error_message',''))):
                result['diagnosis']='免费竞技场券恢复时钟尚未刷新；本次匹配被拒绝'
        elif row.get('path')=='/MissionClear':
            m=re.fullmatch(r'groupId=(\d+), current dayNumber=(\d+), missionGroupId=\[([\d,]+)\]',str(transport.get('error_message','')))
            if m:
                result['diagnosis']=f'活动任务组 {m[1]} 尚未开放；当前开放日序号 {m[2]}（从 0 起）'
        elif row.get('path')=='/PassReward':
            m=re.fullmatch(r'Not match pass step\. \(user current step = (\d+), try reward step = (\d+)\)',str(transport.get('error_message','')))
            if m:result['diagnosis']=f'新手通行证阶段不符：当前第 {m[1]} 阶段，所选第 {m[2]} 阶段；未重发'
        elif row.get('path')=='/GachaBuy':
            from assistant_gacha import gacha_transaction_busy
            if gacha_transaction_busy(transport):
                result['diagnosis']=('服务器抽卡事务暂忙；已重新确认卡池资格与免费次数' if row.get('free_gacha_rejection_checked') is True
                    else '服务器抽卡事务暂忙；本次请求已被拒绝')
    elif transport.get('transport_error'):
        result['diagnosis'] = ('登录钱包响应未能完整读取' if row.get('path') == '/LoginUser' and transport['transport_error'] == 'IncompleteRead'
                               else '传输未确认；需核对服务器状态')
    return result


def collected_rewards(responses, catalog):
    """Only dedicated reward containers, never post-query inventory balances.

    Each element is an actual mutation response, not a recursively exported
    workflow object. LoginUser also has a dedicated reward_info_bundle.
    """
    totals = defaultdict(int)
    def reward_message(value):
        if not isinstance(value, Message):
            return
        name = value.DESCRIPTOR.name
        if name == 'RewardDBInfo':
            if value.reward_count > 0:
                totals[value.reward_type, value.reward_id] += value.reward_count
            return
        if name == 'ItemDBInfo':
            if value.item_count > 0:
                totals[value.type, value.item_id] += value.item_count
            return
        if name in ('CharDBInfo','CostumeDBInfo','EquipDBInfo'):
            kind={'CharDBInfo':'character','CostumeDBInfo':'costume','EquipDBInfo':'equipment'}[name]
            ident=value.base_info.id if name=='EquipDBInfo' else value.id
            totals[kind,ident]+=1
            return
        for field, item in value.ListFields():
            if not field.message_type:
                continue
            if name=='RewardDBInfoBundle' and field.name not in ('item_info','char_info','costume_info','equip_info','repaid_currency'):
                continue
            for child in item if field.is_repeated else (item,):
                reward_message(child)
    for response in responses:
        if not isinstance(response, Message):
            continue
        if response.DESCRIPTOR.name == 'AttendanceResponse':
            # Explicit obtained IDs, never cumulative attendance_count. Only
            # the always-attendance channel is unambiguous without extra event
            # schedule input. Preserve a random-box reward as that box itself.
            always={(x.event_schedule_id,x.attendance_group_id) for x in response.attendance_always_info}
            seen=set()
            for x in response.attendance_event_reward_obtain_info:
                key=x.event_schedule_id,x.group_id,x.id
                if key in seen or (x.event_schedule_id,x.group_id) not in always:continue
                seen.add(key)
                row=catalog.tables.rows('AttendanceAlwaysRewardTable').get((x.group_id,x.id))
                if row is not None and row.rewardCount>0:
                    totals[row.rewardType,row.rewardId]+=row.rewardCount
            continue
        for field, value in response.ListFields():
            dedicated_items=response.DESCRIPTOR.name in ('DispatchRewardResponse',) and field.name=='item_info'
            if field.message_type and ('reward' in field.name or field.message_type.name == 'RewardDBInfoBundle' or dedicated_items):
                for child in value if field.is_repeated else (value,):
                    reward_message(child)
    return [dict(type=t, id=i, count=str(n), _name=catalog.lookup(t,i) if isinstance(t,str) else catalog.item(t, i))
            for (t, i), n in totals.items()]


def response_rewards(client, catalog, read_only=()):
    source=getattr(client, 'reward_responses', [])
    values = [entry[1] for entry in source if isinstance(entry,tuple) and entry[0].lstrip('/') not in read_only] if isinstance(source,(list,tuple)) else []
    login = getattr(client, 'login_response', None)
    if isinstance(login, Message):
        values.insert(0, login)
    return collected_rewards(values, catalog)
