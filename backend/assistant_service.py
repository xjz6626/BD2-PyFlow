"""Structured, current-state WebUI adapters for the existing BD2 workflows.

No game request runs during construction, configuration, or preview. Mutations
are single-send, bounded, selected by the user and followed by current reads.
"""
from dataclasses import fields, is_dataclass
from datetime import datetime
import json
from pathlib import Path
import re
import time

from google.protobuf.message import Message
import protos_pb2 as pb
from account_inventory_module import AccountInventory, InventorySnapshot
from captured_api import ROUTES
from client_data import load_client_data
from assistant_metadata import equipment_details, adventure_details, checklist, event_mission_gate, pass_details
from gacha_module import available_free_pulls
from assistant_resources import hunt_currency, hunt_eligibility, hunt_plan, resource_cards, free_balances, PAIRS, cafeteria_gate, DISPATCH_BLOCKED
from assistant_state import observation
from assistant_gacha import gacha_transaction_busy
from assistant_daily import run_daily
from daily_resources import normalize_daily_parameters, DAILY_V2_DEFAULTS, STEP_ORDER, DAILY_EQUIPMENT_STEPS
from dispatch_rules import dispatch_options, dispatch_plan
from arena_batch import arena_options, arena_plan, arena_match_scope, write_batch_manifest
from game_workflows import (MailFlow, RewardFlow, EquipmentFlow, GrowthFlow,
    PvpFlow, WorkflowFailure, material_selection, require, require_mutation,
    observe_after)
from assistant_permanent_combat import OPERATIONS as PERMANENT_OPERATIONS
from battle_charge import initialize_battle_charge_costs


FREE_GACHA_INTERVAL = 2.0


# The UI owns this grouping, not the capture manifest. Every registered route
# belongs to one visible page, including modules without a high-level adapter.
FEATURES = [
    dict(id='routine', label='自动收菜', icon='bot', description='勾选任务，一次执行，逐步查看结果', modules=['mail','cafeteria']),
    dict(id='gacha', label='抽卡', icon='sparkles', description='当前卡池、免费单抽与指定抽卡券', modules=['gacha']),
    dict(id='growth', label='角色养成', icon='users', description='角色升级、服装潜能与突破进度', modules=['characters']),
    dict(id='equipment', label='装备工坊', icon='shield', description='装备库存、锁定、强化级别精炼、分解与制作', modules=['equipment','crafting']),
    dict(id='shops', label='常驻商店', icon='gift', description='按货币管理常驻兑换、限购、心愿单与货币预留', modules=[]),
    dict(id='dispatch', label='派遣', icon='compass', description='领取已完成派遣，选择天赋角色重新派遣', modules=[]),
    dict(id='adventure', label='狩猎、卡带与副本', icon='mountain', description='卡带剧情进度、狩猎与资源副本扫荡', modules=['dispatch','battle','map']),
    dict(id='rewards', label='任务与奖励', icon='gift', description='每日每周、通行证与登录奖励', modules=['missions','account','items']),
    dict(id='activities', label='活动中心', icon='sparkles', description='当期与兑换期活动、剧情、任务、奖励、商店与小游戏', modules=['events','minigames']),
    dict(id='arena', label='镜中之战（竞技场）', icon='swords', description='免费门票、倍率、段位进度与连续挑战', modules=['pvp']),
    dict(id='relationships', label='好感与约会', icon='heart', description='咨询、送礼、剧情与约会进度推进', modules=['dating']),
    dict(id='permanent', label='常驻周期挑战', icon='swords', description='黄金竞技场、末日之书、恶魔城与救赎之塔', modules=['raids']),
    dict(id='guild', label='公会', icon='flag', description='公会状态与周期奖励', modules=['guild']),
    dict(id='life', label='生活与收藏', icon='leaf', description='地图调查、钓鱼商店、生活世界、小屋与图鉴', modules=['fishing','housing','collection','life']),
    dict(id='system', label='账号与系统', icon='settings', description='公告、时间、版本和会话查询', modules=['session']),
]
FEATURE_IDS = {f['id'] for f in FEATURES}
QUERY_ROUTES = {
    'routine': ['CafeteriaInfo','DispatchInfo','TotalWarRewardState','MissionInfo','PassInfo','EventMissionInfo',
                'ChargeCostInfo','GachaInfo','HuntDispatchInfo','HuntingGroundInfoList','SkyWayInfo',
                'SkyWayScheduleInfo','ItemInfo','EventScheduleInfo','ServerNowTime','PackInfo','TodayQuestInfo'],
    'gacha': ['ServerNowTime','GachaInfo','ItemInfo','GachaLog'],
    'activities': [],
    'growth': ['CharInfo','CostumeInfo','ItemInfo','CharAwakeInfo'],
    'equipment': ['EquipInfo','CharInfo','CostumeInfo','ItemInfo'],
    'shops': ['CashShopInfo','CashShopPurchaseCountInfo','ItemInfo','ServerNowTime'],
    'dispatch': ['DispatchInfo','CharInfo','ServerNowTime'],
    'adventure': ['ChargeCostInfo','HuntDispatchInfo','HuntingGroundInfoList','SkyWayInfo','PackInfo','SkyWayScheduleInfo','ItemInfo','ServerNowTime'],
    'rewards': ['MissionInfo','PassInfo','EventMissionInfo','AttendanceInfo','EventScheduleInfo','ServerNowTime'],
    'arena': ['ChargeCostInfo','PvpBattleUserInfo','PvpBattleDeckInfo','PvpBattleHistory','BattleVerifyState','ScheduleInfo','ServerNowTime'],
    'guild': ['GuildInitInfo','TotalWarRewardState','EvilCastleDailyRewardState'],
    'life': ['FishingInfo','FishingTrapInfo','FishingItemInfo','ServerNowTime','MyRoomUserInfo'],
    'system': ['NoticeInfo','ServerNowTime'],
    'permanent': [],
}
OPERATIONS = {
    'panel': '刷新功能状态', 'routine': '执行选中收菜任务',
    'mail': '领取当前邮件附件', 'cafeteria': '领取餐厅收益与熟客奖励',
    'fishing_claim': '领取捕鱼装置累计收益',
    'daily_smelt': '精炼装备一次', 'daily_dismantle': '分解一件装备',
    'fishing_buy': '购买所选钓鱼商品', 'fishing_sell': '出售所选鱼',
    'fishing_rod_set': '装备所选鱼竿', 'fishing_skin_buy': '购买所选渔船外观',
    'fishing_skin_set': '使用所选渔船外观', 'life_world_choose': '选择生活世界',
    'event_board_play': '在活动棋盘上走一次',
    'inventory_use': '使用所选库存道具', 'costume_all_rounder': '购买并使用万能突破',
    'pack_story_clear': '交付当前卡带剧情阶段', 'pack_story_quick': '快速挑战卡带困难与超困难',
    'pack_jam_claim': '领取所选卡带事件奖励',
    'dispatch_claim': '领取已完成派遣', 'dispatch_start': '使用天赋重新派遣',
    'daily': '领取每日任务', 'weekly': '领取每周任务',
    'events': '领取当前活动任务', 'passes': '领取当前通行证奖励',
    'pass': '领取所选通行证', 'event': '领取所选活动任务组',
    'attendance': '领取登录奖励', 'totalwar': '领取末日之书每日奖励',
    'free_all': '领取当前免费单抽', 'pull': '执行所选抽卡',
    'hunt': '执行所选副本扫荡', 'grow': '使用所选材料升级角色',
    'char_heal': '给所选倒下角色补血',
    'nodes': '激活所选服装潜能', 'equip_lock': '设置装备锁定',
    'item_keep': '切换道具保护', 'smelt': '精炼所选装备（强化级别）',
    'dismantle': '分解所选装备', 'upgrade_break': '升级并分解所选装备',
    'equipment_salvage': '按仓库选择批量处理装备',
    'monster_equipment': '魔兽装备强化满级或回收',
    'target_crafting': '按达标件数连续打造 UR 装备',
    'shop_buy': '兑换所选常驻商品',
    'equip_main_option': '切换专武首条主属性',
    'equipment_economy': '按预算强化并分解所选装备',
    'version_check': '检查官方游戏版本与本地适配数据',
    'content_update': '一键更新活动与卡池（自动切换并重启）',
    'content_scan': '扫描并准备新版活动与卡池数据',
    'content_activate': '应用已校验数据并自动重启',
    'content_rollback': '回退上一份数据并自动重启',
    'arcade_play': '完成一局温泉连连看街机',
    'daily_arcade': '按任务需要玩温泉连连看街机',
    'growth_plan': '执行固定角色与服装养成计划',
    'inventory_loadout': '应用库存五槽配装计划',
    'crafting_plan': '按预算制作与递归炼金',
    'dispatch_manage': '按催化剂预算领取后重新派遣',
    'field_talent': '按预算使用当前地图天赋',
    'field_research': '前往并调查所选真实地图对象',
    'field_research_talent': '单次激活调查并紧接所选特殊调查点',
    'field_reward': '前往并开启所选地图宝箱',
    'equip_refine': '属性精炼并生成候选词条',
    'equip_refine_confirm': '确认属性精炼候选结果',
    'equip_refine_auto': '按目标和预算连续属性精炼',
    'equip_upgrade': '使用所选材料强化装备', 'equip_use': '给角色装备所选装备',
    'craft': '按所选配方制作',
    'arena': '完成一场竞技场战斗',
    'arena_batch': '按门票预算连续竞技场挑战',
    'daily_run': '一键执行每日清单', 'home':'前往自己的小屋',
    'daily_room_visit':'补齐拜访他人小屋任务', 'daily_room_like':'为他人小屋增加人气（按任务需要）',
    'daily_arcade_menu':'补齐浏览街机菜单任务', 'daily_explore':'完成当前公告板每周探索',
    'exploration_quest':'执行明确选择的一条探索链',
    'daily_hunt':'消耗免费米饭', 'daily_torch':'消耗免费火把',
    'daily_dating':'消耗约会次数', 'daily_friendship':'消耗好感度咨询次数',
    'daily_event_battle':'推进活动普通／困难，通关后扫荡',
    'daily_event_mini':'完成活动转盘／拼图／宾果并收尾奖励',
    'daily_event_rewards':'领取小游戏完成后的活动任务奖励',
    'relationship_claim':'领取已读约会聊天礼物',
    'statue':'领取女神像许愿奖励', 'tower':'领取傲慢之塔每日奖励',
    'event_story':'完成所选活动剧情并领取奖励', 'event_shop_buy':'兑换所选活动商品',
    'event_mini':'执行所选活动小游戏操作', 'gacha_history':'读取更早抽卡记录',
    'event_battle':'完成一场活动普通／挑战战斗', 'event_sweep':'扫荡所选活动关卡', 'monster_hunt':'完成一场魔兽狩猎',
}
OPERATIONS.update(PERMANENT_OPERATIONS)
ROUTINE_STEPS = [dict(id=k,label=OPERATIONS[k],default=k in ('mail','dispatch_claim','daily','weekly'))
    for k in ('mail','dispatch_claim','cafeteria','fishing_claim','statue','tower','daily','weekly','events','passes','attendance','totalwar','free_all')]
