"""Account-scoped, versioned read cache. Never performs login or mutations."""
import base64
import hashlib
import json
from pathlib import Path
import time
from datetime import datetime, timezone
from assistant_state import observation

import protos_pb2 as pb
from google.protobuf.json_format import MessageToDict, ParseDict
from config import APP_VERSION, BUNDLE_VERSION


STABLE = {'CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo', 'PackInfo',
          'HuntingGroundInfoList', 'SkyWayInfo', 'PictorialBookInfo', 'CharPartnerInfo'}
SCHEDULE = {'GachaInfo', 'SkyWayScheduleInfo', 'EventScheduleInfo', 'EventHubInfo', 'MiniEventHubInfo', 'CashShopInfo', 'PassInfo', 'ScheduleInfo', 'NoticeInfo'}
TTL = {**dict.fromkeys(STABLE, 900), **dict.fromkeys(SCHEDULE, 60),
       'ItemInfo': 20, 'ChargeCostInfo': 15, 'ServerNowTime': 5}
INVALIDATIONS = {
    'hunt': {'HuntDispatchInfo', 'ItemInfo', 'ChargeCostInfo', 'MissionInfo', 'EventMissionInfo'},
    'arena': {'PvpBattleUserInfo', 'PvpBattleHistory', 'BattleVerifyState', 'ChargeCostInfo', 'ItemInfo', 'MissionInfo', 'EventMissionInfo'},
    'grow': {'CharInfo', 'ItemInfo'}, 'nodes': {'CostumeInfo', 'CharAwakeInfo', 'ItemInfo'},
    'char_heal': {'CharInfo', 'ItemInfo', 'PackInGameInfo', 'MissionInfo', 'EventMissionInfo'},
    'equip_lock': {'EquipInfo'}, 'item_keep': {'ItemInfo'}, 'equip_use': {'EquipInfo', 'CharInfo'},
    'smelt': {'EquipInfo', 'ItemInfo', 'CharInfo', 'CostumeInfo', 'MissionInfo', 'EventMissionInfo'}, 'dismantle': {'EquipInfo', 'ItemInfo'},
    'upgrade_break': {'EquipInfo', 'ItemInfo'}, 'equip_upgrade': {'EquipInfo', 'ItemInfo'},
    'equipment_salvage': {'EquipInfo', 'ItemInfo', 'MissionInfo', 'EventMissionInfo'},
    'monster_equipment': {'EquipInfo', 'ItemInfo', 'CharInfo', 'MissionInfo', 'EventMissionInfo'},
    'target_crafting': {'EquipInfo', 'ItemInfo', 'CharInfo', 'MissionInfo', 'EventMissionInfo'},
    'craft': {'EquipInfo', 'ItemInfo', 'CharInfo'}, 'pull': {'GachaInfo', 'ItemInfo', 'CharInfo', 'CostumeInfo'},
    'free_all': {'GachaInfo', 'ItemInfo', 'CharInfo', 'CostumeInfo'},
    'dispatch_claim': {'DispatchInfo', 'ItemInfo'}, 'dispatch_start': {'DispatchInfo', 'CharInfo', 'ItemInfo'},
}
INVALIDATIONS['arena_batch']=INVALIDATIONS['arena']
INVALIDATIONS['arena_resume']=INVALIDATIONS['arena']
INVALIDATIONS['gacha_history'] = set()
INVALIDATIONS['fishing_claim']={'FishingInfo','FishingTrapInfo','FishingItemInfo','FishingCollectionInfo',
    'ItemInfo','MissionInfo','EventMissionInfo'}
for _name in ('fishing_buy','fishing_sell','fishing_rod_set','fishing_skin_buy','fishing_skin_set'):
    INVALIDATIONS[_name]={'FishingInfo','FishingItemInfo','FishingShopBuyInfo','MissionInfo','EventMissionInfo'}
