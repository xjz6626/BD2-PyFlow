"""Exact pack-scoped design data and authored scene interaction references."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from google.protobuf import message_factory


class PackDesign:
    """Identify a database by its own pack-bearing records, never row IDs.

    Pack-local IDs collide. Prefer explicit NPC/talk PackId. Some hub packs
    leave PackId zero: their NPCs' globally owned MapTable IDs identify the
    source instead. Unknown/mixed map ownership or conflicting positive PackId
    never qualifies for this fallback. Ambiguous sources remain an error.
    """
    def __init__(self,tables,pack_id):
        if type(pack_id) is not int or pack_id<=0:raise ValueError('无效卡带标识。')
        self.tables=tables;self.pack_id=pack_id;self.package=f'Proto.Design.pack{pack_id}'
        key=('routine_pack_database',pack_id)
        cache=getattr(tables,'cache',{})
        if key not in cache:
            matches=[];map_owned=[]
            for name in ('FieldNpcTable','NPCTalkTable'):
                for path in tables.databases.get(name,()):
                    ids=set();map_packs=set()
                    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
                        descriptor=tables.pool.FindMessageTypeByName(self.package+'.'+name)
                        cls=message_factory.GetMessageClass(descriptor)
                        for raw, in db.execute('SELECT ProtoBuf FROM "'+name+'"'):
                            row=cls.FromString(raw);value=row.packId
                            if value:ids.add(value)
                            if name=='FieldNpcTable'and row.mapId:
                                map_row=tables.rows('MapTable').get(row.mapId)
                                map_packs.add(map_row.packId if map_row is not None else None)
                    # A source DB for another pack contains a historical NPC
                    # with erroneous PackId=1001 but MapId=1100200. Its own
                    # authored map is authoritative corroboration; never pick
                    # that DB for pack1001 or hide the ambiguity by first hit.
                    # NPCs can reference another pack's map (pack1006 has a
                    # historical map3 record). Explicit, unanimous PackId
                    # still needs at least one real map owned by that pack;
                    # an unrelated map alone cannot corroborate its identity.
                    if ids=={pack_id}and(name!='FieldNpcTable'or pack_id in map_packs and None not in map_packs):matches.append(path)
                    elif name=='FieldNpcTable'and not ids and map_packs=={pack_id}:
                        map_owned.append(path)
                if matches:break
            if not matches:matches=map_owned
            if len(matches)!=1:
                raise ValueError(f'卡带 {pack_id} 未找到唯一、显式属于该卡带的设计数据库（{len(matches)} 个）。')
            cache[key]=matches[0]
        self.path=cache[key]

    def rows(self,name):
        if not name.isidentifier():raise ValueError('无效设计表。')
        key=('routine_pack_rows',self.pack_id,name)
        cache=self.tables.cache
        if key not in cache:
            descriptor=self.tables.pool.FindMessageTypeByName(self.package+'.'+name)
            cls=message_factory.GetMessageClass(descriptor)
            with closing(sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True)) as db:
                columns=db.execute('PRAGMA table_info("'+name+'")').fetchall()
                primary=[c[1] for c in sorted(columns,key=lambda c:c[5]) if c[5]]
                if not primary:raise ValueError('设计表缺少原生主键。')
                selected=','.join('"'+c+'"' for c in primary+['ProtoBuf'])
                result={}
                for row in db.execute('SELECT '+selected+' FROM "'+name+'"'):
                    key_value=tuple(row[:-1]);key_value=key_value[0] if len(key_value)==1 else key_value
                    result[key_value]=cls.FromString(row[-1])
            cache[key]=result
        return cache[key]

    def text(self,name,ident):
        row=self.rows(name).get(ident)
        if row is None:return ''
        for field in ('text_cn','textCN','textCn','text_tw','textTW','textTw','text','text_en','textEN','textEn'):
            if field in row.DESCRIPTOR.fields_by_name and getattr(row,field):return getattr(row,field)
        # Text table field names are read from the actual language schema.
        fields=[f for f in row.DESCRIPTOR.fields if f.type==f.TYPE_STRING]
        chinese=[f for f in fields if 'chinese' in f.name.lower() or f.name.lower().endswith('_cn')]
        return next((getattr(row,f.name) for f in chinese if getattr(row,f.name)), '')


class SceneCatalog:
    def __init__(self,tables,path=None):
        from client_data import load_client_data
        from runtime_content import field_scenes_path
        path=Path(path) if path else field_scenes_path()
        self.data=json.loads(path.read_text(encoding='utf-8'))
        if self.data.get('schema')!=1 or self.data.get('assembly_sha256','').lower()!=load_client_data()['assembly_sha256'].lower():
            raise ValueError('地图场景索引与当前客户端源码版本不匹配，请更新本地场景索引。')
        self.tables=tables

    def objects(self,pack_id,map_id,kind=None):
        row=self.tables.rows('MapTable').get(map_id)
        if row is None or row.packId!=pack_id:raise ValueError('地图不属于所选卡带。')
        scene=self.data['scenes'].get(f'{pack_id}:{map_id}')
        if scene is None or scene['scene']!=row.mapScenePath:
            raise ValueError('当前地图缺少经过核实的本地场景对象。')
        return [dict(item) for item in scene['objects'] if kind is None or item['kind']==kind]

    def object(self,pack_id,map_id,kind,ident):
        matches=[o for o in self.objects(pack_id,map_id,kind) if o['id']==ident]
        if len(matches)!=1:raise ValueError(f'地图交互对象不唯一：{kind} {ident}。')
        return matches[0]