ROUTINE_IDS = {s['id'] for s in ROUTINE_STEPS}
DAILY_STEPS=list(STEP_ORDER)
DAILY_DEFAULTS=dict(steps=[s for s in DAILY_STEPS if s not in ('daily_dating','daily_friendship','relationship_claim','daily_room_like')],
                    hunt_group_id=2,hunt_id=1,rice_budget=40,fishing_auto_sell=False,**DAILY_V2_DEFAULTS)
MUTATIONS = set(OPERATIONS)-{'panel','gacha_history','version_check','content_update','content_scan','content_activate','content_rollback'}


class AssistantCondition(ValueError):
    """Safe, deliberately authored user-facing precondition failure."""
    def __init__(self, message, eligibility=None):
        super().__init__(message)
        self.eligibility = eligibility


class Stopped(Exception):
    pass


def integer(v, minimum=1, maximum=2**63-1):
    if type(v) is bool or not re.fullmatch(r'[0-9]+',str(v)) or not minimum<=int(v)<=maximum:
        raise AssistantCondition('请输入范围内的整数；库存索引请保留完整数字。')
    return int(v)


def normalize(name, params):
    limits = {
        'fishing_buy': {'group': (1, 2**31-1), 'id': (1, 2**31-1), 'count': (1, 100), 'price': (1, 2**53-1)},
        'fishing_rod_set': {'rod': (1, 2**63-1)},
        'fishing_skin_buy': {'skin_id': (1, 2**31-1), 'price': (1, 2**53-1)},
        'fishing_skin_set': {'skin_id': (1, 2**31-1)},
        'life_world_choose': {'world_id': (1, 2**31-1)},
        'event_board_play': {'uid': (1, 2**31-1), 'cost': (1, 2**31-1), 'cost_type': (1, 99), 'cost_id': (1, 2**31-1)},
        'inventory_use': {'index': (1, 2**63-1), 'count': (1, 100), 'choice': (0, 2**31-1), 'type': (8, 9), 'id': (1, 2**31-1)},
        'costume_all_rounder': {'index': (1, 2**63-1), 'group': (1, 2**31-1), 'id': (1, 2**31-1),
                                'price': (1, 2**53-1), 'reset': (1, 2**63-1), 'costume_id': (1, 2**31-1), 'level': (0, 4)},
        'pack_story_clear': {'pack_id': (1, 2**31-1), 'quest_id': (1, 2**31-1)},
        'pack_story_quick': {'pack_id': (1, 2**31-1)},
        'pack_jam_claim': {'pack_id': (1, 2**31-1)},
    }
    if name in limits:
        fields = limits[name]
        expected = {'expected'} if name == 'pack_story_clear' else set()
        if not isinstance(params, dict) or set(params) != set(fields) | expected:
            raise AssistantCondition('所选操作参数不完整。')
        normalized = {key: integer(params[key], *bounds) for key, bounds in fields.items()}
        if expected:
            fingerprint = params['expected']
            if not isinstance(fingerprint, str) or not re.fullmatch(r'[0-9a-f]{64}', fingerprint):
                raise AssistantCondition('请刷新当前卡带剧情状态。')
            normalized['expected'] = fingerprint
        return normalized
    if name == 'fishing_sell':
        if not isinstance(params, dict) or set(params) != {'ids'} or not isinstance(params['ids'], list) or not 1 <= len(params['ids']) <= 100:
            raise AssistantCondition('请选择 1–100 条鱼。')
        ids = [integer(i) for i in params['ids']]
        if len(set(ids)) != len(ids):
            raise AssistantCondition('出售选择含重复的鱼。')
        return dict(ids=ids)
    if name=='fishing_claim':
        if not isinstance(params,dict) or set(params) not in (set(),{'auto_sell'}) or (
                'auto_sell' in params and type(params['auto_sell']) is not bool):
            raise AssistantCondition('捕鱼领取仅接受是否自动出售的布尔设置。')
        return dict(params)
    if name=='panel' and isinstance(params,dict) and set(params)=={'feature','pack_id'} and params['feature']=='adventure':
        return dict(feature='adventure',pack_id=integer(params['pack_id'],1,2**31-1))
    if name=='exploration_quest':
        from assistant_exploration import normalize_quest
        try:return normalize_quest(params,integer)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    if name in ('field_talent','field_research','field_reward','field_research_talent'):
        from assistant_field_talents import normalize_field_talent,normalize_field_research,normalize_field_research_talent
        try:return (normalize_field_research_talent if name=='field_research_talent' else normalize_field_talent if name=='field_talent' else normalize_field_research)(params,integer)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    if name in PERMANENT_OPERATIONS:
        from permanent_combat_rules import normalize_permanent
        try:return normalize_permanent(name,params,integer)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    if name=='crafting_plan':
        from assistant_crafting_plan import normalize_crafting
        try:return normalize_crafting(params,integer)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    if name=='char_heal':
        if not isinstance(params,dict) or params.keys()!={'ids'} or not isinstance(params['ids'],list) or not 1<=len(params['ids'])<=100:
            raise AssistantCondition('请选择需要补血的角色。')
        ids=[integer(value) for value in params['ids']]
        if len(set(ids))!=len(ids):raise AssistantCondition('补血目标不能重复。')
        return dict(ids=ids)
    if name=='monster_equipment':
        from assistant_monster_equipment import normalize_monster_equipment
        try:return normalize_monster_equipment(params)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    if name=='target_crafting':
        from assistant_target_crafting import normalize_target_crafting
        try:return normalize_target_crafting(params,integer)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    if name=='dispatch_manage':
        from assistant_field_tasks import normalize as normalize_field
        try:return normalize_field(params,integer)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    if name in ('arcade_play','daily_arcade'):
        from assistant_arcade import normalize_arcade
        try:return normalize_arcade(params,integer)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    if name in ('growth_plan','inventory_loadout'):
        if name=='growth_plan':
            from assistant_growth_plan import normalize_growth as normalize_plan
        else:
            from assistant_loadouts import normalize_loadout as normalize_plan
        try:return normalize_plan(params,integer)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    if name=='equip_main_option':
        from assistant_main_option import normalize_main_option
        try:return normalize_main_option(params,integer)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    if name=='equipment_economy':
        from assistant_economy import normalize_economy
        try:return normalize_economy(params,integer)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    if name in ('content_update','content_scan','content_activate','content_rollback'):
        from content_adapter import normalize as normalize_content
        try:return normalize_content(name,params)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    if name=='version_check':
        if params!={}:raise AssistantCondition('版本检查不接受客户端提供的版本或下载地址。')
        return {}
    if name=='shop_buy':
        from assistant_shops import normalize_purchase
        try:return normalize_purchase(params,integer)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    if name=='smelt':
        from smelting_rules import normalize_smelt
        try:return normalize_smelt(params,integer)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    if name in ('equip_refine','equip_refine_confirm','equip_refine_auto'):
        from assistant_refinement import normalize_refinement
        try:return normalize_refinement(name,params,integer)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    if name=='equipment_salvage':
        from assistant_equipment import normalize_salvage
        try:return normalize_salvage(params,integer)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    if name=='daily_run':
        if not isinstance(params,dict):raise AssistantCondition('日常配置必须为参数对象。')
        numeric={'hunt_group_id':(1,2),'hunt_id':(1,10000),'rice_budget':(0,100000),
                 'torch_budget':(0,100000),'torch_group_id':(1,2),'torch_hunt_id':(0,10000),
                 'arena_ticket_budget':(0,100000),'arena_tickets':(1,40)}
        value=dict(params)
        for key,bounds in numeric.items():
            if key in value:value[key]=integer(value[key],*bounds)
        try:return normalize_daily_parameters(value)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    specs = {
        'panel': {'feature'}, 'routine': {'steps'}, 'pull': {'group_id','mode'},
        'hunt': {'group_id','id','count'}, 'pass': {'pass_id'}, 'event': {'event_id','group_id'},
        'dispatch_start': {'character','ids'}, 'grow': {'character','materials'},
        'nodes': {'character','costume','ids','materials'}, 'equip_lock': {'equipment','locked'},
        'item_keep': {'ids'},
        'dismantle': {'ids'}, 'upgrade_break': {'ids','target_level'},
        'equip_upgrade': {'equipment','materials'}, 'equip_use': {'character','ids'},
        'craft': {'recipe_type','recipe','character','count'},
        'arena': {'tickets'},
        'arena_batch': {'tickets','persistent_tickets'},
        'event_story': {'uid'}, 'event_shop_buy': {'uid','group_id','id','sale_group','count'},
        'event_mini': {'uid','mini_action','count','cell'}, 'gacha_history': {'cursor'},
        'event_battle': {'uid','id'}, 'event_sweep': {'uid','id','count'}, 'monster_hunt': {'id','season','practice'},
        'daily_run': {'steps','hunt_group_id','hunt_id','rice_budget'}, 'home':set(),
    }
    specs.update({step:set() for step in ROUTINE_IDS})
    specs.update({step:set() for step in ('daily_room_visit','daily_room_like','daily_arcade_menu','daily_explore')})
    if name=='pull' and isinstance(params,dict) and params.get('mode') in ('ticket1','ticket10'):
        specs['pull']=specs['pull']|{'ticket_id'}
    if name=='arena' and isinstance(params,dict) and 'persistent_tickets' in params:
        specs['arena']=specs['arena']|{'persistent_tickets'}
    if name=='event_story' and isinstance(params,dict) and set(params)=={'uid','group_id','id'}:
        specs['event_story']={'uid','group_id','id'}
    if name not in OPERATIONS or name not in specs or not isinstance(params,dict) or set(params)!=specs.get(name,set()):
        raise AssistantCondition('操作参数不完整，或包含不支持的字段。')
    result = {}
    for k,v in params.items():
        if k=='feature':
            if v not in QUERY_ROUTES:raise AssistantCondition('未知功能页。')
            result[k]=v
        elif k=='recipe_type':
            if v not in ('equipment','alchemy'):raise AssistantCondition('未知制作类别。')
            result[k]=v
        elif k=='mini_action':
            if v not in ('free','paid','renew'):raise AssistantCondition('未知小游戏操作。')
            result[k]=v
        elif k=='mode':
            if v not in ('free','ticket1','ticket10'):raise AssistantCondition('请选择免费或指定数量的抽卡券。')
            result[k]=v
        elif k=='steps':
            allowed=DAILY_STEPS if name=='daily_run' else ROUTINE_IDS
            if not isinstance(v,list) or not v or len(v)>len(allowed) or any(x not in allowed for x in v) or len(set(v))!=len(v):
                raise AssistantCondition('请选择不重复的收菜步骤。')
            result[k]=list(v)
        elif k in ('locked','practice'):
            if type(v) is not bool:raise AssistantCondition('该选项必须为布尔值。')
            result[k]=v
        elif k=='materials':
            if not isinstance(v,dict) or (not v and name!='nodes') or len(v)>100:raise AssistantCondition('请选择实际库存材料与数量。')
            result[k]={str(integer(i)):integer(n,1,1000000) for i,n in v.items()}
        elif k=='ids':
            if not isinstance(v,list) or not v or len(v)>100:raise AssistantCondition('请选择 1–100 个项目。')
            ids=[integer(i,0 if name=='equip_use' else 1) for i in v]
            nonzero=[i for i in ids if i]
            if len(set(nonzero))!=len(nonzero):raise AssistantCondition('不可重复选择同一项目。')
            result[k]=ids
        else:
            bounds={'count':(1,100),'attempts':(1,100),'target_score':(0,100000),
                'target_level':(1,9),'tickets':(1,40),'persistent_tickets':(0,10000),'group_id':(1,2**31-1),'id':(1,2**31-1),
                'rice_budget':(0,200),'hunt_group_id':(1,2),'hunt_id':(1,10000),
                'sale_group':(0,2**31-1),'cell':(0,2**31-1),'cursor':(0,2**63-1)}
            result[k]=integer(v,*bounds.get(k,(1,2**63-1)))
    return result


