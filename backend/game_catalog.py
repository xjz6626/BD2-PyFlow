"""Names from the installed client's design data, with explicit ID namespaces.

No captured account IDs or network requests are used to build this catalog.
LocalText is deliberately read from the common database only: pack-local IDs
collide and must never be silently merged with common text IDs.
"""
from collections import Counter
from contextlib import closing
from pathlib import Path
import sqlite3

from google.protobuf import message_factory
from google.protobuf.json_format import MessageToDict

from battle_engine.tables import DesignTables

ROOT = Path(__file__).resolve().parents[1]
from runtime_content import data_root
DATA = data_root()

# kind -> (table, name field, localization table). These are actual descriptor
# fields, not inferred from an arbitrary response's field named "id".
SPECS = {
    'character': ('CharTable', 'charNameTextId', 'NameTextTable'),
    'costume': ('CostumeTable', 'costumeNameTextId', 'NameTextTable'),
    'equipment': ('EquipmentTable', 'itemNameTextId', 'NameTextTable'),
    'resource': ('ResourceTable', 'itemNameTextId', 'NameTextTable'),
    'food': ('FoodTable', 'itemNameTextId', 'NameTextTable'),
    'box': ('RandomBoxTable', 'itemNameRandomBoxTextId', 'RandomBoxTextTable'),
    'use_item': ('UseItemTable', 'itemNameTextId', 'NameTextTable'),
    'collection': ('CollectionTable', 'itemNameTextId', 'NameTextTable'),
    'quest_item': ('QuestItemTable', 'itemNameTextId', 'NameTextTable'),
    'ticket': ('ContentTicketTable', 'itemNameTextId', 'NameTextTable'),
    'title': ('TitleItemTable', 'titleNameTextId', 'LocalTextTable'),
    'avatar': ('AvatarItemTable', 'itemNameTextId', 'NameTextTable'),
    'room_item': ('MyRoomItemTable', 'objectNameTextId', 'NameTextTable'),
    'trophy': ('MyRoomTrophyItemTable', 'objectNameTextId', 'NameTextTable'),
    'instant': ('InstantUseItemTable', 'itemNameTextId', 'NameTextTable'),
    'fish': ('FishingFishTable', 'nameTextId', 'NameTextTable'),
    'fishing_item': ('FishingItemTable', 'nameTextId', 'NameTextTable'),
    'rod': ('FishingRodTable', 'nameTextId', 'NameTextTable'),
    'pack': ('PackTable', 'packNameTextId', 'NameTextTable'),
    'dispatch': ('DispatchTable', 'nameTextId', 'NameTextTable'),
    'hunt': ('HuntDispatchTable', 'dispatchNameTextId', 'NameTextTable'),
    'gacha': ('GachaTable', 'gachaLocalTextId', 'LocalTextTable'),
    'mission': ('MissionTable', 'titleLocalTextId', 'LocalTextTable'),
    'achievement': ('AchievementTable', 'titleLocalTextId', 'LocalTextTable'),
    'dating_episode': ('DatingEpisodeTable', 'episodeTitleDatingTextId', 'DatingTextTable'),
    'lobby': ('LobbySettingItemTable', 'itemNameTextId', 'NameTextTable'),
    'id_card': ('IdCardItemTable', 'itemNameTextId', 'NameTextTable'),
    'equipment_recipe': ('EquipmentMakingTable', 'itemNameLocalTextId', 'LocalTextTable'),
    'gacha_group': ('GachaGroupTable', 'gachaNameTextId', 'NameTextTable'),
    'pass': ('PassTable', 'passNameTextId', 'NameTextTable'),
}
KIND_LABELS = dict(zip(SPECS, ('角色形态','服装','装备','材料','料理','随机箱','使用道具','收藏品',
    '任务道具','内容票券','称号','外观','小屋家具','小屋奖杯','即时道具','鱼','钓鱼耗材','鱼竿',
    '卡带','派遣','狩猎派遣','抽卡商品','任务','成就','约会章节')))
KIND_LABELS.update(unique_character='角色', friendship='好感服装', dating='约会对象',lobby='大厅装饰',id_card='名片道具',
                  equipment_recipe='装备制作配方',alchemy='炼金配方')
KIND_LABELS.update({'gacha_group':'卡池','pass':'通行证'})
ITEM_KINDS = {5:'food',6:'character',8:'resource',9:'box',10:'equipment',11:'costume',
    13:'quest_item',14:'use_item',17:'collection',19:'ticket',25:'lobby',26:'title',27:'room_item',28:'trophy',
    29:'instant',47:'id_card',49:'avatar',56:'fish',57:'rod',58:'fishing_item'}
