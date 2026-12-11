"""Exercise the new assistant pages through local HTTP. Live mode reads only.

--live refreshes login once, then queries each supported feature. It never runs
routine, pulls, claims, crafting, growth, equipment mutations, dating or battles.
"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit


ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live',action='store_true')
    parser.add_argument('--url',default='http://127.0.0.1:8771')
    parser.add_argument('--reuse-session',action='store_true',help='Query cached current session without forcing another login')
    parser.add_argument('--output',type=Path,default=ROOT/'local-validation/2026-11-16/webui')
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    parsed=urlsplit(args.url)
    if parsed.scheme!='http' or parsed.hostname not in ('127.0.0.1','localhost') or parsed.path:
        raise ValueError('Expected a loopback-only URL')
    import requests
    session=requests.Session()
    url=args.url.rstrip('/')
    html=session.get(url+'/',timeout=15);html.raise_for_status()
    csrf=re.search(r'name="bd2-csrf" content="([^"]+)"',html.text).group(1)
    def get(path):
        r=session.get(url+path,timeout=30);r.raise_for_status();return r.json()
    def post(path,data):
        r=session.post(url+path,json=data,headers={'X-BD2-CSRF':csrf},timeout=30);r.raise_for_status();return r.json()
    meta=get('/api/meta')
    report=dict(at=datetime.now().astimezone().isoformat(),url=url,live=args.live,features=len(meta['features']),
        routes=len(meta['routes']),resource_mutations=0,jobs=[],browser_visual_qa=False)
    (args.output/'meta.private.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
    for feature in meta['features']:
        if not feature['query']:continue
        preview=post('/api/prepare',dict(kind='workflow',name='panel',parameters={'feature':feature['id']}))
        assert preview['network_requests_sent']==0 and not preview['mutation']
    def run(kind,name,params):
        p=post('/api/prepare',dict(kind=kind,name=name,parameters=params))
        ident=post('/api/execute',dict(intent=p['intent']))['id']
        deadline=time.monotonic()+240
        while time.monotonic()<deadline:
            state=get('/api/state')
            job=next(j for j in state['jobs'] if j['id']==ident)
            if job['state']!='running':
                report['jobs'].append(dict(id=ident,name=name,feature=params.get('feature'),state=job['state'],
                    error_type=job.get('error_type'),evidence=job.get('evidence')))
                print(json.dumps(report['jobs'][-1],ensure_ascii=False),flush=True)
                (args.output/'http-validation.private.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
                return job
            time.sleep(.3)
        raise TimeoutError('Local job timed out; do not resubmit mutation')
    if args.live:
        job=run('action','status' if args.reuse_session else 'login',{})
        if job['state']!='succeeded':raise RuntimeError('Current login/status failed; see private evidence')
        for feature in meta['features']:
            if feature['query']:run('workflow','panel',{'feature':feature['id']})
        state=get('/api/state')
        (args.output/'current-ui-state.private.json').write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding='utf-8')
    (args.output/'http-validation.private.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(features=report['features'],routes=report['routes'],jobs=len(report['jobs']),
        succeeded=sum(j['state']=='succeeded' for j in report['jobs']),resource_mutations=0),ensure_ascii=False))


if __name__=='__main__':main()
