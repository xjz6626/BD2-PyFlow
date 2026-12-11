r"""WebUI for current captured APIs and relationship workflows.

Start from the repository root: .venv\Scripts\python.exe -X utf8 backend/webui.py
Opening the page, searching names and preparing a call never contacts the game.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, is_dataclass
from datetime import datetime
import hmac
import hashlib
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import secrets
import socket
import threading
import time
import traceback
from urllib.parse import urlsplit

from flask import Flask, abort, g, jsonify, redirect, render_template, request, send_from_directory
from google.protobuf.message import Message

import protos_pb2 as pb
from neon_auth import LoginError
from captured_api import CapturedAPI, MANIFEST, ARCHIVE_MANIFEST, SOURCE_MANIFEST, FISH_MANIFEST, ROUTES
from game_catalog import NameCatalog, CURRENCIES, ROOT
from game_workflows import require, require_mutation, WorkflowFailure, WorkflowPrecondition, BattleTeamPrecondition
from battle_engine.targeting import UnsupportedBattleMechanism
from battle_engine.inputs import BattleInputError
from relationship_cli import connect
from relationship_journal import RelationshipJournalClient
from relationship_module import RelationshipService, RelationshipCondition, RelationshipAction
from config import APP_VERSION, BUNDLE_VERSION
from api_client import PUBLIC_CONFIG_ENDPOINTS
from webui_support import public_request, response_rewards, failure_category, permanent_daily_outcome
from login_support import login_failure_details
from assistant_cache import QueryCache, PanelAPI, INVALIDATIONS, data_version
from assistant_resources import PAIRS
from content_adapter import LOCAL_OPERATIONS
import runtime_content
from assistant_recovery import RecoveryCondition, recovery_descriptor, reconcile_hunt, arena_not_started
from assistant_service import (AssistantService, AssistantCondition, Stopped,
    normalize as normalize_workflow, settings as normalize_settings,
    feature_registry, ROUTINE_STEPS, DAILY_STEPS, DAILY_DEFAULTS, OPERATIONS, QUERY_ROUTES)

MODULE_LABELS = dict(account='账号与道具',battle='普通战斗',cafeteria='餐厅',characters='角色与服装',
    collection='图鉴与外观',dating='好感度与约会',dispatch='派遣与狩猎',equipment='装备',events='活动',
    fishing='钓鱼',gacha='抽卡',guild='公会',housing='小屋',mail='邮件',map='地图与卡带',
    minigames='小游戏',missions='任务与通行证',pvp='镜中之战（竞技场）',raids='末日之书与恶魔城',session='会话与公告',crafting='炼金与制作',
    life='生活世界',items='库存道具')

# Reviewed query list. Neither suffix matching nor absence of parameters makes
# an endpoint read-only (Attendance/AllCharRefresh/matching are counterexamples).
READ_ONLY = set('''AttendanceInfo CashBonusInfo CashShopInfo ColosseumUserInfo DailyStoryInfo FriendInfoList
ItemInfo MasterTitleInfo PersonalInfo RecipeInfo RoomChatReportAndBlockInfo RootSortIdInfo SeasonRewardInfo
SkyWayInfo SkyWayScheduleInfo TutorialInfo BattleRecordInfo SupporterBattleInfo CafeteriaInfo
CafeteriaRegularCostumeNoteInfo CharAwakeInfo CharInfo CharPartnerInfo CharScoutInfo ChargeCostInfo
CostumeInfo DeckCostumeSettingInfo DeckInfo AvatarInfo AvatarShopWishListInfo IdCardPresetInfo MyLikeInfo
PictorialBookInfo PrestigeSkinInfo SpineInteractionAchievementInfo DatingInfo FriendshipInfo
FriendshipSpecialEpisodeInfo DispatchInfo HuntDispatchInfo HuntingGroundInfo HuntingGroundInfoList
EquipInfo EquipPresetInfo PresetInfo CommunityRewardInfo EventExchangeInfo EventHubInfo EventMissionInfo
EventRewardHistory EventScheduleInfo FireWorksInfo MiniEventHubInfo SquareRewardInfo FishingCollectionInfo
FishingInfo FishingItemInfo FishingTrapInfo GachaInfo GuildInfo GuildInitInfo GuildNoticeInfo LifeHelperRewardInfo
LifeUserInfo MyRoomItemInfo MyRoomUserInfo CashMailInfo MailHistoryInfo MailInfo FieldDeckInfo FieldObjectInfo
FieldTrapInfo MonsterInfo PackEventBattleInfo PackEventStoryInfo PackInGameInfo PackInfo PackPreviewInfo
QuestMaxClearInfo StatueHitInfo TodayQuestInfo WaypointInfo MiniGameDefenseInfo MiniGameHubInfo
MiniGameRouletteInfo AchievementInfo MissionInfo PassInfo PvpBattleDeckInfo PvpBattleHistory
PvpBattleOnceRewardInfo PvpBattleUserInfo EvilCastleDailyRewardState EvilCastleTowerInfo MonsterHuntDeckInfo
MonsterHuntPresetInfo MonsterHuntScheduleInfo MonsterHuntUserInfo TotalWarRewardState BalanceVersionCheck
NoticeInfo ScheduleInfo ServerNowTime MiniGameBingoInfo MiniPuzzleInfo GachaLog CashShopPurchaseCountInfo MaintenanceInfo ServerInfo BattleVerifyState'''.split())
READ_ONLY.update(('MyRoomSearchRecommend', 'PopularCostumeInfo'))
READ_ONLY.update(('FishingShopBuyInfo','LifeInfo','LifeShopBuyInfo','SpineInteractionRewardInfo','MiniGameBoardInfo'))
READ_ONLY.update(('MiniGameSichuanInfo','MiniGameSichuanUserRecordInfo','FieldObjectPreview','FieldObjectRewardList',
    'TotalWarInfo','TotalWarDeckInfo','TotalWarDeckPresetInfo','TotalWarContentsItemRenew',
    'ColosseumDeckInfo','ColosseumBlessInfo','ColosseumBattleHistory','ColosseumPromotionRewardInfo',
    'ColosseumPresetInfo','ColosseumContentsItemRenew','EvilCastleInfo','EvilCastleRogueLikeInfo',
    'EvilCastleRogueLikeGiveUpInfo','EvilCastleRogueLikeAllUserScoreInfo'))
MANAGED = {'LoginUser':'使用右上角“登录”，凭据仅由服务端缓存读取。',
    'QuickBattle':'活动扫荡需核对当前日程、挑战完成状态和免费次数；请使用活动扫荡或一键日常。',
    'BattleEnd':'结算只能使用战斗引擎独立计算的结果；请使用已有战斗工作流。',
    'PvpBattleEnd':'结算只能使用战斗引擎独立计算的结果；请使用已有竞技场工作流。'}
MANAGED['MonsterHuntChangeTeam']='请在活动中心使用魔兽狩猎完整流程，自动换队并核对原局。'
for _routes, _page in (
    (('FishingBoatSkinBuy','FishingBoatSkinSet','FishingShopSell','FishingShopBuy','FishingRodSet','LifeWorldChoice'), '生活与收藏'),
    (('EquipSmelting',), '装备工坊'), (('MiniGameBoardPlay',), '活动中心'),
    (('UseRandomBox','UseResourceItem'), '角色与库存'), (('CostumeAllRounderUpgrade',), '角色养成'),
    (('PackJamEvent',), '生活与收藏'),
):
    MANAGED.update((n, '请在“'+_page+'”中选择目标，确认后执行。') for n in _routes)
for _name in ('FriendshipCounseling','FriendshipGift','FriendshipSpecialEpisodeClear','DatingMessageUpdate',
              'DatingEpisodeClear','DatingMessageReward','DatingApBuy','CharPartnerReward','CharPartnerStoryReward'):
    MANAGED[_name]='请在“好感度与约会”使用当前状态驱动的操作，执行后自动核对。'
ROUTE_LABELS = {
    'CharInfo':'持有角色','CostumeInfo':'持有服装','EquipInfo':'装备库存','ItemInfo':'道具库存',
    'FriendshipInfo':'好感进度','DatingInfo':'约会进度','FriendshipSpecialEpisodeInfo':'特殊剧情进度',
    'CharPartnerInfo':'旧伙伴进度','ChargeCostInfo':'可恢复次数','ServerNowTime':'服务器时间',
    'GachaInfo':'当前卡池','MailInfo':'收件箱','MailOpen':'领取邮件','PackInfo':'卡带进度',
    'PackPreviewInfo':'卡带预览','MissionInfo':'任务进度','AchievementInfo':'成就进度',
    'FriendshipCounseling':'咨询','FriendshipGift':'赠送礼物','DatingApBuy':'购买约会次数',
    'DatingEpisodeClear':'完成约会章节','DatingMessageUpdate':'推进约会聊天','DatingMessageReward':'领取聊天礼物',
    'FriendshipSpecialEpisodeClear':'完成特殊剧情','LoginUser':'刷新登录','PvpBattleMatching':'竞技场匹配',
    'PvpBattleEnd':'竞技场结算','GachaBuy':'抽卡','EquipBreak':'分解装备','CharGrowth':'角色成长',
    'AlchemyBatch':'批量炼金','EquipMaking':'制作装备','MiniGameBingoInfo':'宾果活动信息',
    'TalentSkillUse':'使用角色天赋','CharHealing':'复活所选角色','TimePause':'暂停／恢复状态','MaintenanceInfo':'版本与资源信息','ServerInfo':'服务器配置',
}
ROUTE_LABELS.update(dict(
    MonsterHuntChangeTeam='魔兽自动换队',
    Attendance='领取登录奖励',AttendanceInfo='登录奖励记录',CashBonusInfo='充值赠礼信息',CashShopInfo='商店信息',
    ColosseumUserInfo='角斗场状态',DailyStoryInfo='每日剧情',FriendInfoList='好友列表',MasterTitleInfo='收藏称号',
    PersonalInfo='个人信息',RecipeInfo='已知配方',RoomChatReportAndBlockInfo='聊天屏蔽列表',RootSortIdInfo='排序配置',
    SeasonRewardInfo='赛季奖励信息',SkyWayInfo='天路进度',SkyWayScheduleInfo='天路日程',TutorialInfo='教程进度',
    BattleEnter='进入普通战斗',BattleStart='开始普通战斗',BattleEnd='普通战斗结算',BattleExit='退出当前战斗',
    BattleVerifyState='当前战斗状态',BattleRecordInfo='战斗记录',SupporterBattleInfo='助战信息',
    CafeteriaCumulativeReward='领取餐厅累计收益',CafeteriaInfo='餐厅状态',CafeteriaRegularCostumeInteractionAllReward='领取餐厅互动奖励',
    CafeteriaRegularCostumeNoteInfo='餐厅常客笔记',AllCharRefresh='恢复全体角色',CharAwakeInfo='觉醒进度',
    CharScoutInfo='招募状态',CharSpecialScoutBuy='特殊招募',CostumeNodeActivation='激活服装潜能',
    DeckCostumeSettingInfo='战队服装设置',DeckInfo='当前战队',DeckSave='保存战队',
    CharPartnerReward='领取伙伴阶段奖励',CharPartnerStoryReward='领取伙伴故事奖励',
    AvatarInfo='头像与外观',AvatarShopWishListInfo='外观愿望单',IdCardPresetInfo='名片预设',MyLikeInfo='收到的点赞',
    PictorialBookInfo='图鉴记录',PrestigeSkinInfo='尊贵外观',SpineInteractionAchievementInfo='互动成就',
    DispatchInfo='当前派遣',HuntDispatch='副本扫荡',HuntDispatchInfo='狩猎派遣状态',
    HuntingGroundInfo='所选狩猎场状态',HuntingGroundInfoList='狩猎场进度',
    EquipBatchUse='批量穿戴装备',EquipPresetInfo='装备预设',EquipSequenceSmelting='连续强化级别精炼',
    EquipUpgradeToBreakAuto='升级后自动分解',PresetInfo='预设信息',PresetUse='使用预设',
    CommunityRewardInfo='社区奖励资格',EventExchangeInfo='活动兑换信息',EventHubInfo='活动中心',
    EventMissionInfo='活动任务进度',EventRewardHistory='活动奖励记录',EventScheduleInfo='活动日程',
    FireWorksInfo='烟花活动信息',MiniEventHubInfo='小型活动中心',SquareReward='领取广场奖励',SquareRewardInfo='广场奖励资格',
    FishingCollectionInfo='钓鱼图鉴',FishingInfo='钓鱼状态',FishingItemInfo='钓鱼道具',FishingTrapInfo='捕鱼装置状态',
    FishingShopBuyInfo='钓鱼商店限购',FishingShopBuy='购买钓鱼商品',FishingShopSell='出售选中的鱼',
    FishingRodSet='装备鱼竿',FishingBoatSkinBuy='购买渔船外观',FishingBoatSkinSet='使用渔船外观',
    FishingVoyageStart='开始钓鱼航程',FishingVoyageEnd='结束钓鱼航程',FishingCasting='钓鱼抛竿',
    FishingBiteStart='鱼咬钩',FishingBiteFishStaminaUpdate='鱼体力状态',FishingBiteEnd='钓鱼结算',
    LifeInfo='生活世界详情',LifeShopBuyInfo='生活商店限购',LifeWorldChoice='选择生活世界',
    EquipSmelting='单次强化级别精炼',MiniGameBoardInfo='活动棋盘进度',MiniGameBoardPlay='活动棋盘走格',
    UseRandomBox='打开库存箱子',UseResourceItem='使用资源道具',CostumeAllRounderUpgrade='服装万能突破',
    SpineInteractionRewardInfo='互动奖励状态',SpineInteractionAchievementSave='记录互动成就',TutorialClear='教程完成回执',
    FishingTrapCumulativeReward='领取捕鱼累计收益',GuildInfo='公会信息',GuildInitInfo='公会概况',
    GuildNoticeInfo='公会公告',GuildRaidSeasonReward='领取公会讨伐赛季奖励',LifeHelperRewardInfo='生活助手奖励',
    LifeUserInfo='生活信息',MyRoomItemInfo='小屋家具库存',MyRoomUserInfo='小屋状态',
    CashMailInfo='付费邮件',MailHistoryInfo='邮件领取记录',ActiveMap='激活地图',FieldDeckInfo='野外战队',
    FieldObjectInfo='地图对象状态',FieldObjectReward='领取地图对象奖励',FieldTrapInfo='地图陷阱状态',
    MonsterInfo='当前地图怪物',PackEventBattleInfo='卡带活动战斗进度',PackEventStoryInfo='卡带活动故事进度',
    PackInGameInfo='当前卡带信息',PackJamEvent='卡带突发事件',QuestClear='完成当前任务',
    QuestMaxClearInfo='任务最高完成进度',QuestUpdate='更新任务进度',SaveUserPosition='保存地图位置',
    StatueHitInfo='神像交互记录',StatueObjectReward='领取神像奖励',TodayQuestInfo='今日委托',WaypointInfo='传送点',
    MiniGameDefenseInfo='防守小游戏信息',MiniGameHubInfo='小游戏中心',MiniGameRouletteDraw='转盘抽取',
    MiniGameRouletteInfo='转盘活动状态',AchievementClear='领取成就奖励',AchievementInfo='成就进度',
    MissionClear='领取任务奖励',MissionSectionReward='领取任务阶段奖励',PassInfo='当前通行证',PassReward='领取通行证奖励',
    PvpBattleDeckInfo='竞技场战队',PvpBattleHistory='竞技场战绩',PvpBattleOnceRewardInfo='竞技场首次奖励',
    PvpBattleUserInfo='竞技场账号状态',EvilCastleDailyReward='领取恶魔城日常奖励',
    EvilCastleDailyRewardState='恶魔城领奖资格',EvilCastleTowerInfo='恶魔城进度',
    MonsterHuntDeckInfo='魔兽战队',MonsterHuntPresetInfo='魔兽预设',MonsterHuntScheduleInfo='魔兽日程',
    MonsterHuntUserInfo='魔兽账号进度',TotalWarReward='领取末日之书每日奖励',TotalWarRewardState='末日之书领奖资格',
    BalanceVersionCheck='数据版本检查',LoginEvent='登录事件',NoticeInfo='游戏公告',
    SaveTotalBattlePower='保存总战力',ScheduleInfo='全局日程'))
FIELD_LABELS = dict(inven_index='库存索引',char_inven_index='角色库存索引',costume_inven_index='服装库存索引',
    costume_id='服装 ID',group_id='组 ID',id='配置 ID',item_info='道具选择',element_type='次数类型列表',
    pack_id='卡带 ID',select_count='读取数量',start_inven_index='起始库存索引',all='读取全部',
    count='数量',buy_count='购买次数',use_item_info='支付道具',select_index='选项序号',session_id='会话 ID',
    alchemy_id='炼金配方 ID',alchemy_count='炼金次数',making_id='制作配方 ID',making_count='制作次数',
    object_id='当前对象 ID 列表',food_index='料理库存索引',action_type='暂停动作类型')
DEFAULTS = {'ChargeCostInfo':{'element_type':[41,71]},'MailInfo':{'start_inven_index':'0','select_count':50},
            'PopularCostumeInfo':{'content_type':6},
            'FriendInfoList':{'all':True},
            'MaintenanceInfo':{'market_type':4,'version':APP_VERSION,'bundle_version':BUNDLE_VERSION}}
SECRET_KEY = re.compile(r'^key$|token|cookie|password|secret|user_?key|access_?key|session_?key|authorization|encryption|private_?key|user_?id',re.I)


def safe(value):
    if isinstance(value,dict):
        return {str(k):'[已隐藏]' if SECRET_KEY.search(str(k)) else safe(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [safe(v) for v in value]
    if isinstance(value,int) and not isinstance(value,bool) and abs(value)>9007199254740991:return str(value)
    if isinstance(value,Message):raise TypeError('Messages must be annotated before export')
    if is_dataclass(value):return safe(asdict(value))
    if value is None or isinstance(value,(str,int,float,bool)):return value
    raise TypeError('Unsupported public export type: '+type(value).__name__)


def fields_schema(descriptor, depth=0):
    result=[]
    for f in descriptor.fields:
        if f.name=='seq' or SECRET_KEY.search(f.name):continue
        row=dict(name=f.name,label=FIELD_LABELS.get(f.name,f.name),repeated=f.is_repeated,
                 type=f.type,number=f.number)
        if f.enum_type:row['options']=[dict(name=v.name,value=v.number) for v in f.enum_type.values]
        if f.message_type:
            row['message']=f.message_type.name
            if depth<2:row['fields']=fields_schema(f.message_type,depth+1)
        result.append(row)
    return result


def routes_public():
    captured={r['name'] for r in MANIFEST['routes'] + FISH_MANIFEST['routes']}
    archived={r['name'] for r in ARCHIVE_MANIFEST['routes']}
    return [dict(name=n,label=ROUTE_LABELS.get(n,n),module=r['module'],module_label=MODULE_LABELS[r['module']],
        path=r['path'],request=r['request'],response=r['response'],fields=fields_schema(getattr(pb,r['request']).DESCRIPTOR),
        mode='managed' if n in MANAGED else 'query' if n in READ_ONLY else 'mutation',
        note=MANAGED.get(n,'' if n in READ_ONLY else '此底层变更尚无独立的完整资格／支付／后查流程；请使用对应功能页的业务按钮。保留协议绑定供定位，不提供盲发入口。'),
        enabled=n in READ_ONLY,captured=n in captured,archived=n in archived,defaults=DEFAULTS.get(n,{}),
        captured_versions=r.get('captured_versions',[]),current_wire_compatible=r.get('current_wire_compatible'),
        capture_pairs=r.get('validation',{}).get('capture_pairs',0),
        preconditions=r.get('preconditions',[]),source_tokens=r.get('builder_tokens',[])) for n,r in ROUTES.items()]


class Busy(ValueError):pass


def connect_public(directory,**_):
    return CapturedAPI(RelationshipJournalClient({},directory,allow_anonymous=True)),None


class WebController:
    def __init__(self,catalog=None,connector=connect,evidence=None,public_connector=None):
        self.catalog=catalog or NameCatalog()
        self.connector=connector
        self.public_connector=public_connector or (connect_public if connector is connect else connector)
        self.evidence=Path(evidence or ROOT/'local-validation'/datetime.now().strftime('%Y-%m-%d')/'webui/live')
        self.settings_path=(Path(evidence)/'settings.private.json') if evidence else ROOT/'local-validation/webui-settings.private.json'
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='bd2-webui')
        self.lock=threading.RLock()
        self.jobs={}
        self.active=None
        self.intents={}
        self.snapshot=None
        self.panels={}
        self.stop_event=threading.Event()
        self.preferences={'routine_steps':[s['id'] for s in ROUTINE_STEPS if s['default']]}
        if self.settings_path.exists():
            self.preferences=normalize_settings(json.loads(self.settings_path.read_text(encoding='utf-8')))
        self.reconciliation_required=False
        self.session=None
        self.user=None
        # Identity-bound login facts outlive a wallet observation. A successful
        # mutation must invalidate money without erasing the pack hint needed
        # by read-only map panels; this never authorizes a map action/payment.
        self.login_pack_context={}
        self.wallet_current=False
        self.logged_in_at=None
        self.login_context={}
        self.pending_path=(Path(evidence)/'pending.private.json') if evidence else ROOT/'local-validation/webui-pending.private.json'
        self.wallet_login_path=self.pending_path.with_name('webui-wallet-login.private.json')
        self.pending_case=json.loads(self.pending_path.read_text(encoding='utf-8')) if self.pending_path.exists() else None
        if arena_not_started(self.pending_case,READ_ONLY):
            self.pending_path.write_text('null',encoding='utf-8')
            self.pending_case=None
        if self.pending_case and self.pending_case.get('kind')=='login-rewards':
            ledger=Path(self.pending_case['evidence'])/'ledger.private.json'
            if ledger.exists():
                sent=json.loads(ledger.read_text(encoding='utf-8'))
                if sent and all(r.get('path','').lstrip('/') in READ_ONLY or r.get('path')=='/LoginUser' for r in sent):
                    # The durable journal records before transport. This marker
                    # was written but no reward request was ever begun.
                    self.pending_path.write_text('null',encoding='utf-8')
                    self.pending_case=None
        self.reconciliation_required=bool(self.pending_case)
        self.history_path=(Path(evidence)/'history.private.json') if evidence else ROOT/'local-validation/webui-history.private.json'
        if self.history_path.exists():
            history=json.loads(self.history_path.read_text(encoding='utf-8'))
            self.jobs={j['id']:j for j in history[-50:] if j.get('state')!='running'}
        self.offline_api=CapturedAPI.anonymous()
        self.cache=None
        self.sync_tasks={}
        self.sync_status={}
        self.background_active=None
        self.restart_context=None
        self.data_version=data_version(self.catalog.tables)
        self.session_restore_error=None
        # Restoring a previously explicit login does not call LoginUser or
        # Attendance. Tests/custom connectors must remain entirely isolated.
        if connector is connect and evidence is None:self.restore_explicit_session()

    def restore_explicit_session(self):
        import config
        self.login_pack_context={}
        path=Path(config.SESSION_CACHE_FILE)
        if not path.is_file():return
        session=json.loads(path.read_text(encoding='utf-8'))
        if self.wallet_login_path.is_file():
            reference=json.loads(self.wallet_login_path.read_text(encoding='utf-8'))
            response=Path(reference.get('evidence',''))/'login-response.private.pb'
            if response.is_file():
                login=pb.LoginUserResponse.FromString(response.read_bytes())
                if (login.user_info.user_key==session.get('user_key') and
                    str(login.user_info.owner_index)==str(session.get('owner_index'))):
                    self.session=session;self.user=login.user_info;self.wallet_current=False
                    WebController.bind_login_pack(self,login.user_info)
                    self.logged_in_at=reference.get('observed_at')
                    self.login_context={'newbie_pass_step':login.user_info.newbie_pass_step}
                    self.attach_cache(login.user_info,self.logged_in_at or '')
                    return
        for job in reversed(list(self.jobs.values())):
            if job.get('name')!='login' or job.get('state')!='succeeded':continue
            evidence=ROOT/job.get('evidence','')
            response=evidence/'login-response.private.pb'
            if not response.is_file():continue
            login=pb.LoginUserResponse.FromString(response.read_bytes())
            if (login.user_info.user_key!=session.get('user_key') or
                str(login.user_info.owner_index)!=str(session.get('owner_index'))):
                return
            self.session=session
            self.user=login.user_info
            WebController.bind_login_pack(self,login.user_info)
            self.wallet_current=False
            self.logged_in_at=job.get('finished_at',job.get('started_at'))
            self.login_context={'newbie_pass_step':login.user_info.newbie_pass_step}
            self.attach_cache(login.user_info,job.get('started_at',''))
            return

    def bind_login_pack(self,user):
        """Remember only a real login's pack hint, bound to this session owner."""
        self.login_pack_context={}
        owner=str((getattr(self,'session',None)or{}).get('owner_index',''))
        if (isinstance(user,pb.UserDBInfo)and user.owner_index>0
                and str(user.owner_index)==owner and user.last_play_pack_id>0):
            self.login_pack_context=dict(owner_index=owner,pack_id=user.last_play_pack_id)

    def current_login_pack(self):
        context=getattr(self,'login_pack_context',{})or{}
        owner=str((getattr(self,'session',None)or{}).get('owner_index',''))
        cache=getattr(self,'cache',None)
        if (not owner or context.get('owner_index')!=owner
                or cache is not None and str(cache.account)!=hashlib.sha256(owner.encode()).hexdigest()[:24]):
            return 0
        pack=context.get('pack_id',0)
        return pack if type(pack)is int and pack>0 else 0

    def attach_cache(self,user,observed_at):
        manager=getattr(self,'auth_manager',None)
        root=manager.store.root.parent/'query-cache' if manager else ROOT/'local-validation/webui-cache'
        self.cache=QueryCache(root,str(user.owner_index),self.data_version)
        from assistant_wallet import login_wallet_snapshot
        if not self.cache.data['wallet'] or self.cache.data['wallet'].get('observed_at')!=observed_at or 'source' not in self.cache.data['wallet']:
            self.cache.data['wallet']=login_wallet_snapshot(user,observed_at,account=self.cache.account,data_version=self.data_version)
        self.panels=self.cache.data['panels']
        self.snapshot=self.cache.data.get('snapshot')
        self.cache.save()

    def observe_queries(self,api):
        api.client.wallet_snapshot=self.cache.data['wallet'] if self.cache else None
        api.client.state_context=dict(account=self.cache.account if self.cache else None,data_version=self.data_version)
        def response(path,request,value):
            name=path.lstrip('/')
            if self.cache and name in READ_ONLY:
                from google.protobuf.json_format import MessageToDict
                params=MessageToDict(request,preserving_proto_field_name=True)
                params.pop('seq',None)
                self.cache.put(name,params,value)
            elif self.cache:
                # Invalidate at the actual successful mutation boundary, so
                # preflight results never survive as post-payment balances.
                self.cache.invalidate(INVALIDATIONS.get((self.pending_case or {}).get('name'),set(READ_ONLY)))
                self.cache.data['wallet']['validity']='stale'
        api.client.on_response=response

    def recovery(self):
        try:
            return recovery_descriptor(self.pending_case,READ_ONLY)
        except (OSError,ValueError,KeyError,TypeError):
            return dict(operation='unknown',label='原操作证据暂时无法读取，可以在操作记录查看或放弃旧操作。',
                        action=None,can_resume=False)

    def abandonment(self):
        """Bind a local discard to this account's current unresolved work."""
        jobs=[]
        for job in self.jobs.values():
            if job.get('resolved_by') or job.get('state') in ('running','restarting'):
                continue
            status=((job.get('result') or {}).get('daily_summary') or job.get('daily_summary') or {}).get('status')
            incomplete_daily=job.get('name') in ('daily_run','daily_resume') and status not in ('completed','completed_with_skips')
            failed=job.get('state') in ('failed','stopped')
            if (incomplete_daily or failed and (job.get('reconciliation_required') or
                    job.get('name')=='exploration_quest' or '已停止后续步骤，请核对当前状态' in (job.get('error') or ''))):
                jobs.append(job['id'])
        if not (self.pending_case or self.reconciliation_required or jobs):
            return None
        payload=json.dumps([self.pending_case,self.reconciliation_required,jobs],sort_keys=True,ensure_ascii=False)
        return dict(token=hashlib.sha256(payload.encode()).hexdigest(),jobs=jobs)

    def abandon_recovery(self,token):
        from content_update import write
        with self.lock:
            if self.active or self.background_active or self.sync_tasks or getattr(self,'auth_busy',False) or self.content_deployment_pending():
                raise Busy('有操作、查询或授权正在进行，请等它结束后再放弃旧操作。')
            current=self.abandonment()
            if not current or not hmac.compare_digest(current['token'],token):
                raise Busy('待处理的旧操作已变化，请刷新后再确认。')
            stamp=datetime.now().astimezone().isoformat()
            archive=self.pending_path.parent/'abandoned-recovery'/(secrets.token_hex(8)+'.private.json')
            job_ids=set(current['jobs'])
            jobs={i:dict(job,resolved_by='已放弃旧操作',abandoned_at=stamp) if i in job_ids else job
                  for i,job in self.jobs.items()}
            try:
                write(archive,dict(abandoned_at=stamp,pending=self.pending_case,jobs=current['jobs']))
                write(self.history_path,list(jobs.values()))
                self.jobs=jobs
                self.persist_pending(None)
            except OSError as exc:
                raise AssistantCondition('旧操作归档未完成，请检查本地存储后刷新状态。') from exc
            self.reconciliation_required=False
            self.intents.clear()
            self.snapshot=None
            self.wallet_current=False
            self.panels={}
            self.sync_status={}
            if self.cache:
                self.cache.invalidate(READ_ONLY)
                self.cache.data.update(panels={},snapshot=None)
                self.cache.data['wallet']['validity']='stale'
                try:self.cache.save()
                except OSError:pass
            return dict(message='已放弃旧操作并解锁。下一次操作会重新查询当前库存或进度。',
                        network_requests_sent=0,mutation_requests_sent=0,abandoned_jobs=len(job_ids))

    def exploration_resume_case(self,job_id=None):
        """Select one explicit historical job; never discover a latest folder."""
        if job_id is None:
            if (self.pending_case or {}).get('name')!='exploration_quest':
                raise AssistantCondition('没有可继续的手动探索原任务。')
            return dict(self.pending_case),None
        job=self.jobs.get(job_id)
        if (not job or job.get('id')!=job_id or job.get('name')!='exploration_quest'
            or job.get('state')!='failed' or job.get('kind','workflow')!='workflow' or job.get('resolved_by')):
            raise AssistantCondition('没有对应的已失败手动探索原任务。')
        stored=job.get('evidence')
        if not isinstance(stored,str)or not stored:
            raise AssistantCondition('原探索任务缺少固定证据目录。')
        root=(ROOT/stored).resolve()
        local_root=self.evidence.resolve()
        dated_live=(root.parent.name=='live'and root.parent.parent.name=='webui'
                    and re.fullmatch(r'\d{4}-\d{2}-\d{2}',root.parent.parent.parent.name)
                    and root.parent.parent.parent.parent==ROOT/'local-validation')
        if (root.parent!=local_root and not dated_live
            or re.fullmatch(r'\d{8}-\d{6}-\d{6}-'+re.escape(job_id),root.name)is None):
            raise AssistantCondition('原探索证据不属于该历史任务的固定目录。')
        from types import SimpleNamespace as NS
        from exploration_battle_recovery import _bound,_receipts
        from assistant_exploration import JOURNAL,_battle_binding
        try:
            journal=json.loads((root/JOURNAL).read_text('utf8'))
            context=dict(account=self.cache.account if self.cache else None,data_version=self.data_version)
            if (any(not context[k]or journal.get(k)!=context[k]for k in context)
                or journal.get('operation')!='exploration_quest' or journal.get('current')
                or not isinstance(journal.get('battle'),dict)
                or journal['battle'].get('status')not in('finished','reconciled')
                or 'parameters'in job and job['parameters']!=journal.get('parameters')):
                raise ValueError('原探索账号、版本、参数或已完成子场不一致。')
            result=json.loads((root/'web-result.private.json').read_text('utf8'))
            if result.get('state')!='failed'or result.get('evidence')!=stored:
                raise ValueError('原探索历史与原失败结果不一致。')
            case=dict(name='exploration_quest',kind='workflow',evidence=str(root),
                started_at=job.get('started_at'),parameters=journal['parameters'],**context)
            if self.pending_case:
                pending=self.pending_case
                if (pending.get('name')!='exploration_quest'
                    or Path(pending.get('evidence','')).resolve()!=root
                    or any(pending.get(k)!=case[k]for k in('parameters','account','data_version'))):
                    raise ValueError('另有待核对原操作，不能切换到历史探索。')
                case=dict(pending)
            service=NS(tables=self.catalog.tables,api=NS(client=NS(state_context=context)))
            _,bound,state=_bound(service,case)
            _receipts(state['evidence'],attempts=bound.get('battle_recoveries',[]))
            _battle_binding(service,state)
            source_hashes={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest()
                           for p in sorted(root.rglob('*'))if p.is_file()}
        except (ValueError,OSError,KeyError,TypeError)as exc:
            raise AssistantCondition('原探索历史、战斗回执或固定预算未通过核对，未发送请求。')from exc
        binding=hashlib.sha256(json.dumps(dict(case=case,job={k:job.get(k)for k in
            ('id','name','kind','state','evidence','started_at','parameters')},source_sha256=source_hashes),
            sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
        return case,binding

    def preserve_exploration_battle_failure(self,directory,assistant):
        """Keep a finished child pending until its parent's settlement closes."""
        if assistant is None:return False
        from assistant_exploration import JOURNAL
        from exploration_battle_recovery import _bound
        try:
            root=Path(directory).resolve();journal=json.loads((root/JOURNAL).read_text('utf8'))
            case=self.pending_case or {}
            if (journal.get('operation')!='exploration_quest' or journal.get('current')
                or not isinstance(journal.get('battle'),dict)
                or journal['battle'].get('status')not in('finished','reconciled')
                or case.get('name')!='exploration_quest'
                or Path(case.get('evidence','')).resolve()!=root
                or case.get('parameters')!=journal.get('parameters')):return False
            _bound(assistant,case)
        except (ValueError,OSError,KeyError,TypeError):return False
        self.persist_pending(case);self.reconciliation_required=True
        return True

    def daily_resume_case(self,job_id):
        """Resolve only an existing local job, never a browser-supplied path."""
        from assistant_daily import load_daily_checkpoint,validate_daily_resume,DailyPlanError
        job=self.jobs.get(job_id)
        if not job or job.get('name') not in ('daily_run','daily_resume') or job.get('state')=='running' or job.get('abandoned_at'):
            raise AssistantCondition('没有对应的已保存日常计划。')
        source=(ROOT/job.get('evidence','')).resolve()
        try:
            checkpoint=load_daily_checkpoint(source)
            validate_daily_resume(checkpoint,checkpoint['parameters'],account=self.cache.account if self.cache else None,data_version=self.data_version)
        except (DailyPlanError,ValueError,OSError,KeyError) as exc:
            raise AssistantCondition('日常恢复证据尚未满足安全条件，请先核对原步骤。') from exc
        if checkpoint.get('status') in ('completed','completed_with_skips'):
            raise AssistantCondition('这份日常计划已经结束，不会再次执行。')
        return source,checkpoint

    def daily_recovery(self):
        from assistant_daily import load_daily_checkpoint,summarize_daily
        seen=set()
        for job in reversed(list(self.jobs.values())):
            if job.get('name') not in ('daily_run','daily_resume') or job.get('state')=='running':continue
            if job.get('abandoned_at'):return None
            source=ROOT/job.get('evidence','')
            if not (source/'daily-checkpoint.private.json').is_file():continue
            try:
                checkpoint=load_daily_checkpoint(source)
                path=checkpoint.get('_checkpoint_path')
                if path in seen:continue
                seen.add(path)
                # A completed newest plan ends the current daily recovery card.
                # Older interrupted plans remain in history, not as today's task.
                if checkpoint.get('status') in ('completed','completed_with_skips'):return None
                self.daily_resume_case(job['id'])
                return dict(job_id=job['id'],can_resume=not self.reconciliation_required,
                            label='继续剩余日常步骤',summary=summarize_daily(checkpoint),
                            reason='请先核对结果不明的实际步骤。' if self.reconciliation_required else '已完成与已跳过步骤保留；只继续尚未完成部分。')
            except (ValueError,OSError,KeyError):
                return dict(job_id=job['id'],can_resume=False,reason='日常检查点包含未核对步骤或证据不完整，请查看原操作记录。')
        return None

    def reconcile_hunt(self,api):
        WebController.validate_daily_identity(self,self.pending_case or {})
        value=reconcile_hunt(api,self.pending_case or {},list(self.jobs.values()),self.catalog,READ_ONLY)
        value=WebController.resolve_daily_recovery(self,self.pending_case or {},api,value,'skipped')
        original=(self.pending_case or {}).get('evidence')
        self.persist_pending(None);self.reconciliation_required=False
        for job in self.jobs.values():
            if original and str(ROOT/job.get('evidence',''))==str(Path(original)):
                job['resolved_by']='只读扫荡核对：'+str(api.client.directory)
        return value

    def reconcile_events(self,api):
        from assistant_event_recovery import reconcile_received
        from assistant_daily_events import canonical_event_case
        case=canonical_event_case(self.pending_case or {})
        if (not self.cache or case.get('account')!=self.cache.account
                or case.get('data_version')!=self.data_version):
            raise AssistantCondition('原活动操作账号或设计版本不一致；保留原记录。')
        WebController.validate_daily_identity(self,case)
        from assistant_daily_equipment import pending_equipment_step, reconcile_daily_equipment
        equipment_step=pending_equipment_step(case)
        if equipment_step:
            value=reconcile_daily_equipment(AssistantService(api,self.catalog),case,equipment_step,READ_ONLY)
        else:
            value=reconcile_received(api,case,self.catalog,READ_ONLY)
        value=self.resolve_daily_recovery(case,api,value,'completed')
        self.persist_pending(None);self.reconciliation_required=False
        if self.cache:self.cache.invalidate(set(READ_ONLY))
        for panel in self.panels.values():panel['stale']=True
        return value

    def combat_case(self):
        from assistant_daily_events import canonical_event_case
        case=canonical_event_case(self.pending_case or {})
        daily=case.get('daily_step')=='daily_event_battle' and case.get('daily_action')=='event_battle'
        if daily:
            from assistant_daily_events import bound_daily_action
            WebController.validate_daily_identity(self,case)
            _,_,current=bound_daily_action(case)
            # The pending UI case keeps the whole daily plan in parameters.
            # Combat recovery must bind the checkpoint's actual child instead.
            case=dict(case,parameters=current['parameters'])
        if (not daily and case.get('name') not in ('event_battle','monster_hunt') or not self.cache
                or case.get('account')!=self.cache.account or case.get('data_version')!=self.data_version):
            raise AssistantCondition('原战斗账号或设计版本未确认，保留原记录。')
        return case

    def reconcile_combat(self,api):
        from battle_engine.pve_resume import event_entry_recovery
        case=self.combat_case()
        recover=event_entry_recovery(case)
        if recover is not None:
            from assistant_event_round_cancellation import event_network_recovery_candidate,event_worker_recovery_candidate
            value=recover(AssistantService(api,self.catalog,stopped=self.stop_event.is_set),case,
                          cancel=event_network_recovery_candidate(case) or event_worker_recovery_candidate(case))
            if value.get('resolved') is not True:
                return value
            value=self.resolve_daily_recovery(case,api,value,'completed')
            self.persist_pending(None);self.reconciliation_required=False
            if self.cache:self.cache.invalidate(set(READ_ONLY))
            for panel in self.panels.values():panel['stale']=True
            return value
        from battle_engine.pve_resume import saved_session,boundary_matches,recovery_status
        from assistant_event_combat import combat_postcheck
        from battle_engine.native_pve import decode
        from event_combat import EVENT_MODE
        saved,plan,data,claims=saved_session(case['evidence'],api.client.state_context)
        status=recovery_status(case['evidence'])
        if not boundary_matches(api,case['evidence'],claims):
            raise AssistantCondition('服务器战斗与原局证据不一致，未重发任何变更。')
        if not {'end','exit'}<=set(claims):
            return dict(resolved=False,**status,validation='原局已确认回合与服务器一致，可继续未发送步骤。')
        before=decode(saved['before'],pb.PackEventBattleInfoResponse if plan.mode==EVENT_MODE else pb.MonsterHuntUserDBInfo)
        ended=pb.BattleEndResponse.FromString((Path(case['evidence'])/'combat-received-end.private.pb').read_bytes())
        submitted=pb.BattleEndRequest.FromString((Path(case['evidence'])/'combat-request-end.private.pb').read_bytes())
        checks=combat_postcheck(AssistantService(api,self.catalog),plan,before,saved['wallet'],ended,
                               expected_achievements=submitted.achieve_index)
        if checks.get('verified') is not True:raise AssistantCondition('原战斗结算后查未通过，保留原记录。')
        value=dict(resolved=True,postcheck=checks,validation='原结算及退出回执与当前进度一致；未重发任何战斗变更。')
        value=self.resolve_daily_recovery(case,api,value,'completed')
        self.persist_pending(None);self.reconciliation_required=False
        if self.cache:self.cache.invalidate(set(READ_ONLY))
        for panel in self.panels.values():panel['stale']=True
        return value

    def resolve_daily_recovery(self,case,api,result,outcome):
        parent=case.get('daily_evidence',case.get('evidence',''))
        if case.get('name') not in ('daily_run','daily_resume') or not (Path(parent)/'daily-checkpoint.private.json').is_file():
            return result
        from assistant_daily import resolve_daily_step
        WebController.validate_daily_identity(self,case)
        extra={'battle_source':case['evidence']} if case.get('daily_evidence') else {}
        resolution=resolve_daily_step(parent,evidence=api.client.directory,outcome=outcome,result=result,**extra)
        return dict(result,daily_resolution=resolution)

    def reconcile_routine(self,api):
        from assistant_routine_tasks import reconcile_routine
        case=self.pending_case or {}
        WebController.validate_daily_identity(self,case)
        if (self.recovery() or {}).get('operation')!='routine_tasks':
            raise AssistantCondition('当前待核对记录不是日周常缺项动作。')
        result=reconcile_routine(AssistantService(api,self.catalog),case)
        if result.get('resolved') is not True:
            raise AssistantCondition('日周常原动作尚未核对完成，保留原记录。')
        if case.get('name')=='exploration_quest'and result.get('incomplete'):
            return dict(result,continuation_required=True,validation='原动作已只读核对；请明确继续所选探索链，仍保留原任务记录。')
        result=self.resolve_daily_recovery(case,api,result,'completed')
        self.persist_pending(None);self.reconciliation_required=False
        if self.cache:self.cache.invalidate(set(READ_ONLY))
        for panel in self.panels.values():panel['stale']=True
        return result

    def validate_daily_identity(self,case):
        parent=case.get('daily_evidence',case.get('evidence',''))
        if case.get('name') not in ('daily_run','daily_resume') or not (Path(parent)/'daily-checkpoint.private.json').is_file():return
        from assistant_daily import load_daily_checkpoint
        checkpoint=load_daily_checkpoint(parent)
        cache=getattr(self,'cache',None)
        if (cache is None or not checkpoint.get('account') or checkpoint['account']!=cache.account
                or not checkpoint.get('data_version') or checkpoint['data_version']!=getattr(self,'data_version',None)
                or case.get('account')!=cache.account):
            raise AssistantCondition('日常恢复账号或数据版本未确认；保留原步骤和锁。')

    def synchronize(self,feature,force=False):
        if feature not in {*QUERY_ROUTES,'relationships','account'}:raise AssistantCondition('未知同步页面。')
        with self.lock:
            if getattr(self,'auth_busy',False):return dict(state='deferred',reason='正在验证账号身份')
            if getattr(self,'account_version_compatible',True) is False:raise AssistantCondition('账号已验证，但本进程游戏数据与官方版本不一致。请更新数据并重启后使用游戏功能。')
            if self.content_deployment_pending():return dict(state='deferred',reason='正在自动重启并加载新版数据')
            if not self.logged_in_at:raise AssistantCondition('请先点击右上角“登录”；后台同步不会登录。')
            if feature in self.sync_tasks:return dict(state='running',deduplicated=True)
            # A cache hit never enters the game executor or the operation log.
            last=self.sync_status.get(feature,{})
            if not force and not self.panels.get(feature,{}).get('stale') and time.time()-last.get('completed_at',0)<15 and last.get('state')=='succeeded':
                return dict(state='cached',deduplicated=True)
            if self.active:return dict(state='deferred')
            self.sync_status[feature]=dict(state='running')
            self.sync_tasks[feature]=True
            self.pool.submit(self._synchronize,feature,force)
            return dict(state='running',deduplicated=False)

    def _synchronize(self,feature,force):
        directory=self.evidence.parent/'sync'/(datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'-'+secrets.token_hex(4))
        evidence=str(directory.relative_to(ROOT)) if directory.is_relative_to(ROOT) else str(directory)
        api=None
        try:
            self.background_active=feature
            if self.connector is connect:
                api=CapturedAPI(RelationshipJournalClient(self.session,directory))
            else:api,_=self.connector(directory,refresh=False)
            api.client.login_context=self.login_context
            api.client.fishing_capacity=getattr(self.user,'fishing_fish_inven_slot',None) or None
            api.client.managed_refresh_wallet_available=callable(getattr(self,'refresh_arena_wallet',None))
            api.client.current_pack_id=WebController.current_login_pack(self)
            from assistant_shops import wallet_values
            api.client.managed_wallet_snapshot=wallet_values(self.user)
            self.observe_queries(api)
            # Test connectors without an account cache still use actual reads.
            cached=PanelAPI(api,self.cache,READ_ONLY,force) if self.cache else api
            if feature in ('relationships','account'):
                service=RelationshipService(cached,self.catalog.tables,self.user)
                service.wallet_current=False
                service.refresh()
                value=self._named_summary(service)
                self.snapshot=value
                if self.cache:self.cache.data['snapshot']=value
            else:
                assistant=AssistantService(cached,self.catalog)
                selected=(self.panels.get(feature,{}).get('pack_story',{}).get('selected') or {}).get('id')
                value=assistant.panel(feature,selected) if selected else assistant.panel(feature)
                if feature=='arena':value['arena_options']['persistent_refresh_available']=True
                value['cache_hits']=list(getattr(cached,'hits',[]))
                with self.lock:self.panels[feature]=safe(value)
            if self.cache:
                self.cache.data['panels']=self.panels
                self.cache.save()
            requests=[public_request(r) for r in getattr(api.client,'rows',[])]
            result=dict(state='succeeded',completed_at=time.time(),queried_at=datetime.now().astimezone().isoformat(),
                        evidence=evidence,request_count=len(requests),requests=requests,
                        cache_hits=getattr(cached,'hits',[]))
        except Exception:
            if directory.exists():(directory/'exception.private.txt').write_text(traceback.format_exc(),encoding='utf-8')
            if feature in self.panels:self.panels[feature]['stale']=True
            result=dict(state='failed',completed_at=time.time(),error='后台同步失败，保留已有快照；当前操作所需状态仍须成功前查。',
                        evidence=evidence,requests=[public_request(r) for r in getattr(api.client,'rows',[])] if api else [])
        finally:
            if api:
                try:api.client.close()
                except Exception:result.update(state='failed',error='后台会话收尾失败，当前状态未确认；请检查私有证据。')
            with self.lock:
                self.sync_status[feature]=result
                self.sync_tasks.pop(feature,None)
                self.background_active=None
            if directory.exists():(directory/'sync-result.private.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')

    def persist_pending(self,case):
        self.pending_path.parent.mkdir(parents=True,exist_ok=True)
        tmp=self.pending_path.with_suffix('.tmp')
        tmp.write_text(json.dumps(case,ensure_ascii=False,indent=2),encoding='utf-8')
        from durable_file import replace_file
        replace_file(tmp,self.pending_path)
        self.pending_case=case

    def refresh_arena_wallet(self,client,phase,*,purpose='arena'):
        """Acquire an authoritative wallet within an explicitly selected workflow."""
        directory=Path(client.directory)
        index=1
        while (directory/f'wallet-refresh-{index:04d}').exists():index+=1
        target=directory/f'wallet-refresh-{index:04d}'
        row=dict(path='/LoginUser',prefix=target.name+'/login',status='pending',
                 time=datetime.now().astimezone().isoformat(),arena_wallet_phase=phase,wallet_purpose=purpose)
        client.rows.append(row);client.save()
        if client.on_event:client.on_event(dict(row))
        expected_owner=str(client.owner_index)
        refreshed=None
        try:
            if self.connector is connect and getattr(self,'auth_manager',None):
                refreshed,user=self.auth_manager.refresh_for_workflow(target,client)
            elif self.connector is connect:
                refreshed,user=connect(target,refresh=True,existing_client=client)
            else:
                refreshed,user=self.connector(target,refresh=True)
            response=getattr(refreshed.client,'login_response',None)
            if not isinstance(user,pb.UserDBInfo) or not isinstance(response,pb.LoginUserResponse):
                raise AssistantCondition('资源消费需要本次登录的真实钱包响应；未开始新的消费步骤。')
            if str(user.owner_index)!=expected_owner:
                self.session=None;self.user=None;self.wallet_current=False;self.logged_in_at=None
                self.login_pack_context={};self.login_context={}
                raise AssistantCondition('登录钱包账号发生变化，已停止当前流程。请重新登录目标账号。')
            evidence_response=pb.LoginUserResponse();evidence_response.CopyFrom(response)
            if getattr(self,'auth_manager',None):evidence_response.user_info.ClearField('user_key')
            (target/'login.response.private.pb').write_bytes(evidence_response.SerializeToString())
            # Keep the raw login response and its session reference private.
            (target/'login-response.private.pb').write_bytes(evidence_response.SerializeToString())
            for key in ('user_key','session_cookie','owner_index'):
                setattr(client,key,getattr(refreshed.client,key))
            self.session={k:getattr(client,k,'') for k in ('user_key','session_cookie','owner_index')}
            self.user=user;self.wallet_current=False
            WebController.bind_login_pack(self,user)
            client.current_pack_id=WebController.current_login_pack(self)
            observed_at=datetime.now().astimezone().isoformat()
            self.logged_in_at=observed_at
            self.login_context={'newbie_pass_step':user.newbie_pass_step}
            client.login_context=self.login_context
            if self.cache:
                from assistant_wallet import login_wallet_snapshot
                self.cache.data['wallet']=login_wallet_snapshot(user,observed_at,account=self.cache.account,data_version=self.data_version)
                self.cache.save()
            tmp=self.wallet_login_path.with_suffix('.tmp')
            tmp.write_text(json.dumps(dict(evidence=str(target),observed_at=observed_at)),encoding='utf-8')
            tmp.replace(self.wallet_login_path)
            result_path=target/'login-result.private.json'
            transport=json.loads(result_path.read_text(encoding='utf-8')) if result_path.is_file() else {}
            row.update(status='returned',decoded=True,transport=transport)
            return user
        except Exception as exc:
            row.update(status='raised',decoded=False)
            if isinstance(exc, LoginError) and exc.diagnostics.get('error_type') == 'IncompleteRead':
                row['transport'] = dict(transport_error='IncompleteRead', http_status=exc.diagnostics.get('http_status'))
            raise
        finally:
            client.save()
            if client.on_event:client.on_event(dict(row))
            if refreshed is not None:refreshed.client.close()

    def reconcile_arena(self,api):
        case=self.pending_case or {}
        WebController.validate_daily_identity(self,case)
        directory=Path(case.get('evidence',''))
        if (self.recovery() or {}).get('operation')!='arena' or not (directory/'ledger.private.json').is_file():
            raise AssistantCondition('当前记录不属于可自动核对的竞技场匹配拒绝，请查看详细日志。')
        from assistant_recovery import operation_rows
        rows=operation_rows(case,'arena')
        status=self.recovery() or {}
        if status.get('stage')=='postcheck' and status.get('can_resume'):
            if (not self.cache or case.get('account')!=self.cache.account
                    or case.get('data_version')!=self.data_version):
                raise AssistantCondition('原竞技场账号或数据版本未确认，保留原记录。')
            from battle_engine.resume import resume_pvp
            result=resume_pvp(api,self.catalog.tables,directory,postcheck_only=True)
            result=WebController.resolve_daily_recovery(self,case,api,result,'completed')
            self.persist_pending(None);self.reconciliation_required=False
            if self.cache:self.cache.invalidate(set(READ_ONLY))
            for panel in self.panels.values():panel['stale']=True
            return result
        matches=[r for r in rows if r.get('path')=='/PvpBattleMatching']
        if not matches and case.get('daily_evidence') and arena_not_started(dict(name='arena_batch',evidence=str(directory)),READ_ONLY):
            from arena_rules import arena_idle
            state=require(api.call('BattleVerifyState'),'Daily arena before matching recovery')
            if not arena_idle(state):raise AssistantCondition('服务器仍有对局，不能按未匹配步骤恢复。')
            from assistant_daily import reset_daily_unstarted_arena
            resolution=reset_daily_unstarted_arena(case['daily_evidence'],battle_source=str(directory))
            self.persist_pending(None);self.reconciliation_required=False
            return dict(message='已确认本场尚未发送匹配，保留此前已完成场次；可继续剩余日常步骤。',daily_resolution=resolution)
        forbidden=[r for r in rows if r.get('path','').lstrip('/') not in READ_ONLY and r.get('path') not in ('/PvpBattleMatching','/LoginUser')]
        if len(matches)!=1 or forbidden:
            raise AssistantCondition('存在结算或其他变更记录，不能只凭空闲状态解除核对。')
        t=matches[0].get('transport',{})
        if t.get('http_status')!=200 or type(t.get('error_type')) is not int or t['error_type']==0:
            raise AssistantCondition('匹配结果未明确拒绝，不能自动解除核对。')
        before=rows[:rows.index(matches[0])]
        def frozen(name):
            records=[r for r in before if r.get('path')=='/'+name and r.get('decoded')]
            if not records:raise AssistantCondition('缺少竞技场匹配前的资源或账号证据；继续保留锁。')
            return getattr(pb,name+'Response').FromString((directory/(records[-1]['prefix']+'.response.private.pb')).read_bytes())
        before_costs=frozen('ChargeCostInfo');before_info=frozen('PvpBattleUserInfo')
        request_path=directory/(matches[0]['prefix']+'.request.private.pb')
        if not request_path.is_file():raise AssistantCondition('缺少原匹配请求，不能确定门票类型与倍率；继续保留锁。')
        matching_request=pb.PvpBattleMatchingRequest.FromString(request_path.read_bytes())
        state=require(api.call('BattleVerifyState'),'BattleVerifyState reconciliation')
        if state.state!=3 or state.blue_char_info or state.red_char_info:
            raise AssistantCondition('服务器仍有对局，请保留本场输入和日志继续处理。')
        from assistant_resources import free_balances
        after_costs=require(api.call('ChargeCostInfo',element_type=[15]),'PvP ticket reconciliation')
        after_info=require(api.call('PvpBattleUserInfo'),'PvP user reconciliation')
        if (free_balances(before_costs).get(15) is None or
            free_balances(before_costs).get(15)!=free_balances(after_costs).get(15) or
            before_info.SerializeToString(deterministic=True)!=after_info.SerializeToString(deterministic=True)):
            raise AssistantCondition('竞技场门票或账号状态与匹配前不一致，继续保留锁。')
        if matching_request.boost_pvp_ticket>free_balances(before_costs).get(15):
            login=frozen('LoginUser')
            if not login.HasField('user_info'):
                raise AssistantCondition('缺少匹配前的持久券真实钱包，继续保留锁。')
            current=self.refresh_arena_wallet(api.client,'matching-reconciliation')
            if current.pvp_ticket_stack!=login.user_info.pvp_ticket_stack:
                raise AssistantCondition('持久竞技场券与匹配前不一致，继续保留锁。')
            current_state=require(api.call('BattleVerifyState'),'PvP state after wallet reconciliation')
            current_costs=require(api.call('ChargeCostInfo',element_type=[15]),'PvP tickets after wallet reconciliation')
            current_info=require(api.call('PvpBattleUserInfo'),'PvP user after wallet reconciliation')
            from arena_rules import arena_idle
            if (not arena_idle(current_state) or free_balances(current_costs).get(15)!=free_balances(before_costs).get(15)
                    or current_info.SerializeToString(deterministic=True)!=before_info.SerializeToString(deterministic=True)):
                raise AssistantCondition('刷新钱包后的竞技场状态与前查不一致，继续保留锁。')
        result=dict(message='已确认服务器拒绝匹配，门票和竞技场账号状态与前查一致，当前无进行中对局；安全解除核对。',business_code=t['error_type'])
        result=WebController.resolve_daily_recovery(self,case,api,result,'skipped')
        self.persist_pending(None)
        self.reconciliation_required=False
        return result

    def reconcile_missions(self,api):
        """Unlock only a journaled business rejection with unchanged state."""
        case=self.pending_case or {}
        WebController.validate_daily_identity(self,case)
        if case.get('name') not in ('daily_run','daily_resume','events','event','daily','weekly','passes','pass'):
            raise AssistantCondition('当前没有可按任务拒绝规则核对的记录。')
        directory=Path(case['evidence'])
        from assistant_recovery import operation_rows
        rows=operation_rows(case,'missions')
        mutations=[r for r in rows if r.get('path','').lstrip('/') not in READ_ONLY and r.get('path')!='/LoginUser']
        if not mutations:raise AssistantCondition('记录中缺少待核对的任务请求。')
        last=mutations[-1];t=last.get('transport',{})
        certain=lambda r:r.get('status')=='returned' and r.get('decoded') and r.get('transport',{}).get('error_type')==0
        if (last.get('path') not in ('/MissionClear','/PassReward') or last.get('status')!='returned' or t.get('http_status')!=200
            or type(t.get('error_type')) is not int or t['error_type']==0 or not all(certain(r) for r in mutations[:-1])):
            raise AssistantCondition('存在发送状态不明的变更，不能自动解除核对。')
        if last['path']=='/PassReward':name='PassInfo'
        else:
            req=pb.MissionClearRequest.FromString((directory/(last['prefix']+'.request.private.pb')).read_bytes())
            name='EventMissionInfo' if req.group_type==2 else 'MissionInfo'
        at=rows.index(last)
        def read(subset):
            found=[r for r in subset if r.get('path')=='/'+name and certain(r)]
            if not found:raise AssistantCondition('缺少拒绝请求的前查或后查证据。')
            return getattr(pb,name+'Response').FromString((directory/(found[-1]['prefix']+'.response.private.pb')).read_bytes())
        before=read(rows[:at]);after=read(rows[at+1:])
        if before.SerializeToString(deterministic=True)!=after.SerializeToString(deterministic=True):
            raise AssistantCondition('拒绝前后任务状态不同，需保留证据进一步核对。')
        current=require(api.call(name),name+' reconciliation')
        if current.SerializeToString(deterministic=True)!=after.SerializeToString(deterministic=True):
            raise AssistantCondition('当前任务状态已变化，不能自动解除核对。')
        result=dict(message='已确认最后任务请求被拒绝、前后及当前任务状态一致；已成功领取的内容保留，未重发任何变更。',business_code=t['error_type'])
        result=WebController.resolve_daily_recovery(self,case,api,result,'skipped')
        self.persist_pending(None);self.reconciliation_required=False
        return result

    def normalize_action(self, action, params):
        allowed={'status':set(),'login':set(),'arena_check':set(),'arena_resume':set(),'combat_check':set(),'combat_resume':set(),'exploration_battle_check':set(),'exploration_battle_resume':set(),'exploration_battle_cancel':set(),'exploration_quest_resume':{'job_id'},'daily_resume':{'job_id'},'missions_check':set(),'hunt_check':set(),'events_check':set(),'shop_check':set(),'refine_check':set(),'smelt_check':set(),'equip_main_check':set(),'equipment_economy_check':set(),'arcade_check':set(),'growth_plan_check':set(),'inventory_loadout_check':set(),'crafting_plan_check':set(),'field_check':set(),'field_talent_check':set(),'permanent_check':set(),'permanent_resume':set(),'permanent_cancel':set(),'routine_check':set(),'counsel':{'friendship_id','quick'},
            'gift':{'friendship_id','inventory_index','count'},'dating':{'group_id','episodes','choice'},
            'story':{'group_id','episode_id'},'buy':{'count','price_index'},'partner':set(),
            'partner_claim':{'route','inven_index','reward_step','partner_char_index'}}
        if action not in allowed or not isinstance(params,dict) or set(params)-allowed[action]:
            raise ValueError('操作或参数不在支持清单中')
        normalized={}
        for k,v in params.items():
            if k=='job_id':
                if not isinstance(v,str) or not re.fullmatch(r'[0-9a-f]{16}',v):raise AssistantCondition('恢复任务编号无效。')
                normalized[k]=v
            elif k=='route':
                if v not in ('CharPartnerReward','CharPartnerStoryReward'):raise ValueError('未知伙伴奖励')
                normalized[k]=v
            elif k=='quick':
                if type(v) is not bool:raise ValueError('quick 必须为布尔值')
                normalized[k]=v
            else:
                if isinstance(v,bool) or not re.fullmatch(r'[0-9]+',str(v)):raise ValueError('请输入非负整数')
                normalized[k]=int(v)
        required={'counsel':['friendship_id'],'gift':['friendship_id','inventory_index','count'],
                  'dating':['group_id'],'story':['group_id','episode_id'],'buy':['count']}.get(action,[])
        if any(normalized.get(k,0)<=0 for k in required):raise ValueError('缺少正整数参数')
        if action=='dating' and not 0<=normalized.get('episodes',1)<=3:raise ValueError('每次运行章节数必须为 0–3')
        if normalized.get('choice',0) not in (0,1) or normalized.get('price_index',0) not in (0,1):
            raise ValueError('无效选项')
        if action=='buy' and normalized['count']>3:raise ValueError('单次购买不能超过 3')
        if action=='partner_claim':
            route=normalized.get('route')
            keys={'route','inven_index','reward_step'} if route=='CharPartnerReward' else {'route','inven_index','partner_char_index'}
            if route is None or set(normalized)!=keys or any(normalized[k]<=0 for k in keys-{'route'}):
                raise ValueError('缺少当前伙伴奖励参数')
        return normalized

    def prepare(self,kind,name,parameters):
        prepared_epoch=getattr(self,'account_epoch',0)
        if not isinstance(parameters,dict):raise ValueError('参数必须是 JSON 对象')
        if kind=='route':
            if name in MANAGED:raise ValueError(MANAGED[name])
            if name not in READ_ONLY:
                raise AssistantCondition('此底层变更需要完整资格与后查流程，请使用对应功能页业务按钮；未发送请求。')
            # Forbid credentials in every nested object, not just LoginUser.
            def check(obj):
                if isinstance(obj,dict):
                    for k,v in obj.items():
                        if SECRET_KEY.search(k):raise ValueError('网页不接受凭据字段')
                        check(v)
                elif isinstance(obj,list):
                    for v in obj:check(v)
            check(parameters)
            call=self.offline_api.build(name,**parameters)
            call.serialize()
            # Store normalized canonical protobuf JSON; no client-side payload
            # may change after the preview has been prepared.
            from google.protobuf.json_format import MessageToDict
            parameters=MessageToDict(call.request,preserving_proto_field_name=True)
            mutation=name not in READ_ONLY
            label=ROUTE_LABELS.get(name,name)
        elif kind=='action':
            parameters=self.normalize_action(name,parameters)
            if name=='daily_resume':
                if 'job_id' not in parameters:raise AssistantCondition('缺少日常恢复任务编号。')
                self.daily_resume_case(parameters['job_id'])
            if name=='arena_resume' and (self.recovery() or {}).get('operation')!='arena':
                raise AssistantCondition('没有可继续的已保存竞技场。')
            if name=='combat_resume':self.combat_case()
            if name=='exploration_battle_resume':
                recovery=self.recovery() or {}
                if recovery.get('operation')!='exploration_battle' or not recovery.get('can_resume'):
                    raise AssistantCondition('没有可继续的每周探索原战斗。')
            if name=='exploration_quest_resume':
                _,exploration_job_binding=self.exploration_resume_case(parameters.get('job_id'))
            if name=='permanent_resume':
                recovery=self.recovery() or {}
                if recovery.get('operation')!='permanent' or not recovery.get('can_resume'):
                    raise AssistantCondition('当前常驻挑战原操作不满足继续条件。')
            if name=='exploration_battle_cancel':
                recovery=self.recovery() or {}
                if recovery.get('operation')!='exploration_battle' or recovery.get('can_cancel') is not True:
                    raise AssistantCondition('当前探索原场尚不满足明确取消条件。')
            if name=='permanent_cancel':
                recovery=self.recovery() or {}
                if recovery.get('operation')!='permanent' or recovery.get('can_cancel') is not True:
                    raise AssistantCondition('当前原场尚不满足明确放弃条件，请先核对。')
            mutation=name not in ('status','login','partner','arena_check','missions_check','hunt_check','events_check','combat_check','exploration_battle_check','shop_check','refine_check','smelt_check','routine_check','equip_main_check','equipment_economy_check','growth_plan_check','inventory_loadout_check','arcade_check','crafting_plan_check','field_check','field_talent_check','permanent_check')
            if name=='combat_check':
                from assistant_event_round_cancellation import event_network_recovery_candidate,event_worker_recovery_candidate
                case=self.combat_case()
                mutation=event_network_recovery_candidate(case) or event_worker_recovery_candidate(case)
            label={'status':'查询当前账号','login':'登录','arena_check':'核对竞技场状态','arena_resume':'继续当前竞技场','combat_check':'核对活动挑战／魔兽原局','combat_resume':'继续原活动／魔兽战斗','daily_resume':'继续剩余日常步骤','missions_check':'核对任务拒绝状态','hunt_check':'核对副本扫荡状态','events_check':'核对活动／收菜结果','shop_check':'核对原商店兑换','refine_check':'核对属性精炼候选','smelt_check':'核对强化级别精炼原结果','equip_main_check':'核对专武主属性','equipment_economy_check':'核对经济强化分解','arcade_check':'核对原街机','growth_plan_check':'核对原养成计划','inventory_loadout_check':'核对原库存配装','crafting_plan_check':'核对原制作炼金计划','field_check':'核对原派遣管理','field_talent_check':'核对原地图天赋与调查','permanent_check':'核对常驻周期挑战原操作','permanent_resume':'继续常驻挑战原操作','permanent_cancel':'放弃常驻挑战原场','counsel':'咨询一次','gift':'送礼',
                   'dating':'继续约会','story':'完成特殊剧情','buy':'购买约会次数','partner':'查询伙伴资格','partner_claim':'领取伙伴奖励','routine_check':'核对日周常原动作','exploration_battle_check':'核对每周探索原战斗','exploration_battle_resume':'继续每周探索原战斗','exploration_battle_cancel':'核对并取消未开始的探索原场','exploration_quest_resume':'继续明确选择的原探索链'}[name]
        elif kind=='workflow':
            parameters=normalize_workflow(name,parameters)
            mutation=name not in ({'panel','gacha_history','version_check'} | LOCAL_OPERATIONS)
            label=OPERATIONS[name]
        else:raise ValueError('未知请求类型')
        if (mutation or kind=='action' and name=='login') and runtime_content.restart_required():
            raise AssistantCondition('已切换本地数据，请先重启服务加载，随后再执行游戏操作。')
        if mutation and self.reconciliation_required and not (kind=='action' and name in ('arena_resume','combat_check','combat_resume','exploration_battle_resume','exploration_battle_cancel','exploration_quest_resume','permanent_resume','permanent_cancel')):
            raise ValueError('上一项变更结果不确定，请先检查本地账本并核对当前状态；本进程暂停变更')
        preview={'kind':kind,'name':name,'label':label,'parameters':parameters,'mutation':mutation,
                 'network_requests_sent':0,'expires_in_seconds':300}
        if kind=='action'and name in('combat_check','exploration_quest_resume','exploration_battle_check','exploration_battle_resume','exploration_battle_cancel','permanent_cancel','smelt_check'):
            preview['recovery_binding']=hashlib.sha256(json.dumps(self.pending_case,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
        if kind=='action'and name=='exploration_quest_resume'and parameters.get('job_id'):
            preview['exploration_job_binding']=exploration_job_binding
            preview['note']='先核对指定原任务已完成子场，再继续同一探索固定链；沿用原怪物、场次及免费／持久米饭累计上限。'
        if kind=='action' and name in('permanent_cancel','exploration_battle_cancel'):
            preview['note']='只放弃当前绑定原场，不结算胜利、不增加通关进度；原已发送回合保留，不会重新开战。'
        if kind=='action' and name=='combat_check' and mutation:
            preview['label']='刷新活动断线状态并恢复日常'
            preview['note']='刷新服务器进度、次数和入场状态；必要时清理未结算的原入场，保留已完成步骤，随后可继续剩余日常。'
        if kind=='workflow':
            preview['note']='执行时重新查询当前资格与库存；变更不会自动重试。'
            if name=='routine':preview['steps']=[dict(id=s,label=OPERATIONS[s]) for s in parameters['steps']]
            if name=='hunt':
                from assistant_resources import hunt_currency
                row=self.catalog.tables.rows('HuntDispatchTable').get((parameters['group_id'],parameters['id']))
                if row is None:raise AssistantCondition('所选关卡不在当前设计表。')
                preview['cost']={'name':PAIRS[hunt_currency(row,self.catalog.tables)]['free_name'],'count':row.apPerTime*parameters['count']}
            if name=='pull':
                preview['cost']={'name':'免费次数' if parameters['mode']=='free' else self.catalog.item(8,parameters['ticket_id'])['display_name'],
                    'count':10 if parameters['mode']=='ticket10' else 1}
            if name=='craft':
                table='EquipmentMakingTable' if parameters['recipe_type']=='equipment' else 'AlchemyTable'
                row=self.catalog.tables.rows(table).get(parameters['recipe'])
                if row is None:raise AssistantCondition('配方不在当前设计表中。')
                preview['cost']=[dict(name=self.catalog.item(t,i)['display_name'],count=n*parameters['count'])
                    for t,i,n in zip(row.materialItemType,row.materialItemId,row.materialItemCount)]
                preview['note']='仅从当前库存选择配方要求的未保护、未过期材料；材料不足停止。'
            if name in ('grow','nodes','equip_upgrade'):
                cached=self.panels.get('growth' if name in ('grow','nodes') else 'equipment',{})
                owned={i['item_unique_id']:i for i in cached.get('inventory',{}).get('items',[])}
                preview['selected_materials']=[dict(index=k,name=owned.get(k,{}).get('_name',{}).get('display_name','待执行时核对'),count=n)
                    for k,n in parameters.get('materials',{}).items()]
                if name=='nodes':
                    nodes=cached.get('potential',{}).get(str(parameters['costume']),[])
                    preview['cost']=[dict(node=n['id'],costs=n['costs']) for n in nodes if n['id'] in parameters['ids']]
            if name in ('arena','arena_batch'):
                preview['note']='按所选固定倍率匹配，免费券优先；持久券最多使用显式预算。选择持久券时刷新登录核实余额。逐场计算、结算并后查，停止后不再新开对局。'
            if name=='exploration_quest':
                preview['note']='仅执行所选根任务的剩余阶段，链尾停止。会在任务卡带内移动和切换地图，完成后保留结束位置；遇到中断先核对原动作或继续原战斗。'
            if name in ('dismantle','upgrade_break'):preview['note']='执行时检查持有、装备中、保护和锁定状态。分解不可撤回；升级后分解结果按服务端 result_type 展示。'
            if name=='equipment_salvage':
                from equipment_cleanup import TARGETS
                if parameters['mode'] in TARGETS:
                    preview['note']='只处理预览中的固定名单。执行前核对库存、预设和预计费用，逐批核对库存及回收材料。资源不足时保留剩余装备。'
                    if parameters['include_exclusive']:
                        preview['note']+='专武按角色及装备系列保留最优一件，只处理核对后仍属于重复的副本。'
                else:
                    preview['note']='只处理预览中固定的装备；执行前核对库存指纹、穿戴和保护状态，每 100 件后查。SR／UR 按当前设计表强化满级后分解；资源不足停止，不会自动重发。'
            if name=='shop_buy':
                from assistant_shops import currency_key
                costs={};selected=[]
                for item in parameters['products']:
                    row=self.catalog.tables.rows('CashProductTable').get((item['group_id'],item['id'],item['sale_group']))
                    if row is None:raise AssistantCondition('商品不在当前设计表。')
                    key=currency_key(row.priceType,row.priceId)
                    costs[key]=costs.get(key,0)+row.priceCount*item['count']
                    selected.append(dict(name=self.catalog.text('LocalTextTable',row.productLocalTextId)[0] or str(row.id),count=item['count']))
                preview['selected_products']=selected
                preview['cost']=[dict(name=self.catalog.item(*map(int,k.split(':')))['display_name'],count=v,
                    reserve=parameters['reserves'].get(k,0)) for k,v in costs.items()]
                preview['note']='仅兑换这份固定清单，执行前刷新余额并核对限购、周期和预留；不追加商品、不自动换货币。'
            if name in ('equip_refine','equip_refine_auto'):
                preview['note']='生成结果由服务器决定。仅使用所设金币与材料预算；连续模式未达目标保留原词条，达标采用新词条。结果不明时停下并保留候选核对入口。'
            if name=='smelt':
                preview['note']='按装备当前设计表费用精炼强化级别，固定最多次数与金币／材料预算。目标分数仅是停止条件，实际结果、次数、费用及里程以服务器回执和独立后查为准；结果不明只核对原操作，不重发。'
        if kind=='action' and name=='buy':
            row=next(iter(self.catalog.tables.rows('DatingDefaultTable').values()))
            index=parameters.get('price_index',0)
            preview['cost']={'name':self.catalog.item(row.PurchasePriceType[index],row.PurchasePriceId[index])['name'],
                             'count':row.PurchasePriceCount[index]*parameters['count']}
        if kind=='action' and name=='login':
            preview['note']='登录游戏并领取当前登录奖励；后续操作复用本次会话。'
        if kind=='route' and mutation:
            preview['note']='底层接口：只核对服务端业务响应，不代表完整业务流程已后查验证。失败或超时不会自动重发。'
        nonce=secrets.token_urlsafe(24)
        with self.lock:
            if prepared_epoch!=getattr(self,'account_epoch',0):raise Busy('账号已经切换，请重新预览当前账号的操作。')
            self.intents={k:v for k,v in self.intents.items() if v['expires']>time.monotonic()}
            self.intents[nonce]={'preview':preview,'expires':time.monotonic()+300,'account_epoch':getattr(self,'account_epoch',0)}
        return {**preview,'intent':nonce}

    def submit(self,nonce):
        with self.lock:
            if getattr(self,'auth_busy',False):raise Busy('正在验证账号，请等待验证完成。')
            if self.content_deployment_pending():raise Busy('版本更新正在自动重启或核对加载，请等待完成。')
            if self.active is not None:raise Busy('已有任务执行中，请等待完成')
            intent=self.intents.pop(nonce,None)
            if not intent or intent['expires']<time.monotonic():raise ValueError('预览已使用或过期，请重新预览')
            if intent.get('account_epoch',0)!=getattr(self,'account_epoch',0):raise Busy('账号已经切换，请重新预览当前账号的操作。')
            p=intent['preview']
            if getattr(self,'auth_manager',None) and p['kind']=='action' and p['name']=='login':
                raise AssistantCondition('请通过右上角账号入口完成网页登录；领取登录奖励请使用日常功能。')
            public=p['kind']=='route' and ROUTES[p['name']]['path'] in PUBLIC_CONFIG_ENDPOINTS
            local=p['kind']=='workflow' and p['name'] in LOCAL_OPERATIONS
            if not public and not local and getattr(self,'account_version_compatible',True) is False:
                raise AssistantCondition('账号身份已验证，但游戏数据版本不兼容。请先更新数据并重启，未发送游戏请求。')
            if not public and not local and not (p['kind']=='action' and p['name']=='login') and not self.logged_in_at:
                raise AssistantCondition('请先点击右上角“登录”。其他操作不会自动登录。')
            if local and p['name']!='content_scan':
                self.validate_content_switch()
                from content_update import ensure_available
                try:ensure_available(self.restart_context)
                except ValueError as exc:raise AssistantCondition(str(exc)) from exc
            if (p['mutation'] or p['kind']=='action' and p['name']=='login') and runtime_content.restart_required():
                raise AssistantCondition('已切换本地数据，请先重启服务加载。')
            if p.get('recovery_binding')and p['recovery_binding']!=hashlib.sha256(json.dumps(self.pending_case,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest():
                raise AssistantCondition('原操作核对记录已变化，请重新预览当前原操作；未发送请求。')
            if p.get('exploration_job_binding'):
                _,binding=self.exploration_resume_case(p['parameters'].get('job_id'))
                if binding!=p['exploration_job_binding']:
                    raise AssistantCondition('原探索历史证据已变化，请重新预览；未发送请求。')
            if p['mutation'] and self.reconciliation_required and not (p['kind']=='action' and p['name'] in ('arena_resume','combat_check','combat_resume','exploration_battle_resume','exploration_battle_cancel','exploration_quest_resume','permanent_resume','permanent_cancel')):raise ValueError('存在待核对的变更，本进程暂停变更')
            ident=secrets.token_hex(8)
            self.stop_event.clear()
            job=dict(id=ident,label=p['label'],name=p['name'],state='running',started_at=datetime.now().astimezone().isoformat())
            self.jobs[ident]=job
            self.active=ident
            # Keep a bounded history in memory; durable private receipts remain.
            for key in list(self.jobs)[:-50]:self.jobs.pop(key,None)
            self.pool.submit(self._run,ident,p)
            return dict(job)

    def _named_summary(self,service):
        result=service.summary()
        for r in result['friendship']:r['name']=self.catalog.lookup('friendship',r['costume_id'])['display_name']
        for r in result['dating']:r['name']=self.catalog.lookup('dating',r['group_id'])['display_name']
        for r in result['gifts']:
            r['name']=self.catalog.item(r['type'],r['id'])['display_name']
            r['inven_index']=str(r['inven_index'])
        result['special_stories_available']=[dict(group_id=g,episode_id=i,
            name=self.catalog.lookup('friendship',g)['display_name']) for g,i in result['special_stories_available']]
        result['balances']=[dict(type=k,name=CURRENCIES.get(k,str(k)),count=str(v)) for k,v in result['balances'].items()]
        row=next(iter(self.catalog.tables.rows('DatingDefaultTable').values()))
        result['dating_daily_purchased']=service.state.dating.daily_purchase_count
        result['dating_purchase_remaining']=max(0,row.DailyPurchaseLimit-service.state.dating.daily_purchase_count)
        by_index={c.inven_index:c for c in service.state.characters.char_info}
        for plan in result['partner_rewards']:
            char=by_index.get(plan['parameters']['inven_index'])
            plan['label']=self.catalog.lookup('character',char.id)['name'] if char is not None else '未知角色'
        result['purchase_options']=[dict(index=i,name=self.catalog.item(t,row.PurchasePriceId[i])['name'],
            count=row.PurchasePriceCount[i],daily_limit=row.DailyPurchaseLimit) for i,t in enumerate(row.PurchasePriceType)]
        result['queried_at']=datetime.now().astimezone().isoformat()
        result['characters']=self.catalog.annotate(service.state.characters).get('char_info',[])
        result['costumes']=self.catalog.annotate(service.state.costumes).get('costume_info',[])
        result['items']=self.catalog.annotate(service.state.items).get('item_info',[])
        from assistant_capture_items import consumable
        for entry, stack in zip(result['items'], service.state.items.item_info):
            if stack.keep_flag:
                continue
            try:
                action = consumable(self.catalog, stack)
            except (KeyError, ValueError):
                continue
            if action is not None and stack.item_count > 0 and not 0 < stack.expiry_time <= service.state.now_ms:
                entry['_use'] = action
        return safe(result)

    def validate_content_switch(self):
        if self.reconciliation_required or self.pending_case or self.daily_recovery():
            raise AssistantCondition('请先完成原操作核对与暂停的日常，再切换数据；原记录已保留。')
        if self.background_active or self.sync_tasks:
            raise Busy('后台查询仍在执行，请完成后再切换数据。')

    def content_deployment_pending(self):
        from content_update import public_status
        return bool((public_status(self.history_path) or {}).get('pending'))

    def refresh_content_deployment(self):
        from content_update import read
        value=read()
        if not value or Path(value['history']).resolve()!=self.history_path.resolve():return
        job=self.jobs.get(value['job_id'])
        if not job or job.get('state')!='restarting' or value['stage'] not in ('succeeded','failed'):return
        if value['stage']=='succeeded':
            active=runtime_content.active_bundle()
            running=(active or {}).get('manifest',{}).get('id')
            if (running!=value['candidate'] or runtime_content.restart_required() or
                    not self.restart_context or self.restart_context['instance']==value['server']['instance']):return
        job.update(state=value['stage'],finished_at=value['finished_at'],phase='结束',
                   error=value.get('error'),result={**job.get('result',{}),'validation':value['validation']})
        job.setdefault('result',{}).setdefault('data',{}).update(
            loaded=value['stage']=='succeeded',restart_required=runtime_content.restart_required(),
            deployment=dict(stage=value['stage'],rollback_loaded=value.get('rollback_loaded')))
        from content_update import write
        write(self.history_path,list(self.jobs.values()))

    def _run_content(self,ident,p):
        """Local jobs share the sole executor, but never open an account connector."""
        from content_adapter import scan,activate,rollback
        import content_update
        deployment=None
        previous=runtime_content.read_pointer()
        target=None
        try:
            def progress(done,total,step,status):
                if self.stop_event.is_set():raise ValueError('已停止扫描；当前生效数据未改变。')
                with self.lock:self.jobs[ident]['progress']=dict(done=done,total=total,step=step,status=status)
            if p['name'] in ('content_scan','content_update'):
                value=scan(self.catalog.tables,progress=progress)
            else:
                value={}
            if p['name']!='content_scan' and value.get('status') not in ('failed','review_required'):
                progress(0,1,'启用新版数据并准备自动重启','running')
                with self.lock:self.validate_content_switch()
                content_update.ensure_available(self.restart_context)
                if p['name']=='content_rollback':applied=rollback()
                else:applied=activate(value['id'] if p['name']=='content_update' else p['parameters']['candidate'])
                target=runtime_content.read_pointer()
                value.update(applied)
                if runtime_content.restart_required():
                    deployment=content_update.arm(job_id=ident,history=self.history_path,
                        server=self.restart_context,previous=previous,validation='新版数据校验通过，正在自动重启并加载。')
                    value.update(loaded=False,validation=deployment['validation'])
                else:value.update(loaded=True,validation='所选版本已加载生效，无需重启。')
            value.pop('extraction',None)
            review=value.get('status')=='review_required'
            failed=value.get('status')=='failed' or review
            payload=dict(state='failed' if failed else 'restarting' if deployment else 'succeeded',result=dict(data=value,
                validation=value.get('validation','本地扫描未完成，请查看待适配原因。')),rewards=[],
                error=(value.get('validation') if review else value.get('error')) if failed else None,
                request_status='已查询官方版本；未发送游戏变更' if value.get('game_requests_sent') else '未发送游戏请求',requests=[])
            if review:payload['failure_category']='content_review_required'
            if p['name'] in ('content_scan','content_update') and isinstance(value.get('id'),str):
                payload['evidence']='local-validation/content-adapter/candidates/'+value['id']
        except Exception as exc:
            if target is not None and not deployment and runtime_content.read_pointer()==target:
                content_update.restore_pointer(target,previous)
            payload=dict(state='failed',error=str(exc) if isinstance(exc,ValueError) else '本地数据操作失败，请检查候选数据目录。',
                         error_type=type(exc).__name__,requests=[],request_status='未发送游戏请求')
        with self.lock:
            self.jobs[ident].update(payload,phase='自动重启并核对加载' if deployment else '结束')
            if not deployment:self.jobs[ident]['finished_at']=datetime.now().astimezone().isoformat()
            self.active=None
            self.history_path.parent.mkdir(parents=True,exist_ok=True)
            temp=self.history_path.with_suffix('.tmp')
            temp.write_text(json.dumps(list(self.jobs.values()),ensure_ascii=False,indent=2),encoding='utf-8')
            temp.replace(self.history_path)
            if deployment:content_update.release(ident)

    def _run(self,ident,p):
        if p['kind']=='workflow' and p['name'] in LOCAL_OPERATIONS:
            return self._run_content(ident,p)
        api=None
        login_established=False
        service=None
        assistant=None
        directory=self.evidence/(datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'-'+ident)
        result=None
        prior_pending=self.pending_case
        try:
            if p['kind']=='action'and p['name']=='exploration_quest_resume':
                if (p.get('recovery_binding')and p['recovery_binding']!=hashlib.sha256(json.dumps(
                    self.pending_case,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()):
                    raise AssistantCondition('原操作核对记录已变化，请重新预览；未发送请求。')
                case,binding=self.exploration_resume_case(p['parameters'].get('job_id'))
                if p.get('exploration_job_binding')and binding!=p['exploration_job_binding']:
                    raise AssistantCondition('原探索历史证据已变化，请重新预览；未发送请求。')
                if p['parameters'].get('job_id'):
                    self.persist_pending(case);self.reconciliation_required=True;prior_pending=case
            with self.lock:self.jobs[ident]['phase']='登录游戏' if p['name']=='login' else '复用会话'
            refresh=p['kind']=='action' and p['name']=='login'
            connected_at=time.monotonic()
            connector=self.public_connector if p['kind']=='route' and ROUTES[p['name']]['path'] in PUBLIC_CONFIG_ENDPOINTS else self.connector
            if connector is connect and not refresh:
                api,user=CapturedAPI(RelationshipJournalClient(self.session,directory)),self.user
            else:api,user=connector(directory,refresh=refresh)
            login_meta=directory/'login-result.private.json'
            if refresh and isinstance(getattr(api.client,'rows',None),list) and login_meta.exists():
                api.client.rows.append(dict(path='/LoginUser',prefix='000-LoginUser',time=datetime.now().astimezone().isoformat(),
                    status='returned',elapsed_ms=round((time.monotonic()-connected_at)*1000),decoded=True,
                    transport=json.loads(login_meta.read_text(encoding='utf-8'))))
                api.client.save()
            def event(row):
                value=public_request(row)
                with self.lock:
                    log=self.jobs[ident].setdefault('requests',[])
                    if log and log[-1].get('prefix')==value.get('prefix'):log[-1]=value
                    else:log.append(value)
            api.client.on_event=event
            with self.lock:self.jobs[ident]['phase']='执行与状态核对'
            if refresh:
                login_established=True
                self.session={k:getattr(api.client,k,'') for k in ('user_key','session_cookie','owner_index')}
                self.user=user
                WebController.bind_login_pack(self,user)
                self.wallet_current=user is not None
                self.logged_in_at=datetime.now().astimezone().isoformat()
                self.login_context={'newbie_pass_step':user.newbie_pass_step} if isinstance(user,pb.UserDBInfo) else {}
                self.snapshot=None
                self.panels={}
                if isinstance(user,pb.UserDBInfo):
                    self.attach_cache(user,self.jobs[ident]['started_at'])
                    self.cache.invalidate(set(READ_ONLY))
                    self.panels={};self.cache.data['panels']=self.panels
                    self.snapshot=None;self.cache.data['snapshot']=None
                if self.reconciliation_required and (self.pending_case or {}).get('name')=='arena':
                    try:self.reconcile_arena(api)
                    except AssistantCondition:pass
                # Login rewards belong to this explicit login, not to queries.
                if not self.reconciliation_required:
                    self.persist_pending(dict(name='login',kind='login-rewards',evidence=str(directory)))
                    require_mutation(api.call('Attendance'),'Attendance after login')
                    observe=require(api.call('AttendanceInfo'),'AttendanceInfo after login')
                    self.persist_pending(None)
                    self.wallet_current=False
            api.client.login_context=self.login_context
            api.client.current_pack_id=WebController.current_login_pack(self)
            api.client.fishing_capacity=getattr(self.user,'fishing_fish_inven_slot',None) or None
            api.client.arena_refresh_wallet=lambda phase: self.refresh_arena_wallet(api.client,phase)
            api.client.relationship_refresh_wallet=lambda phase: self.refresh_arena_wallet(api.client,phase,purpose='relationships')
            api.client.event_refresh_wallet=lambda phase: self.refresh_arena_wallet(api.client,phase,purpose='event_shop')
            api.client.managed_refresh_wallet=lambda phase: self.refresh_arena_wallet(api.client,phase,purpose='managed_shop_refinement')
            from assistant_shops import wallet_values
            api.client.managed_wallet_snapshot=wallet_values(self.user)
            daily_case=p['name'] in ('daily_run','daily_resume')
            def parent_case():
                return dict(name=p['name'],kind=p['kind'],evidence=str(directory),started_at=self.jobs[ident]['started_at'],
                            parameters=p['parameters'],account=self.cache.account if self.cache else None,data_version=self.data_version)
            def arena_started(index,evidence,parameters):
                api.client.save()
                case=dict(name='arena_batch',kind='workflow',evidence=evidence,
                    batch_evidence=str(directory),started_at=self.jobs[ident]['started_at'],
                    parameters=parameters,account=self.cache.account if self.cache else None,data_version=self.data_version)
                if daily_case:
                    case.update(name=p['name'],kind=p['kind'],daily_evidence=str(directory),daily_step='arena',
                                parameters=p['parameters'],arena_parameters=parameters)
                self.persist_pending(case)
            def arena_verified(index,evidence,value):
                self.persist_pending(parent_case() if daily_case else None)
            api.client.arena_match_started=arena_started
            api.client.arena_match_verified=arena_verified
            def event_started(step,current):
                api.client.save()
                case=parent_case()
                case.update(daily_evidence=str(directory),daily_step=step,evidence=current['evidence'],
                    daily_action=current['name'],event_parameters=current['parameters'])
                self.persist_pending(case)
            api.client.event_action_started=event_started
            api.client.event_action_verified=lambda:self.persist_pending(parent_case())
            def exploration_quest_started(parameters):
                case=parent_case();case.update(name='exploration_quest',kind='workflow',parameters=parameters)
                if p['name']=='exploration_quest_resume':
                    source=p['parameters'].get('job_id')or(prior_pending or{}).get('resumed_from_job_id')
                    if source:case['resumed_from_job_id']=source
                self.persist_pending(case)
            api.client.exploration_quest_started=exploration_quest_started
            self.observe_queries(api)
            if p['mutation'] and self.cache:
                self.cache.invalidate(INVALIDATIONS.get(p['name'],set(READ_ONLY)))
            if p['mutation'] and p['name'] not in ('arena_resume','combat_check','combat_resume','exploration_battle_resume','exploration_battle_cancel','exploration_quest_resume','permanent_resume','permanent_cancel'):
                if p['name'] in ('arena','arena_batch'):api.client.save()
                self.persist_pending(dict(name=p['name'],kind=p['kind'],evidence=str(directory),started_at=self.jobs[ident]['started_at'],
                                          parameters=p['parameters'],account=self.cache.account if self.cache else None,data_version=self.data_version))
            if p['kind']=='route':
                response=require(api.call(p['name'],**p['parameters']),p['name'])
                result={'route':p['name'],'response':safe(self.catalog.annotate(response)),
                        'validation':'服务端业务成功；底层调用未做业务后查' if p['mutation'] else '当前服务器只读查询成功'}
                if p['mutation']:
                    with self.lock:self.snapshot=None
            elif p['kind']=='workflow':
                def progress(done,total,step,status):
                    with self.lock:
                        job=self.jobs[ident]
                        job['progress']={'done':done,'total':total,'step':OPERATIONS.get(step,step),'status':status}
                        job.setdefault('steps',[]).append(dict(done=done,total=total,step=OPERATIONS.get(step,step),status=status))
                assistant=AssistantService(api,self.catalog,progress,self.stop_event.is_set)
                value=assistant.run(p['name'],p['parameters'])
                if p['name']=='panel':
                    with self.lock:self.panels[p['parameters']['feature']]=safe(value)
                elif p['name']=='gacha_history':
                    with self.lock:
                        panel=self.panels.get('gacha')
                        if panel is not None:
                            history=panel.get('history',{})
                            existing=history.get('rows',[])
                            from collections import Counter
                            keys=Counter(r.get('record_key') for r in existing)
                            added=[]
                            for row in value['rows']:
                                key=row.get('record_key')
                                if keys[key]>0:keys[key]-=1
                                else:added.append(row)
                            # Older pages may omit account-wide totals; retain the
                            # authoritative totals already returned with page one.
                            merged=dict(value)
                            for key in ('statistics','totals'):
                                if not merged.get(key) and history.get(key):merged[key]=history[key]
                            history.update(merged,rows=existing+added,
                                has_more=bool(added) and int(value['next_cursor'])<p['parameters']['cursor'])
                            panel['history']=history
                            panel['queried_at']=datetime.now().astimezone().isoformat()
                elif p['name']=='daily_run' and getattr(assistant,'last_daily_panel',None):
                    with self.lock:self.panels['routine']=safe(assistant.last_daily_panel)
                result={'data':assistant.export(value),'completed_mutations':assistant.completed,
                        'validation':'工作流完成；逐项响应和后查见结果' if p['mutation'] else '当前服务器功能状态查询成功'}
                if isinstance(value,dict) and 'summary' in value:
                    result['daily_summary']=value['summary']
                    result['validation']=value['validation']
                if isinstance(value,dict) and 'equipment_summary' in value:
                    result['equipment_summary']=value['equipment_summary']
                    result['validation']=value['validation']
                if p['name'] in ('monster_equipment','target_crafting') and isinstance(value,dict):
                    result['validation']=value['validation']
                if isinstance(value,dict) and 'batch_summary' in value:
                    result['batch_summary']=value['batch_summary']
                    summary=value['batch_summary']
                    result['validation']=f"竞技场已核对 {summary['completed_battles']} / {summary['planned_battles']} 场，免费券消耗 {summary['free_used']}，持久券消耗 {summary['persistent_used']}。"+('已停止，未继续新开对局。' if summary['stopped'] else '')
            elif p['name']=='arena_check':
                result=self.reconcile_arena(api)
            elif p['name']=='missions_check':
                result=self.reconcile_missions(api)
            elif p['name']=='hunt_check':
                result=self.reconcile_hunt(api)
            elif p['name']=='events_check':
                result=self.reconcile_events(api)
            elif p['name']=='routine_check':
                result=self.reconcile_routine(api)
                prior_pending=None
            elif p['name']=='exploration_quest_resume':
                case=self.pending_case or {}
                if case.get('name')!='exploration_quest':raise AssistantCondition('没有可继续的手动探索原任务。')
                from assistant_exploration import resume_quest
                assistant=AssistantService(api,self.catalog,stopped=self.stop_event.is_set)
                result=resume_quest(assistant,case)
                original_job_id=p['parameters'].get('job_id')or case.get('resumed_from_job_id')
                if original_job_id:
                    original_job=self.jobs.get(original_job_id)
                    if original_job and original_job.get('name')=='exploration_quest':
                        original_job['resolved_by']=ident
                        self.jobs[ident]['resumed_from']=original_job_id
                self.persist_pending(None);self.reconciliation_required=False;prior_pending=None
                if self.cache:self.cache.invalidate(set(READ_ONLY))
                for panel in self.panels.values():panel['stale']=True
            elif p['name'] in ('exploration_battle_check','exploration_battle_resume','exploration_battle_cancel'):
                case=self.pending_case or {}
                WebController.validate_daily_identity(self,case)
                recovery=self.recovery() or {}
                if recovery.get('operation')!='exploration_battle':
                    raise AssistantCondition('当前待核对记录不是每周探索原战斗。')
                assistant=AssistantService(api,self.catalog,stopped=self.stop_event.is_set)
                from assistant_exploration import reconcile_exploration_battle,resume_exploration_battle
                if p['name']=='exploration_battle_cancel':
                    if recovery.get('can_cancel') is not True:raise AssistantCondition('当前探索原局不满足明确取消条件。')
                    from exploration_battle_recovery import cancel_exploration_battle
                    result=cancel_exploration_battle(assistant,case)
                elif p['name']=='exploration_battle_resume':
                    if not recovery.get('can_resume'):raise AssistantCondition('当前探索原局尚不满足继续条件。')
                    result=resume_exploration_battle(assistant,case)
                else:result=reconcile_exploration_battle(assistant,case)
                if result.get('resolved') is not True:raise AssistantCondition('探索原局尚未核对完成，保留原记录。')
                if case.get('name')=='exploration_quest'and result.get('incomplete')and not result.get('original_start_rejected'):
                    if p['name']=='exploration_battle_check':
                        result=dict(result,continuation_required=True,
                            validation='原战斗已只读核对；继续入口将补上原局实际击杀进度并完成所选探索链。')
                    else:
                        from assistant_exploration import resume_quest
                        result=resume_quest(assistant,case,battle_checked=True)
                if result.get('continuation_required'):
                    prior_pending=case
                else:
                    result=self.resolve_daily_recovery(case,api,result,'completed')
                    self.persist_pending(None);self.reconciliation_required=False;prior_pending=None
                if self.cache:self.cache.invalidate(set(READ_ONLY))
                for panel in self.panels.values():panel['stale']=True
            elif p['name'] in ('shop_check','refine_check','smelt_check','equip_main_check','equipment_economy_check','growth_plan_check','inventory_loadout_check','arcade_check','crafting_plan_check','field_check','field_talent_check','permanent_check','permanent_resume','permanent_cancel'):
                case=self.pending_case or {}
                WebController.validate_daily_identity(self,case)
                expected_operation={'shop_check':'shop','refine_check':'refinement','smelt_check':'smelting','equip_main_check':'equip_main','equipment_economy_check':'equipment_economy','arcade_check':'arcade','growth_plan_check':'growth_plan','inventory_loadout_check':'inventory_loadout','crafting_plan_check':'crafting_plan','field_check':'field','field_talent_check':'field_talent','permanent_check':'permanent','permanent_resume':'permanent','permanent_cancel':'permanent'}[p['name']]
                if (self.recovery() or {}).get('operation')!=expected_operation:
                    raise AssistantCondition('当前待核对记录与所选核对入口不一致。')
                assistant=AssistantService(api,self.catalog)
                if p['name']=='shop_check':
                    from assistant_shops import reconcile_shop
                    result=reconcile_shop(assistant,case)
                elif p['name']=='refine_check':
                    from assistant_refinement import reconcile_refinement
                    result=reconcile_refinement(assistant,case)
                elif p['name']=='smelt_check':
                    from assistant_smelting import reconcile_smelt
                    result=reconcile_smelt(assistant,case,READ_ONLY)
                elif p['name']=='equip_main_check':
                    from assistant_main_option import reconcile_main_option
                    result=reconcile_main_option(assistant,case)
                elif p['name']=='equipment_economy_check':
                    from assistant_economy import reconcile_economy
                    result=reconcile_economy(assistant,case)
                elif p['name']=='crafting_plan_check':
                    from assistant_crafting_plan import reconcile_crafting
                    result=reconcile_crafting(assistant,case)
                elif p['name'] in ('permanent_check','permanent_resume','permanent_cancel'):
                    from assistant_permanent_recovery import reconcile_permanent,resume_permanent,cancel_permanent
                    if p['name']=='permanent_cancel':
                        if (self.recovery() or {}).get('can_cancel') is not True:
                            raise AssistantCondition('当前原场尚不满足明确放弃条件。')
                        assistant.stopped=self.stop_event.is_set
                        result=cancel_permanent(assistant,case)
                        if (not isinstance(result,dict) or result.get('verification',{}).get('level')!='business_postconditions'
                                or result.get('cancelled') is not True or result.get('stage_completed') is not False
                                or result.get('battle_completed') is not False):
                            raise AssistantCondition('放弃原场尚未通过完整后查，保留原记录。')
                    elif p['name']=='permanent_resume':
                        if not (self.recovery() or {}).get('can_resume'):raise AssistantCondition('常驻挑战原操作尚不满足继续条件。')
                        assistant.stopped=self.stop_event.is_set
                        result=resume_permanent(assistant,case)
                        if not isinstance(result,dict) or result.get('verification',{}).get('level')!='business_postconditions':
                            raise AssistantCondition('常驻挑战原操作缺少完整业务后查，保留原记录。')
                        result=dict(result,resolved=result.get('resolved',True))
                    else:result=reconcile_permanent(assistant,case)
                elif p['name']=='field_talent_check':
                    from assistant_field_talents import reconcile_field_talent
                    result=reconcile_field_talent(assistant,case)
                elif p['name']=='field_check':
                    from assistant_field_tasks import reconcile as reconcile_field
                    result=reconcile_field(assistant,case)
                elif p['name']=='arcade_check':
                    from assistant_arcade import reconcile_arcade
                    result=reconcile_arcade(assistant,case)
                elif p['name']=='growth_plan_check':
                    from assistant_growth_plan import reconcile_growth
                    result=reconcile_growth(assistant,case)
                else:
                    from assistant_loadouts import reconcile_loadout
                    result=reconcile_loadout(assistant,case)
                if result.get('resolved') is not True:
                    raise AssistantCondition('原操作尚未核对完成，保留原记录。')
                outcome=permanent_daily_outcome(p['name'],result) if p['name']in('permanent_check','permanent_resume','permanent_cancel')else'completed'
                result=self.resolve_daily_recovery(case,api,result,outcome)
                self.persist_pending(None);self.reconciliation_required=False;prior_pending=None
                if self.cache:self.cache.invalidate(set(READ_ONLY))
                for panel in self.panels.values():panel['stale']=True
            elif p['name']=='combat_check':
                result=self.reconcile_combat(api)
                if result.get('resolved') is True:prior_pending=None
            elif p['name']=='combat_resume':
                case=self.combat_case()
                from battle_engine.pve_resume import resume_pve,event_entry_recovery
                assistant=AssistantService(api,self.catalog,stopped=self.stop_event.is_set)
                recover=event_entry_recovery(case)
                if recover is not None:
                    result=recover(assistant,case,cancel=True)
                    if result.get('resolved') is not True:
                        raise AssistantCondition('未结算的活动原入场尚未核对结清，保留原记录。')
                else:
                    result=resume_pve(assistant,case['evidence'])
                result=self.resolve_daily_recovery(case,api,result,'completed')
                self.persist_pending(None);self.reconciliation_required=False
                prior_pending=None
            elif p['name']=='daily_resume':
                source,checkpoint=self.daily_resume_case(p['parameters']['job_id'])
                def progress(done,total,step,status):
                    with self.lock:
                        self.jobs[ident]['progress']=dict(done=done,total=total,step=OPERATIONS.get(step,step),status=status)
                        self.jobs[ident].setdefault('steps',[]).append(dict(done=done,total=total,step=OPERATIONS.get(step,step),status=status))
                assistant=AssistantService(api,self.catalog,progress,self.stop_event.is_set)
                value=assistant.run_daily_plan(checkpoint['parameters'],resume_from=source)
                if getattr(assistant,'last_daily_panel',None):self.panels['routine']=safe(assistant.last_daily_panel)
                result=dict(data=assistant.export(value),completed_mutations=assistant.completed,validation=value['validation'],daily_summary=value['summary'])
            elif p['name']=='arena_resume':
                case=self.pending_case or {}
                if (self.recovery() or {}).get('operation')!='arena' or not case.get('evidence'):
                    raise AssistantCondition('没有可继续的已保存竞技场。请查看操作记录。')
                if not self.cache or not case.get('account') or case['account']!=self.cache.account:
                    raise AssistantCondition('已保存竞技场账号未确认或属于其他账号；保留锁，不能继续或重新匹配。')
                if case.get('data_version')!=self.data_version:
                    raise AssistantCondition('已保存竞技场数据版本未确认或已变化；保留同场记录，不能直接提交。')
                self.validate_daily_identity(case)
                from battle_engine.resume import resume_pvp
                result=resume_pvp(api,self.catalog.tables,case['evidence'],client_verified_skip=True)
                result=self.resolve_daily_recovery(case,api,result,'completed')
                for original in self.jobs.values():
                    if str(ROOT/original.get('evidence','')) in (str(Path(case['evidence'])),str(Path(case.get('batch_evidence',case['evidence'])))):
                        original['resolved_by']='原场恢复并完成资源后查：'+str(directory)
                self.persist_pending(None)
                self.reconciliation_required=False
                prior_pending=None
            else:
                service=RelationshipService(api,self.catalog.tables,user)
                service.wallet_current=self.wallet_current
                service.refresh()
                v=p['parameters'];name=p['name']
                if name=='counsel':result=service.counsel(v['friendship_id'],quick=v.get('quick',False))
                elif name=='gift':result=service.gift(v['friendship_id'],{v['inventory_index']:v['count']})
                elif name=='dating':result=service.run_dating(v['group_id'],choice=v.get('choice',0),max_episodes=v.get('episodes',1))
                elif name=='story':result=service.clear_special(v['group_id'],v['episode_id'])
                elif name=='buy':result=service.buy_dating_ap(v['count'],price_index=v.get('price_index',0))
                elif name=='partner':result=[asdict(a) for a in service.partner_plans()]
                elif name=='partner_claim':result=service.claim_partner(RelationshipAction(v['route'],{k:x for k,x in v.items() if k!='route'}))
                else:result={'message':'当前状态已查询'}
                # Do not claim a fresh full wallet after rewards invalidate it.
                if p['mutation']:service.refresh()
                summary=self._named_summary(service)
                self.user=service.user
                self.wallet_current=service.wallet_current
                with self.lock:self.snapshot=summary
                result={'result':result,'completed_mutations':service.completed,'snapshot':summary,
                        'validation':'变更已通过当前状态后查核对' if p['mutation'] else '当前服务器只读查询成功'}
            payload={'state':'succeeded','result':safe(result),'rewards':safe(response_rewards(api.client,self.catalog,READ_ONLY)),
                     'evidence':str(directory.relative_to(ROOT)) if directory.is_relative_to(ROOT) else str(directory)}
        except Exception as exc:
            if directory.exists():(directory/'exception.private.txt').write_text(traceback.format_exc(),encoding='utf-8')
            # Exception strings can contain request values or URLs. Never relay
            # arbitrary transport/server exception text to the browser/log.
            uncertain=bool(getattr(exc,'reconciliation_required',False) or (service and service.reconciliation_required) or (assistant and assistant.pending))
            if assistant and assistant.start_row is not None:
                sent=api.client.rows[assistant.start_row:]
                # Precondition/read failures before any mutating send must not
                # lock an otherwise healthy account. A post-query cannot erase
                # an earlier unknown mutation from the durable ledger.
                mutation_rows=[r for r in sent if r.get('path','').lstrip('/') not in READ_ONLY and r.get('path') not in ('/BatchRequest','/LoginUser')]
                if not mutation_rows:uncertain=False
            if assistant and isinstance(exc,AssistantCondition) and not assistant.pending:uncertain=False
            if self.preserve_exploration_battle_failure(directory,assistant):uncertain=True
            if (p['kind']=='action'and p['name']=='exploration_quest_resume'
                and prior_pending and self.pending_case==prior_pending):uncertain=True
            if (p['kind']=='action'and p['name']=='combat_check'and p['mutation']
                and prior_pending and self.pending_case==prior_pending):uncertain=True
            if p['mutation'] and service is None and assistant is None and api is not None:
                transport=getattr(api.client,'last_result',{})
                logged=getattr(api.client,'rows',None)
                if isinstance(logged,list) and not any(r.get('path','').lstrip('/') not in READ_ONLY and r.get('path') not in ('/BatchRequest','/LoginUser') for r in logged):
                    uncertain=False
                else:uncertain=transport.get('error_type') in (None,0)
            if p['mutation']:
                with self.lock:self.snapshot=None
            if uncertain:self.reconciliation_required=True
            message=str(exc) if isinstance(exc,(RelationshipCondition,AssistantCondition,RecoveryCondition,WorkflowPrecondition)) else '操作未完成，请查看状态和本地私有账本。'
            if isinstance(exc,BattleInputError):message=exc.public_message
            if isinstance(exc,UnsupportedBattleMechanism):message='战斗引擎遇到尚未支持的机制：'+str(exc)
            if isinstance(exc,WorkflowFailure):message='流程在 '+exc.phase+' 未完成；已停止后续步骤，请核对当前状态。'
            diagnostics=getattr(exc,'diagnostics',{})
            login_failure=isinstance(exc,WorkflowFailure) and exc.phase=='Current login refresh'
            if diagnostics.get('error_type') not in (None,0) and not login_failure:
                message+=' HTTP '+str(diagnostics.get('http_status','?'))+'，业务码 '+str(diagnostics['error_type'])+'。'
                if not uncertain:message+=' 已通过后查核对本次拒绝，可以继续操作。'
            if isinstance(exc,Stopped):message='已按请求在步骤之间停止，已完成步骤保留。'
            current_rows=getattr(api.client,'rows',[]) if api is not None else []
            category=failure_category(current_rows if isinstance(current_rows,list) else [],READ_ONLY,
                local=(not uncertain and isinstance(exc,(RelationshipCondition,AssistantCondition,RecoveryCondition,
                                                        WorkflowPrecondition,BattleInputError))),
                unsupported=isinstance(exc,UnsupportedBattleMechanism),uncertain=uncertain)
            if getattr(exc,'summary',None) and not uncertain:
                # Prior completed matches do not make a later zero-send local
                # failure an uncertain mutation or justify a misleading lock.
                category='query_failed'
                if isinstance(exc.__cause__,(BattleInputError,BattleTeamPrecondition)):
                    category='local_validation'
                    message=exc.__cause__.public_message
                if isinstance(exc.__cause__,PermissionError):
                    category='local_validation'
                    message='写入日常进度文件时遇到 Windows 文件占用；当前子场未发送变更，此前成功步骤保留，可继续剩余日常。'
            if login_failure:
                detail=login_failure_details(diagnostics)
                message=detail['message']
                if not uncertain:category=detail['category']
            if isinstance(exc,WorkflowPrecondition) and '引擎类型' in str(exc):category='engine_unsupported'
            if category=='local_validation' and '未发送' not in message:message+=' 当前步骤本地校验未通过／未发送该步骤变更请求；此前成功步骤保留。'
            if category=='post_query_failed':message+=' 变更已发送，但后查或状态核对未完成；保留锁，不会重发。'
            elif category=='network_unknown':message+=' 请求结果未确认；请先核对当前状态，不会自动重发。'
            payload={'state':'stopped' if isinstance(exc,Stopped) else 'failed','error_type':type(exc).__name__,'error':message,
                     'failure_category':category,'reconciliation_required':uncertain,'completed_mutations':assistant.completed if assistant else service.completed if service else [],
                     'evidence':str(directory.relative_to(ROOT)) if directory.is_relative_to(ROOT) else str(directory)}
            if getattr(exc,'eligibility',None):payload['eligibility']=exc.eligibility
            if assistant and assistant.step_results:payload['step_results']=assistant.export(assistant.step_results)
            manifest=directory/'arena-batch.private.json'
            if p['name']=='arena_batch' and manifest.is_file():
                batch=json.loads(manifest.read_text(encoding='utf-8'))
                payload['batch_summary']=batch.get('batch_summary',{})
            equipment_manifest=directory/'equipment-batch.private.json'
            if p['name']=='equipment_salvage' and equipment_manifest.is_file():
                equipment_batch=json.loads(equipment_manifest.read_text(encoding='utf-8'))
                summary=equipment_batch.get('summary',{})
                payload['equipment_summary']=summary
                payload['error']+=f" 此前已后查确认分解 {summary.get('dismantled',0)} / {summary.get('planned',0)} 件；当前未核对批次不会重发。"
            if getattr(exc,'summary',None):payload['daily_summary']=exc.summary
            if diagnostics:payload['failure_request']=public_request({'transport':diagnostics,'path':diagnostics.get('path')})
            if login_failure and api is None:
                row=dict(path='/LoginUser',prefix='000-LoginUser',status='returned' if 'http_status' in diagnostics else 'raised',
                         decoded=False,transport=diagnostics)
                payload.update(requests=[public_request(row)],network_requests_sent=1,mutation_requests_sent=0,
                               request_status='登录请求失败；未发送后续签到或任务请求')
        finally:
            try:
                if api is not None:
                    rows=getattr(api.client,'rows',[])
                    if not isinstance(rows,list):rows=[]
                    payload['requests']=[public_request(r) for r in rows]
                    payload['network_requests_sent']=len(rows)
                    payload['mutation_requests_sent']=sum(r.get('path','').lstrip('/') not in READ_ONLY for r in rows)
                    if payload.get('state')=='failed' and not rows:
                        payload['request_status']='本地校验未通过／未发送请求' if payload.get('failure_category')=='local_validation' else '未发送业务请求'
                    elif payload.get('state')=='failed' and not payload['mutation_requests_sent']:
                        payload['request_status']='已执行必要查询；'+('本地校验未通过／未发送变更请求' if payload.get('failure_category')=='local_validation' else '查询未完成／未发送变更请求')
                    # Preserve successful earlier rewards if a later step fails.
                    payload.setdefault('rewards',safe(response_rewards(api.client,self.catalog,READ_ONLY)))
                    if any(r.get('path') not in ('/LoginUser',) and r.get('path','').lstrip('/') not in READ_ONLY for r in rows if isinstance(r,dict)):
                        self.wallet_current=False
                        if p['kind']!='action':self.user=None
                    if refresh and getattr(api.client,'login_response',None) is not None:
                        payload.setdefault('rewards',safe(response_rewards(api.client,self.catalog,READ_ONLY)))
                if p['mutation']:
                    if payload.get('reconciliation_required'):self.reconciliation_required=True
                    else:self.persist_pending(prior_pending)
                elif refresh and payload.get('state')!='succeeded':
                    # LoginUser may succeed even when a later reward/query fails.
                    payload['login_established']=login_established
                if api is not None:api.client.close()
                if self.cache:
                    self.cache.data['panels']=self.panels
                    self.cache.data['snapshot']=self.snapshot
                    self.cache.save()
                if directory.exists():
                    (directory/'web-result.private.json').write_text(json.dumps(safe(payload),ensure_ascii=False,indent=2),encoding='utf-8')
            except Exception as exc:
                payload.pop('result',None)
                payload.update(state='failed',error_type=type(exc).__name__,error='任务收尾或持久化失败，请检查本地证据。')
                if p['mutation']:
                    self.reconciliation_required=True
                    payload['reconciliation_required']=True
            with self.lock:
                if p['mutation']:
                    if p['kind']!='action':self.snapshot=None
                    invalid=INVALIDATIONS.get(p['name'],set(READ_ONLY))
                    for name,panel in self.panels.items():
                        if not (p['name']=='daily_run' and payload.get('state')=='succeeded' and name=='routine' and getattr(assistant,'last_daily_panel',None)):
                            observed=set(panel.get('responses',{}))|set(panel.get('dependent_queries',()))
                            if not panel.get('responses') or observed&invalid:panel['stale']=True
                self.jobs[ident].update(payload,finished_at=datetime.now().astimezone().isoformat())
                self.jobs[ident]['phase']='结束'
                self.active=None
                if self.cache:
                    self.cache.data['panels']=self.panels
                    self.cache.save()
                history_tmp=self.history_path.with_suffix('.tmp')
                history_tmp.parent.mkdir(parents=True,exist_ok=True)
                history_tmp.write_text(json.dumps(list(self.jobs.values()),ensure_ascii=False,indent=2),encoding='utf-8')
                history_tmp.replace(self.history_path)

    def save_preferences(self,value):
        with self.lock:
            if isinstance(value,dict):
                value={k:v for k,v in value.items() if k!='crafting_targets'}
                if 'shops' in self.preferences:value.setdefault('shops',self.preferences['shops'])
                if 'crafting_targets' in self.preferences:value['crafting_targets']=self.preferences['crafting_targets']
            return self._write_preferences(value)

    def save_crafting_targets(self,changes):
        if not isinstance(changes,dict):raise ValueError('打造目标应按配方填写。')
        with self.lock:
            targets={**self.preferences.get('crafting_targets',{}),**changes}
            return self._write_preferences({**self.preferences,'crafting_targets':targets})['crafting_targets']

    def _write_preferences(self,value):
        value=normalize_settings(value)
        self.settings_path.parent.mkdir(parents=True,exist_ok=True)
        tmp=self.settings_path.with_suffix('.tmp')
        tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
        tmp.replace(self.settings_path)
        self.preferences=value
        return value

    def close(self):
        if getattr(self,'auth_broker',None):self.auth_broker.close()
        self.pool.shutdown(wait=True)


def create_app(controller=None, *, bind_host='127.0.0.1', restart_port=None, account_manager=None, web_password=None):
    # Freeze the code identity once at process/app startup. Reading only the
    # disk hash on every /meta falsely labels an old Python process as new.
    def source_fingerprint():
        files = sorted(p for p in (ROOT/'backend').rglob('*')
                       if p.suffix in ('.py','.js','.css','.html') and '__pycache__' not in p.parts and 'tests' not in p.parts)
        return hashlib.sha256(b''.join(str(p.relative_to(ROOT)).encode()+p.read_bytes() for p in files)).hexdigest()[:16]
    running_build = source_fingerprint()
    app=Flask(__name__)
    bind_address=ipaddress.ip_address(bind_host)
    local_hosts={'127.0.0.1','localhost','::1',str(bind_address)}
    if bind_address.is_unspecified:
        local_hosts.add(socket.gethostname().lower())
    # Fixed warehouse plans can include 10000 int64 IDs and SHA256 fingerprints.
    app.config['MAX_CONTENT_LENGTH']=2*1024*1024
    if controller is None:
        from game_catalog import DATA
        if (DATA/'design-db/index.json').is_file() and (DATA/'current-design-protocol.pb').is_file():
            c=WebController()
        else:
            from types import SimpleNamespace
            # Authentication is independent of extracted game data. Never
            # replace unavailable tables with guessed gameplay defaults.
            catalog=SimpleNamespace(ready=False,tables=SimpleNamespace(databases={}))
            c=WebController(catalog=catalog)
    else:c=controller
    service_instance=secrets.token_hex(16)
    loaded_bundle=runtime_content.active_bundle()
    loaded_content=dict(candidate=(loaded_bundle or {}).get('manifest',{}).get('id'),
        manifest_sha256=runtime_content.digest(loaded_bundle['base']/'bundle.json') if loaded_bundle else None)
    if restart_port is not None:
        c.restart_context=dict(port=int(restart_port),listen_host=str(bind_address),
            instance=service_instance,process_id=os.getpid())
    app.extensions['bd2']=c
    csrf=secrets.token_urlsafe(32)
    auth_error=None
    if account_manager is None and controller is None:
        from web_accounts import AccountManager
        from auth_store import AuthStoreError
        from neon_auth import LoginError
        try:account_manager=AccountManager(c,migrate=True)
        except (AuthStoreError,LoginError) as exc:
            auth_error=str(exc)
            c.logged_in_at=None;c.session=None;c.user=None
            c.auth_manager=None
    from web_auth import register_auth
    c.auth_broker=register_auth(app,c,csrf,account_manager,auth_error)
    from web_access import register_access
    access_guard=register_access(app,csrf,web_password if web_password is not None else os.environ.get('BD2_WEB_PASSWORD'))

    @app.before_request
    def validate_request_origin():
        g.bd2_account_epoch=getattr(c,'account_epoch',0)
        # Wildcard listeners accept IP-address URLs and this computer's name,
        # while arbitrary DNS hosts remain blocked against DNS rebinding.
        host=urlsplit(request.host_url).hostname
        if host not in local_hosts:
            try:
                ipaddress.ip_address(host)
            except ValueError:
                abort(403)
            if not bind_address.is_unspecified:abort(403)
        if request.headers.get('Sec-Fetch-Site')=='cross-site':abort(403)
        origin=request.headers.get('Origin')
        if origin and origin!=request.host_url.rstrip('/'):abort(403)
        if request.method=='POST' and not hmac.compare_digest(request.headers.get('X-BD2-CSRF',''),csrf):abort(403)
        denied=access_guard()
        if denied is not None:return denied
        if account_manager and request.method=='POST' and request.path in ('/api/prepare','/api/execute','/api/run','/api/sync','/api/settings','/api/settings/crafting-targets','/api/stop','/api/recovery/abandon'):
            c.lock.acquire()
            g.bd2_account_lock=True
            g.bd2_account_epoch=c.account_epoch
            if request.headers.get('X-BD2-Account-Epoch')!=str(c.account_epoch):
                return jsonify(error='账号状态已经变化，请刷新当前页面后再操作。未发送游戏请求。',code='account_changed'),409
        if not getattr(c.catalog,'ready',True) and not (request.path in ('/','/login','/setup','/access','/api/state','/api/meta','/api/recovery/abandon') or request.path.startswith(('/api/auth/','/static/','/api/access/'))):
            return jsonify(error='缺少与当前版本匹配的游戏设计数据。可先进入 /login 完成授权；游戏功能请按 docs/web-login.md 准备数据并重启。',code='content_not_ready'),409

    @app.teardown_request
    def release_account_request(_):
        if getattr(g,'bd2_account_lock',False):
            g.bd2_account_lock=False
            c.lock.release()

    @app.after_request
    def headers(response):
        response.headers['X-BD2-Account-Epoch']=str(getattr(g,'bd2_account_epoch',getattr(c,'account_epoch',0)))
        response.headers['X-BD2-Service-Instance']=service_instance
        response.headers.update({'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
            'Referrer-Policy':'no-referrer','X-Frame-Options':'DENY',
            'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"})
        if request.path=='/login':
            response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self' https://www.gstatic.com https://apis.google.com; style-src 'self'; img-src 'self' data: https://*.googleusercontent.com; connect-src 'self' https://identitytoolkit.googleapis.com https://securetoken.googleapis.com https://www.googleapis.com https://browndust2-839cf.firebaseapp.com https://signin.browndust2.global; frame-src https://browndust2-839cf.firebaseapp.com https://signin.browndust2.global https://accounts.google.com; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
            response.headers['Cross-Origin-Opener-Policy']='same-origin-allow-popups'
        return response

    @app.errorhandler(ValueError)
    def bad_request(exc):
        # Public validation occurs before networking and credential fields are
        # rejected before protobuf parsing; don't expose parser input excerpts.
        message=str(exc) if isinstance(exc,(Busy,AssistantCondition)) else '参数无效、操作需使用业务入口，或预览已过期。请检查所选字段。'
        return jsonify(error=message,error_type=type(exc).__name__,failure_category='local_validation',network_requests_sent=0,
                       request_status='本地校验未通过／未发送请求'),409 if isinstance(exc,Busy) else 400

    @app.get('/')
    def index():return redirect('/login') if not getattr(c.catalog,'ready',True) else render_template('index.html',csrf=csrf)

    @app.get('/static/game-icons/<name>')
    def content_artwork(name):
        active=runtime_content.active_bundle()
        if active and (name in ('manifest.json','artwork-manifest.json','growth-catalog.json') or re.fullmatch(r'[0-9a-f]{24}\.webp',name)):
            directory=active['base']/'game-icons'
            if (directory/name).is_file():return send_from_directory(directory,name)
        return send_from_directory(ROOT/'backend/static/game-icons',name)

    @app.get('/api/meta')
    def meta():
        if not getattr(c.catalog,'ready',True):
            return jsonify(setup_required=True,build_id=running_build,source_changed=source_fingerprint()!=running_build,
                service_instance=service_instance,process_id=os.getpid(),loaded_content=loaded_content,
                data_version=c.data_version,account_epoch=getattr(c,'account_epoch',0),listen_host=str(bind_address),
                canonical_url=request.host_url.rstrip('/'),features=[],routes=[])
        from assistant_relationship_daily import relationship_daily_options
        from daily_resources import REWARDS
        return jsonify(routes=routes_public(),catalog=c.catalog.coverage(),captured_routes=len(MANIFEST['routes'])+len(FISH_MANIFEST['routes']),
        archived_routes=len(ARCHIVE_MANIFEST['routes']),source_routes=len(SOURCE_MANIFEST['routes']),version=APP_VERSION,
        features=feature_registry(),routine_steps=ROUTINE_STEPS,daily_steps=[dict(id=s,label=OPERATIONS[s],phase='claim' if s in REWARDS else 'activity') for s in DAILY_STEPS],
        daily_defaults=DAILY_DEFAULTS,daily_relationship_options=relationship_daily_options(c.catalog.tables),operations=OPERATIONS,api_version=3,
        build_id=running_build,source_changed=source_fingerprint()!=running_build,
        service_instance=service_instance,process_id=os.getpid(),loaded_content=loaded_content,
        data_version=c.data_version,account_epoch=getattr(c,'account_epoch',0),canonical_url=request.host_url.rstrip('/'),listen_host=str(bind_address))

    @app.get('/api/names')
    def names():
        offset=max(0,int(request.args.get('offset',0)));limit=min(100,max(1,int(request.args.get('limit',50))))
        return jsonify(c.catalog.search(request.args.get('q','')[:100],request.args.get('kind',''),offset,limit))

    @app.get('/api/names/<kind>/<ident>')
    def lookup(kind,ident):return jsonify(c.catalog.lookup(kind,ident))

    @app.get('/api/state')
    def state():
        def compact(job):
            value={k:v for k,v in job.items() if k!='result'}
            if 'result' in job:
                value['result_available']=True
                value['result']={k:v for k,v in job['result'].items() if k in ('validation','message','route','battle_result','change_vp','turns','events','daily_summary','batch_summary','equipment_summary')}
            return value
        from content_adapter import status as content_status
        with c.lock:
            c.refresh_content_deployment()
            account_state=account_manager.list_accounts() if account_manager else {}
            return jsonify(service_instance=service_instance,account_epoch=getattr(c,'account_epoch',0),snapshot=c.snapshot,active=c.active,auth_busy=getattr(c,'auth_busy',False),queued_queries=bool(c.sync_tasks),content_adapter=content_status(),
            login={'authenticated':bool(c.logged_in_at),'logged_in_at':c.logged_in_at,'selected':account_state.get('selected'),'actual':account_state.get('actual'),
                'needs_reauthorization':any(a.get('selected') and a.get('needs_reauthorization') for a in account_state.get('accounts',[])),
                'owner_index':str((c.session or {}).get('owner_index','')) if c.logged_in_at else '',
                'provider':next((a['provider'] for a in account_state.get('accounts',[]) if a['connected']),None)},
            panels=c.panels,settings=c.preferences,reconciliation_required=c.reconciliation_required,
            # Recovery is displayed after the worker stops. Its live journal
            # may be mid-write; internal reconciliation still uses c.recovery().
            recovery=None if c.active else c.recovery(),daily_recovery=c.daily_recovery(),abandonment=None if c.active else c.abandonment(),
            synchronization=c.sync_status,background_active=c.background_active,
            arena_pending=(c.pending_case or {}).get('name') in ('arena','arena_batch') or (c.pending_case or {}).get('daily_step')=='arena',
            missions_pending=(c.pending_case or {}).get('name') in ('daily_run','events','event','daily','weekly','passes','pass'),jobs=[compact(j) for j in reversed(list(c.jobs.values()))])

    @app.post('/api/sync')
    def synchronize():
        value=request.get_json()
        if not isinstance(value,dict) or set(value)-{'feature','force'} or type(value.get('force',False)) is not bool:
            raise AssistantCondition('同步参数无效；未发送请求。')
        return jsonify(c.synchronize(value.get('feature'),value.get('force',False)))

    @app.post('/api/recovery/abandon')
    def abandon_recovery():
        value=request.get_json()
        if (not isinstance(value,dict) or set(value)!={'confirm','token'} or value['confirm'] is not True or
                not isinstance(value['token'],str) or re.fullmatch('[0-9a-f]{64}',value['token']) is None):
            raise AssistantCondition('请确认放弃当前待处理的旧操作。')
        return jsonify(c.abandon_recovery(value['token']))

    @app.get('/api/jobs/<ident>')
    def job_result(ident):
        with c.lock:
            job=c.jobs.get(ident)
            if job is None:abort(404)
            return jsonify(job)

    @app.post('/api/settings')
    def preferences():return jsonify(c.save_preferences(request.get_json()))

    @app.post('/api/settings/crafting-targets')
    def crafting_targets():return jsonify(c.save_crafting_targets(request.get_json()))

    @app.post('/api/stop')
    def stop():
        with c.lock:
            if c.active is None:raise ValueError('No active task')
            c.stop_event.set()
            c.jobs[c.active]['stop_requested']=True
        return jsonify(message='当前不可拆分操作结束后停止；不会中断发送中的结算。')

    @app.post('/api/prepare')
    def prepare():
        value=request.get_json()
        if not isinstance(value,dict):raise ValueError('Expected an object')
        return jsonify(safe(c.prepare(value.get('kind'),value.get('name'),value.get('parameters',{}))))

    @app.post('/api/execute')
    def execute():
        value=request.get_json()
        if not isinstance(value,dict) or not isinstance(value.get('intent'),str):raise ValueError('Expected an intent')
        return jsonify(c.submit(value['intent'])),202

    @app.post('/api/run')
    def run_now():
        value=request.get_json()
        if not isinstance(value,dict):raise ValueError('Expected an object')
        prepared=c.prepare(value.get('kind'),value.get('name'),value.get('parameters',{}))
        return jsonify(c.submit(prepared['intent'])),202

    return app


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=8772)
    parser.add_argument('--host',type=ipaddress.ip_address,default=ipaddress.ip_address('0.0.0.0'),
                        help='监听 IP（默认 0.0.0.0，所有 IPv4 网卡；仅本机可设为 127.0.0.1）')
    args=parser.parse_args()
    # Existing transports sometimes log raw server errors; the UI exposes only
    # filtered results and durable private evidence, never those console logs.
    logging.disable(logging.CRITICAL)
    app=create_app(bind_host=str(args.host),restart_port=args.port)
    print(f'控制台监听：{args.host}:{args.port}；网页登录：http://localhost:{args.port}/login（无自动游戏请求）',flush=True)
    print('局域网访问须单独配置 BD2_WEB_PASSWORD；不配置时只允许本机使用。',flush=True)
    app.run(host=str(args.host),port=args.port,debug=False,use_reloader=False,threaded=True)


if __name__=='__main__':main()