def settings(value):
    if not isinstance(value,dict) or not {'routine_steps'}<=set(value)<= {'routine_steps','daily','daily_events_version','daily_fishing_version','daily_equipment_version','shops','crafting_targets'}:
        raise AssistantCondition('仅保存收菜任务选择，不接受账号凭据。')
    steps=value['routine_steps']
    if not isinstance(steps,list) or len(steps)>len(ROUTINE_IDS) or any(x not in ROUTINE_IDS for x in steps) or len(set(steps))!=len(steps):
        raise AssistantCondition('收菜配置无效。')
    result={'routine_steps':steps}
    if 'shops' in value:
        from assistant_shops import normalize_preferences
        try:result['shops']=normalize_preferences(value['shops'],integer)
        except ValueError as exc:raise AssistantCondition(str(exc)) from exc
    if 'crafting_targets' in value:
        from assistant_crafting_plan import UR_TARGET_RECIPES
        targets=value['crafting_targets']
        if not isinstance(targets,dict) or not targets.keys()<={str(ident) for ident in UR_TARGET_RECIPES}:
            raise AssistantCondition('打造目标包含未知配方。')
        result['crafting_targets']={key:integer(count,0,2**31-1) for key,count in targets.items()}
    if 'daily' in value:
        daily=normalize('daily_run',value['daily'])
        if set(daily)=={'steps','hunt_group_id','hunt_id','rice_budget'}:
            # Older settings had no resource mode; this revision adopts the
            # requested free-resource defaults while retaining target choices.
            daily={**DAILY_DEFAULTS,**daily,**DAILY_V2_DEFAULTS,
                   'steps':[s for s in DAILY_STEPS if s in set(daily['steps'])|{'daily_hunt','daily_torch','arena'}]}
            daily=normalize('daily_run',daily)
        version=value.get('daily_events_version',0)
        if type(version) is not int or version not in (0,1):
            raise AssistantCondition('活动日常配置版本无效。')
        if version==0:
            daily=dict(daily,steps=[s for s in DAILY_STEPS if s in set(daily['steps'])|
                {'daily_event_battle','daily_event_mini','events','attendance'}])
            daily=normalize('daily_run',daily)
        result['daily_events_version']=1
        fishing_version=value.get('daily_fishing_version',0)
        if type(fishing_version) is not int or fishing_version not in (0,1):
            raise AssistantCondition('钓鱼日常配置版本无效。')
        if fishing_version==0:
            daily=normalize('daily_run',dict(daily,steps=[s for s in DAILY_STEPS
                if s in set(daily['steps'])|{'fishing_claim'}]))
        result['daily_fishing_version']=1
        equipment_version=value.get('daily_equipment_version',0)
        if type(equipment_version) is not int or equipment_version not in (0,1):
            raise AssistantCondition('装备日常配置版本无效。')
        if equipment_version==0:
            selected=set(daily['steps'])|set(DAILY_EQUIPMENT_STEPS)
            daily=normalize('daily_run',dict(daily,steps=[s for s in DAILY_STEPS if s in selected]))
        result['daily']=daily
        result['daily_equipment_version']=1
    return result


