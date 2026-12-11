"""Permanent content workflows, independent of event battles and arena PvP.

All account writes have immutable send claims and typed receipts. The golden
arena follows the client's own server-verified skip path (7F9/88B); ordinary
field/tower battles use their actual original IL mode, pack and round requests.
"""
import base64
import json
import os
from pathlib import Path
import time

from google.protobuf.json_format import ParseDict
import protos_pb2 as pb
from arena_rules import arena_idle
from battle_charge import SOURCE_CHARGE_TYPES, source_charge_state, initialize_battle_charge_costs
from battle_engine.inputs import clone
from battle_engine.native_pve import encoded, selected_queues
from battle_engine.permanent import FieldPlan, NativeFieldDriver, field_runtime, validate_field_host, EXPLORATION_MODES
from event_combat import EventCombatFlow
from game_workflows import WorkflowFailure, WorkflowPrecondition
from permanent_combat_rules import (signature, paid_balance, verified_colosseum,
    colosseum_postcheck, validate_totalwar_deck, validate_contents, normalize_permanent,
    validate_connections,permanent_character,colosseum_bless_limits,validate_colosseum_bless,
    colosseum_season_rules,colosseum_costs,validate_colosseum_deck,colosseum_bless_options,
    validate_roguelike_deck,colosseum_match_type,totalwar_contents_equal,totalwar_deck_equal,
    COLOSSEUM_FREE, ROGUELIKE_FREE, roguelike_deck_equal)


OPERATIONS = {
    'colosseum_battle':'黄金竞技场免费挑战', 'colosseum_team':'保存黄金竞技场独立配队',
    'colosseum_bless':'保存黄金竞技场祝福', 'colosseum_reward':'领取黄金竞技场赛季奖励',
    'totalwar_team':'保存末日之书出战与应援', 'totalwar_equipment':'保存末日之书独立配装',
    'castle_battle':'完成所选恶魔城楼层', 'castle_reward':'领取恶魔城楼层奖励',
    'tower_battle':'完成所选贪欲／愤怒／嫉妒之塔楼层',
    'roguelike_enter':'进入救赎之塔', 'roguelike_room':'进入救赎之塔房间',
    'roguelike_select':'选择救赎之塔奖励', 'roguelike_event':'选择救赎之塔事件',
    'roguelike_choice':'确认救赎之塔事件选项', 'roguelike_shop':'购买救赎之塔商品',
    'roguelike_exit_shop':'离开救赎之塔商店', 'roguelike_reroll':'重掷救赎之塔奖励',
    'roguelike_team':'保存救赎之塔临时战队', 'roguelike_quick':'扫荡已解锁的救赎之塔',
    'roguelike_reward':'领取救赎之塔赛季奖励',
    'roguelike_battle':'完成救赎之塔当前战斗房间',
    'totalwar_battle':'完成末日之书当前挑战',
}
READS = ('TotalWarInfo','TotalWarDeckInfo','ColosseumUserInfo','ColosseumDeckInfo',
         'ColosseumBlessInfo','ColosseumBattleHistory','PopularCostumeInfo',
         'EvilCastleTowerInfo','EvilCastleRogueLikeInfo')


