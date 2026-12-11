"""Export authored field objects/coordinates from locally installed scenes.

Offline only. No game requests, account files, scene edits, or invented IDs.
The snapshot pins the installed source assembly and Addressables bundle hashes.
"""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys
import warnings

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from client_data import load_client_data
from game_catalog import default_tables
from extract_ui_icons import bundle_options

KINDS={'NPCController':'npc','FieldQuestObjectController':'quest',
       'FieldMonsterController':'monster','FieldRewardObjectController':'reward',
       'FieldResearchObjectController':'research','FieldActionObjectController':'action',
       'FieldPointPositionController':'point','WayPointController':'waypoint',
       'GateController':'gate','FieldGateController':'gate','GateSpotData':'gate'}
DETAILS=('_objectPointTableId','_warpPlayerPosition','_warpColleaguePositions',
         '_questBeforeMapData','_questAfterMapData','_autoMoveOffset')


def rotate(q,v):
    x,y,z,w=(q[k] for k in ('x','y','z','w'));vx,vy,vz=v
    tx,ty,tz=2*(y*vz-z*vy),2*(z*vx-x*vz),2*(x*vy-y*vx)
    return [vx+w*tx+y*tz-z*ty,vy+w*ty+z*tx-x*tz,vz+w*tz+x*ty-y*tx]


def export(client_data,catalog,output,pack_ids=None,*,tables=None,assembly_sha=None):
    import UnityPy
    warnings.filterwarnings('ignore',category=Warning,module='UnityPy')
    data=Path(client_data);tables=tables if tables is not None else default_tables()
    assembly=data/'Managed/Assembly-CSharp.dll'
    source_sha=hashlib.sha256(assembly.read_bytes()).hexdigest()
    expected_sha=assembly_sha or load_client_data()['assembly_sha256']
    if source_sha.lower()!=expected_sha.lower():
        raise ValueError('Scene source assembly does not match selected client data')
    with (data/'globalgamemanagers').open('rb') as stream:
        version=re.search(rb'20\d{2}\.\d+\.\d+[abfp]\d+',stream.read(256))
    if version is None:raise ValueError('Cannot identify installed Unity version')
    UnityPy.config.FALLBACK_UNITY_VERSION=version[0].decode('ascii')
    catalog=Path(catalog);catalog_bytes=catalog.read_bytes();content=json.loads(catalog_bytes.decode('utf-8-sig'))
    scripts={}
    for path in (data/'StreamingAssets'/'aa').glob('*monoscripts*.bundle'):
        for obj in UnityPy.load(str(path)).objects:
            if obj.type.name=='MonoScript':
                tree=obj.read_typetree();scripts[obj.path_id]=tree['m_ClassName']
    if not scripts:raise ValueError('Installed MonoScript definitions are missing')
    scenes={};sources=[];missing=[]
    maps={r.mapScenePath:(r.packId,r.id) for r in tables.rows('MapTable').values()}
    for name,options in bundle_options(content):
        short=name.replace('\\','/').rsplit('/',1)[-1]
        match=re.match(r'pack(\d+)-.*_scenes_.*\.bundle$',short,re.I)
        if match is None or pack_ids and int(match[1]) not in pack_ids:continue
        path=data/'Addressable'/options['m_BundleName']/options['m_Hash']/'__data'
        if not path.is_file():missing.append(short);continue
        env=UnityPy.load(str(path));source=dict(bundle=short,sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        sources.append(source);asset_scenes={}
        for obj in env.objects:
            if obj.type.name=='AssetBundle':
                for scene,asset in obj.read_typetree().get('m_SceneHashes',[]):asset_scenes[asset]=scene
        files=defaultdict(list)
        for obj in env.objects:files[obj.assets_file.name].append(obj)
        for asset,scene in asset_scenes.items():
            if scene not in maps:continue
            pack_id,map_id=maps[scene]
            if pack_id!=int(match[1]):raise ValueError('Scene pack does not match current MapTable')
            gameobjects={};transforms={};behaviours=[];go_transforms={}
            for obj in files[asset]:
                if obj.type.name not in ('GameObject','Transform','MonoBehaviour'):continue
                tree=obj.read_typetree()
                if obj.type.name=='GameObject':gameobjects[obj.path_id]=tree
                elif obj.type.name=='Transform':
                    transforms[obj.path_id]=tree;go_transforms[tree['m_GameObject']['m_PathID']]=obj.path_id
                elif '_tableId' in tree:
                    cls=scripts.get(tree['m_Script']['m_PathID'])
                    if cls in KINDS:behaviours.append((obj.path_id,cls,tree))
            def world_point(tid,point=None,visited=None):
                visited=set() if visited is None else visited
                if tid in visited:raise ValueError('Cyclic scene transform')
                visited.add(tid);t=transforms[tid]
                p=[0.,0.,0.] if point is None else point
                scaled=[p[i]*t['m_LocalScale'][k] for i,k in enumerate(('x','y','z'))]
                p=[v+t['m_LocalPosition'][k] for k,v in zip(('x','y','z'),rotate(t['m_LocalRotation'],scaled))]
                parent=t['m_Father']['m_PathID']
                return world_point(parent,p,visited) if parent else p
            objects=[]
            for pid,cls,tree in behaviours:
                gid=tree['m_GameObject']['m_PathID'];go=gameobjects[gid]
                tid=go_transforms[gid];position=world_point(tid)
                objects.append(dict(kind=KINDS[cls],id=tree['_tableId'],class_name=cls,
                    scene_object_id=pid,name=go['m_Name'],authored_active=bool(go['m_IsActive']),
                    position={k:round(v,6) for k,v in zip(('x','y','z'),position)},
                    details={k:tree[k] for k in DETAILS if k in tree}))
            scenes[f'{pack_id}:{map_id}']=dict(pack_id=pack_id,map_id=map_id,scene=scene,
                source=source,objects=sorted(objects,key=lambda x:(x['kind'],x['id'],x['scene_object_id'])))
    if hashlib.sha256(assembly.read_bytes()).hexdigest()!=source_sha or catalog.read_bytes()!=catalog_bytes:
        raise ValueError('Client resources changed during scene extraction')
    manifest=dict(schema=1,assembly_sha256=source_sha,
        catalog_sha256=hashlib.sha256(catalog_bytes).hexdigest(),sources=sources,scenes=scenes,missing_bundles=missing)
    Path(output).write_text(json.dumps(manifest,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
    return dict(packs=len(set(x['pack_id'] for x in scenes.values())),maps=len(scenes),
                objects=sum(len(x['objects']) for x in scenes.values()),missing=len(missing))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--client-data',required=True)
    parser.add_argument('--catalog',required=True);parser.add_argument('--output',default=str(ROOT/'backend/field_scenes.json'))
    parser.add_argument('--packs',default='');args=parser.parse_args()
    packs={int(p) for p in args.packs.split(',')} if args.packs else None
    print(json.dumps(export(args.client_data,args.catalog,args.output,packs),ensure_ascii=False))