class AssistantService:
    def __init__(self, api, catalog, progress=None, stopped=None):
        self.api=api
        self.catalog=catalog
        self.tables=catalog.tables
        self.progress=progress or (lambda *args:None)
        self.stopped=stopped or (lambda:False)
        self.completed=[]
        self.mutation_started=False
        self.pending=False
        self.facts={}
        self.step_results=[]
        rows=getattr(api.client,'rows',None)
        self.start_row=len(rows) if isinstance(rows,list) else None

    def export(self,value):
        if isinstance(value,Message):return self.catalog.annotate(value)
        if is_dataclass(value):return {f.name:self.export(getattr(value,f.name)) for f in fields(value)}
        if isinstance(value,dict):return {str(k):self.export(v) for k,v in value.items()}
        if isinstance(value,(tuple,list)):return [self.export(v) for v in value]
        return value

    def read(self,name,**params):
        value=self.api.call(name,**params)
        if value is None:
            raise WorkflowFailure(name,diagnostics=dict(getattr(self.api.client,'last_result',{})))
        context=getattr(self.api.client,'state_context',{})
        if not isinstance(context,dict):context={}
        observations=getattr(self.api,'observations',{})
        self.facts[name]=(observations.get(name) if isinstance(observations,dict) else None) or observation(
            source='server_response', account=context.get('account'), data_version=context.get('data_version'),
            server_time=getattr(value,'server_time',None))
        return value

    def snapshot(self):
        return InventorySnapshot(self.read('ItemInfo'),self.read('CharInfo'),self.read('CostumeInfo'),self.read('EquipInfo'))

    def begin(self):
        self.mutation_started=True
        self.pending=True

    def mutation(self,name,**params):
        self.begin()
        return require_mutation(self.api.call(name,**params),name)

    def legacy(self,name,**params):
        self.begin()
        response=self.api.client.send_request('/'+name,getattr(pb,name+'Request')(**params),getattr(pb,name+'Response'),retries=1)
        return require_mutation(response,name)

    def verified(self,name,result,checks=None):
        recorder=getattr(self.api.client,'record_verified',None)
        verification=dict(level='business_postconditions' if checks else 'post_queries_completed', checks=list(checks or []))
        if recorder:recorder(dict(workflow=name,validation=verification))
        self.completed.append(name)
        self.pending=False
        if isinstance(result,dict):result=dict(result,verification=verification)
        return result

    def arena_match(self,tickets,persistent_tickets=0):
        """Run one separately journaled match, including live payment checks."""
        flow=PvpFlow(self.api,self.tables)
        try:
            response=flow.run(tickets,persistent_tickets=persistent_tickets,on_matching=self.begin,
                              client_verified_skip=True)
        except WorkflowFailure as exc:
            if exc.phase=='PvpBattleMatching' and not exc.reconciliation_required:
                self.pending=False
            raise
        finally:
            directory=getattr(self.api.client,'directory',None)
            if isinstance(directory,(str,Path)) and flow.result_provider is not None:
                (Path(directory)/'python-pvp-calculation.private.json').write_text(
                    json.dumps(flow.result_provider.report(),ensure_ascii=False,indent=2),encoding='utf-8')
        return self.verified('arena',self.export(dict(response=response,post=flow.post_user,exit_state=flow.post_state,
            resource_changes=flow.resource_changes,checks=flow.postcheck['checks'],
            eligibility=flow.eligibility,preflight=getattr(flow.result_provider,'preflight',None),
            finish_source=flow.result_provider.finish_source)),
            checks=[key for key,value in flow.postcheck['checks'].items() if value])

    def arena_batch_run(self,tickets,persistent_tickets=0):
        """Freeze a finite ticket budget and confirm each match before the next."""
        client=self.api.client
        idle=self.read('BattleVerifyState')
        from arena_rules import arena_idle
        if not arena_idle(idle):
            raise AssistantCondition('服务器仍有进行中的原战斗，请先核对。')
        costs=initialize_battle_charge_costs(self.read,idle_state=idle)
        persistent_balance=None
        if persistent_tickets:
            refresh=getattr(client,'arena_refresh_wallet',None)
            if not callable(refresh):
                raise AssistantCondition('当前服务未提供持久竞技场券实时登录刷新，未发送匹配请求。')
            wallet=require(refresh('batch-plan'),'LoginUser before PvP batch')
            persistent_balance=int(wallet.pvp_ticket_stack)
        responses={
            'BattleVerifyState':idle,
            'ChargeCostInfo':costs,
            'PvpBattleUserInfo':self.read('PvpBattleUserInfo'),
        }
        plan=arena_plan(responses,tickets,persistent_tickets,tables=self.tables,
            persistent_balance=persistent_balance,persistent_balance_current=persistent_balance is not None)
        if not plan['available']:
            raise AssistantCondition(plan['reason'],plan)
        root=getattr(client,'directory',None)
        total=plan['battle_count']
        summary=dict(planned_battles=total,completed_battles=0,planned_tickets=plan['tickets_to_use'],
                     used_tickets=0,free_used=0,persistent_used=0,stopped=False)
        manifest=dict(status='planned',plan=plan,batch_summary=summary,current_match=None,completed=[])
        write_batch_manifest(root,manifest)
        battles=[]
        for index in range(1,total+1):
            if self.stopped():
                summary['stopped']=True
                break
            remaining=max(0,plan['authorized_persistent_tickets']-summary['persistent_used'])
            parameters=dict(tickets=tickets,persistent_tickets=remaining,batch_index=index,batch_total=total,
                            budget=persistent_tickets)
            self.progress(index-1,total,f'竞技场 {index}/{total} · {tickets} 倍','running')
            try:
                with arena_match_scope(self.api,index) as evidence:
                    manifest.update(status='running',current_match=dict(index=index,evidence=str(evidence) if evidence else None,
                                                                       parameters=parameters))
                    write_batch_manifest(root,manifest)
                    started=getattr(client,'arena_match_started',None)
                    if callable(started):started(index,str(evidence) if evidence else None,parameters)
                    result=self.arena_match(tickets,remaining)
                    battles.append(dict(result,batch_index=index,multiplier=tickets))
                    summary['completed_battles']+=1
                    summary['used_tickets']+=tickets
                    for change in result['resource_changes']:
                        if change.get('type')==15:summary['free_used']-=change['delta']
                        elif change.get('type')==24:summary['persistent_used']-=change['delta']
                    manifest['completed'].append(dict(index=index,evidence=str(evidence) if evidence else None,
                                                      checks=result['checks']))
                    manifest.update(status='between_matches',current_match=None)
                    write_batch_manifest(root,manifest)
                    verified=getattr(client,'arena_match_verified',None)
                    if callable(verified):verified(index,str(evidence) if evidence else None,result)
            except Exception as exc:
                manifest.update(status='failed',failure_phase=getattr(exc,'phase',type(exc).__name__))
                write_batch_manifest(root,manifest)
                raise
            self.progress(index,total,f'竞技场 {index}/{total} 已核对','completed')
        manifest.update(status='stopped' if summary['stopped'] else 'completed',current_match=None)
        write_batch_manifest(root,manifest)
        changes={}
        for battle in battles:
            for change in battle['resource_changes']:
                key=(change.get('type'),change['name'])
                if key not in changes:changes[key]=dict(change)
                else:
                    changes[key]['after']=change['after']
                    changes[key]['delta']+=change['delta']
        last=battles[-1] if battles else {}
        return self.verified('arena_batch',dict(plan=plan,batch_summary=summary,battles=battles,
            resource_changes=list(changes.values()),post=last.get('post'),exit_state=last.get('exit_state')),
            checks=['each_match_postconditions_verified','persistent_budget_not_exceeded','finite_fixed_multiplier_plan'])

    def panel(self,feature,pack_id=None):
        if feature=='permanent':
            from assistant_permanent_combat import permanent_panel
            return dict(feature=feature,**permanent_panel(self))
        if feature=='shops':
            from assistant_shops import ShopAdapter
            return ShopAdapter(self).panel()
        if feature=='activities':
            from assistant_events import EventAdapter
            return EventAdapter(self).panel()
        responses={}
        for name in QUERY_ROUTES[feature]:
            params={}
            if name=='MyRoomUserInfo':
                params={'target_owner_index':integer(getattr(self.api.client,'owner_index','')),'all':True}
            if name=='ChargeCostInfo':params={'element_type':[15] if feature=='arena' else [21,32] if feature=='adventure' else [15,21,32,41,71]}
            responses[name]=self.read(name,**params)
        data={'feature':feature,'queried_at':datetime.now().astimezone().isoformat(),
              'responses':self.export(responses),'facts':{n:self.facts[n] for n in responses}}
        if feature=='system':
            from assistant_updates import local_versions
            data['versions']=local_versions(self.tables)
        if feature=='life':
            from assistant_fishing import fishing_details
            data['fishing']=fishing_details(responses['FishingInfo'],responses['FishingTrapInfo'],
                responses['FishingItemInfo'],self.tables,responses['ServerNowTime'].server_time,
                getattr(self.api.client,'fishing_capacity',None))
            from assistant_field_talents import field_talent_options
            from assistant_fish_shop import fishing_shop_panel, life_world_panel
            from assistant_pack_story import jam_options
            for key, build in (
                ('fishing_shop', lambda: fishing_shop_panel(self, responses['FishingInfo'], responses['FishingItemInfo'],
                    self.read('FishingShopBuyInfo'), responses['ServerNowTime'].server_time)),
                ('life_world', lambda: life_world_panel(self, self.read('LifeInfo'))),
                ('pack_jam', lambda: jam_options(self)),
            ):
                try:
                    data[key] = build()
                except (WorkflowFailure, KeyError, ValueError):
                    data[key] = [] if key == 'pack_jam' else dict(reason='当前状态未确认，请刷新本页。')
            data['field_talents']=field_talent_options(self)
            data['dependent_queries']=['CharInfo','PackInfo','PackInGameInfo','FieldObjectInfo','MonsterInfo','ServerNowTime','FishingShopBuyInfo','LifeInfo','LifeUserInfo','PackPreviewInfo']
            data['facts'].update(self.facts)
        if 'ChargeCostInfo' in responses and 'ServerNowTime' in responses:
            data['resources']=resource_cards(responses['ChargeCostInfo'],self.tables,responses['ServerNowTime'].server_time,
                                             getattr(self.api.client,'wallet_snapshot',None))
            for card in data['resources']:
                card['freshness']=self.facts['ChargeCostInfo']
                card['source']='账号缓存' if card['freshness']['source']=='account_cache' else '服务器响应'
        if feature=='gacha':
            from assistant_gacha import gacha_details
            data['pools']=self.pools(responses['GachaInfo'],responses['ItemInfo'],responses['ServerNowTime'].server_time)
            data['history']=gacha_details(self.catalog,data['pools'],responses['GachaLog'])
        if feature in ('growth','equipment'):
            data['inventory']={k:self.export(responses[n]).get(field,[]) for k,n,field in (
                ('characters','CharInfo','char_info'),('costumes','CostumeInfo','costume_info'),
                ('items','ItemInfo','item_info'))}
            if feature=='equipment':
                data['inventory']['equipment']=self.export(responses['EquipInfo']).get('equip_info',[])
                for value,record in zip(data['inventory']['equipment'],responses['EquipInfo'].equip_info):
                    value['_equipment']=equipment_details(record,self.catalog)
                    from assistant_refinement import refinement_options
                    value['_refinement']=refinement_options(record,self.catalog)
                    from assistant_main_option import main_option_choices
                    value['_main_option']=main_option_choices(record,self.catalog)
                    from smelting_rules import smelting_options
                    value['_smelting']=smelting_options(record,self.catalog)
                from assistant_refinement import refinement_candidate
                data['refinement_candidate']=refinement_candidate(responses['EquipInfo'],self.catalog)
                from equipment_cleanup import PROTECTION_ROUTES, cleanup_panel, preset_equipment
                equipment_presets=None
                try:
                    equipment_presets=preset_equipment(self)
                    data['equipment_cleanup']=cleanup_panel(self,responses['EquipInfo'],equipment_presets)
                except (WorkflowFailure, KeyError, ValueError):
                    data['equipment_cleanup']=dict(reason='暂时无法核对预设或回收配置，请同步装备工坊后重试。')
                data['dependent_queries']=list(PROTECTION_ROUTES)
                data['facts'].update(self.facts)
                for value,record in zip(data['inventory']['characters'],responses['CharInfo'].char_info):
                    row=self.tables.rows('CharTable').get(record.id)
                    value['unique_character_id']=row.uniqueCharId if row else None
                for value,record in zip(data['inventory']['costumes'],responses['CostumeInfo'].costume_info):
                    row=self.tables.rows('CostumeTable').get(record.id)
                    value['unique_character_id']=row.useUniqueCharId if row else None
            if feature=='equipment':
                data['recipes']=[]
                for kind,table in [('equipment','EquipmentMakingTable'),('alchemy','AlchemyTable')]:
                    for r in self.tables.rows(table).values():
                        data['recipes'].append(dict(type=kind,id=r.id,name=self.catalog.lookup('equipment_recipe' if kind=='equipment' else 'alchemy',r.id)['display_name'],
                            level=r.talentLevel,costs=[dict(type=t,id=i,count=n,name=self.catalog.item(t,i)['display_name'])
                                for t,i,n in zip(r.materialItemType,r.materialItemId,r.materialItemCount)]))
            if feature=='growth':
                data['potential']=self.potential(responses['CostumeInfo'])
                from assistant_healing import healing_options
                data['healing_characters']=healing_options(self,responses['CharInfo'])
                from assistant_growth_plan import growth_options
                data['growth_options']=growth_options(self,{k:responses[k] for k in ('CharInfo','CostumeInfo','CharAwakeInfo')})
                from assistant_capture_items import all_rounder_products
                try:
                    data['all_rounder'] = all_rounder_products(self, self.read('CashShopInfo'),
                        self.read('CashShopPurchaseCountInfo'), self.read('ServerNowTime').server_time)
                except (WorkflowFailure, KeyError, ValueError):
                    data['all_rounder'] = []
                data['dependent_queries'] = ['CashShopInfo','CashShopPurchaseCountInfo','ServerNowTime']
                data['facts'].update(self.facts)
            if feature=='equipment':
                from assistant_loadouts import loadout_options
                data['loadout_options']=loadout_options(self,responses['EquipInfo'],responses['CharInfo'])
                from assistant_crafting_plan import crafting_options
                data['crafting_options']=crafting_options(self,responses['EquipInfo'],responses['CharInfo'],responses['ItemInfo'])
                from assistant_monster_equipment import monster_panel
                if any(e['_equipment'].get('monster_hunt') for e in data['inventory']['equipment']):
                    try:
                        data['monster_equipment']=monster_panel(self,responses['EquipInfo'],responses['ItemInfo'],
                                                               data['crafting_options']['server_time'],equipment_presets)
                    except (WorkflowFailure,KeyError,ValueError):
                        data['monster_equipment']=dict(reason='请处理待确认精炼或重新同步魔兽装备和预设。')
                else:
                    data['monster_equipment']=dict(rows=[])
                data['dependent_queries']+=['MonsterHuntPresetInfo','ServerNowTime']
                data['facts'].update(self.facts)
        if feature=='adventure':
            data.update(adventure_details(responses,self.catalog,data['facts']))
            from assistant_pack_story import pack_story_panel
            from assistant_events import EventAdapter
            try:
                data['pack_story'] = pack_story_panel(self, responses['PackInfo'], pack_id)
            except (WorkflowFailure, KeyError, ValueError):
                data['pack_story'] = dict(reason='当前卡带详情未确认，请刷新本页。')
            try:
                data['event_pack_story'] = dict(stories=EventAdapter(self).pack_story_panel(responses['ServerNowTime'].server_time))
            except (WorkflowFailure, KeyError, ValueError):
                data['event_pack_story'] = dict(reason='活动章节进度暂未确认，请同步本页。')
            data['dependent_queries'] = ['PackInGameInfo','EventScheduleInfo','PackEventStoryInfo']
            data['facts'].update(self.facts)
        if feature=='routine':
            from assistant_fishing import fishing_details
            data['fishing']=fishing_details(self.read('FishingInfo'),self.read('FishingTrapInfo'),
                self.read('FishingItemInfo'),self.tables,responses['ServerNowTime'].server_time,
                getattr(self.api.client,'fishing_capacity',None))
            data['dependent_queries']=['FishingInfo','FishingTrapInfo','FishingItemInfo']
            data['facts'].update({n:self.facts[n] for n in data['dependent_queries']})
            data['checklist']=checklist(responses,self.catalog,getattr(self.api.client,'login_context',{}))
            data['cafeteria']=cafeteria_gate(responses['CafeteriaInfo'],self.tables,responses['ServerNowTime'].server_time)
            data['cafeteria']['freshness']={n:self.facts[n] for n in ('CafeteriaInfo','ServerNowTime')}
            from assistant_daily_rewards import cafeteria_details
            data['cafeteria']['regular']=cafeteria_details(responses['CafeteriaInfo'],
                self.read('CafeteriaRegularCostumeNoteInfo'),self.tables)
            data['cafeteria']['income_eligible']=data['cafeteria']['eligible']
            data['cafeteria']['eligible']=data['cafeteria']['eligible'] or bool(
                data['cafeteria']['regular']['waiting'] or data['cafeteria']['regular']['note_ready'])
            if data['cafeteria']['regular']['waiting'] or data['cafeteria']['regular']['note_ready']:
                data['cafeteria']['reason']='待领熟客互动 '+str(len(data['cafeteria']['regular']['waiting']))+' 位，熟客笔记 '+str(len(data['cafeteria']['regular']['note_ready']))+' 项；与累计收益分别核对。'
            data['daily_rewards']={key:self.export(self.read(route)) for key,route in
                (('statue','SquareRewardInfo'),('tower','EvilCastleDailyRewardState'))}
            data['pools']=self.pools(responses['GachaInfo'],responses['ItemInfo'],responses['ServerNowTime'].server_time)
            data.update(adventure_details(responses,self.catalog,data['facts']))
        if feature=='arena':
            from arena_rules import arena_eligibility
            from arena_rank import arena_rank_progress
            data['eligibility']=arena_eligibility(responses,context=data['facts'])
            data['arena_options']=arena_options(responses,self.tables,getattr(self.api.client,'wallet_snapshot',None),
                refresh_available=callable(getattr(self.api.client,'arena_refresh_wallet',None)))
            data['arena_plan']=arena_plan(responses,tables=self.tables,context=data['facts'])
            data['rank_progress']=arena_rank_progress(self.tables,responses,responses['ServerNowTime'].server_time)
        if feature=='dispatch':
            context=getattr(self.api.client,'state_context',{})
            context=dict(context) if isinstance(context,dict) else {}
            context['facts']=data['facts']
            options=dispatch_options(self.tables,responses['CharInfo'],responses['DispatchInfo'],
                now=responses['ServerNowTime'].server_time,wallet=getattr(self.api.client,'wallet_snapshot',None),context=context)
            from assistant_healing import healing_status
            pack_id=getattr(self.api.client,'current_pack_id',0)
            for char in options['characters']:
                char['name']=self.catalog.lookup('character',char['id'])['display_name']
                char.update(healing_status(self,responses['CharInfo'],int(char['index']),pack_id))
                for option in char['options']:
                    option['name']=self.catalog.lookup('dispatch',option['id'])['display_name']
            data.update(options)
            data['server_time']=str(responses['ServerNowTime'].server_time)
            data['start_blocked']=options['eligibility']['reason'] if not options['eligibility']['available'] else ''
            data['manage_available']=bool(getattr(self.api.client,'managed_refresh_wallet_available',False) or callable(getattr(self.api.client,'managed_refresh_wallet',None)))
        if feature=='rewards':
            data.update(self.reward_cards(responses))
            data['checklist']=checklist(responses,self.catalog,getattr(self.api.client,'login_context',{}))
        if feature in ('routine','rewards'):
            from assistant_routine_tasks import panel as routine_tasks_panel
            data['routine_tasks']=routine_tasks_panel(self,responses['MissionInfo'])
            from assistant_arcade import arcade_options
            data['arcade']={k:v for k,v in arcade_options(self).items()if k!='_choices'}
        if feature=='routine':
            from assistant_exploration import quest_options
            data['exploration']=quest_options(self,responses['TodayQuestInfo'],responses['PackInfo'],responses['MissionInfo'])
        return data

    def pools(self,info,items,now):
        data=load_client_data()
        free={p['group_id'] for p in available_free_pulls(info,now)}
        users={u.group_id:u for u in info.gacha_user_info}
        result=[]
        for s in info.schedule_info:
            if not s.start_date<=now<=s.end_date:continue
            group=data['gacha_groups'].get(str(s.id),{})
            product=data['gacha_products'].get(str(group.get('single_id')), {})
            ten=data['gacha_products'].get(str(group.get('ten_id')), {})
            ticket_ids=product.get('ticket_ids',[])
            tickets=sum(i.item_count for i in items.item_info if i.type==8 and i.item_id in ticket_ids and not i.keep_flag and (i.expiry_time<=0 or i.expiry_time>now))
            options=[]
            for ident in sorted(set(ticket_ids+ten.get('ticket_ids',[]))):
                count=sum(i.item_count for i in items.item_info if i.type==8 and i.item_id==ident and not i.keep_flag and (i.expiry_time<=0 or i.expiry_time>now))
                options.append(dict(id=ident,name=self.catalog.item(8,ident)['display_name'],count=count))
            result.append(dict(group_id=s.id,product_id=group.get('single_id',0),name=self.catalog.lookup('gacha_group',s.id)['display_name'],
                free=s.id in free,tickets=tickets,point=users[s.id].point if s.id in users else 0,
                end_date=str(s.end_date),verified=bool(group),ticket_options=options,
                single_ticket_ids=ticket_ids,ten_ticket_ids=ten.get('ticket_ids',[])))
        return result

    def potential(self,costumes):
        result={}
        rows=self.tables.rows('CostumeNodeTable')
        for c in costumes.costume_info:
            # CostumeNode.groupId is the costume ID in the current tables.
            nodes=[r for r in rows.values() if r.groupId==c.id]
            result[str(c.inven_index)]=[dict(id=r.id,active=r.id in c.potential_id,
                prerequisite=list(r.conditionNodeId),grade=r.conditionGrade,
                costs=[dict(type=t,id=i,count=n,name=self.catalog.item(t,i)['display_name'])
                    for t,i,n in zip(r.activeItemType,r.activeItemId,r.activeItemCount)]) for r in nodes]
        return result

    def dispatch_characters(self,chars):
        rows=self.tables.rows('CharTable');talents=self.tables.rows('TalentTable')
        result=[]
        for c in chars.char_info:
            row=rows.get(c.id);talent=talents.get(row.talentId) if row else None
            if talent is not None and talent.classType==18:
                skill=self.tables.rows('TalentSkillTable').get((talent.talentSkillGroupId,c.talent_level))
                result.append(dict(index=str(c.inven_index),name=self.catalog.lookup('character',c.id)['name'],level=c.talent_level,
                                   catalyst_per_dispatch=skill.catalystValue if skill else None))
        return result

    def reward_cards(self,responses):
        from mission_rules import mission_index
        mission_rows=mission_index(self.tables)
        missions=[]
        for m in responses['MissionInfo'].mission_info:
            entry=self.catalog.lookup('mission',f'{m.group_id}:{m.id}')
            # Resolve the actual composite table key rather than guessing order.
            row=mission_rows.get((m.group_type,m.group_id,m.id))
            title=self.catalog.text('LocalTextTable',row.titleLocalTextId)[0] if row else None
            missions.append(dict(group_id=m.group_id,id=m.id,group_type=m.group_type,name=title or entry['display_name'],
                value=m.value,target=row.conditionValue if row else None,complete=m.is_complete))
        events=sorted({(m.event_id,m.group_id) for m in responses['EventMissionInfo'].event_mission_info})
        passes=[]
        for p in responses['PassInfo'].pass_info:
            passes.append(dict(premium=p.active_premium_1,
                **pass_details(p.id,responses['PassInfo'],self.catalog,getattr(self.api.client,'login_context',{}))))
        cards=[]
        for e,g in events:
            unlocked,reason=event_mission_gate(e,g,responses,self.catalog,getattr(self.api.client,'login_context',{}))
            claimable=sum(not m.is_complete and m.value>=r.conditionValue
                for m in responses['EventMissionInfo'].event_mission_info if (m.event_id,m.group_id)==(e,g)
                for r in [mission_rows.get((2,m.group_id,m.id))] if r is not None) if unlocked else 0
            cards.append(dict(event_id=str(e),group_id=g,unlocked=unlocked,claimable=claimable,
                reason=reason or ('' if claimable else '当前没有进度达标且未领取的任务')))
        return dict(missions=missions,events=cards,passes=passes)

    def batch_free_purchase(self, plan, now):
        """Try one more free purchase only after a definite, freshly checked rejection."""
        for attempt in range(2):
            if self.stopped():raise Stopped()
            self.begin()
            response=self.api.call('GachaBuy',id=plan['product_id'],buy_type=0)
            if response is not None:return response
            transport=dict(getattr(self.api.client,'last_result',{}))
            if not gacha_transaction_busy(transport):
                raise WorkflowFailure('GachaBuy',reconciliation_required=True,diagnostics=transport)
            rows=getattr(self.api.client,'rows',None)
            rejected=rows[-1] if isinstance(rows,list) and rows else None
            if attempt==0:time.sleep(FREE_GACHA_INTERVAL)
            info=self.read('GachaInfo');fresh_now=self.read('ServerNowTime').server_time
            if fresh_now<now:
                raise WorkflowFailure('GachaBuy free quota postcheck',reconciliation_required=True)
            current=next((p for p in available_free_pulls(info,fresh_now) if p['group_id']==plan['group_id']),None)
            if rejected is not None:
                rejected['free_gacha_rejection_checked']=True
                save=getattr(self.api.client,'save',None)
                if callable(save):save()
            self.pending=False
            if current!=plan:
                return dict(skipped=True,reason='该卡池的免费资格或次数已变化，按最新状态跳过。')
        return dict(skipped=True,transaction_busy=True,reason='服务器抽卡事务仍忙，该池的免费次数保留，已继续其余步骤。')

    def pull(self,group_id,mode,ticket_id=None,*,free_batch=False):
        info=self.read('GachaInfo');now=self.read('ServerNowTime').server_time
        if now<=0:raise AssistantCondition('服务器时间尚未确认，未发送抽卡请求。')
        if not any(s.id==group_id and s.start_date<=now<=s.end_date for s in info.schedule_info):
            if free_batch:return dict(skipped=True,reason='该卡池已结束，已继续检查其他卡池。')
            raise AssistantCondition('所选卡池当前不在开放时间内，请刷新卡池。')
        group=load_client_data()['gacha_groups'].get(str(group_id))
        if not group:raise AssistantCondition('当前设计表尚无该卡池商品，不能猜测商品 ID。')
        if mode=='free':
            plan=next((p for p in available_free_pulls(info,now) if p['group_id']==group_id),None)
            if plan is None:
                return {'skipped':True,'reason':'当前已无经过源码验证的基础免费次数'}
            response=(self.batch_free_purchase(plan,now) if free_batch else
                self.mutation('GachaBuy',id=plan['product_id'],buy_type=0))
            if isinstance(response,dict):return response
        else:
            count=1 if mode=='ticket1' else 10
            product_id=group['single_id' if count==1 else 'ten_id']
            product=load_client_data()['gacha_products'].get(str(product_id),{})
            if product.get('count')!=count:raise AssistantCondition('该商品的抽卡数量尚未验证。')
            if ticket_id not in product.get('ticket_ids',[]):raise AssistantCondition('请选择此卡池商品允许的抽卡券；不会切换券种。')
            inventory=self.read('ItemInfo')
            selection={};left=count
            for i in inventory.item_info:
                if i.type!=8 or i.item_id!=ticket_id or i.keep_flag or (i.expiry_time>0 and i.expiry_time<=now):continue
                if i.item_count<=0:continue
                selection[i.item_unique_id]=min(left,i.item_count);left-=selection[i.item_unique_id]
                if not left:break
            if left:raise AssistantCondition('可用抽卡券不足；不会改用钻石支付。')
            mats=material_selection(InventorySnapshot(inventory,None,None,None),selection,now_ms=now)
            response=self.mutation('GachaBuy',id=product_id,buy_type=1,use_gacha_ticket_info=mats)
        post=self.read('GachaInfo')
        self.read('ItemInfo')
        if mode=='free' and free_batch:
            counts=[row.one_free_pick_count for row in post.gacha_user_info if row.group_id==group_id]
            if counts!=[plan['used']+1]:
                raise WorkflowFailure('GachaBuy free quota postcheck',reconciliation_required=True)
        return self.verified('pull',dict(response=self.export(response),post=self.export(post)))

    def each(self,names,runner):
        results=[]
        for index,name in enumerate(names):
            if self.stopped():raise Stopped()
            self.progress(index,len(names),str(name),'running')
            value=runner(name)
            results.append(dict(name=str(name),result=self.export(value)))
            self.progress(index+1,len(names),str(name),'completed')
        return results

    def run_daily_plan(self,parameters,resume_from=None):
        """Resume uses the original account-bound checkpoint, never a whole rerun."""
        return run_daily(self,parameters,resume_from=resume_from)

    def run(self,name,v):
        if name == 'pack_story_quick':
            from assistant_pack_quick import run
            try:
                return run(self, v)
            except (KeyError, ValueError) as exc:
                raise AssistantCondition(str(exc)) from exc
        capture_actions = {
            'inventory_use': ('assistant_capture_items', 'use_inventory_item'),
            'costume_all_rounder': ('assistant_capture_items', 'upgrade_all_rounder'),
            'pack_story_clear': ('assistant_pack_story', 'finish_story_stage'),
            'pack_jam_claim': ('assistant_pack_story', 'claim_pack_jam'),
        }
        if name in capture_actions or name in ('event_board_play','life_world_choose','fishing_buy',
                                               'fishing_sell','fishing_rod_set','fishing_skin_buy','fishing_skin_set'):
            try:
                if name.startswith('fishing_'):
                    from assistant_fish_shop import run_fishing_shop
                    return run_fishing_shop(self, name, v)
                if name == 'event_board_play':
                    from assistant_events import EventAdapter
                    return EventAdapter(self).play_board(v)
                if name == 'life_world_choose':
                    from assistant_fish_shop import life_world_choose
                    return life_world_choose(self, v['world_id'])
                from importlib import import_module
                module, action = capture_actions[name]
                return getattr(import_module(module), action)(self, v)
            except ValueError as exc:
                raise AssistantCondition(str(exc)) from exc
        if name in ('field_talent','field_research','field_reward','field_research_talent'):
            from assistant_field_talents import run_field_talent,run_field_research,run_field_reward,run_field_research_talent
            try:return {'field_talent':run_field_talent,'field_research':run_field_research,'field_reward':run_field_reward,
                'field_research_talent':run_field_research_talent}[name](self,v)
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
        if name in PERMANENT_OPERATIONS:
            from assistant_permanent_combat import run_permanent
            try:return run_permanent(self,name,v)
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
        if name=='crafting_plan':
            from assistant_crafting_plan import run_crafting
            try:return run_crafting(self,v)
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
        if name=='monster_equipment':
            from assistant_monster_equipment import run_monster_equipment
            try:return run_monster_equipment(self,v)
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
        if name=='target_crafting':
            from assistant_target_crafting import run_target_crafting
            try:return run_target_crafting(self,v)
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
        if name=='char_heal':
            from assistant_healing import run_heal
            try:return run_heal(self,v)
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
        if name=='dispatch_manage':
            from assistant_field_tasks import run as run_field
            try:return run_field(self,v)
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
        if name in ('arcade_play','daily_arcade'):
            from assistant_arcade import run_arcade
            try:return run_arcade(self,v,daily=name=='daily_arcade')
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
        if name=='version_check':
            from assistant_updates import check_updates
            return check_updates(self.tables)
        if name in ('growth_plan','inventory_loadout'):
            if name=='growth_plan':
                from assistant_growth_plan import run_growth as run_plan
            else:
                from assistant_loadouts import run_loadout as run_plan
            try:return run_plan(self,v)
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
        if name=='equip_main_option':
            from assistant_main_option import run_main_option
            try:return run_main_option(self,v)
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
        if name=='equipment_economy':
            from assistant_economy import run_economy
            try:return run_economy(self,v)
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
        if name in ('daily_room_visit','daily_room_like','daily_arcade_menu','daily_explore','exploration_quest'):
            from assistant_routine_tasks import run as run_routine_task
            try:return run_routine_task(self,name,v)
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
        if name=='shop_buy':
            from assistant_shops import ShopAdapter
            try:return ShopAdapter(self).buy(v)
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
        if name in ('equip_refine','equip_refine_confirm','equip_refine_auto'):
            from assistant_refinement import run
            try:return run(self,name,v)
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
        if name=='panel':return self.panel(v['feature'],v['pack_id']) if 'pack_id' in v else self.panel(v['feature'])
        if name in ('event_battle','event_sweep','monster_hunt'):
            from assistant_event_combat import CombatAdapter
            return CombatAdapter(self).run(name,v)
        if name=='gacha_history':
            from assistant_gacha import gacha_details
            return gacha_details(self.catalog,[],self.read('GachaLog',last_log_time=v['cursor']))
        if name in ('event_story','event_shop_buy','event_mini'):
            from assistant_events import EventAdapter
            try:return getattr(EventAdapter(self),{'event_story':'story','event_shop_buy':'buy','event_mini':'mini'}[name])(v)
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
        if name in ('statue','tower'):
            from assistant_daily_rewards import claim_daily_reward
            return claim_daily_reward(self,name)
        if name=='fishing_claim':
            from assistant_fishing import claim_fishing
            return claim_fishing(self,auto_sell=v.get('auto_sell',False))
        if name=='routine':return self.each(v['steps'],lambda step:self.run(step,{}))
        if name=='daily_run':
            return self.run_daily_plan(v)
        if name in ('daily_dating','daily_friendship'):
            from assistant_relationship_daily import run_daily_relationships
            return run_daily_relationships(self,kind='dating' if name=='daily_dating' else 'friendship',
                                           buy_deco=v.get('buy_deco',False),stopped=self.stopped,
                                           budget_remaining=v.get('budget_remaining'))
        if name=='relationship_claim':
            from assistant_relationship_daily import claim_daily_relationship_rewards
            return claim_daily_relationship_rewards(self,stopped=self.stopped)
        if name=='home':
            owner=integer(getattr(self.api.client,'owner_index',''))
            return dict(response=self.export(self.read('MyRoomUserInfo',target_owner_index=owner,all=True)))
        if name=='pull':return self.pull(v['group_id'],v['mode'],v.get('ticket_id'))
        if name=='free_all':
            info=self.read('GachaInfo');now=self.read('ServerNowTime').server_time
            if now<=0:raise AssistantCondition('服务器时间尚未确认，未发送抽卡请求。')
            plans=available_free_pulls(info,now)
            last_finished=None
            def claim(group_id):
                nonlocal last_finished
                if last_finished is not None:
                    delay=FREE_GACHA_INTERVAL-(time.monotonic()-last_finished)
                    if delay>0:time.sleep(delay)
                if self.stopped():raise Stopped()
                result=self.pull(group_id,'free',free_batch=True)
                last_finished=time.monotonic()
                return result
            return self.each([p['group_id'] for p in plans],claim)
        rewards=RewardFlow(self.api)
        if name=='mail':
            # The adapter asks server time first; no reliance on a stale capture.
            now=self.read('ServerNowTime').server_time
            self.begin();return self.verified(name,self.export(MailFlow(self.api).claim_all(now_ms=now)))
        if name=='dispatch_claim':
            self.begin();return self.verified(name,self.export(rewards.completed_dispatches()))
        if name=='cafeteria':
            from assistant_daily_rewards import claim_cafeteria
            return claim_cafeteria(self)
        if name in ('daily','weekly'):
            return self.claim_ready_missions(name)
        if name in ('events','event'):
            return self.claim_ready_missions('events',(v['event_id'],v['group_id']) if name=='event' else None)
        if name in ('passes','pass'):
            info=self.read('PassInfo');ids=[p.id for p in info.pass_info]
            if name=='pass':
                if v['pass_id'] not in ids:raise AssistantCondition('所选通行证已不在当前服务器状态中。')
                ids=[v['pass_id']]
            def claim(ident):
                current=self.read('PassInfo')
                plan=pass_details(ident,current,self.catalog,getattr(self.api.client,'login_context',{}))
                if not plan['claimable']:return dict(skipped=True,reason=plan['reason'],eligibility=plan)
                self.begin()
                try:value=rewards.pass_rewards(ident,before=current)
                except WorkflowFailure as exc:
                    if not exc.reconciliation_required:self.pending=False
                    raise
                return self.verified('pass',dict(eligibility=plan,response=self.export(value)))
            return self.each(ids,claim)
        if name=='attendance':
            from assistant_daily_rewards import claim_attendance
            return claim_attendance(self)
        if name=='totalwar':
            if not self.read('TotalWarRewardState').is_obtainable_daily_reward:return dict(skipped=True,reason='当前没有可领取的末日之书每日奖励')
            r=self.mutation('TotalWarReward');post=self.read('TotalWarRewardState')
            if post.is_obtainable_daily_reward:raise WorkflowFailure('TotalWarReward post-state',reconciliation_required=True)
            return self.verified(name,self.export(dict(response=r,post=post)))
        if name=='hunt':
            row=self.tables.rows('HuntDispatchTable').get((v['group_id'],v['id']))
            if row is None:raise AssistantCondition('设计表不存在所选狩猎关卡。')
            currency=hunt_currency(row,self.tables)
            before={n:self.read(n,**({'element_type':[currency]} if n=='ChargeCostInfo' else {}))
                    for n in ('ChargeCostInfo','HuntDispatchInfo','PackInfo','SkyWayInfo','HuntingGroundInfoList','ItemInfo','ServerNowTime')}
            plan=hunt_plan(row,before,self.tables,v['count'],context={n:self.facts[n] for n in before})
            if not plan['available']:raise AssistantCondition(plan['reason']+'；本地校验未通过，未发送扫荡请求。',plan)
            needed=plan['expected_cost'][0]['count'];available=free_balances(before['ChargeCostInfo'])[currency]
            # Freeze all preconditions before the single mutating send.
            self.begin()
            r=self.api.call('HuntDispatch',hunt_dispatch_group_id=v['group_id'],hunt_dispatch_id=v['id'],count=v['count'])
            diagnostic=dict(getattr(self.api.client,'last_result',{}))
            post={n:self.read(n,**({'element_type':[currency]} if n=='ChargeCostInfo' else {}))
                  for n in ('HuntDispatchInfo','ChargeCostInfo','ItemInfo')}
            after=free_balances(post['ChargeCostInfo']).get(currency)
            rejected=(diagnostic.get('http_status')==200 and type(diagnostic.get('error_type')) is int and diagnostic['error_type']!=0)
            unchanged=(before['HuntDispatchInfo'].SerializeToString(deterministic=True)==post['HuntDispatchInfo'].SerializeToString(deterministic=True)
                       and before['ItemInfo'].SerializeToString(deterministic=True)==post['ItemInfo'].SerializeToString(deterministic=True)
                       and after==available)
            if r is None:
                if rejected and unchanged:self.pending=False
                raise WorkflowFailure('HuntDispatch',reconciliation_required=not(rejected and unchanged),observation=post,diagnostics=diagnostic)
            if after!=available-needed:
                raise WorkflowFailure('HuntDispatch resource post-state mismatch',reconciliation_required=True,observation=post)
            # The free-only guard means stacked currency must not be debited.
            changes=[dict(type=currency,name=PAIRS[currency]['free_name'],before=available,after=after,delta=after-available)]
            return self.verified(name,self.export(dict(response=r,post=post,requested_ap=needed,resource_changes=changes,
                                                       eligibility=plan,validation='单次发送成功；免费资源实际扣除与请求一致，已重新查询库存和扫荡状态。')),
                                 checks=['free_resource_delta_matches','hunt_and_inventory_queried'])
        if name=='dispatch_start':
            chars=self.read('CharInfo')
            if v['character'] not in {int(c['index']) for c in self.dispatch_characters(chars)}:
                raise AssistantCondition('请选择当前持有、具有派遣天赋的角色。')
            before=self.read('DispatchInfo')
            now=self.read('ServerNowTime').server_time
            context=getattr(self.api.client,'state_context',{})
            plan=dispatch_plan(self.tables,chars,before,v['character'],v['ids'],now=now,
                               wallet=getattr(self.api.client,'wallet_snapshot',None),context=context)
            if not plan['available']:raise AssistantCondition(plan['reason']+'；未发送派遣请求。',plan)
            from assistant_healing import heal_if_needed
            try:heal_if_needed(self,chars,[v['character']])
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
            # Positive catalyst costs cannot reach this branch without an
            # independently audited post-balance source. A design-backed zero
            # cost can be fully checked through the current dispatch records.
            response=self.mutation('TalentSkillUse',**plan['request_parameters'])
            post=self.read('DispatchInfo')
            observed={r.id:r for r in post.dispatch_info}
            if any(i not in observed or observed[i].end_time<=now for i in v['ids']):
                raise WorkflowFailure('Dispatch start post-state',reconciliation_required=True,observation=post)
            return self.verified(name,self.export(dict(response=response,post=post,eligibility=plan)),
                                 checks=['selected_dispatches_started','zero_catalyst_cost'])
        if name=='arena':
            # A provider exception after matching must leave the UI locked for
            # reconciliation. No hand-entered victory or fallback settlement.
            return self.arena_match(v['tickets'],v.get('persistent_tickets',0))
        if name=='arena_batch':
            return self.arena_batch_run(v['tickets'],v['persistent_tickets'])
        snapshot=self.snapshot()
        if name in ('equipment_salvage','equip_lock','equip_upgrade','smelt','dismantle','upgrade_break','equip_use') and snapshot.equipment.HasField('equip_option_re_roll_info') and snapshot.equipment.equip_option_re_roll_info.inven_index>0:
            raise AssistantCondition('请先在装备工坊采用或保留待确认的属性精炼候选，再修改装备。')
        if name=='equipment_salvage':
            from assistant_equipment import salvage
            return salvage(self,snapshot,v)
        if name=='smelt':
            from assistant_smelting import run_smelt
            try:return run_smelt(self,v)
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
        flow=EquipmentFlow(self.api)
        mats={int(i):n for i,n in v.get('materials',{}).items()}
        if name=='craft':
            table='EquipmentMakingTable' if v['recipe_type']=='equipment' else 'AlchemyTable'
            row=self.tables.rows(table).get(v['recipe'])
            char=next((c for c in snapshot.characters.char_info if c.inven_index==v['character']),None)
            if row is None or char is None:raise AssistantCondition('配方或持有角色不存在。')
            ct=self.tables.get('CharTable',char.id);talent=self.tables.get('TalentTable',ct.talentId)
            if talent.classType!=(9 if v['recipe_type']=='equipment' else 8) or char.talent_level<row.talentLevel:
                raise AssistantCondition('所选角色的制作天赋或等级不满足配方要求。')
            need={}
            for t,i,n in zip(row.materialItemType,row.materialItemId,row.materialItemCount):
                if t not in (8,5,14):raise AssistantCondition('配方含尚未支持的支付类型，不能用其他资源替代。')
                need[t,i]=need.get((t,i),0)+n*v['count']
            selection={};now=self.read('ServerNowTime').server_time
            if now<=0:raise AssistantCondition('服务器时间尚未确认，不能校验制作材料有效期。')
            for (t,ident),count in need.items():
                for item in snapshot.items.item_info:
                    if item.type!=t or item.item_id!=ident or item.keep_flag or item.item_count<=0 or (item.expiry_time>0 and item.expiry_time<=now):continue
                    n=min(count,item.item_count);selection[item.item_unique_id]=n;count-=n
                    if count==0:break
                if count:raise AssistantCondition('当前未保护、未过期的配方材料不足。')
            params=dict(inven_index=v['character'],item_info=material_selection(snapshot,selection,now_ms=now))
            if v['recipe_type']=='equipment':params.update(making_id=v['recipe'],making_count=v['count'])
            else:params.update(alchemy_id=v['recipe'],alchemy_count=v['count'])
            from assistant_healing import heal_if_needed
            try:heal_if_needed(self,snapshot.characters,[v['character']])
            except ValueError as exc:raise AssistantCondition(str(exc)) from exc
            r=self.mutation('EquipMaking' if v['recipe_type']=='equipment' else 'Alchemy',**params)
            r=dict(response=r,items=self.read('ItemInfo'),equipment=self.read('EquipInfo'))
        elif name=='grow':
            self.begin();r=GrowthFlow(self.api).grow(snapshot,v['character'],mats)
        elif name=='nodes':
            costume=next((c for c in snapshot.costumes.costume_info if c.inven_index==v['costume']),None)
            char=next((c for c in snapshot.characters.char_info if c.inven_index==v['character']),None)
            if costume is None or char is None:raise AssistantCondition('角色或服装已不在库存中。')
            ct=self.tables.get('CostumeTable',costume.id);ch=self.tables.get('CharTable',char.id)
            if ct.useUniqueCharId!=ch.uniqueCharId:raise AssistantCondition('所选服装不属于这个角色。')
            nodes=self.tables.rows('CostumeNodeTable')
            active=set(costume.potential_id)
            for ident in v['ids']:
                row=nodes.get((costume.id,ident))
                if row is None or ident in active or any(i not in active for i in row.conditionNodeId):raise AssistantCondition('潜能节点不存在、已激活或前置节点未满足。')
                active.add(ident)
            self.begin();r=GrowthFlow(self.api).activate_nodes(snapshot,v['character'],v['costume'],v['ids'],mats)
        elif name=='equip_lock':
            self.begin();r=AccountInventory(self.api.client).set_equipment_locked(snapshot,v['equipment'],v['locked'])
            require_mutation(r,'EquipLock');post=self.read('EquipInfo')
            found=next((e for e in post.equip_info if e.inven_index==v['equipment']),None)
            if found is None or bool(found.lock_flag)!=v['locked']:raise WorkflowFailure('EquipLock post-state',reconciliation_required=True)
            r=dict(response=r,post=post)
        elif name=='item_keep':
            self.begin();r=AccountInventory(self.api.client).toggle_item_keep(snapshot,v['ids'])
            require_mutation(r,'ItemLock');post=self.read('ItemInfo')
            before={i.item_unique_id:bool(i.keep_flag) for i in snapshot.items.item_info}
            after={i.item_unique_id:bool(i.keep_flag) for i in post.item_info}
            if any(i not in after or after[i]==before[i] for i in v['ids']):raise WorkflowFailure('ItemLock post-state',reconciliation_required=True)
            r=dict(response=r,post=post)
        elif name=='equip_upgrade':
            if v['equipment'] not in {e.inven_index for e in snapshot.equipment.equip_info}:raise AssistantCondition('所选装备不在库存。')
            r=self.legacy('EquipUpgrade',inven_index=v['equipment'],item_info=material_selection(snapshot,mats))
            r=dict(response=r,post=self.read('EquipInfo'))
        elif name=='dismantle':
            self.begin();r=flow.dismantle(snapshot,v['ids'])
        elif name=='upgrade_break':
            selected=set(v['ids'])
            designs=self.tables.rows('EquipmentTable')
            if any(e.inven_index in selected and (row:=designs.get(e.base_info.id)) and row.isMonsterHunt
                   for e in snapshot.equipment.equip_info):
                raise AssistantCondition('魔兽装备无法批量强化后分解，请取消选择该装备。')
            self.begin();r=flow.upgrade_to_break(snapshot,v['ids'],v['target_level'])
        elif name=='equip_use':
            if len(v['ids'])!=5:raise AssistantCondition('必须为五个装备位置提供完整配置。')
            char=next((c for c in snapshot.characters.char_info if c.inven_index==v['character']),None)
            if char is None:raise AssistantCondition('当前角色不存在。')
            unique=self.tables.get('CharTable',char.id).uniqueCharId
            owned={e.inven_index:e for e in snapshot.equipment.equip_info}
            for slot,index in enumerate(v['ids']):
                if not index:continue
                equip=owned.get(index)
                if equip is None:raise AssistantCondition('所选装备不在当前库存。')
                row=self.tables.rows('EquipmentTable').get(equip.base_info.id)
                if row is None or row.slotType!=slot:raise AssistantCondition('装备类型与所选位置不符。')
                if row.privateUniqueCharId and row.privateUniqueCharId!=unique:raise AssistantCondition('专武不属于当前角色。')
                if equip.use_char and equip.use_char!=char.inven_index:raise AssistantCondition('装备正由其他角色使用，请先卸下，避免隐式改变其他角色装备。')
            self.begin();r=flow.apply_batch(snapshot,{v['character']:v['ids']})
            post=self.read('EquipInfo')
            actual={e.inven_index for e in post.equip_info if e.use_char==char.inven_index}
            if actual!={i for i in v['ids'] if i}:raise WorkflowFailure('EquipBatchUse equipment ownership post-state',reconciliation_required=True)
            r=dict(response=r,equipment=post)
        else:raise AssistantCondition('尚未支持的工作流。')
        return self.verified(name,self.export(r))

    def claim_ready_missions(self,name,selected=None):
        """Daily runner avoids speculative empty reward sends."""
        info=self.read('EventMissionInfo' if name=='events' else 'MissionInfo')
        entries=info.event_mission_info if name=='events' else info.mission_info
        if selected is not None and selected not in {(m.event_id,m.group_id) for m in entries}:
            raise AssistantCondition('所选活动任务组已不在当前服务器状态中。')
        rows={(r.groupType,r.groupId,r.id):r for r in self.tables.rows('MissionTable').values()}
        gt=2 if name=='events' else 0 if name=='daily' else 1
        ready=[]
        for m in entries:
            if name!='events' and m.group_type!=gt:continue
            if selected is not None and (m.event_id,m.group_id)!=selected:continue
            row=rows.get((gt,m.group_id,m.id))
            if row and not m.is_complete and m.value>=row.conditionValue:ready.append(m)
        if name=='events':
            groups=sorted({(m.event_id,m.group_id) for m in ready})
            if not groups:return dict(skipped=True,reason='当前没有进度达标且未领取的活动／通行证任务')
            context={n:self.read(n) for n in ('EventScheduleInfo','ServerNowTime')}
            allowed=[];skipped=[]
            for group in groups:
                valid,reason=event_mission_gate(*group,context,self.catalog,getattr(self.api.client,'login_context',{}))
                if valid:allowed.append(group)
                else:skipped.append(dict(event_id=str(group[0]),group_id=group[1],reason=reason))
            def claim(group):
                self.begin()
                try:value=RewardFlow(self.api).missions(2,group[1],group[0])
                except WorkflowFailure as exc:
                    if not exc.reconciliation_required:self.pending=False
                    raise
                expected={(m.event_id,m.group_id,m.id) for m in ready if (m.event_id,m.group_id)==group}
                confirmed={(m.event_id,m.group_id,m.id) for m in value[1].event_mission_info if m.is_complete}
                if not expected <= confirmed:
                    raise WorkflowFailure('Event mission claim postcheck',reconciliation_required=True)
                return self.verified('event',self.export(value),['all_selected_ready_event_missions_claimed'])
            return dict(claimed=self.each(allowed,claim),locked=skipped)
        return self.claim_period_missions(name,gt,info,rows)

    def claim_period_missions(self,name,gt,info,rows):
        """Claim to a bounded fixed point; never resend an unverified claim."""
        from mission_rules import mission_sections
        reset_field='daily_mission_reset_time' if gt==0 else 'weekly_mission_reset_time'
        reset=getattr(info,reset_field)
        results=[];attempted=set();post=info
        def check_period(value):
            if getattr(value,reset_field)!=reset:
                raise WorkflowFailure('Mission period changed during claim',reconciliation_required=True,observation=value)
        # Every iteration must claim at least one previously unattempted task.
        # The design table bounds the number of legitimate dependency rounds.
        for _ in range(len(rows)+1):
            if self.stopped():raise Stopped()
            ready=[m for m in post.mission_info if m.group_type==gt and not m.is_complete
                and (gt,m.group_id,m.id) in rows and m.value>=rows[(gt,m.group_id,m.id)].conditionValue]
            if not ready:break
            gid=min(m.group_id for m in ready)
            expected={(m.group_id,m.id) for m in ready if m.group_id==gid}
            if expected & attempted:
                raise WorkflowFailure('Mission claim made no stable progress',reconciliation_required=True,observation=post)
            self.begin()
            try:
                value=RewardFlow(self.api).missions(gt,gid,expected=expected,period_reset=reset)
            except WorkflowFailure as exc:
                if not exc.reconciliation_required:self.pending=False
                raise
            post=value[1];check_period(post)
            confirmed={(m.group_id,m.id) for m in post.mission_info if m.group_type==gt and m.is_complete}
            if not expected<=confirmed:
                raise WorkflowFailure('Mission claim postcheck',reconciliation_required=True,observation=post)
            attempted.update(expected)
            results.append(self.verified(name,self.export(value),['all_selected_ready_missions_claimed','mission_period_unchanged']))
        else:
            raise WorkflowFailure('Mission dependency round limit',reconciliation_required=True,observation=post)
        sections={r['id'] for r in mission_sections(post,self.tables,gt) if r['status']=='claimable'}
        if sections:
            if self.stopped():raise Stopped()
            # Recheck immediately before a stage claim, including the reset marker.
            post=self.read('MissionInfo')
            if getattr(post,reset_field)!=reset:
                raise AssistantCondition('任务周期刚刚重置，请刷新后重新领取。')
            sections={r['id'] for r in mission_sections(post,self.tables,gt) if r['status']=='claimable'}
            if sections:
                response=self.mutation('MissionSectionReward',group_type=gt,is_all=True)
                after=observe_after('MissionSectionReward',lambda:self.read('MissionInfo'))
                check_period(after)
                confirmed={r.id for r in after.mission_section_reward_info if r.group_type==gt}
                if not sections<=confirmed:
                    raise WorkflowFailure('Mission section reward postcheck',reconciliation_required=True,observation=after)
                results.append(self.verified(name,self.export(dict(response=response,post=after)),
                    ['all_ready_sections_claimed','mission_period_unchanged']))
        return results or dict(skipped=True,reason='当前没有可领取的任务或阶段奖励')


def feature_registry():
    result=[]
    overrides={'DispatchInfo':'dispatch','TalentSkillUse':'dispatch',
        'CashShopInfo':'shops','CashShopPurchaseCountInfo':'shops','CashShopBuy':'shops',
        'PackEventStoryInfo':'activities','PackEventStoryClear':'activities',
        'SquareRewardInfo':'routine','SquareReward':'routine','StatueHitInfo':'routine'}
    overrides.update({'LifeUserInfo':'life','LifeHelperRewardInfo':'life',
                      'SpineInteractionAchievementInfo':'life','PackJamEvent':'life'})
    overrides.update({n:'permanent' for n in ROUTES if n.startswith(('TotalWar','Colosseum','EvilCastle')) and n not in ('TotalWarRewardState','TotalWarReward','EvilCastleDailyRewardState','EvilCastleDailyReward')})
    for f in FEATURES:
        routes=[n for n,r in ROUTES.items() if overrides.get(n)==f['id'] or (n not in overrides and r['module'] in f['modules'])]
        result.append({**f,'routes':routes,'query':f['id'] in QUERY_ROUTES})
    return result
