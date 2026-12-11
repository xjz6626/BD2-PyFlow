"""Revive the owned characters required by a confirmed operation."""
from copy import deepcopy
import json
from pathlib import Path

import protos_pb2 as pb
from asset_plan_common import checked, identity, new_journal, save, send

JOURNAL='character-healing.private.json'


def _owned(service,char):
    row=service.tables.rows('CharTable').get(char.id)
    return row is not None and not row.type and not row.usePackTemporary and char.expiry_time<=0


def healing_options(service,characters):
    return [dict(index=str(char.inven_index),name=service.catalog.lookup('character',char.id)['display_name'])
            for char in characters.char_info if char.inven_index>0 and char.hp==0 and _owned(service,char)]


def _characters(info):
    result={char.inven_index:char for char in info.char_info}
    if len(result)!=len(info.char_info):raise ValueError('角色库存索引重复，无法核对补血目标。')
    return result


def _targets(service,characters,ids):
    owned=_characters(characters)
    targets=[]
    for ident in dict.fromkeys(ids):
        char=owned.get(ident)
        if char is None:raise ValueError('需要补血的角色不在当前库存。')
        if char.hp>0:continue
        if char.hp<0 or not _owned(service,char):raise ValueError('当前倒下的角色不是可复活的常驻角色。')
        targets.append(ident)
    return targets


def healing_quote(service,characters,ids,pack_id):
    targets=_targets(service,characters,ids)
    if not targets:return None
    pack=service.tables.rows('PackTable').get(pack_id)
    if pack is None or pack.packType==4:raise ValueError('当前卡带无法用常驻角色的复活天赋自动补血。')
    talent_rows=service.tables.rows('TalentTable')
    char_rows=service.tables.rows('CharTable')
    skill_rows=service.tables.rows('TalentSkillTable')
    casters=[]
    for char in characters.char_info:
        if char.hp<=0 or not _owned(service,char):continue
        talent=talent_rows.get(char_rows[char.id].talentId)
        if talent is None or talent.classType!=10 or pack_id in talent.banPackId:continue
        skill=skill_rows.get((talent.talentSkillGroupId,char.talent_level))
        if skill is not None and skill.classType==10 and skill.catalystValue>=0:
            casters.append((skill.catalystValue*len(targets),char.inven_index,talent))
    if not casters:raise ValueError('需要补血的角色已倒下，当前卡带没有存活且可用的复活天赋角色。')
    cost,caster,talent=min(casters,key=lambda row:row[:2])
    actor=_characters(characters)[caster]
    exp_cap=sum(row.needExp for row in service.tables.rows('TalentGrowthTable').values()
                if row.groupId==talent.growthGroupId and row.id<=actor.talent_level)
    exp_limit=max((s.getExp for s in skill_rows.values() if s.groupId==talent.talentSkillGroupId),default=0)*len(targets)
    return dict(caster=caster,targets=targets,catalyst=cost,exp_cap=exp_cap,exp_limit=exp_limit)


def healing_plan(service,characters,state,ids,*,reserve=0,limit=None):
    plan=healing_quote(service,characters,ids,state['user'].last_play_pack_id)
    if plan:
        cost=plan['catalyst']
        if cost+reserve>state['balances']['12:0'] or limit is not None and cost>limit:
            raise ValueError(f'补血需 {cost} 个天赋神药，可用数量或本次预算不足。')
    return plan


def healing_status(service,characters,ident,pack_id):
    char=_characters(characters).get(ident)
    if char is None or char.hp!=0:return dict(needs_healing=False,healing_cost=0)
    try:plan=healing_quote(service,characters,[ident],pack_id)
    except ValueError as exc:return dict(needs_healing=True,healing_cost=None,healing_reason=str(exc))
    return dict(needs_healing=True,healing_cost=plan['catalyst'])