# UI translations of the source enum (0200046A), not fabricated text-table IDs.
CURRENCIES = {0:'免费',1:'现金',2:'付费钻石',3:'免费钻石',4:'金币',12:'催化剂',
    15:'免费竞技场券',16:'竞技场奖章',18:'恶魔城币',20:'里程',21:'免费狩猎饭',
    22:'希望粉末',23:'可堆叠米饭',24:'可堆叠竞技场券',30:'免费活动次数',31:'累积活动次数',32:'免费火把',33:'可堆叠火把',
    35:'肉鸽免费券',36:'肉鸽成长点数',37:'肉鸽币',38:'肉鸽付费券',39:'公会币',40:'餐厅币',41:'免费约会次数',
    42:'累积约会次数',43:'小游戏币',44:'装饰币',52:'免费角斗场券',53:'角斗场券',
    54:'钓鱼币',55:'多重钓鱼券',60:'角斗场币',64:'本地里程',68:'精炼痕迹',
    70:'IB金币',71:'免费咨询次数',72:'累积咨询次数'}


def default_tables():
    return DesignTables(DATA/'design-db', DATA/'current-design-protocol.pb')


def key_string(key):
    return ':'.join(map(str, key)) if isinstance(key, tuple) else str(key)


class NameCatalog:
    def __init__(self, tables=None):
        self.tables = tables or default_tables()
        self.texts = {n:self.tables.rows(n) for n in ('NameTextTable','RandomBoxTextTable','DatingTextTable')}
        self.texts['LocalTextTable'] = self._common_text()
        self.entries = {}
        self._build()
        self.records = list(self.entries.values())

    def _common_text(self, table='LocalTextTable'):
        dbs = self.tables.databases['NameTextTable']
        if len(dbs) != 1:
            raise ValueError('Common text database is ambiguous')
        if table not in ('LocalTextTable', 'QuestTextTable'):
            raise ValueError('Unsupported common text table')
        cls = message_factory.GetMessageClass(self.tables.pool.FindMessageTypeByName('Proto.Design.common.' + table))
        with closing(sqlite3.connect(dbs[0].as_uri()+'?mode=ro', uri=True)) as conn:
            return {key:cls.FromString(blob) for key,blob in conn.execute('SELECT id, ProtoBuf FROM ' + table)}

    def text(self, table, text_id):
        if table == 'QuestTextTable' and table not in self.texts:
            self.texts[table] = self._common_text(table)
        try:
            row = self.texts.get(table, {}).get(int(text_id))
        except (ValueError, TypeError):
            row = None
        if row is not None:
            for lang in ('text_cn','text_tw','text_en','text'):
                value = getattr(row,lang,'').strip()
                if value:
                    return value,lang
        return None,None

    def _build(self):
        for kind,(table,field,text_table) in SPECS.items():
            for key,row in self.tables.rows(table).items():
                text_id = getattr(row,field)
                name,lang = self.text(text_table,text_id)
                item = dict(kind=kind,id=key_string(key),name=name or f'未解析 {KIND_LABELS[kind]} #{key_string(key)}',
                    resolved=name is not None,language=lang,source_table=table,source_field=field,
                    text_table=text_table,text_id=str(text_id),kind_label=KIND_LABELS[kind])
                for attr in ('uniqueCharId','useUniqueCharId','costumeId','groupId','groupType','episodeGroupId'):
                    if attr in row.DESCRIPTOR.fields_by_name:
                        item[attr]=str(getattr(row,attr))
                self.entries[kind,item['id']] = item
        grouped = {}
        for item in list(self.entries.values()):
            if item['kind']=='character':
                grouped.setdefault(item['uniqueCharId'],[]).append(item)
        for uid,items in grouped.items():
            # Source may include evolution variants, but one unique character
            # must not arbitrarily inherit one of several conflicting names.
            labels = {i['name'] for i in items if i['resolved']}
            source = next((i for i in items if i['resolved']), items[0])
            item = {**source,'kind':'unique_character','id':uid,'kind_label':'角色',
                    'character_ids':[i['id'] for i in items]}
            if len(labels)>1:
                item.update(name=f'角色 #{uid}（多个名称）',resolved=False,candidate_names=sorted(labels))
            self.entries['unique_character',uid] = item
        for kind,table,id_field in (('friendship','FriendshipCostumeTable','id'),('dating','DatingCostumeTable','episodeGroupId')):
            for row in self.tables.rows(table).values():
                source = self.lookup('costume',row.costumeId)
                item = {**source,'kind':kind,'id':str(getattr(row,id_field)),'kind_label':KIND_LABELS[kind],
                        'costume_id':str(row.costumeId),'relation_table':table}
                self.entries[kind,item['id']] = item
        for row in self.tables.rows('AlchemyTable').values():
            # Alchemy rows name their output through an item-type/ID relation.
            source=self.item(row.resultItemType,row.resultItemId)
            self.entries['alchemy',str(row.id)]={**source,'kind':'alchemy','kind_label':'炼金配方',
                'id':str(row.id),'name':'炼金 · '+source['name'],'source_table':'AlchemyTable',
                'source_field':'resultItemType + resultItemId','result_type':row.resultItemType,
                'result_id':str(row.resultItemId)}
        for item in self.entries.values():
            uid = item.get('useUniqueCharId')
            char = self.entries.get(('unique_character',uid)) if uid else None
            item['display_name'] = (char['name']+' · '+item['name']) if char and char['resolved'] else item['name']

    def lookup(self, kind, ident):
        ident = key_string(ident)
        return self.entries.get((kind,ident),dict(kind=kind,id=ident,name=f'未解析 {KIND_LABELS.get(kind,kind)} #{ident}',
            display_name=f'未解析 {KIND_LABELS.get(kind,kind)} #{ident}',resolved=False,kind_label=KIND_LABELS.get(kind,kind)))

    def item(self, item_type, ident):
        item_type,ident = int(item_type),int(ident)
        if item_type in ITEM_KINDS:
            result = self.lookup(ITEM_KINDS[item_type],ident)
        elif ident==0 and item_type in CURRENCIES:
            result = dict(kind='currency',id=str(ident),name=CURRENCIES[item_type],display_name=CURRENCIES[item_type],
                resolved=True,language='ui_zh',source_table='Client.ItemType enum 0200046A',kind_label='货币／次数')
        else:
            result = self.lookup('item_type_'+str(item_type),ident)
        return {**result,'item_type':item_type}

    def search(self, query='',kind='',offset=0,limit=50):
        words=query.casefold().strip().split()
        records=[r for r in self.records if (not kind or r['kind']==kind)
            and all(w in (r['display_name']+' '+r['id']+' '+r['source_table']).casefold() for w in words)]
        return {'total':len(records),'items':records[offset:offset+limit],'offset':offset,'limit':limit}

    def coverage(self):
        total, resolved = Counter(),Counter()
        for r in self.records:
            total[r['kind']]+=1
            resolved[r['kind']]+=int(r['resolved'])
        return [{'kind':k,'label':KIND_LABELS[k],'total':n,'resolved':resolved[k],
                 'unresolved':n-resolved[k]} for k,n in total.items()]

    def annotate(self, message):
        """Parallel labels based on exact protobuf message semantics.

        The original IDs remain untouched. int64s use protobuf JSON strings to
        preserve inventory indices beyond JavaScript's safe integer range.
        """
        data = MessageToDict(message,preserving_proto_field_name=True)
        def visit(msg, obj):
            name=msg.DESCRIPTOR.name
            label=None
            if name=='CharDBInfo': label=self.lookup('character',msg.id)
            elif name=='CostumeDBInfo': label=self.lookup('costume',msg.id)
            elif name=='EquipDBInfo': label=self.lookup('equipment',msg.base_info.id)
            elif name=='EquipBaseInfo': label=self.lookup('equipment',msg.id)
            elif name=='ItemDBInfo': label=self.item(msg.type,msg.item_id)
            elif name=='RewardDBInfo': label=self.item(msg.reward_type,msg.reward_id)
            elif name in ('GachaScheduleDBInfo','GachaUserDBInfo'):
                label=self.lookup('gacha_group',msg.id if name=='GachaScheduleDBInfo' else msg.group_id)
            elif name=='PassDBInfo': label=self.lookup('pass',msg.id)
            if label:obj['_name']=label
            for f,v in msg.ListFields():
                if not f.message_type or f.name not in obj:continue
                if f.message_type.GetOptions().map_entry:
                    if f.message_type.fields_by_name['value'].message_type:
                        for key,child in v.items():visit(child,obj[f.name][str(key)])
                elif f.is_repeated:
                    for child,out in zip(v,obj[f.name]):visit(child,out)
                else:visit(v,obj[f.name])
        visit(message,data)
        return data
