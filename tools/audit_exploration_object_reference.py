"""Read-only evidence for the pack1005 authored object / quest association.

Scans every local design SQLite database rather than a first matching pack DB.
The optional installed bundle scan reads every MonoBehaviour, including classes
excluded from the normal scene index. No account files or game APIs are used.
"""
import argparse
from collections import defaultdict
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
import warnings

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
sys.path.insert(0,str(ROOT/'tools'))
from game_catalog import default_tables
from google.protobuf import message_factory
from google.protobuf.json_format import MessageToDict
from extract_ui_icons import bundle_options

TARGETS=(100502202,100502301)


def varint(value):
    result=bytearray()
    while value>127:
        result.append((value&127)|128);value>>=7
    result.append(value)
    return bytes(result)


def numeric_fields(message,targets,prefix=''):
    result=[]
    for field,value in message.ListFields():
        path=prefix+field.name
        values=value if field.is_repeated else [value]
        for index,item in enumerate(values):
            loc=path+('['+str(index)+']'if field.is_repeated else'')
            if field.type==field.TYPE_MESSAGE:
                result.extend(numeric_fields(item,targets,loc+'.'))
            elif field.type not in(field.TYPE_STRING,field.TYPE_BYTES)and item in targets:
                result.append(dict(field=loc,value=item))
    return result


def database_audit(tables):
    records=[];count=0;row_count=0;bytes_total=0
    for path in sorted(tables.directory.glob('*.db')):
        count+=1;bytes_total+=path.stat().st_size
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True))as db:
            names=[r[0]for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            for name in names:
                quoted='"'+name.replace('"','""')+'"'
                columns=db.execute('PRAGMA table_info('+quoted+')').fetchall()
                if not any(c[1]=='ProtoBuf'for c in columns):continue
                keys=[c[1]for c in sorted(columns,key=lambda c:c[5])if c[5]]
                selected=','.join('"'+k.replace('"','""')+'"'for k in keys+['ProtoBuf'])
                for values in db.execute('SELECT '+selected+' FROM '+quoted):
                    row_count+=1;blob=values[-1]
                    key_hits=[dict(column=k,value=v)for k,v in zip(keys,values)if type(v)is int and v in TARGETS]
                    if not key_hits and not any(varint(t)in blob for t in TARGETS):continue
                    decoded={}
                    for type_name in tables.types.get(name,[]):
                        cls=message_factory.GetMessageClass(tables.pool.FindMessageTypeByName(type_name))
                        try:message=cls.FromString(blob);hits=numeric_fields(message,TARGETS)
                        except Exception:continue
                        if hits:decoded[type_name]=dict(matches=hits,row=MessageToDict(message,preserving_proto_field_name=True))
                    if key_hits or decoded:
                        # Equivalent pack descriptors should not print dozens
                        # of identical field paths for a single SQLite record.
                        grouped=defaultdict(list)
                        for schema,hits in decoded.items():grouped[json.dumps(hits,sort_keys=True)].append(schema)
                        records.append(dict(database=path.name,table=name,key=dict(zip(keys,values[:-1])),
                            key_matches=key_hits,decoded=[dict(schemas=schemas,**json.loads(hits))for hits,schemas in grouped.items()]))
    return dict(database_count=count,database_bytes=bytes_total,row_count=row_count,matches=records)


def scalar_matches(value,prefix=''):
    result=[]
    if isinstance(value,dict):
        for key,item in value.items():result.extend(scalar_matches(item,prefix+'.'+key if prefix else key))
    elif isinstance(value,list):
        for index,item in enumerate(value):result.extend(scalar_matches(item,prefix+'['+str(index)+']'))
    elif type(value)is int and value in TARGETS:result.append(dict(field=prefix,value=value))
    return result


def bundle_audit(data,catalog):
    import UnityPy
    warnings.filterwarnings('ignore',category=Warning,module='UnityPy')
    version=re.search(rb'20\d{2}\.\d+\.\d+[abfp]\d+',(data/'globalgamemanagers').read_bytes()[:256])
    if version is None:raise ValueError('No installed Unity version')
    UnityPy.config.FALLBACK_UNITY_VERSION=version[0].decode('ascii')
    catalog=catalog or data/'StreamingAssets/aa/catalog.json';content=json.loads(catalog.read_text('utf-8-sig'))
    sources=[];missing=[]
    for name,options in bundle_options(content):
        short=name.replace('\\','/').rsplit('/',1)[-1]
        if not re.match(r'pack1005-.*_scenes_.*\.bundle$',short,re.I):continue
        path=data/'Addressable'/options['m_BundleName']/options['m_Hash']/'__data'
        if not path.is_file():missing.append(short);continue
        matches=[];counts=defaultdict(int)
        for obj in UnityPy.load(str(path)).objects:
            counts[obj.type.name]+=1
            if obj.type.name!='MonoBehaviour':continue
            tree=obj.read_typetree();hits=scalar_matches(tree)
            if hits:matches.append(dict(asset=obj.assets_file.name,path_id=obj.path_id,
                table_id=tree.get('_tableId'),matches=hits))
        sources.append(dict(bundle=short,sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            object_counts=dict(counts),matches=matches))
    if not sources:raise ValueError('No pack1005 scene bundle in installed catalog')
    return dict(catalog_sha256=hashlib.sha256(catalog.read_bytes()).hexdigest(),sources=sources,missing_bundles=missing)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True)
    parser.add_argument('--client-data',type=Path);parser.add_argument('--catalog',type=Path);args=parser.parse_args()
    tables=default_tables();result=dict(targets=list(TARGETS),offline=True,game_requests=0,design=database_audit(tables))
    if args.client_data:result['bundles']=bundle_audit(args.client_data,args.catalog)
    output=Path(args.output);output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(dict(output=str(output),databases=result['design']['database_count'],
        design_records=len(result['design']['matches']),bundles=len(result.get('bundles',{}).get('sources',[]))),ensure_ascii=False))


if __name__=='__main__':main()
