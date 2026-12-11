"""Repeat non-consuming interface checks; writes summaries without credentials."""
import argparse
import json
import time
from pathlib import Path

import config
import protos_pb2 as pb
from api_client import APIClient
from client_data import load_client_data
from login_module import perform_game_login
from map_module import send_batch_request_for_map


def verify(pack_id=None, refresh_login=False):
    cache_path=Path(config.SESSION_CACHE_FILE)
    cache=json.loads(cache_path.read_text(encoding='utf-8')) if cache_path.exists() else {}
    if refresh_login or not cache.get('user_key') or time.time()-cache.get('timestamp',0)>config.CACHE_DURATION_SECONDS:
        key,cookie=perform_game_login()
        if not key or not cookie: raise RuntimeError('Login failed; capture a fresh login token.')
        cache={'user_key':key,'session_cookie':cookie,'timestamp':time.time(),
               'owner_index':getattr(perform_game_login,'last_owner_index',None)}
        cache_path.write_text(json.dumps(cache),encoding='utf-8')
    client=APIClient(cache['user_key'],cache['session_cookie'],owner_index=cache.get('owner_index'))
    reads=[('DeckInfo',{}),('GachaInfo',{}),('GachaLog',{'last_log_time':0}),
           ('MailInfo',{'select_count':100}),('EventMissionInfo',{}),('TodayQuestInfo',{}),
           ('FieldDeckInfo',{}),('ItemInfo',{}),('DispatchInfo',{}),('HuntDispatchInfo',{}),('MissionInfo',{})]
    if pack_id is not None:
        reads += [(name,{'pack_id':pack_id}) for name in
                  ['PackPreviewInfo','WaypointInfo','FieldObjectInfo','FieldTrapInfo','PackInGameInfo']]
        groups=load_client_data()['monster_groups'].get(str(pack_id))
        if groups is None: raise ValueError('Pack is absent from the verified client data snapshot.')
        if groups: reads.append(('MonsterInfo',{'group_id':groups}))
    checks=[]
    for name,values in reads:
        request=getattr(pb,name+'Request')(**values)
        result=client.send_request('/'+name,request,getattr(pb,name+'Response'))
        checks.append({'path':'/'+name,'passed':result is not None,
                       'http_status':client.last_result.get('http_status'),
                       'error_type':client.last_result.get('error_type'),
                       'populated_fields':[f.name for f,_ in result.ListFields()] if result is not None else []})
    if pack_id is not None:
        result=send_batch_request_for_map(client,pack_id)
        checks.append({'path':'/BatchRequest','passed':bool(result) and all(v is not None for v in result.values())})
    return {'checked_at':time.strftime('%Y-%m-%d %H:%M:%S'),'consuming_actions_executed':False,'checks':checks}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pack',type=int)
    parser.add_argument('--refresh-login',action='store_true')
    parser.add_argument('--output',type=Path,default=Path(__file__).resolve().parents[1]/'local-validation/latest-readonly.json')
    args=parser.parse_args()
    report=verify(args.pack,args.refresh_login)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))
    raise SystemExit(0 if all(c['passed'] for c in report['checks']) else 1)
