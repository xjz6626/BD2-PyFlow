"""Catalog/coverage report, optionally exercise the local WebUI's live reads.

Default: offline only. --live queries current login/status and four information
routes; it never sends crafting, rewards, gifts, dating or battle mutations.
"""
import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from game_catalog import NameCatalog
from captured_api import MANIFEST,ARCHIVE_MANIFEST,SOURCE_MANIFEST,ROUTES


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live',action='store_true')
    parser.add_argument('--url',default='http://127.0.0.1:8767')
    parser.add_argument('--output',type=Path,default=ROOT/'local-validation/2026-11-15/webui')
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    catalog=NameCatalog()
    coverage=catalog.coverage()
    report={'checked_at':datetime.now().astimezone().isoformat(),
        'current_window_capture_routes':len(MANIFEST['routes']),'additional_archived_routes':len(ARCHIVE_MANIFEST['routes']),
        'source_only_routes':len(SOURCE_MANIFEST['routes']),'total_bindings':len(ROUTES),
        'catalog_coverage':coverage,'catalog_rows':sum(r['total'] for r in coverage),
        'catalog_resolved':sum(r['resolved'] for r in coverage),
        'browser_visual_qa':{'performed':False,'reason':'Computer Use could not verify the current Chrome URL; app input stopped'},
        'live_performed':False,'resource_mutations_sent':0}
    if args.live:
        import requests
        url=args.url.rstrip('/')
        parsed=urlsplit(url)
        if parsed.scheme!='http' or parsed.hostname not in ('127.0.0.1','localhost') or parsed.path:
            raise ValueError('Only the local loopback WebUI is accepted')
        session=requests.Session()
        def get(path):
            response=session.get(url+path,timeout=(5,15),allow_redirects=False)
            response.raise_for_status();return response
        token=re.search(r'name="bd2-csrf" content="([^"]+)"',get('/').text).group(1)
        def post(path,payload):
            response=session.post(url+path,json=payload,headers={'X-BD2-CSRF':token},timeout=(5,15),allow_redirects=False)
            response.raise_for_status();return response.json()
        def run(kind,name,params):
            prepared=post('/api/prepare',{'kind':kind,'name':name,'parameters':params})
            assert prepared['network_requests_sent']==0 and not prepared['mutation']
            job=post('/api/execute',{'intent':prepared['intent']})
            deadline=time.monotonic()+150
            while time.monotonic()<deadline:
                data=get('/api/state').json()
                current=next(j for j in data['jobs'] if j['id']==job['id'])
                if current['state']!='running':
                    if current['state']!='succeeded':raise RuntimeError('Live task failed: '+name+' ('+current.get('error_type','unknown')+')')
                    return current,data['snapshot']
                time.sleep(.5)
            raise TimeoutError('Task still running; query state without resubmitting: '+name)
        job,snapshot=run('action','login',{})
        assert not job['result']['completed_mutations']
        resolved={kind:sum(bool(v['_name']['resolved']) for v in snapshot[kind]) for kind in ('characters','costumes','items')}
        missing=Counter(str(v.get('type',0)) for v in snapshot['items'] if not v['_name']['resolved'])
        report.update(live_performed=True,live_login_status_evidence=job['evidence'],
            live_entities={kind:{'total':len(snapshot[kind]),'resolved':resolved[kind]} for kind in resolved},
            unresolved_inventory_types=dict(missing),live_snapshot_at=snapshot['queried_at'])
        assert resolved['characters']==len(snapshot['characters']) and resolved['costumes']==len(snapshot['costumes'])
        results=[]
        from webui import DEFAULTS
        for name in ('ServerInfo','MaintenanceInfo','EquipInfo','GachaInfo'):
            job,_=run('route',name,DEFAULTS.get(name,{}))
            response=job['result']['response']
            lists=[v for v in response.values() if isinstance(v,list)]
            result={'name':name,'state':job['state'],'evidence':job['evidence'],
                    'response_fields':list(response),'list_entries':sum(len(v) for v in lists)}
            if name=='EquipInfo':
                items=response.get('equip_info',[])
                result.update(equipment_count=len(items),equipment_names_resolved=sum(v['_name']['resolved'] for v in items))
                assert all(v['_name']['resolved'] for v in items)
            results.append(result)
        report['live_information_queries']=results
        (args.output/'latest-ui-state.private.json').write_text(json.dumps(get('/api/state').json(),ensure_ascii=False,indent=2),encoding='utf-8')
        session.close()
    path=args.output/'webui-validation.private.json'
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ('catalog_coverage','browser_visual_qa')},ensure_ascii=False))


if __name__=='__main__':main()