INVALIDATIONS['life_world_choose']={'LifeInfo','LifeUserInfo','PackInGameInfo'}
INVALIDATIONS['pack_story_clear']={'PackInfo','PackInGameInfo','QuestMaxClearInfo','CharInfo','CostumeInfo','ItemInfo','DeckInfo','MissionInfo'}
INVALIDATIONS['pack_story_quick']=INVALIDATIONS['pack_story_clear'] | {'EquipInfo','PresetInfo','BattleVerifyState','ChargeCostInfo','EventMissionInfo'}
INVALIDATIONS['pack_jam_claim']={'PackPreviewInfo','PackInfo','ItemInfo'}
INVALIDATIONS['event_board_play']={'MiniGameBoardInfo','ItemInfo','EventScheduleInfo','EventMissionInfo','MissionInfo'}
INVALIDATIONS['inventory_use']={'ItemInfo','CostumeInfo','CharInfo','EquipInfo','MissionInfo'}
INVALIDATIONS['costume_all_rounder']={'CostumeInfo','CharInfo','CashShopInfo','CashShopPurchaseCountInfo','MissionInfo'}
INVALIDATIONS['shop_buy']={'CashShopInfo','CashShopPurchaseCountInfo','ItemInfo','MissionInfo','EventMissionInfo','CharInfo','CostumeInfo','EquipInfo'}
for _name in ('equip_refine','equip_refine_auto','equip_refine_confirm'):
    INVALIDATIONS[_name]={'EquipInfo','CharInfo','ItemInfo','MissionInfo','EventMissionInfo'}
for _name in ('event_battle','monster_hunt'):
    INVALIDATIONS[_name]={'BattleVerifyState','PackEventBattleInfo','MonsterHuntUserInfo',
        'CharInfo','ItemInfo','EventScheduleInfo','EventMissionInfo','MissionInfo','ChargeCostInfo'}
INVALIDATIONS['event_battle'].update({'EquipInfo','CostumeInfo','DeckInfo','DeckCostumeSettingInfo','PresetInfo'})
for _name in ('event_story','event_shop_buy','event_mini'):
    INVALIDATIONS[_name]={'EventScheduleInfo','EventHubInfo','PackEventStoryInfo','FriendshipSpecialEpisodeInfo',
        'EventMissionInfo','EventRewardHistory','MiniGameRouletteInfo','MiniGameBingoInfo','MiniPuzzleInfo',
        'ItemInfo','CashShopInfo','CashShopPurchaseCountInfo','MissionInfo','ChargeCostInfo'}
for _name in ('pull','free_all'):
    INVALIDATIONS[_name].add('GachaLog')


def data_version(tables):
    """The installed extracted databases are the persistent fixed-data cache."""
    paths = sorted({p for values in tables.databases.values() for p in values})
    fingerprint = [(str(p.name), p.stat().st_size, p.stat().st_mtime_ns) for p in paths]
    schema=Path(__file__).parent/'protos.proto'
    return hashlib.sha256(json.dumps([APP_VERSION, BUNDLE_VERSION, fingerprint,
        hashlib.sha256(schema.read_bytes()).hexdigest()]).encode()).hexdigest()[:20]


class QueryCache:
    def __init__(self, root, account, version):
        self.version = version
        self.account = hashlib.sha256(str(account).encode()).hexdigest()[:24]
        self.path = Path(root) / (self.account + '-' + version + '.private.json')
        self.data = dict(queries={}, panels={}, wallet={}, snapshot=None)
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding='utf-8'))
                if data.get('account') == self.account:
                    self.data.update(data)
            except (ValueError, OSError):
                pass

    @staticmethod
    def key(name, params):
        # Same protobuf (including int64 strings and omitted defaults) means
        # the same query even when entered through different page adapters.
        request=ParseDict(params,getattr(pb,name+'Request')())
        normalized=MessageToDict(request,preserving_proto_field_name=True)
        normalized.pop('seq',None)
        return name + ':' + json.dumps(normalized, sort_keys=True, separators=(',', ':'))

    def get(self, name, params):
        item = self.data['queries'].get(self.key(name, params))
        if item is None or time.time() - item['at'] >= TTL.get(name, 20):
            return None
        value = getattr(pb, name + 'Response').FromString(base64.b64decode(item['pb']))
        # Dynamic schedules cannot outlive their earliest active expiry.
        now = int(time.time() * 1000)+self.data.get('server_offset_ms',0)
        then=int(item['at']*1000)+self.data.get('server_offset_ms',0)
        def crossed(message):
            for field,child in message.ListFields():
                if field.name in ('start_date','end_date','start_time','end_time') and field.type in (3,4):
                    if then < child <= now:return True
                if field.message_type:
                    if any(crossed(c) for c in (child if field.is_repeated else (child,))):return True
            return False
        if name in SCHEDULE and crossed(value):return None
        return value

    def put(self, name, params, response):
        if name=='ServerNowTime' and response.server_time>0:
            self.data['server_offset_ms']=response.server_time-int(time.time()*1000)
        self.data['queries'][self.key(name, params)] = dict(
            at=time.time(), pb=base64.b64encode(response.SerializeToString()).decode('ascii'))

    def invalidate(self, names):
        for key in list(self.data['queries']):
            if key.split(':', 1)[0] in names:
                del self.data['queries'][key]
        for panel in self.data['panels'].values():
            if (set(panel.get('responses', {})) | set(panel.get('dependent_queries', ()))) & names:
                panel['stale'] = True

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(dict(self.data, account=self.account), ensure_ascii=False), encoding='utf-8')
        tmp.replace(self.path)