def _verify(service,record,response):
    from assistant_crafting_plan import _craft_resources, _pack_context, item_totals
    plan=record['plan']
    original=pb.CharInfoResponse.FromString(bytes.fromhex(record['characters']))
    expected=_characters(original)
    replies=_characters(response)
    checked(replies.keys()==set(plan['targets']) and all(char.hp>0 for char in replies.values()),
            'Character revival exact selected targets and positive HP')
    for ident,char in replies.items():
        checked(char.id in (0,expected[ident].id),'Character revival receipt identity')
        expected[ident].hp=char.hp
    caster=expected[plan['caster']]
    exp=response.add_talent_exp
    checked(0<=exp<=plan['exp_limit'],'Character revival talent experience bounds')
    caster.talent_exp+=max(0,min(exp,plan['exp_cap']-caster.talent_exp))
    state=_craft_resources(service,{'4:0','12:0'},'character_healing_postcheck')
    characters=service.read('CharInfo')
    wallet=dict(record['wallet']);wallet['12:0']-=plan['catalyst']
    checked(_characters(characters)==expected and state['balances']==wallet and
            item_totals(state['items'])==record['items'],'Character revival health, catalyst and inventory postcheck')
    try:pack=_pack_context(service,state['user'],state['login_marker'])
    except ValueError:checked(False,'Character revival current pack postcheck')
    checked(all(pack[k]==record['pack'][k] for k in ('pack_id','owner_index','pack_info','position')),
            'Character revival unchanged current pack')
    return characters,state,dict(revived=[str(i) for i in plan['targets']],catalyst=plan['catalyst'])


def send_healing(service,characters,state,plan):
    from assistant_crafting_plan import _pack_context, item_totals
    if callable(getattr(service,'stopped',None)) and service.stopped():
        raise ValueError('任务已停止，未执行角色补血。')
    try:pack=_pack_context(service,state['user'],state['login_marker'])
    except ValueError as exc:raise ValueError('自动补血需要已进入且没有未完成战斗的当前卡带。') from exc
    path=Path(service.api.client.directory)/JOURNAL
    if path.is_file():
        journal=json.loads(path.read_text('utf-8'))
        identity(service,journal,identity(service))
        if journal.get('status')!='completed':raise ValueError('上一次角色补血尚未完成核对。')
    else:journal=new_journal(service,'char_heal',{},JOURNAL)
    params=dict(inven_index=plan['caster'],char_inven=plan['targets'])
    wallet={k:state['balances'][k] for k in ('4:0','12:0')}
    record=dict(route='CharHealing',plan=plan,request=params,ledger_start=len(service.api.client.rows),
                characters=characters.SerializeToString().hex(),wallet=wallet,items=item_totals(state['items']),
                pack=pack,cost={'12:0':plan['catalyst']})
    journal['status']='running'
    post=[]
    def verify(service,record,response):
        characters,state,result=_verify(service,record,response)
        post.extend((characters,state))
        return result
    result=send(service,journal,JOURNAL,record,params,verify)
    journal['status']='completed';save(service,journal,JOURNAL)
    return post[0],post[1],result


def heal_if_needed(service,characters,ids,*,reserve=0,limit=None):
    from assistant_crafting_plan import _craft_resources
    if not _targets(service,characters,ids):return characters,None,None
    state=_craft_resources(service,{'4:0','12:0'},'character_healing_precheck')
    current=service.read('CharInfo')
    if _characters(current)!=_characters(characters):raise ValueError('角色状态已变化，请同步后重试补血。')
    plan=healing_plan(service,current,state,ids,reserve=reserve,limit=limit)
    return send_healing(service,current,state,plan)


def verified_healing_indices(directory,rows):
    """Exclude only separately verified, transcript-bound healing from parent recovery."""
    path=Path(directory)/JOURNAL
    if not path.is_file():return set()
    indices=set()
    journal=json.loads(path.read_text('utf-8'))
    for action in journal['actions']:
        if action.get('status')!='verified':continue
        index=action['ledger_start']
        if not 0<=index<len(rows):raise ValueError('补血账本位置无效。')
        row=rows[index];transport=row.get('transport') or {};prefix=row.get('prefix','')
        if (row.get('path')!='/CharHealing' or row.get('status')!='returned' or row.get('decoded') is not True or
                transport.get('http_status')!=200 or transport.get('error_type')!=0 or not prefix or Path(prefix).name!=prefix):
            raise ValueError('原补血回执无法核对。')
        request=pb.CharHealingRequest.FromString((path.parent/(prefix+'.request.private.pb')).read_bytes())
        request.ClearField('seq')
        if (request!=pb.CharHealingRequest(**action['request']) or
                (path.parent/(prefix+'.response.private.pb')).read_bytes()!=bytes.fromhex(action['response'])):
            raise ValueError('原补血请求或回执与记录不符。')
        indices.add(index)
    return indices


def run_heal(service,value):
    _,_,result=heal_if_needed(service,service.read('CharInfo'),value['ids'])
    if result is None:return dict(validation='所选角色已有生命值，无需补血。')
    return dict(result,validation=f'已复活 {len(result["revived"])} 名角色，消耗 {result["catalyst"]} 个天赋神药。')