def _save_once(path, value, *, binary=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb' if binary else 'x', **({} if binary else {'encoding':'utf-8'})) as f:
        f.write(value if binary else json.dumps(value, ensure_ascii=False, sort_keys=True))
        f.flush(); os.fsync(f.fileno())


def _check(checks, phase):
    if not all(checks.values()):
        raise WorkflowFailure(phase+': '+','.join(k for k,v in checks.items() if not v), reconciliation_required=True)


class ModeLedger:
    def __init__(self, service, operation, *, directory=None, resume=False):
        self.s, self.operation = service, operation
        location = directory if directory is not None else getattr(service.api.client,'directory',None)
        if not isinstance(location,(str,Path)):
            raise WorkflowPrecondition('常驻挑战缺少持久记录目录，未发送请求。')
        self.directory = Path(location)
        self.context = dict(getattr(service.api.client,'state_context',{}) or {})
        self.number = max((int(p.name.split('-')[1])for p in self.directory.glob('permanent-*-claim.private.json')),default=0)if resume else 0

    def observe(self, label, message):
        _save_once(self.directory/('permanent-observed-'+label+'.private.pb'), message.SerializeToString(deterministic=True), binary=True)

    def context_file(self, data):
        _save_once(self.directory/'permanent-context.private.json',dict(operation=self.operation, context=self.context, data=data))

    def send(self, name, **params):
        self.number += 1
        request = getattr(pb,name+'Request')(**params)
        stem = 'permanent-'+str(self.number).zfill(3)+'-'+name
        _save_once(self.directory/(stem+'-claim.private.json'), dict(operation=self.operation, context=self.context,
            route=name,request_sha256=signature(request)))
        _save_once(self.directory/(stem+'-request.private.pb'),request.SerializeToString(deterministic=True),binary=True)
        response = self.s.mutation(name,request=request)
        if not isinstance(response,getattr(pb,name+'Response')):
            raise WorkflowFailure(name+' typed response',reconciliation_required=True)
        _save_once(self.directory/(stem+'-response.private.pb'),response.SerializeToString(deterministic=True),binary=True)
        return response


def _proto(name, data):
    if not isinstance(data,dict): raise WorkflowPrecondition('配置格式不正确。')
    try: return ParseDict(data,getattr(pb,name)(),ignore_unknown_fields=False)
    except (ValueError,TypeError) as exc: raise WorkflowPrecondition('配置包含未知字段或无效值。') from exc


def _stopped(s):
    return callable(getattr(s,'stopped',None)) and s.stopped()


def _owned_pair(tables, decks, characters, costumes):
    chars={c.inven_index:c for c in characters}
    outfits={c.inven_index:c for c in costumes}
    expected=set();positions=set();sequences=set();selected_costumes=set()
    for r in decks:
        if r.position < 0: continue
        char=chars.get(r.char_inven_index); outfit=outfits.get(r.costume_inven_index)
        if char is None or outfit is None:
            raise WorkflowPrecondition('黄金竞技场配置含未持有的角色或服装。')
        unique=tables.get('CharTable',char.id).uniqueCharId
        if tables.get('CostumeTable',outfit.id).useUniqueCharId!=unique:
            raise WorkflowPrecondition('黄金竞技场服装归属不一致。')
        if r.position in positions or r.sequence in sequences or outfit.inven_index in selected_costumes:
            raise WorkflowPrecondition('黄金竞技场位置、出手顺序或出战服装重复。')
        positions.add(r.position);sequences.add(r.sequence);selected_costumes.add(outfit.inven_index)
        expected.add((char.inven_index,char.id,outfit.inven_index,outfit.id))
    if not expected: raise WorkflowPrecondition('请先保存黄金竞技场的独立战队。')
    return expected


def _opponent_pair(enemy):
    """Only the server's selected deck participates; roster may contain reserves."""
    active=[r for r in enemy.enemy_deck_info if r.position>=0]
    roster={r.inven_index:r for r in enemy.enemy_char_info}
    outfits={r.inven_index:r for r in enemy.enemy_costume_info}
    ids={r.char_inven_index for r in active};costumes={r.costume_inven_index for r in active}
    if (not ids or len(costumes)!=len(active) or len({r.position for r in active})!=len(active)
            or len(roster)!=len(enemy.enemy_char_info)or len(outfits)!=len(enemy.enemy_costume_info)
            or any(i<=0 or i not in roster or roster[i].id<=0 for i in ids)
            or any(i<=0 or i not in outfits or outfits[i].id<=0 for i in costumes)):
        raise WorkflowFailure('Golden arena opponent deck identity absent',reconciliation_required=True)
    return {(r.char_inven_index,roster[r.char_inven_index].id,r.costume_inven_index,outfits[r.costume_inven_index].id)for r in active}


def _colosseum_match_target(tables, season, matched):
    """6D5F/BBA3: direct matching receives its real enemy only in Start."""
    if colosseum_match_type(tables,season)==0:
        return 0,None
    candidates=list(matched.enemyInfo)
    if not candidates:
        raise WorkflowFailure('Golden arena choice matching returned no opponent',reconciliation_required=True)
    enemy=candidates[0]
    if enemy.enemy_owner_index<=0:
        raise WorkflowFailure('Golden arena selected opponent identity absent',reconciliation_required=True)
    return enemy.enemy_owner_index,_opponent_pair(enemy)


def _colosseum_started_opponent(started, owner, selected):
    """6D63 requires EnemyInfo for direct mode; never synthesize its team."""
    if selected is None and not started.HasField('enemy_info'):
        raise WorkflowFailure('Golden arena direct Start returned no opponent',reconciliation_required=True)
    if started.HasField('enemy_info'):
        if selected is not None and started.enemy_info.enemy_owner_index!=owner:
            raise WorkflowFailure('Golden arena start changed opponent',reconciliation_required=True)
        return _opponent_pair(started.enemy_info)
    return selected


def _colosseum_deck_check(service, decks, costumes, season):
    rules=colosseum_season_rules(service.tables,season)
    popularity=service.read('PopularCostumeInfo',content_type=6)if rules['cost_limit']is not None else None
    checked=validate_colosseum_deck(service.tables,decks,costumes,season,popularity)
    return checked,popularity


def run_colosseum(service, value, *, ledger=None, start_attempt=0):
    """Finite, free-only independent golden-arena sessions, no guessed result."""
    if ledger is None:
        ledger=ModeLedger(service,'colosseum_battle');ledger.context_file(dict(parameters=value))
    results=[]
    defaults=next(iter(service.tables.rows('ColosseumDefaultTable').values()))
    for attempt in range(start_attempt,value['count']):
        if _stopped(service): break
        idle=service.read('BattleVerifyState')
        if not arena_idle(idle):
            raise WorkflowPrecondition('仍有进行中的原战斗，请先核对。')
        charge_initialized=initialize_battle_charge_costs(service.read,idle_state=idle)
        costs=service.read('ChargeCostInfo',element_type=[COLOSSEUM_FREE])
        free=paid_balance(costs,COLOSSEUM_FREE)
        if free < 1: break
        before=service.read('ColosseumUserInfo')
        deck=service.read('ColosseumDeckInfo')
        chars=service.read('CharInfo'); costumes=service.read('CostumeInfo')
        blue=_owned_pair(service.tables,deck.deck_info,chars.char_info,costumes.costume_info)
        _checked,popularity=_colosseum_deck_check(service,deck.deck_info,costumes.costume_info,before.season)
        bless=service.read('ColosseumBlessInfo')
        validate_colosseum_bless(service.tables,{0:list(bless.attack_id),1:list(bless.defense_id)},before.season)
        colosseum_match_type(service.tables,before.season)
        ledger.observe('colosseum-'+str(attempt)+'-before',before)
        ledger.observe('colosseum-'+str(attempt)+'-deck',deck)
        ledger.observe('colosseum-'+str(attempt)+'-costs',costs)
        ledger.observe('colosseum-'+str(attempt)+'-charge-initialized',charge_initialized)
        ledger.observe('colosseum-'+str(attempt)+'-characters',chars)
        ledger.observe('colosseum-'+str(attempt)+'-costumes',costumes)
        ledger.observe('colosseum-'+str(attempt)+'-blessings',bless)
        if popularity is not None:ledger.observe('colosseum-'+str(attempt)+'-popularity',popularity)
        # Original matching UI always uses IsReload=false for the initial
        # candidate list. Paid rerolls and AP purchases are not auto-enabled.
        matched=ledger.send('ColosseumBattleMatching',is_reload=False)
        owner,selected=_colosseum_match_target(service.tables,before.season,matched)
        started=ledger.send('ColosseumBattleStart',enemy_owner_index=owner)
        red=_colosseum_started_opponent(started,owner,selected)
        # Original Colosseum uses the same BattleProcessManager server verify
        # as PvP. 7F9 chooses the verified winner; 88B applies these final units.
        state=None
        for _ in range(120):
            state=service.read('BattleVerifyState')
            if verified_colosseum(state,blue,red): break
            if _stopped(service): raise WorkflowFailure('Golden arena paused at verifier',reconciliation_required=True)
            time.sleep(.25)
        else: raise WorkflowFailure('Golden arena verifier incomplete or wrong teams',reconciliation_required=True)
        ledger.observe('colosseum-'+str(attempt)+'-verified',state)
        current=service.read('BattleVerifyState')
        if signature(current)!=signature(state):
            raise WorkflowFailure('Golden arena changed before settlement',reconciliation_required=True)
        ended=ledger.send('ColosseumBattleEnd',battle_result=state.team_type)
        _check(dict(winner=ended.battle_result==state.team_type),'Golden arena settlement')
        service.read('BattleVerifyState')
        ledger.send('BattleExit')
        after=service.read('ColosseumUserInfo')
        remaining=paid_balance(service.read('ChargeCostInfo',element_type=[COLOSSEUM_FREE]),COLOSSEUM_FREE)
        checks=colosseum_postcheck(before,after,ended,free,remaining,defaults.VP_Min)
        checks['checks']['idle']=arena_idle(service.read('BattleVerifyState'))
        _check(checks['checks'],'Golden arena final state')
        results.append(dict(response=ended,after=after,checks=checks['checks']))
        service.verified('colosseum_battle',{},list(checks['checks']))
    return service.export(dict(matches=results,completed=len(results),requested=value['count'],free_only=True))


def totalwar_postcheck(service,before,ended):
    after=service.read('TotalWarInfo')
    old=sum(r.value for r in before.score_info);score=sum(r.value for r in ended.score_info);highest=sum(r.value for r in after.score_info)
    checks=dict(nonnegative=all(r.value>=0 for r in ended.score_info),highest_score=highest==max(old,score),
        current_percentile=0<=after.top_percent<=100,receipt_percentile=0<=ended.top_percent<=100,
        idle=arena_idle(service.read('BattleVerifyState')))
    if score>old:checks['new_record_rows']=signature(after.score_info)==signature(ended.score_info)
    _check(checks,'TotalWar score and reward tier post-state')
    tiers=sorted(service.tables.rows('TotalWarRewardTable').values(),key=lambda r:r.score)
    return dict(verified=True,checks=checks,after=after,score=str(score),highest_score=str(highest),
        reward_tiers=[dict(id=r.id,score=str(r.score),reached=highest>=r.score)for r in tiers])


def run_totalwar(service,value):
    from battle_engine.totalwar import NativeTotalWarDriver,runtime_input,verified_terminal,PACK,DECK,MODE
    from routine_design import PackDesign
    if value:raise WorkflowPrecondition('末日之书使用当前独立战队，不接受本地分数或历史种子。')
    idle=service.read('BattleVerifyState')
    if not arena_idle(idle):raise WorkflowPrecondition('仍有原战斗待处理，请先核对。')
    charge_initialized=initialize_battle_charge_costs(service.read,idle_state=idle)
    packs=service.read('PackInfo')
    owned=[row for row in packs.pack_info if row.id==PACK]
    if len(owned)!=1 or owned[0].is_retry:
        raise WorkflowPrecondition('当前账号没有唯一可进入的末日之书卡带。')
    # Original192AA/192AC establish the selected physical pack before its UI.
    pack_state=service.read('PackInGameInfo',pack_id=PACK)
    if pack_state.has_active_battle:raise WorkflowPrecondition('末日之书卡带仍有原战斗待核对。')
    before=service.read('TotalWarInfo');deck=service.read('TotalWarDeckInfo')
    if before.engine_type!=pb.BATTLE_ENGINE_V2:raise WorkflowPrecondition('当前末日之书尚未使用已校验的原V2战斗引擎。')
    messages={n:service.read(n)for n in('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo')}
    validate_totalwar_deck(service.tables,deck.deck_info,messages['CharInfo'],messages['CostumeInfo'])
    validate_contents(service.tables,deck.contents_item_info,messages['CharInfo'],messages['EquipInfo'])
    validate_connections(service.tables,deck.contents_item_info,messages['CharInfo'],messages['CostumeInfo'])
    now=service.read('ServerNowTime').server_time
    schedules=service.read('EventScheduleInfo')
    world_buff=next((r for r in schedules.event_schedule_info if r.event_type==pb.EVENT_WORLD_BUFF
        and r.event_sub_id==PACK and r.is_active and r.start_date<=now<r.end_date),None)
    boss=PackDesign(service.tables,PACK).rows('BattleDeckTable')[DECK]
    source_data=runtime_input(service.tables,boss,messages,deck,
        totalwar_info=before,world_buff=world_buff)
    directory=Path(service.api.client.directory);ledger=ModeLedger(service,'totalwar_battle')
    ledger.context_file(dict(parameters=value));ledger.observe('totalwar-before',before);ledger.observe('totalwar-deck',deck)
    ledger.observe('totalwar-charge-initialized',charge_initialized)
    ledger.observe('totalwar-packs',packs);ledger.observe('totalwar-pack-state',pack_state)
    ledger.observe('totalwar-schedules',schedules)
    planner=NativeTotalWarDriver(source_data,directory/'totalwar-deck-preflight')
    plan=planner.plan_deck();desired=plan['desired']
    validate_totalwar_deck(service.tables,desired.deck_info,messages['CharInfo'],messages['CostumeInfo'])
    validate_contents(service.tables,desired.contents_item_info,messages['CharInfo'],messages['EquipInfo'])
    validate_connections(service.tables,desired.contents_item_info,messages['CharInfo'],messages['CostumeInfo'])
    plan_record=dict(source='TotalWarUI14425/1439D/1439E/143C5/143C3',
        source_input_sha256=signature(source_data),needed=plan['needed'],added_costumes=plan['added_costumes'],
        request=encoded(plan['request'])if plan['request'] is not None else None,desired=encoded(desired))
    _save_once(directory/'permanent-totalwar-deck-plan.private.json',plan_record)
    data=runtime_input(service.tables,boss,messages,desired,totalwar_info=before,world_buff=world_buff)
    _save_once(directory/'permanent-totalwar-context.private.json',dict(native_input_sha256=signature(data),
        context=ledger.context,entry_kind='totalwar_synced_direct_start',deck_sync_required=plan['needed'],
        deck_plan_sha256=signature(plan_record)))
    driver=NativeTotalWarDriver(data,directory)
    try:
        driver.preflight()
        if _stopped(service):raise WorkflowPrecondition('已在末日之书进入前停止。')
        if plan['needed']:
            request=plan['request']
            ledger.send('TotalWarDeckSave',**{f.name:v for f,v in request.ListFields()if f.name!='seq'})
            actual=service.read('TotalWarDeckInfo')
            if not totalwar_deck_equal(desired,actual):
                raise WorkflowFailure('TotalWar source roster synchronization post-state mismatch',reconciliation_required=True)
            ledger.observe('totalwar-deck-synced',actual)
            if _stopped(service):raise WorkflowFailure('TotalWar paused after source roster synchronization',reconciliation_required=True)
        collection=ledger.send('AllCharRefresh')
        driver.begin(collection)
        if _stopped(service):raise WorkflowFailure('TotalWar paused after collection refresh before Start',reconciliation_required=True)
        start=driver.start_request();started=ledger.send('TotalWarBattleStart',**{f.name:v for f,v in start.ListFields()if f.name!='seq'})
        driver.accept_start(started)
        for _ in range(240):
            state=service.read('BattleVerifyState')
            if verified_terminal(start,state):break
            if _stopped(service):raise WorkflowFailure('TotalWar paused at original verifier',reconciliation_required=True)
            time.sleep(.25)
        else:raise WorkflowFailure('TotalWar verifier incomplete or mismatched',reconciliation_required=True)
        ledger.observe('totalwar-verified',state)
        if signature(service.read('BattleVerifyState'))!=signature(state):raise WorkflowFailure('TotalWar verifier changed before End',reconciliation_required=True)
        end=driver.settlement(state)
        ended=ledger.send('TotalWarBattleEnd',**{f.name:v for f,v in end.ListFields()if f.name!='seq'})
        ledger.send('BattleExit')
        result=totalwar_postcheck(service,before,ended);result['response']=ended;result['official_verified_skip']=True
        return service.verified('totalwar_battle',service.export(result),list(result['checks']))
    finally:driver.close()


def _configuration(service,name,value):
    total=name.startswith('totalwar_')
    route='TotalWarDeckInfo' if total else ('ColosseumBlessInfo' if name=='colosseum_bless' else 'ColosseumDeckInfo')
    if name=='roguelike_team':route='EvilCastleRogueLikeInfo'
    before=service.read(route)
    if signature(before)!=value['expected']: raise WorkflowPrecondition('配置已变化，请同步后重新保存。')
    mapping={'totalwar_team':'TotalWarDeckSave','totalwar_equipment':'TotalWarEquipSave',
        'colosseum_team':'ColosseumDeckSave','colosseum_bless':'ColosseumBlessSave','roguelike_team':'EvilCastleRogueLikeDeckSave'}
    target=mapping[name]; request=_proto(target+'Request',value['configuration'])
    if request.seq: raise WorkflowPrecondition('配置不能包含传输序号。')
    # Original 143AF saves TotalWar's independent loadouts with its deck.
    # Original 6D51 saves only Colosseum DeckInfo/BattlePower: the server does
    # not apply the legacy ContentsItemInfo field in that request.
    if name=='totalwar_team' and 'contents_item_info' not in value['configuration']:
        request.contents_item_info.extend(before.contents_item_info)
    if name=='colosseum_team' and request.contents_item_info:
        raise WorkflowPrecondition('黄金竞技场当前客户端仅保存战队与战力，不支持通过战队接口保存独立装备或连接潜能；请移除这些字段后重新预览。')
    characters=service.read('CharInfo') if name!='roguelike_team' else before
    if name=='totalwar_team':
        outfits=service.read('CostumeInfo')
        validate_totalwar_deck(service.tables,request.deck_info,characters,outfits)
        validate_contents(service.tables,request.contents_item_info,characters,service.read('EquipInfo'))
        validate_connections(service.tables,request.contents_item_info,characters,outfits)
    elif name=='totalwar_equipment':
        entries=[pb.ContentsCharItemInfo(char_inven_index=r.char_inven_index,equip_info=r.equip_info)for r in request.total_war_item_info]
        validate_contents(service.tables,entries,characters,service.read('EquipInfo'))
    elif name=='colosseum_team':
        outfits=service.read('CostumeInfo')
        _owned_pair(service.tables,request.deck_info,characters.char_info,outfits.costume_info)
        _colosseum_deck_check(service,request.deck_info,outfits.costume_info,service.read('ColosseumUserInfo').season)
        # BattlePower is display telemetry. Preserve a user-specified current
        # value; it is not a local result or a server outcome input.
    elif name=='colosseum_bless':
        groups={r.deck_type:list(r.id)for r in request.bless_info}
        if set(groups)!={0,1} or len(request.bless_info)!=2:
            raise WorkflowPrecondition('黄金竞技场祝福需分别保存进攻与防御两组。')
        validate_colosseum_bless(service.tables,groups,service.read('ColosseumUserInfo').season)
    else:
        validate_roguelike_deck(request.deck_info,before.char_info)
    ledger=ModeLedger(service,name);ledger.context_file(dict(parameters=value));ledger.observe('configuration-before',before)
    params={f.name:v for f,v in request.ListFields() if f.name!='seq'}
    response=ledger.send(target,**params)
    after=service.read(route)
    if name=='totalwar_equipment':
        expected={r.char_inven_index:signature(r.equip_info)for r in request.total_war_item_info}
        observed={r.char_inven_index:signature(r.equip_info)for r in after.contents_item_info}
        checks=dict(equipment=all(observed.get(k)==v for k,v in expected.items()))
    elif name=='colosseum_bless':
        checks=dict(attack=list(after.attack_id)==groups[0],defense=list(after.defense_id)==groups[1])
    else:
        checks=dict(deck=roguelike_deck_equal(request.deck_info,after.deck_info)if name=='roguelike_team'
            else list(after.deck_info)==list(request.deck_info))
        if name=='totalwar_team':
            checks['equipment']=totalwar_contents_equal(request.contents_item_info,after.contents_item_info)
    _check(checks,'Permanent configuration post-state')
    return service.verified(name,service.export(dict(response=response,after=after)),list(checks))


def run_quest_battle(service, quest_info, quest_row, *, encounter=None, charge_baseline=None):
    """Called only after the explorer resolves a current server map encounter."""
    if not isinstance(encounter,dict) or set(encounter)-{'mode','pack_id','battle_deck','group_id','monster_id'}:
        raise WorkflowPrecondition('探索战斗缺少本次地图上的完整遭遇信息。')
    values=dict(encounter);mode=values.pop('mode',4)
    if mode not in EXPLORATION_MODES:raise WorkflowPrecondition('探索战斗模式不是当前原客户端野外遭遇。')
    try:plan=FieldPlan(mode,**values)
    except (ValueError,TypeError) as exc:raise WorkflowPrecondition('探索战斗遭遇信息无效。') from exc
    before=clone(quest_info)
    def postcheck(ended):
        after=service.read('TodayQuestInfo')
        # The explorer verifies the exact accepted quest condition; this
        # boundary also records the current server quest state after battle.
        return dict(verified=True,checks=dict(quest_state_returned=isinstance(after,pb.TodayQuestInfoResponse)),progress=service.export(after))
    return run_field_battle(service,plan,postcheck,charge_baseline=charge_baseline)


def _field_pack_context(service,pack_id):
    """192AA/192AC select the owned physical pack without a stage-zero Enter."""
    if not arena_idle(service.read('BattleVerifyState')):
        raise WorkflowPrecondition('仍有进行中的原战斗，不能切换常驻挑战卡带。')
    packs=service.read('PackInfo')
    owned=[row for row in packs.pack_info if row.id==pack_id]
    if len(owned)!=1 or owned[0].is_retry:
        raise WorkflowPrecondition('当前账号没有唯一可进入的所选常驻挑战卡带。')
    state=service.read('PackInGameInfo',pack_id=pack_id)
    if state.has_active_battle:
        raise WorkflowPrecondition('所选卡带仍有原战斗，请先核对。')
    return dict(pack_id=pack_id,owned=encoded(packs),state=encoded(state))


FIELD_CHARGE_TYPES=SOURCE_CHARGE_TYPES


def field_charge_state(value):
    """Compatibility alias shared with exploration's frozen budget proof."""
    return source_charge_state(value)


def initialize_field_charge_costs(service):
    return initialize_battle_charge_costs(service.read)


def run_field_battle(service,plan,postcheck,*,messages=None,teams=None,charge_baseline=None,stop_between_rounds=True):
    from assistant_event_combat import normal_team
    from routine_design import PackDesign
    deck=PackDesign(service.tables,plan.pack_id).rows('BattleDeckTable').get(plan.battle_deck)
    if deck is None:raise WorkflowPrecondition('当前卡带中不存在所选战斗配置。')
    # BattleStart resolves its deck in the server's selected pack. Native pack
    # initialization alone does not switch that server context (packet14/-9).
    pack_context=_field_pack_context(service,plan.pack_id)
    charge_initialized=initialize_field_charge_costs(service)
    if charge_baseline is not None and field_charge_state(charge_initialized)!=field_charge_state(charge_baseline):
        raise WorkflowPrecondition('资源恢复时钟刷新改变了原支付基线，未进入战斗；请重新核对固定预算。')
    messages=messages or {n:service.read(n)for n in ('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo')}
    teams=teams or normal_team(service.tables,service.read('DeckInfo'),messages['CharInfo'],messages['CostumeInfo'])
    # A field/quest uses the ordinary saved costume queues; the original ED7
    # validates owned burst levels and consumes its normal cursor unchanged.
    queues=selected_queues(service.tables,type('NormalQueueMode',(),dict(mode=pb.PACK_EVENT_BATTLE,monster_hunt_id=0))(),
        service.read('DeckCostumeSettingInfo'),messages['CharInfo'],messages['CostumeInfo'])
    data=field_runtime(service.tables,plan,deck,messages,teams,queues)
    directory=Path(service.api.client.directory)
    if plan.mode == pb.QUEST:
        before = service.read('PackInGameInfo', pack_id=plan.pack_id)
    else:
        before_route='TodayQuestInfo'if plan.mode in EXPLORATION_MODES else 'EvilCastleInfo'if plan.mode==7 else 'EvilCastleTowerInfo'
        before=service.read(before_route,**(dict(pack_id=plan.pack_id)if plan.mode==7 else{}))
    _save_once(directory/'permanent-field-context.private.json',dict(plan=plan.__dict__,native_input_sha256=signature(data),
        context=dict(getattr(service.api.client,'state_context',{})or{}),before=encoded(before),pack_context=pack_context,
        charge_initialized=encoded(charge_initialized),charge_baseline=encoded(charge_baseline)if charge_baseline is not None else None))
    driver=NativeFieldDriver(plan,data,directory)
    def stopped():
        return service.stopped() and (stop_between_rounds or not flow.mutation_started)
    flow=EventCombatFlow(service.api,plan,driver,stopped=stopped,before_mutation=service.begin)
    result=flow.run(postcheck)
    result['terminal']=driver.action.get('state',{})
    result['defeated_chars']=[u['char']for u in result['terminal'].get('teams',{}).get('red',{}).get('units',[])if u.get('hp',1)<=0]
    if plan.mode in EXPLORATION_MODES:
        from battle_engine.permanent import confirmed_deaths
        result['defeated_chars']=confirmed_deaths(driver.action.get('death_events'))
    result['field_plan']=plan.__dict__
    return service.verified('field_battle',service.export(result),list(result['postcheck']['checks']))


def permanent_panel(service):
    states={};errors=[]
    for route in READS:
        try:states[route]=service.read(route)
        except (WorkflowFailure,ValueError,KeyError) as exc:errors.append(dict(route=route,reason=str(exc)))
    result=dict(states=service.export(states),errors=errors,
        fingerprints={n:signature(v)for n,v in states.items()},free_only=True)
    roster={}
    for route in ('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo'):
        try:
            roster[route]=service.read(route)
            result['states'][route]=service.export(roster[route])
            result['fingerprints'][route]=signature(roster[route])
        except (WorkflowFailure,ValueError,KeyError) as exc:errors.append(dict(route=route,reason=str(exc)))
    if all(n in roster for n in ('CharInfo','CostumeInfo','EquipInfo')):
        from assistant_loadouts import loadout_options
        from assistant_metadata import equipment_details
        result['loadout_options']=loadout_options(service,roster['EquipInfo'],roster['CharInfo'])
        inventory={key:service.export(roster[route]).get(field,[])for key,route,field in (
            ('characters','CharInfo','char_info'),('costumes','CostumeInfo','costume_info'),('equipment','EquipInfo','equip_info'))}
        for record,value in zip(roster['CharInfo'].char_info,inventory['characters']):
            row=service.tables.rows('CharTable').get(record.id)
            value.update(unique_character_id=row.uniqueCharId if row else None,
                permanent_eligible=permanent_character(row,record),
                fingerprint=signature(record))
        for record,value in zip(roster['CostumeInfo'].costume_info,inventory['costumes']):
            row=service.tables.rows('CostumeTable').get(record.id)
            value.update(unique_character_id=row.useUniqueCharId if row else None,fingerprint=signature(record))
        for record,value in zip(roster['EquipInfo'].equip_info,inventory['equipment']):
            value['_equipment']=equipment_details(record,service.catalog)
        result['inventory']=inventory
        result['connect_options']=[dict(id=r.id,unique_character_id=service.tables.get('CostumeTable',r.id).useUniqueCharId,
            _name=service.catalog.lookup('costume',r.id))for r in roster['CostumeInfo'].costume_info
            if service.tables.get('CostumeTable',r.id).connectedCostumeDesignId]
    if 'EvilCastleRogueLikeInfo'in states:
        rl=states['EvilCastleRogueLikeInfo']
        result['roguelike_inventory']=dict(characters=service.export(list(rl.char_info)),
            costumes=service.export(list(rl.costume_info)),relics=service.export(list(rl.relic_info)),
            fingerprints={str(r.inven_index):signature(r)for r in rl.char_info})
    try:
        costs=service.read('ChargeCostInfo',element_type=[COLOSSEUM_FREE,ROGUELIKE_FREE])
        result['free_colosseum']=paid_balance(costs,COLOSSEUM_FREE)
        result['free_roguelike']=paid_balance(costs,ROGUELIKE_FREE)
    except (WorkflowFailure,ValueError):pass
    try:validate_field_host();result['field_engine_ready']=True
    except WorkflowPrecondition as exc:result.update(field_engine_ready=False,field_engine_reason=str(exc))
    for key,module,validator in(('roguelike','battle_engine.roguelike','validate_roguelike_host'),('totalwar','battle_engine.totalwar','validate_totalwar_host')):
        import importlib
        try:getattr(importlib.import_module(module),validator)();result[key+'_engine_ready']=True
        except WorkflowPrecondition as exc:result[key+'_engine_ready']=False;result[key+'_engine_reason']=str(exc)
    if 'TotalWarInfo'in states:
        total=sum(r.value for r in states['TotalWarInfo'].score_info)
        thresholds=[]
        for row in service.tables.rows('TotalWarRewardTable').values():
            thresholds.append(service.export(row))
        result['totalwar']=dict(score=str(total),top_percent=states['TotalWarInfo'].top_percent,reward_tiers=thresholds)
        if 'TotalWarDeckInfo'in states and 'CostumeInfo'in roster:
            from permanent_combat_rules import totalwar_roster_counts
            result['totalwar']['roster']=totalwar_roster_counts(states['TotalWarDeckInfo'],roster['CostumeInfo'])
    result['castles']=[dict(id=p.id,pack_type=p.packType)for p in service.tables.rows('PackTable').values()if p.packType==4]
    for pack in result['castles']:
        key='EvilCastleInfo:'+str(pack['id'])
        try:result['states'][key]=service.export(service.read('EvilCastleInfo',pack_id=pack['id']))
        except (WorkflowFailure,ValueError,KeyError) as exc:result['errors'].append(dict(route=key,reason=str(exc)))
    result['castle_stages']=[dict(id=r.id)for r in service.tables.rows('EvilCastleTable').values()]
    result['towers']=[dict(mode=mode,stages=[dict(id=r.id,deck=r.battleDeckId,power=r.battlePower)for r in service.tables.rows(table).values()])
        for mode,table in ((16,'EvilCastleGreedTowerTable'),(19,'EvilCastleRageTowerTable'),(20,'EvilCastleEnvyTowerTable'))]
    result['bless_options']=[]
    if 'ColosseumUserInfo'in states:
        try:
            season=states['ColosseumUserInfo'].season
            rules=colosseum_season_rules(service.tables,season)
            result['colosseum_rules']=rules
            result['bless_limits']=rules['bless_limits']
            result['bless_options']=colosseum_bless_options(service.tables,service.catalog,season)
            if 'PopularCostumeInfo'in states:
                costs=colosseum_costs(service.tables,states['PopularCostumeInfo'])
                result['colosseum_rules']['cost_default']=costs['default']
                result['colosseum_rules']['cost_by_costume_id']={str(k):v for k,v in costs['by_costume_id'].items()}
        except WorkflowPrecondition as exc:result['errors'].append(dict(route='ColosseumRules',reason=str(exc)))
    return result


def run_permanent(service,name,value):
    if name in ('totalwar_team','totalwar_equipment','colosseum_team','colosseum_bless','roguelike_team'):
        return _configuration(service,name,value)
    if name=='colosseum_battle':return run_colosseum(service,value)
    if name=='roguelike_battle':return run_roguelike_battle(service,value)
    if name=='totalwar_battle':return run_totalwar(service,value)
    if name.startswith('roguelike_'):return _roguelike(service,name,value)
    if name=='colosseum_reward':
        before=service.read('ColosseumUserInfo')
        if not before.is_season_reward:raise WorkflowPrecondition('当前没有可领取的黄金竞技场赛季奖励。')
        ledger=ModeLedger(service,name);ledger.context_file(dict(parameters=value));response=ledger.send('ColosseumSeasonReward')
        after=service.read('ColosseumUserInfo');checks=dict(reward_cleared=not after.is_season_reward)
        _check(checks,'Golden arena season reward')
        return service.verified(name,service.export(response),list(checks))
    if name in ('castle_battle','castle_reward','tower_battle'):return _castle(service,name,value)
    raise WorkflowPrecondition('未知常驻战斗操作。')


def _roguelike_costume_matches(received,current,previous=None):
    """Compare every costume value except a snapshot-only acquisition time.

    06007E3E/06007E69 upsert the received row; 06007E38 rebuilds full Info.
    TimeValue is acquisition/sort metadata (060114D0), omitted by SelectReward
    even when Info supplies it.  Do not turn other proto3 defaults into wildcards.
    """
    if current is None or received.inven_index<=0:return False
    if received.time_value==0 and current.time_value>0:
        if previous is not None and previous.time_value>0 and previous.time_value!=current.time_value:return False
        current=clone(current);current.ClearField('time_value')
    return signature(current)==signature(received)


def _roguelike_character_matches(received,current,previous=None):
    """Match BattleEnd rows with only the observed no-expiry representation.

    06019303 -> 06007E5E replaces, rather than merges, the Rogue row. Client
    expiry checks (060192CC/0600BD97) only use positive values. Full Info can
    retain -32400000 where End omits ExpiryTime; require the same sentinel in
    both surrounding snapshots and compare every other byte, including unknown
    protobuf fields. This is receipt comparison only, never a message update.
    """
    if current is None or received.inven_index<=0:return False
    if received.expiry_time==0 and current.expiry_time==-32400000:
        if (previous is None or previous.expiry_time!=-32400000
                or previous.inven_index!=received.inven_index
                or previous.id!=received.id):return False
        current=clone(current);current.ClearField('expiry_time')
    return signature(current)==signature(received)


def _shared_receipt_checks(receipt,after,before=None):
    checks={}
    for field,value in receipt.ListFields():
        aliases={'evile_castle_rogue_like_state_info':'state_info','evile_castle_rogue_like_choice_info':'choice_info',
            'evile_castle_rogue_like_re_roll':'re_roll','evile_castle_rogue_like_deck_info':'deck_info'}
        name=aliases.get(field.name,field.name)
        if name not in after.DESCRIPTOR.fields_by_name or name=='rogue_like_gold':continue
        current=getattr(after,name);target=after.DESCRIPTOR.fields_by_name[name]
        if name in('char_info','costume_info','relic_info')and target.is_repeated:
            received=list(value)if field.is_repeated else[value]
            index={r.inven_index:r for r in current}
            unique=len(index)==len(current) and len({r.inven_index for r in received})==len(received)
            if name=='costume_info':
                previous={r.inven_index:r for r in before.costume_info} if before is not None else {}
                checks['receipt_'+name]=unique and all(_roguelike_costume_matches(r,index.get(r.inven_index),previous.get(r.inven_index))for r in received)
            elif name=='char_info' and isinstance(receipt,pb.BattleEndResponse):
                previous_rows=list(before.char_info) if before is not None else []
                previous={r.inven_index:r for r in previous_rows}
                checks['receipt_'+name]=(unique and len(previous)==len(previous_rows)
                    and all(_roguelike_character_matches(r,index.get(r.inven_index),previous.get(r.inven_index))for r in received))
            else:checks['receipt_'+name]=unique and all(r.inven_index in index and signature(index[r.inven_index])==signature(r)for r in received)
        else:checks['receipt_'+name]=signature(current)==signature(value)
    if 'clear_floor'in receipt.DESCRIPTOR.fields_by_name and receipt.clear_floor>0 and receipt.HasField('clear_room_info'):
        floor=next((r for r in after.floor_info if r.number==receipt.clear_floor),None)
        checks['receipt_clear_room']=floor is not None and any(signature(r)==signature(receipt.clear_room_info)for r in floor.room_info)
    return checks


def roguelike_receipt_checks(before,receipt,after):
    checks=_shared_receipt_checks(receipt,after,before)
    checks['season_preserved']=before.season==after.season
    fields=receipt.DESCRIPTOR.fields_by_name
    delta=getattr(receipt,'rogue_like_gold',0)+getattr(receipt,'used_gold',0)
    if 'event_reward_info'in fields and receipt.HasField('event_reward_info'):
        event=receipt.event_reward_info;delta+=event.rogue_like_gold
        nested=_shared_receipt_checks(event,after,before)
        checks.update({'event_'+k:v for k,v in nested.items()})
        relics={r.inven_index:signature(r)for r in after.relic_info}
        checks['event_added_relics']=all(relics.get(r.inven_index)==signature(r)for r in event.add_relic_info)
        checks['event_removed_relics']=all(r.inven_index not in relics for r in event.remove_relic_info)
    checks['gold']=after.rogue_like_gold==before.rogue_like_gold+delta
    score_name=next((n for n in('score_info','evil_castle_rogue_like_score_info')if n in fields and receipt.HasField(n)),None)
    if score_name:
        score=getattr(receipt,score_name)
        checks.update(obsidian=after.obsidian==before.obsidian+score.obsidian,max_try_level=after.max_try_level==score.max_try_level,
            max_reward_level=after.max_reward_level==score.max_reward_level,highest_crystal_damage=after.highest_crystal_damage==max(before.highest_crystal_damage,score.crystal_damage))
    return checks


def roguelike_source_default_deck(tables,before,receipt):
    """13436 -> 7E8D -> 7E8A, before the next full Info query.

    Both random and wildcard callbacks save the default party when the last
    choice has closed on floor one.  Costume ownership is not character
    uniqueness: choosing a second outfit can leave fewer than five units.
    """
    if (not isinstance(before,pb.EvilCastleRogueLikeInfoResponse)
            or not isinstance(receipt,pb.EvilCastleRogueLikeSelectRewardResponse)):
        raise ValueError('Exact RogueLike choice state and receipt required')
    if (receipt.HasField('choice_info') or not receipt.HasField('state_info')
            or receipt.state_info.floor!=1):
        return None
    # 7E3E upserts the returned temporary characters/relic before invoking
    # the UI callback. Python dictionaries retain that same insertion order.
    characters={row.inven_index:row for row in before.char_info}
    for row in receipt.char_info:characters[row.inven_index]=row
    if not characters or any(index<=0 or row.id<=0 for index,row in characters.items()):
        raise WorkflowFailure('救赎之塔最终选择回执缺少本轮临时角色。',reconciliation_required=True)
    relics={row.inven_index:row for row in before.relic_info}
    if receipt.HasField('relic_info'):
        relics[receipt.relic_info.inven_index]=receipt.relic_info
    reduction=0.0
    for relic in relics.values():
        row=tables.get('RLRelicTable',relic.id)
        for ident in row.relicBuff:
            buff=tables.get('RLBuffTable',ident)
            if buff.effectType==9:reduction+=buff.effectValue
    # 01040 is exactly five; 7E8C truncates the summed double, then clamps.
    maximum=max(1,5-int(reduction))
    return [pb.DeckDBInfo(char_inven_index=row.inven_index,position=i,sequence=i+1)
        for i,row in enumerate(list(characters.values())[:maximum])]


def run_roguelike_battle(service,value):
    from battle_engine.roguelike import RoguePlan,NativeRogueDriver,runtime_input
    from routine_design import PackDesign
    if value:raise WorkflowPrecondition('救赎之塔战斗使用服务器当前房间，不接受自定怪物或结果。')
    charge_initialized=initialize_battle_charge_costs(service.read)
    before=service.read('EvilCastleRogueLikeInfo')
    if before.state_info.state not in(3,9):raise WorkflowPrecondition('当前救赎之塔房间没有待完成的战斗。')
    if before.state_info.state==9:
        default=next(iter(service.tables.rows('RLDefaultTable').values()))
        room=service.tables.get('RLRoomTable',(default.crystalRoomGroupId,default.crystalRoomId));mode=27
    else:
        floor=next((r for r in before.floor_info if r.number==before.state_info.floor),None)
        selected=next((r for r in floor.room_info if r.number==before.state_info.room),None)if floor else None
        if selected is None or selected.is_clear:raise WorkflowPrecondition('本轮救赎之塔当前房间证据不完整。')
        room=service.tables.get('RLRoomTable',(selected.group_id,selected.id));mode=21
    if room.battleDeckId<=0:raise WorkflowPrecondition('当前房间不含战斗配置。')
    plan=RoguePlan(mode,room.battleDeckId,stage_index=before.state_info.floor)
    pack_context=_field_pack_context(service,plan.pack_id)
    deck=PackDesign(service.tables,plan.pack_id).rows('BattleDeckTable').get(plan.battle_deck)
    if deck is None:raise WorkflowPrecondition('当前救赎之塔卡带未找到房间战斗配置。')
    messages={name:service.read(name)for name in('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo')}
    data=runtime_input(service.tables,plan,deck,before,messages)
    directory=Path(service.api.client.directory)
    ledger=ModeLedger(service,'roguelike_battle');ledger.context_file(dict(parameters=value));ledger.observe('roguelike-before',before)
    _save_once(directory/'permanent-field-context.private.json',dict(plan=plan.__dict__,native_input_sha256=signature(data),
        context=dict(getattr(service.api.client,'state_context',{})or{}),before=encoded(before),pack_context=pack_context,
        charge_initialized=encoded(charge_initialized)))
    driver=NativeRogueDriver(plan,data,directory)
    def postcheck(ended):
        after=service.read('EvilCastleRogueLikeInfo');checks=roguelike_receipt_checks(before,ended,after)
        checks['battle_state_received']=ended.HasField('evile_castle_rogue_like_state_info')
        return dict(verified=all(checks.values()),checks=checks,progress=service.export(after))
    flow=EventCombatFlow(service.api,plan,driver,stopped=service.stopped,before_mutation=service.begin)
    result=flow.run(postcheck);result.update(field_plan=plan.__dict__,terminal=driver.action.get('state',{}))
    return service.verified('roguelike_battle',service.export(result),list(result['postcheck']['checks']))


def _roguelike(service,name,value):
    # Only new runs/sweeps enter gameplay here. Choices within an existing
    # run retain their original callback order and never reinitialize clocks.
    charge_initialized=initialize_battle_charge_costs(service.read)if name in('roguelike_enter','roguelike_quick')else None
    before=service.read('EvilCastleRogueLikeInfo')
    state=before.state_info.state
    params=dict(value)
    routes={'roguelike_enter':'Enter','roguelike_room':'RoomEnter','roguelike_select':'SelectReward',
        'roguelike_event':'EventSelect','roguelike_choice':'EventChoice','roguelike_shop':'ShopBuy',
        'roguelike_exit_shop':'ShopExit','roguelike_reroll':'RewardReRoll','roguelike_quick':'QuickBattle',
        'roguelike_reward':'SeasonReward'}
    if name not in routes:raise WorkflowPrecondition('未注册的救赎之塔动作。')
    free_before=None
    default=next(iter(service.tables.rows('RLDefaultTable').values()))
    if name in ('roguelike_enter','roguelike_quick'):
        if state!=0 or before.state_info.floor or before.state_info.room:raise WorkflowPrecondition('本轮救赎之塔尚未完成，请继续当前轮。')
        level=service.tables.get('RLLevelTable',value['level'])
        if value['level']>max(1,before.max_try_level):raise WorkflowPrecondition('所选救赎之塔难度尚未解锁。')
        if name=='roguelike_quick' and level.quickBattleScore<=0:
            raise WorkflowPrecondition('所选难度当前没有设计表扫荡分数。')
        free_before=paid_balance(service.read('ChargeCostInfo',element_type=[ROGUELIKE_FREE]),ROGUELIKE_FREE)
        cost=default.roguelikeApCount*value.get('clear_count',1)
        if cost<1 or free_before<cost:raise WorkflowPrecondition('免费救赎之塔次数不足；不会使用付费次数。')
    elif name=='roguelike_room':
        if state!=0 or before.level<=0:raise WorkflowPrecondition('当前还有奖励、事件、商店或战斗待完成，不能选下一房间。')
        # Floor numbers and room numbers are server identifiers, not list offsets.
        floor=next((f for f in before.floor_info if f.number==before.state_info.floor),None)
        room=next((r for r in floor.room_info if r.number==value['room_number']),None)if floor else None
        if room is None or room.is_clear:raise WorkflowPrecondition('所选房间不在当前楼层或已经清除。')
        service.tables.get('RLRoomTable',(room.group_id,room.id))
    elif name=='roguelike_select':
        if state not in (1,2,8):raise WorkflowPrecondition('当前不处于救赎之塔奖励选择阶段。')
        if value['type']!=before.choice_info.type:raise WorkflowPrecondition('奖励类型已变化，请重新同步。')
        if before.choice_info.id and value['id'] not in before.choice_info.id:
            raise WorkflowPrecondition('所选奖励不在服务器当前候选中。')
        if state==8 and value['type']==1 and any(row.id==value['id']for row in before.costume_info):
            raise WorkflowPrecondition('本轮已持有这件服装，请选择另一件服装。')
    elif name=='roguelike_choice':
        # 060133A3 sends EventChoice(EcrlcRelic=2, owned RelicDBInfo.Id)
        # in SelectChangeRelic/SelectRemoveRelic, not SelectReward.
        if state not in(6,7):raise WorkflowPrecondition('当前不处于事件更换／移除遗物阶段。')
        if value['type']!=2 or not any(r.id==value['id']for r in before.relic_info):
            raise WorkflowPrecondition('请选择本轮持有的目标遗物。')
    elif name=='roguelike_event':
        if state!=5:raise WorkflowPrecondition('当前不处于救赎之塔事件阶段。')
        event=service.tables.get('RLEventTable',(before.event_info.group_id,before.event_info.id))
        if value['choice_id']not in range(1,len(event.choiceType)+1):
            raise WorkflowPrecondition('事件选项必须来自当前事件。')
    elif name=='roguelike_shop':
        if state!=4:raise WorkflowPrecondition('当前不在救赎之塔商店。')
        selected=next((r for r in before.shop_info.item_info if(r.type,r.id)==(value['type'],value['id'])),None)
        if selected is None or selected.sold_out or selected.price<0:raise WorkflowPrecondition('商品已售出或不在本轮商店。')
        if before.rogue_like_gold<selected.price:raise WorkflowPrecondition('本轮救赎之塔金币不足。')
    elif name=='roguelike_exit_shop':
        if state!=4:raise WorkflowPrecondition('当前不在救赎之塔商店。')
    elif name=='roguelike_reroll':
        if state not in(1,2,8) or before.re_roll<=0:raise WorkflowPrecondition('当前没有可重掷的候选或剩余重掷次数。')
    elif name=='roguelike_reward':
        if not before.season_reward:raise WorkflowPrecondition('当前没有待领取的救赎之塔赛季奖励。')
    ledger=ModeLedger(service,name);ledger.context_file(dict(parameters=value));ledger.observe('roguelike-before',before)
    if charge_initialized is not None:ledger.observe('roguelike-charge-initialized',charge_initialized)
    result=ledger.send('EvilCastleRogueLike'+routes[name],**params)
    default_deck=None
    if name=='roguelike_select':
        default_deck=roguelike_source_default_deck(service.tables,before,result)
        if default_deck is not None:
            saved=ledger.send('EvilCastleRogueLikeDeckSave',deck_info=default_deck)
            _check(dict(source_default_deck_receipt=roguelike_deck_equal(default_deck,saved.deck_info)),
                'RogueLike source default party')
    after=service.read('EvilCastleRogueLikeInfo')
    ledger.observe('roguelike-after',after)
    checks=roguelike_receipt_checks(before,result,after)
    if default_deck is not None:
        checks['source_default_deck']=roguelike_deck_equal(default_deck,after.deck_info)
    if name=='roguelike_quick':
        free_after=paid_balance(service.read('ChargeCostInfo',element_type=[ROGUELIKE_FREE]),ROGUELIKE_FREE)
        checks.update(free_payment=free_after==free_before-default.roguelikeApCount*value['clear_count'],
            obsidian=after.obsidian==before.obsidian+result.score_info.obsidian)
    elif name=='roguelike_enter':
        free_after=paid_balance(service.read('ChargeCostInfo',element_type=[ROGUELIKE_FREE]),ROGUELIKE_FREE)
        checks.update(free_payment=free_after==free_before-default.roguelikeApCount,level=after.level==value['level'])
    elif name=='roguelike_shop':
        item=next((r for r in after.shop_info.item_info if(r.type,r.id)==(selected.type,selected.id)),None)
        checks.update(gold=after.rogue_like_gold==before.rogue_like_gold-selected.price,
            purchased=item is not None and bool(item.sold_out))
    elif name=='roguelike_exit_shop':checks['exited_shop']=after.state_info.state!=4
    elif name=='roguelike_reroll':checks['reroll_spent']=after.re_roll==before.re_roll-1
    elif name=='roguelike_reward':checks['reward_cleared']=not after.season_reward
    elif name=='roguelike_room':checks['room_selected']=after.state_info.room==value['room_number']
    else:checks['state_progressed']=signature(before)!=signature(after)
    _check(checks,'RogueLike current-run state')
    return service.verified(name,service.export(dict(response=result,after=after,
        pending_battle=after.state_info.state in(3,9))),list(checks))


def _castle_season_gate(service):
    """Fresh content-2 ScheduleSeason proof for original EvilCastleUI 0600EBAC."""
    schedules=service.read('ScheduleInfo')
    clock=service.read('ServerNowTime')
    if not isinstance(schedules,pb.ScheduleInfoResponse) or not isinstance(clock,pb.ServerNowTimeResponse):
        raise WorkflowPrecondition('傲慢之塔缺少有效的服务器赛季与时间，未进入楼层。')
    rows=[r for r in schedules.schedule_info if r.content_id==2]
    if len(rows)!=1 or not rows[0].HasField('current_season'):
        raise WorkflowPrecondition('傲慢之塔当前赛季配置缺失或不唯一，未进入楼层。')
    current=rows[0].current_season
    # Original 0601AA66/0601AA69: epoch + one day is ComingSoon;
    # a current season is open at start <= Now < end.  The next-season
    # branch asks the server to refresh, so never promote stale next data.
    if current.season<0 or current.start_time<=86400000 or current.end_time<=current.start_time or clock.server_time<=0:
        raise WorkflowPrecondition('傲慢之塔当前赛季或服务器时间无效，未进入楼层。')
    if not current.start_time<=clock.server_time<current.end_time:
        raise WorkflowPrecondition('傲慢之塔当前未处于开放赛季，未进入楼层。')
    return schedules,clock


def _castle(service,name,value):
    if not arena_idle(service.read('BattleVerifyState')):
        raise WorkflowPrecondition('服务器仍有进行中的原战斗，请先核对。')
    if name=='tower_battle':
        mapping={16:(4,'EvilCastleGreedTowerTable'),19:(4,'EvilCastleRageTowerTable'),20:(4,'EvilCastleEnvyTowerTable')}
        if value['mode'] not in mapping:raise WorkflowPrecondition('塔的战斗模式无效。')
        pack_type,table=mapping[value['mode']]
        packs=[p for p in service.tables.rows('PackTable').values()if p.packType==pack_type]
        if len(packs)!=1:raise WorkflowPrecondition('当前塔的卡带配置不唯一。')
        row=service.tables.get(table,value['stage_index'])
        before=service.read('EvilCastleTowerInfo')
        completed={r.id for r in before.info if r.battle_mode==value['mode']}
        if row.id>1 and row.id-1 not in completed:raise WorkflowPrecondition('请先通关本塔前一层。')
        # Original 0600EBAC uses 06007220: stageMagicId, never monsterId.
        plan=FieldPlan(value['mode'],row.battleDeckId,packs[0].id,0,0,row.id)
        def postcheck(ended):
            after=service.read('EvilCastleTowerInfo')
            checks=dict(progress=ended.battle_result!=1 or any(r.id==row.id and r.battle_mode==plan.mode for r in after.info),
                previous_preserved={(r.battle_mode,r.id)for r in before.info}<={(r.battle_mode,r.id)for r in after.info})
            return dict(verified=all(checks.values()),checks=checks,progress=service.export(after))
        return run_field_battle(service,plan,postcheck)
    pack=service.tables.get('PackTable',value['pack_id'])
    if pack.packType!=4:raise WorkflowPrecondition('所选卡带不是当前恶魔城。')
    row=service.tables.get('EvilCastleTable',value['stage_index'])
    before=service.read('EvilCastleInfo',pack_id=pack.id)
    current=next((r for r in before.evil_castle_info if r.stage_index==row.id),None)
    if name=='castle_battle'and row.id>1 and not any(r.stage_index==row.id-1 and r.point>0 for r in before.evil_castle_info):
        raise WorkflowPrecondition('请先完成傲慢之塔前一层。')
    season_proof=_castle_season_gate(service) if name=='castle_battle' else None
    ledger=ModeLedger(service,name);ledger.context_file(dict(parameters=value));ledger.observe('castle-before',before)
    if name=='castle_reward':
        if current is None or current.point<=0 or current.is_rewarded:
            raise WorkflowPrecondition('所选恶魔城楼层尚未达标或奖励已领取。')
        response=ledger.send('EvilCastleStageClearReward',pack_id=pack.id,stage_index=row.id)
        after=service.read('EvilCastleInfo',pack_id=pack.id)
        checks=dict(rewarded=any(r.stage_index==row.id and r.is_rewarded for r in after.evil_castle_info))
        _check(checks,'EvilCastle floor reward')
        return service.verified(name,service.export(response),list(checks))
    if season_proof is not None:
        ledger.observe('castle-schedules',season_proof[0]);ledger.observe('castle-server-time',season_proof[1])
    validate_field_host()
    _field_pack_context(service,pack.id)
    entered=ledger.send('EvilCastleEnter',pack_id=pack.id,stage_index=row.id,is_retry=False)
    if not entered.monster_info:raise WorkflowFailure('EvilCastle enter returned no current encounters',reconciliation_required=True)
    return continue_castle(service,ledger,pack,row,before,entered)


def castle_battle_postcheck(service,plan,before,ended,*,characters=None):
    """1912A keeps ordinary encounter points in-run; only the boss saves a floor.

    Mode 7 is explicitly IsMaxHpMode (006B9 -> 006A4). Its End character
    list is not applied to the owned roster, nor carried into the next fight.
    Bind a fresh owned snapshot to the exact prebattle input instead of
    mistaking 078C's level-one display summaries for persisted characters.
    """
    progress=service.read('EvilCastleInfo',pack_id=plan.pack_id)
    row=service.tables.get('EvilCastleTable',plan.stage_index)
    expected=list(row.monsterId)+[row.bossId]
    boss=plan.monster_id==row.bossId
    receipt=ended.evil_castle_info
    checks=dict(encounter_identity=plan.mode==7 and row.id==plan.stage_index and plan.monster_id in expected
            and len(set(expected))==len(expected)and all(i>0 for i in expected),
        settled_result=ended.battle_result in(1,2),
        season=progress.season==before.season,
        stage_receipt=ended.HasField('evil_castle_info')and receipt.point>=0
            and receipt.stage_index in((plan.stage_index,)if boss and ended.battle_result==1 else(0,plan.stage_index)),
        previous_preserved=all(any(n.stage_index==old.stage_index and n.season_highest_point>=old.season_highest_point for n in progress.evil_castle_info)for old in before.evil_castle_info))
    if boss and ended.battle_result==1:
        checks['boss_progress']=receipt.point>0 and any(r.stage_index==plan.stage_index
            and r.point>=receipt.point and r.season_highest_point>=max(receipt.point,receipt.season_highest_point)
            for r in progress.evil_castle_info)
    else:
        # Ordinary wins do not call 715B. A missing target MonsterDBInfo is
        # normal: 1912A removes the defeated field object locally and upserts
        # only rows actually supplied by the receipt. The source does not
        # query MonsterInfo(0); recorded PackInGameInfo has no castle run rows.
        checks['floor_not_falsely_committed']=all(any(r.stage_index==old.stage_index
            and r.point==old.point for r in progress.evil_castle_info)for old in before.evil_castle_info)
    keys=[(r.group_id,r.monster_id)for r in ended.monster_info]
    checks['receipt_monsters_unique']=len(keys)==len(set(keys))and all(g>=0 and m>0 for g,m in keys)
    current=service.read('CharInfo')
    original={r.inven_index:signature(r)for r in characters.char_info}if isinstance(characters,pb.CharInfoResponse)else{}
    observed={r.inven_index:signature(r)for r in current.char_info}
    checks['max_hp_party_unchanged']=bool(original)and len(original)==len(characters.char_info)and len(observed)==len(current.char_info)and original==observed
    checks['battle_idle']=arena_idle(service.read('BattleVerifyState'))
    return dict(verified=all(checks.values()),checks=checks,progress=service.export(progress))


def continue_castle(service,ledger,pack,row,before,entered,*,completed=()):
    """Original floor encounters then boss, using mode 7's own max-HP party."""
    from arena_batch import arena_match_scope
    from assistant_event_combat import normal_team
    from routine_design import PackDesign
    expected=list(row.monsterId)+[row.bossId]
    if len(set(expected))!=len(expected)or any(i<=0 for i in expected):raise WorkflowFailure('EvilCastle floor encounter design invalid',reconciliation_required=True)
    records={r.monster_id:clone(r)for r in entered.monster_info if r.monster_id in expected}
    if len(records)!=len(expected):raise WorkflowFailure('EvilCastle current floor encounters incomplete',reconciliation_required=True)
    definitions=PackDesign(service.tables,pack.id).rows('FieldMonsterTable')
    results=[]
    if len(completed)>len(expected):raise WorkflowFailure('EvilCastle completed encounter count exceeds this floor',reconciliation_required=True)
    for index,proof in enumerate(completed):
        plan=proof['field_plan'];ended=proof['end_response']
        if plan['monster_id']!=expected[index]or plan['stage_index']!=row.id or plan['pack_id']!=pack.id:
            raise WorkflowFailure('EvilCastle completed child identity mismatch',reconciliation_required=True)
        records.update({r.monster_id:clone(r)for r in ended.monster_info if r.monster_id in expected})
        results.append(dict(restored=True,battle_result=ended.battle_result))
        if ended.battle_result!=1:
            return service.verified('castle_battle',service.export(dict(battles=results,stage_index=row.id,stage_cleared=False,defeated=True)),['original_defeat_settled'])
    for index,ident in enumerate(expected[len(completed):],len(completed)+1):
        if _stopped(service):raise WorkflowFailure('EvilCastle paused between original floor encounters',reconciliation_required=True)
        monster=records[ident];definition=definitions.get(ident)
        if definition is None or monster.battle_deck not in definition.battleDeckId:
            raise WorkflowFailure('EvilCastle current monster/deck differs from physical pack',reconciliation_required=True)
        with arena_match_scope(service.api,index,prefix='event-battle',directory_root=ledger.directory):
            plan=FieldPlan(7,monster.battle_deck,pack.id,monster.group_id,monster.monster_id,row.id)
            messages={n:service.read(n)for n in ('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo')}
            deck=pb.DeckInfoResponse(deck_info=entered.deck_info) if entered.deck_info else service.read('DeckInfo')
            teams=normal_team(service.tables,deck,messages['CharInfo'],messages['CostumeInfo'])
            result=run_field_battle(service,plan,lambda ended:castle_battle_postcheck(service,plan,before,ended,characters=messages['CharInfo']),messages=messages,teams=teams)
            child=Path(service.api.client.directory)
            ended=pb.BattleEndResponse.FromString((child/'combat-received-end.private.pb').read_bytes())
            results.append(result)
            records.update({r.monster_id:clone(r)for r in ended.monster_info if r.monster_id in expected})
            if ended.battle_result!=1:break
        # 716D/716F are unused request builders (zero source IL callers).
        # 1912A advances each actual encounter directly; no Ping transition.
    after=service.read('EvilCastleInfo',pack_id=pack.id)
    stage=next((r for r in after.evil_castle_info if r.stage_index==row.id),None)
    cleared=len(results)==len(expected)and ended.battle_result==1
    checks=dict(season=before.season==after.season,boss_confirmed=not cleared or stage is not None and stage.point>0)
    _check(checks,'EvilCastle floor final progress')
    return service.verified('castle_battle',service.export(dict(battles=results,after=after,stage_index=row.id,stage_cleared=cleared)),list(checks))
