"""Bounded validation against the REAL WebUI listener; never in-process Flask.

Each invocation submits at most ONE user operation, with no retry. A timeout
preserves its receipt and current state for reconciliation rather than resend.
Full responses remain in ignored local-validation; stdout is allow-listed.
"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import sys
import time

import requests

ROOT=Path(__file__).resolve().parents[1]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('command',choices=['state','sync','run'])
    p.add_argument('--feature')
    p.add_argument('--force',action='store_true')
    p.add_argument('--kind',default='workflow')
    p.add_argument('--name')
    p.add_argument('--params',default='{}')
    p.add_argument('--params-file',type=Path)
    p.add_argument('--base',default='http://127.0.0.1:8772')
    p.add_argument('--timeout',type=int,default=300)
    p.add_argument('--label',default='')
    p.add_argument('--output-root',type=Path,default=ROOT/'local-validation/2026-11-16/webui-usability/http')
    args=p.parse_args()
    output=args.output_root.resolve()/(datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'-'+(args.label or args.name or args.feature or args.command))
    output.mkdir(parents=True,exist_ok=False)
    http=requests.Session()
    adapter=requests.adapters.HTTPAdapter(max_retries=0)
    http.mount('http://',adapter)
    def save(name,value):
        (output/(name+'.private.json')).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    def read(path):
        r=http.get(args.base+path,timeout=15);r.raise_for_status();return r.json()
    before=read('/api/state');save('before',before)
    meta=read('/api/meta');save('meta',meta)
    html=http.get(args.base+'/',timeout=15);html.raise_for_status()
    token=re.search(r'name="bd2-csrf" content="([^"]+)"',html.text).group(1)
    headers={'X-BD2-CSRF':token}
    result=before
    if args.command!='state':
        if before['active']:raise SystemExit('Existing active operation; no submission made')
        params=json.loads(args.params_file.read_text(encoding='utf-8-sig') if args.params_file else args.params)
        body=dict(feature=args.feature,force=args.force) if args.command=='sync' else dict(kind=args.kind,name=args.name,parameters=params)
        save('submission',body)
        # The one and only POST. On ambiguous transport failure, never resend.
        try:
            r=http.post(args.base+('/api/sync' if args.command=='sync' else '/api/run'),json=body,headers=headers,timeout=15)
            result=r.json();save('accepted',dict(status=r.status_code,body=result))
        except requests.RequestException:
            save('unknown-submission-state',read('/api/state'))
            raise SystemExit('Submission outcome unknown. Inspect saved current state; do not resend.')
        if r.status_code not in (200,202):
            print(json.dumps(dict(http=r.status_code,result=result,evidence=str(output.relative_to(ROOT))),ensure_ascii=False));return
        deadline=time.monotonic()+args.timeout
        ident=result.get('id')
        while time.monotonic()<deadline:
            state=read('/api/state')
            if args.command=='sync':
                sync=state.get('synchronization',{}).get(args.feature,{})
                if sync.get('state') in ('succeeded','failed'):
                    result=sync;break
            else:
                result=read('/api/jobs/'+ident)
                if result['state']!='running':break
            time.sleep(.3)
        else:
            save('deadline-state',state)
            raise SystemExit('Bounded wait ended. Inspect current job; do not resubmit.')
    save('result',result)
    after=read('/api/state');save('after',after)
    safe={k:result[k] for k in ('id','name','state','error','failure_category','request_status','evidence','mutation_requests_sent','rewards','request_count','cache_hits') if k in result}
    safe.update(reconciliation_required=after['reconciliation_required'],build_id=meta.get('build_id'),validation_evidence=str(output.relative_to(ROOT)))
    if result.get('requests'):safe['requests']=[{k:r[k] for k in ('path','http_status','error_type','request_seq','elapsed_ms') if k in r} for r in result['requests']]
    data=result.get('result',{}).get('data',{})
    if isinstance(data,dict):
        for k in ('resource_changes','validation'): 
            if k in data:safe[k]=data[k]
    if args.command=='state':
        safe.update(login=after['login'],recovery=after.get('recovery'),panels=list(after.get('panels',{})),active=after['active'])
    print(json.dumps(safe,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
