"""Current-event elemental preset selection and single-send preparation.

Account presets are never inferred from names. Current schedule -> design deck
-> CharTable.element identifies opponents. PresetUse is a real configuration
mutation, separately claimed and verified before combat snapshots are built.
"""
from collections import Counter
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path

import protos_pb2 as pb
from battle_engine.inputs import clone
from battle_engine.native_pve import encoded
from event_preset_power import preset_power
from game_workflows import WorkflowFailure, WorkflowPrecondition, BattleTeamPrecondition, require_mutation, arena_idle


ELEMENTS = {0: '水', 1: '火', 2: '风', 3: '光', 4: '暗'}
# Define_CharElementType; original elemental affinity (water/fire/wind cycle,
# light/dark mutual advantage). Zero is WATER, not "missing".
BEATS = {0: 1, 1: 2, 2: 0, 3: 4, 4: 3}
RECORD = 'event-preset.private.json'
VERIFIED = 'event-preset-verified.private.json'
RECOVERY = 'event-preset-recovery.private.json'


class EventPresetPrecondition(BattleTeamPrecondition):
    def __init__(self, message):
        self.public_message = message
        WorkflowPrecondition.__init__(self, message)


def _sha(value):
    if hasattr(value, 'SerializeToString'):
        value = value.SerializeToString(deterministic=True)
    if not isinstance(value, bytes):
        value = json.dumps(value, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(value).hexdigest()


def _write(path, value):
    with Path(path).open('x', encoding='utf8') as stream:
        json.dump(value, stream, ensure_ascii=False, separators=(',', ':'))
        stream.flush(); os.fsync(stream.fileno())


def enemy_elements(tables, deck):
    elements = Counter()
    for ident in deck.charId:
        if ident <= 0:
            continue
        element = tables.get('CharTable', ident).element
        if element not in ELEMENTS:
            raise EventPresetPrecondition('当前关卡出现无法识别的敌方属性，请先更新匹配的设计数据。未换队或入场。')
        elements[element] += 1
    if not elements:
        raise EventPresetPrecondition('当前活动关卡没有可确认属性的敌人，请刷新版本与活动数据。未换队或入场。')
    return elements


def preset_state(tables, preset, characters, costumes, equipment):
    """Resolve owned data, matching client 1B750: absent gear is an empty slot."""
    from assistant_event_combat import normal_team
    chars = {r.inven_index: r for r in characters.char_info}
    outfits = {r.inven_index: r for r in costumes.costume_info}
    equips = {r.inven_index: r for r in equipment.equip_info}
    if (len(chars) != len(characters.char_info) or len(outfits) != len(costumes.costume_info)
            or len(equips) != len(equipment.equip_info) or preset.slot < 0):
        raise WorkflowPrecondition('预设或当前库存包含重复／无效标识。')
    active = [r for r in preset.deck_info if r.deck_base_info.position >= 0]
    if any(r.team != 0 for r in preset.deck_info):
        raise WorkflowPrecondition('当前预设不是普通战队。')
    selected = clone(characters)
    changed = {r.inven_index: r for r in selected.char_info}
    gear, used, elements, absent = {}, set(), Counter(), 0
    for row in active:
        entry = row.deck_base_info
        char = chars.get(entry.char_inven_index)
        costume = outfits.get(row.costume_inven_index)
        if char is None or costume is None:
            raise WorkflowPrecondition('预设角色或服装已不在当前库存。')
        design = tables.get('CharTable', char.id)
        if design.type == 1 or design.usePackTemporary > 0 or char.expiry_time > 0:
            raise WorkflowPrecondition('预设包含剧情／试用临时角色。')
        if design.element not in ELEMENTS:
            raise WorkflowPrecondition('预设角色属性无法识别。')
        changed[char.inven_index].use_costume = costume.inven_index
        slots = {}
        for equip in row.equip_info:
            index = equip.equip_inven_index
            if equip.equip_type not in range(5) or equip.equip_type in slots or index < 0:
                raise WorkflowPrecondition('预设装备槽重复或无效。')
            slots[equip.equip_type] = index
            if not index:
                continue
            if index not in equips:
                # MatchEquipDBInfoList omits unavailable inventory. Never
                # equip a replacement or treat a deleted index as real gear.
                slots[equip.equip_type]=0;absent+=1
                continue
            if index in used:
                raise WorkflowPrecondition('预设重复使用同一件当前持有装备。')
            item = tables.get('EquipmentTable', equips[index].base_info.id)
            if item.slotType != equip.equip_type:
                raise WorkflowPrecondition('预设装备部位与当前设计不一致。')
            if item.privateUniqueCharId and item.privateUniqueCharId != design.uniqueCharId:
                raise WorkflowPrecondition('预设专用装备不属于该角色。')
            used.add(index)
        gear[char.inven_index] = sorted(i for i in slots.values() if i)
        elements[design.element] += 1
    deck = pb.DeckInfoResponse(deck_info=[r.deck_base_info for r in active])
    normal_team(tables, deck, selected, costumes)
    return dict(deck=deck, characters=selected, gear=gear, elements=elements,absent_equipment=absent,
                costumes={r.deck_base_info.char_inven_index: r.costume_inven_index for r in active})


def select_preset(tables, deck, presets, characters, costumes, equipment):
    enemy = enemy_elements(tables, deck)
    slots = [p.slot for p in presets.preset_info]
    if len(slots) != len(set(slots)):
        raise EventPresetPrecondition('服务器返回了重复的普通预设槽位，请重新同步预设；未换队或入场。')
    candidates, invalid = [], 0
    for preset in presets.preset_info:
        try:
            state = preset_state(tables, preset, characters, costumes, equipment)
        except (WorkflowPrecondition, KeyError, ValueError):
            invalid += 1
            continue
        advantageous = sum(n * enemy[BEATS[element]] for element, n in state['elements'].items())
        disadvantaged = sum(n * count for element, n in state['elements'].items()
                            for other, count in enemy.items() if other < 3 and BEATS[other] == element)
        count = sum(state['elements'].values())
        if advantageous > 0 and advantageous > disadvantaged:
            score = (Fraction(advantageous-disadvantaged, count), advantageous, -preset.slot)
            candidates.append((score, preset, state))
    if not candidates:
        target = '、'.join(ELEMENTS[n] for n in sorted(enemy))
        raise EventPresetPrecondition('当前活动敌方为'+target+'属性，没有有效且具有净克制优势的普通预设队伍。'
            '请在游戏中保存对应克制属性的普通预设，确认角色、服装和装备仍持有后继续。未换队或入场。')
    score, preset, state = max(candidates, key=lambda r: r[0])
    summary = dict(slot=preset.slot, name=preset.preset_name[:80],
        enemy_elements=[dict(id=k,name=ELEMENTS[k],count=v) for k,v in sorted(enemy.items())],
        team_elements=[dict(id=k,name=ELEMENTS[k],count=v) for k,v in sorted(state['elements'].items())],
        strategy='实际成员对敌方的净克制覆盖率优先，其次克制覆盖数，同分取较前预设槽位',
        invalid_presets=invalid,unavailable_equipment_slots=state['absent_equipment'])
    return preset, state, summary


def record_power(service, preset, messages, directory):
    """Freeze reproducible local inputs; compute the original growth formula."""
    data = dict(party=dict(raw_messages={n:encoded(v) for n,v in messages.items()}), preset=encoded(preset))
    path = directory/'event-preset-power-input.private.json'
    _write(path,data)
    try:
        value=preset_power(service.tables,preset,messages)
        _write(directory/'event-preset-power.private.json',value)
        return value['power']
    except (OSError,ValueError,KeyError) as exc:
        raise EventPresetPrecondition('预设战力所需的当前角色或设计数据不完整，请同步角色并检查版本诊断。未换队或入场。') from exc


def matches(state, deck, characters, equipment):
    def formation(message):
        return sorted((r.char_inven_index,r.position,r.sequence) for r in message.deck_info if r.position>=0)
    chars={r.inven_index:r for r in characters.char_info}
    gear={c:sorted(r.inven_index for r in equipment.equip_info if r.use_char==c) for c in state['gear']}
    return (formation(deck)==formation(state['deck']) and gear==state['gear']
        and all(c in chars and chars[c].use_costume==costume for c,costume in state['costumes'].items()))


def prepare_team(service, plan, deck):
    directory=Path(service.api.client.directory)
    rows=service.api.client.rows
    start=len(rows)
    messages={n:service.read(n) for n in ('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo')}
    presets=service.read('PresetInfo')
    current=service.read('DeckInfo')
    preset,state,summary=select_preset(service.tables,deck,presets,messages['CharInfo'],messages['CostumeInfo'],messages['EquipInfo'])
    if matches(state,current,messages['CharInfo'],messages['EquipInfo']):
        return dict(summary,changed=False)
    if not arena_idle(service.read('BattleVerifyState')):
        raise EventPresetPrecondition('服务器仍有原战斗，不能自动切换预设。请先核对原局。')
    power=record_power(service,preset,messages,directory)
    if service.stopped():
        raise EventPresetPrecondition('已在换队前停止，未套用预设或入场。')
    context=dict(getattr(service.api.client,'state_context',{}) or {})
    record=dict(schema=1,context=context,plan=plan.__dict__,summary=summary,start=start,
        preset=encoded(preset),deck=encoded(state['deck']),
        costumes={str(k):v for k,v in state['costumes'].items()},gear={str(k):v for k,v in state['gear'].items()},
        request=dict(slot=preset.slot,deck_power=power),
        power_input_sha256=_sha((directory/'event-preset-power-input.private.json').read_bytes()),
        power_result_sha256=_sha((directory/'event-preset-power.private.json').read_bytes()))
    # Exclusive claim exists before a single PresetUse, even across a crash.
    _write(directory/RECORD,record)
    service.begin()
    response=require_mutation(service.api.call('PresetUse',**record['request']),'活动预设套用')
    post={n:service.read(n) for n in ('DeckInfo','CharInfo','EquipInfo')}
    if not matches(state,post['DeckInfo'],post['CharInfo'],post['EquipInfo']):
        raise WorkflowFailure('活动预设套用后队伍、服装或装备不一致；请核对原换队操作。',reconciliation_required=True)
    if sorted((r.char_inven_index,r.position,r.sequence) for r in response.deck_info if r.position>=0)!=sorted(
            (r.char_inven_index,r.position,r.sequence) for r in state['deck'].deck_info):
        raise WorkflowFailure('活动预设套用回执与预定队伍不一致。',reconciliation_required=True)
    save=getattr(service.api.client,'save',None)
    if callable(save):save()
    _write(directory/VERIFIED,dict(record_sha256=_sha(record),end=len(rows),ledger_sha256=_sha(rows[start:]),
        checks=dict(formation=True,costumes=True,equipment=True,single_send=True)))
    return dict(summary,changed=True)


def _json(path):
    return json.loads(Path(path).read_text(encoding='utf8'))


def _packet(root, rows, index, *, success=True):
    row=rows[index];route=row.get('path','').lstrip('/')
    prefix=f'{index+1:03d}-{route}'
    meta=row.get('transport') or {}
    if row.get('prefix')!=prefix or (meta.get('path')!='/'+route if success else meta.get('path') not in (None,'/'+route)):
        raise ValueError('预设账本路由或序号前缀不一致。')
    request=getattr(pb,route+'Request').FromString((root/(prefix+'.request.private.pb')).read_bytes())
    if (success and (request.seq<=0 or request.seq!=meta.get('request_seq'))
            or not success and (request.seq<0 or meta.get('request_seq') is not None and request.seq not in (0,meta['request_seq']))):
        raise ValueError('预设请求序号与传输记录不一致。')
    request.ClearField('seq')
    if success:
        if (row.get('status')!='returned' or row.get('decoded') is not True
                or meta.get('http_status')!=200 or meta.get('error_type')!=0):
            raise ValueError('预设操作缺少已确认的成功回执。')
        response=getattr(pb,route+'Response').FromString((root/(prefix+'.response.private.pb')).read_bytes())
        wire=_json(root/(prefix+'.wire-response.private.txt'))
        if (not (root/(prefix+'.wire-request.private.txt')).read_bytes()
                or wire.get('errorType')!=0 or wire.get('packetCode')!=meta.get('packet_code')
                or wire.get('serverNowTime')!=meta.get('server_now_time')):
            raise ValueError('预设传输回包与元数据不一致。')
    else:response=None
    return route,request,response


def load_preparation(directory, *, context=None, verified=False):
    """Rebuild selection from original protobuf; a JSON success flag is no proof."""
    from event_combat import CombatPlan, EVENT_MODE
    from game_catalog import NameCatalog
    root=Path(directory).resolve();record=_json(root/RECORD);rows=_json(root/'ledger.private.json')
    plan=CombatPlan(**record['plan']);start=record['start']
    if (record.get('schema')!=1 or plan.mode!=EVENT_MODE or type(start) is not int or start<0
            or not record.get('context',{}).get('account') or not record['context'].get('data_version')
            or context is not None and record['context']!=context):
        raise ValueError('预设原操作的账号、版本或活动绑定不一致。')
    names=('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo','PresetInfo','DeckInfo','BattleVerifyState')
    original={}
    for i,name in enumerate(names,start):
        route,request,response=_packet(root,rows,i)
        if route!=name or request!=getattr(pb,name+'Request')():
            raise ValueError('预设原前查链不完整。')
        original[name]=response
    if not arena_idle(original['BattleVerifyState']):
        raise ValueError('换队之前不是空闲状态。')
    tables=NameCatalog().tables
    row=tables.get('PackEventBattleTable',(plan.group_id,plan.stage_id))
    if row.battleDeckId!=plan.battle_deck:
        raise ValueError('预设原操作关卡与设计版本不一致。')
    deck=tables.pack_row('BattleDeckTable',plan.battle_deck,pack_id='common')
    preset,state,summary=select_preset(tables,deck,original['PresetInfo'],original['CharInfo'],original['CostumeInfo'],original['EquipInfo'])
    if (record['preset']!=encoded(preset) or record['summary']!=summary or record['deck']!=encoded(state['deck'])
            or record['costumes']!={str(k):v for k,v in state['costumes'].items()}
            or record['gear']!={str(k):v for k,v in state['gear'].items()}):
        raise ValueError('预设原选择与当前版本对原输入的独立计算不一致。')
    power_input=root/'event-preset-power-input.private.json';power_result=root/'event-preset-power.private.json'
    data=_json(power_input);power=_json(power_result)
    if (record['power_input_sha256']!=_sha(power_input.read_bytes())
            or record['power_result_sha256']!=_sha(power_result.read_bytes())
            or data['preset']!=encoded(preset) or data['party']['raw_messages']!={n:encoded(original[n]) for n in names[:4]}
            or power!=preset_power(tables,preset,{n:original[n] for n in names[:4]})
            or record['request']!=dict(slot=preset.slot,deck_power=power['power'])):
        raise ValueError('预设原战力输入、计算结果或请求不一致。')
    send_index=start+len(names)
    if send_index==len(rows) and not verified:
        # The durable configuration claim may precede the transport journal.
        # Absence of a row is accepted only with no orphaned request artifacts;
        # recovery still performs observations and never resends the claim.
        if any(root.glob(f'{send_index+1:03d}-*')):
            raise ValueError('预设缺少传输记录但存在孤立请求文件。')
    else:
        route,request,_=_packet(root,rows,send_index,success=False)
        if route!='PresetUse' or request!=pb.PresetUseRequest(**record['request']):
            raise ValueError('原预设单次请求与冻结选择不一致。')
    result=dict(root=root,record=record,rows=rows,state=state,original=original,send_index=send_index)
    if verified:
        proof=_json(root/VERIFIED);end=send_index+4
        _,_,response=_packet(root,rows,send_index)
        post={}
        for i,name in enumerate(('DeckInfo','CharInfo','EquipInfo'),send_index+1):
            route,request,value=_packet(root,rows,i)
            if route!=name or request!=getattr(pb,name+'Request')():
                raise ValueError('预设原后查链不完整。')
            post[name]=value
        expected=dict(record_sha256=_sha(record),end=end,ledger_sha256=_sha(rows[start:end]),
            checks=dict(formation=True,costumes=True,equipment=True,single_send=True))
        receipt=pb.DeckInfoResponse(deck_info=response.deck_info)
        chars=post['CharInfo'];equipment=post['EquipInfo']
        if (proof!=expected or not matches(state,post['DeckInfo'],chars,equipment)
                or not matches(state,receipt,chars,equipment)):
            raise ValueError('预设已确认记录未通过原回执与独立后查验证。')
        result['range']=(start,end)
    return result


def verified_preparation_range(directory, context=None):
    root=Path(directory)
    if not (root/RECORD).exists():return None
    return load_preparation(root,context=context,verified=True)['range']


def preparation_only(directory, rows, readonly):
    root=Path(directory)
    if not (root/RECORD).is_file() or any(root.glob('combat-send-*.private.json')):
        return False
    mutations=[r for r in rows if r.get('path','').lstrip('/') not in readonly and r.get('path')!='/LoginUser']
    return len(mutations)<=1 and all(r.get('path')=='/PresetUse' for r in mutations)


def _config(deck,chars,equipment):
    return dict(deck=sorted((r.char_inven_index,r.position,r.sequence) for r in deck.deck_info if r.position>=0),
        costumes=sorted((r.inven_index,r.use_costume) for r in chars.char_info),
        equipment=sorted((r.inven_index,r.use_char) for r in equipment.equip_info))


def _recovery_checks(bundle, observations):
    first,deck,chars,equipment,last=observations
    before=bundle['original']
    applied=matches(bundle['state'],deck,chars,equipment)
    unchanged=_config(deck,chars,equipment)==_config(before['DeckInfo'],before['CharInfo'],before['EquipInfo'])
    checks=dict(no_battle_send_claim=True,single_preset_claim=True,
        idle_before_and_after=arena_idle(first) and arena_idle(last),configuration_confirmed=applied or unchanged)
    if not all(checks.values()):
        raise ValueError('原预设状态仍无法确认，请保持原记录；未发送新的换队或战斗。')
    return checks,'applied' if applied else 'unchanged'


def reconcile_preparation(api, case, readonly):
    from game_workflows import require
    from assistant_recovery import RecoveryCondition
    try:
        root=Path(case['evidence']).resolve();rows=_json(root/'ledger.private.json')
        if not preparation_only(root,rows,readonly):raise ValueError('原操作不是仅换队的活动准备。')
        bundle=load_preparation(root,context=getattr(api.client,'state_context',{}))
        if case.get('parameters') and (case['parameters'].get('uid'),case['parameters'].get('id'))!=(
                bundle['record']['plan']['event_uid'],bundle['record']['plan']['stage_id']):
            raise ValueError('待核对预设不属于本次日常关卡。')
        observations=[]
        for name in ('BattleVerifyState','DeckInfo','CharInfo','EquipInfo','BattleVerifyState'):
            observations.append(require(api.call(name),'原活动预设只读核对'))
        checks,outcome=_recovery_checks(bundle,observations)
        api.client.save()
        _write(Path(api.client.directory)/RECOVERY,dict(schema=1,source=str(root),context=bundle['record']['context'],
            record_sha256=_sha(bundle['record']),source_ledger_sha256=_sha(rows),checks=checks,outcome=outcome))
        return dict(resolved=True,battle_completed=False,free_event_ap_spent=0,configuration_outcome=outcome,
                    checks=checks,mutation_requests_sent=0,message='原换队状态已确认，尚未发起活动战斗；可继续剩余日常。')
    except (OSError,ValueError,KeyError,TypeError,IndexError) as exc:
        raise RecoveryCondition('活动预设准备记录尚未通过完整核对，请保留原记录并查看脱敏诊断；不会重发换队或战斗。') from exc


def verify_preparation_recovery(original, recovery, *, context=None):
    from webui import READ_ONLY
    source=Path(original).resolve();target=Path(recovery).resolve()
    if source==target:raise ValueError('活动预设核对需要独立目录。')
    bundle=load_preparation(source,context=context)
    if not preparation_only(source,bundle['rows'],READ_ONLY):raise ValueError('活动原准备中存在战斗发送记录。')
    rows=_json(target/'ledger.private.json');names=('BattleVerifyState','DeckInfo','CharInfo','EquipInfo','BattleVerifyState')
    if len(rows)!=len(names):raise ValueError('预设核对只能包含固定只读查询。')
    observations=[]
    for index,name in enumerate(names):
        route,request,response=_packet(target,rows,index)
        if route!=name or request!=getattr(pb,name+'Request')():raise ValueError('预设核对查询顺序或参数不一致。')
        observations.append(response)
    checks,outcome=_recovery_checks(bundle,observations)
    proof=_json(target/RECOVERY)
    if proof!=dict(schema=1,source=str(source),context=bundle['record']['context'],record_sha256=_sha(bundle['record']),
                   source_ledger_sha256=_sha(bundle['rows']),checks=checks,outcome=outcome):
        raise ValueError('预设核对证明与原记录或只读回包不一致。')
    return dict(resolved=True,battle_completed=False,free_event_ap_spent=0,checks=checks)