class PanelAPI:
    """Read-through only inside background synchronization, never pre-payment."""
    def __init__(self, api, cache, allowed, force=False):
        self.api, self.client, self.cache = api, api.client, cache
        self.allowed, self.force, self.hits = allowed, force, []
        self.observations = {}

    def call(self, name, **params):
        if name not in self.allowed:
            raise ValueError('Background synchronization cannot mutate: ' + name)
        value = None if self.force else self.cache.get(name, params)
        if value is not None:
            self.hits.append(name)
            item = self.cache.data['queries'][self.cache.key(name, params)]
            self.observations[name] = observation(source='account_cache',
                observed_at=datetime.fromtimestamp(item['at'], timezone.utc).isoformat(),
                account=self.cache.account, data_version=self.cache.version,
                server_time=getattr(value, 'server_time', None))
            return value
        value = self.api.call(name, **params)
        if value is not None:
            self.cache.put(name, params, value)
            self.observations[name] = observation(source='server_response', account=self.cache.account,
                data_version=self.cache.version, server_time=getattr(value, 'server_time', None))
        return value

# Source-backed asset workflows invalidate all their verified inventories.
INVALIDATIONS['growth_plan']={'CharInfo','CostumeInfo','CharAwakeInfo','ItemInfo','MissionInfo','EventMissionInfo'}
INVALIDATIONS['inventory_loadout']={'CharInfo','EquipInfo'}
INVALIDATIONS['equip_main_option']={'EquipInfo','CharInfo'}
INVALIDATIONS['equipment_economy']={'EquipInfo','ItemInfo','MissionInfo','EventMissionInfo'}
INVALIDATIONS['version_check']=set()
INVALIDATIONS['crafting_plan']={'EquipInfo','CharInfo','ItemInfo','MissionInfo','EventMissionInfo'}
INVALIDATIONS['dispatch_manage']={'DispatchInfo','ItemInfo','MissionInfo','EventMissionInfo'}
for _name in ('field_talent','field_research','field_reward','field_research_talent'):
    INVALIDATIONS[_name]={'PackInGameInfo','FieldObjectInfo','MonsterInfo','CharInfo','CostumeInfo','EquipInfo','ItemInfo','MissionInfo','EventMissionInfo','PassInfo'}

from assistant_permanent_combat import OPERATIONS as _PERMANENT_OPERATIONS
for _name in _PERMANENT_OPERATIONS:
    INVALIDATIONS[_name]={'TotalWarInfo','TotalWarDeckInfo','ColosseumUserInfo','ColosseumDeckInfo',
        'ColosseumBlessInfo','ColosseumBattleHistory','EvilCastleTowerInfo','EvilCastleInfo',
        'EvilCastleRogueLikeInfo','ChargeCostInfo','ItemInfo','CharInfo','EquipInfo','MissionInfo','EventMissionInfo'}

for _name in ('arcade_play','daily_arcade'):
    INVALIDATIONS[_name]={'MiniGameHubInfo','MiniGameSichuanInfo','MiniGameSichuanUserRecordInfo','ItemInfo','MissionInfo','EventMissionInfo','PassInfo'}
