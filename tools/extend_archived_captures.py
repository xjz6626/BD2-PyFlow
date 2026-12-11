"""Audit old SAZ-only gaps against the current client; never replay traffic.

The original 149 current-window contracts remain untouched. Extra archive
contracts retain the captured version and separate compatibility results.
"""
import base64
import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'backend'),str(ROOT/'tools')]
from audit_fiddler_capture import Audit

NAMES=('AlchemyBatch','EquipMaking','MiniGameBingoInfo','TalentSkillUse','TimePause','MaintenanceInfo','ServerInfo')
BASE=ROOT/'local-validation/2026-11-15/webui/archive-capture'


def split_http(path):
    data=path.read_bytes()
    head,body=data.split(b'\r\n\r\n',1)
    lines=head.decode('latin1').split('\r\n')
    headers={}
    for line in lines[1:]:
        if ':' in line:
            key,value=line.split(':',1);headers[key]=value.strip()
    return headers,body,hashlib.sha256(data).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--all-business',action='store_true',help='Audit all original API/maintenance SAZ sessions, including batch children; do not rewrite contracts')
    args=parser.parse_args()
    base=BASE.parent/'archive-all' if args.all_business else BASE
    base.mkdir(parents=True,exist_ok=True)
    with (ROOT/'captures/sessions.csv').open(encoding='utf-8-sig',newline='') as stream:
        rows=list(csv.DictReader(stream))
    selected=[r for r in rows if r['method']=='PUT' and
        (r['host'] in ('api.bd2.pmang.cloud','api-cf.bd2.pmang.cloud','mt.bd2.pmang.cloud') if args.all_business
         else r['path_without_query'] in {'/'+n for n in (*NAMES,'LoginUser')})]
    sessions=[]
    for row in selected:
        ident=row['capture']+'-'+row['session']
        req,body,rhash=split_http(ROOT/'captures'/row['request_file'])
        resp,reply,shash=split_http(ROOT/'captures'/row['response_file'])
        meta={'requestHeaders':req,'responseHeaders':resp}
        payload={'result':{'structuredContent':meta,'content':[
            {'type':'resource','resource':{'uri':'archive://'+ident+'/request-body','blob':base64.b64encode(body).decode()}},
            {'type':'resource','resource':{'uri':'archive://'+ident+'/response-body','blob':base64.b64encode(reply).decode()}}
        ]}}
        file=base/(ident+'.private.json')
        file.write_text(json.dumps(payload,ensure_ascii=False),encoding='utf-8')
        sessions.append(dict(id=ident,path=row['path_without_query'],method='PUT',http_status=int(row['status']),
            started_at='archived; original SAZ timestamps retained',new_after_baseline=False,
            file=file.relative_to(ROOT).as_posix(),request_sha256=rhash,response_sha256=shash))
    (base/'manifest.json').write_text(json.dumps({'sessions':sessions},indent=2),encoding='utf-8')
    audit=Audit(base,base/'audit').run()
    if args.all_business:
        from captured_api import BY_PATH
        print(json.dumps({'game_network_requests':0,'unbound_archived_paths':sorted(set(audit['routes'])-set(BY_PATH)),
            'wire_issues_by_path':{p:len(v['wire_issues']) for p,v in audit['routes'].items() if v['wire_issues']}},ensure_ascii=False))
        return
    inventory={r['path']:r for r in json.loads((ROOT/'docs/interfaces/client-inventory.json').read_text(encoding='utf-8'))['interfaces']}
    modules={'AlchemyBatch':'crafting','EquipMaking':'equipment','MiniGameBingoInfo':'minigames',
             'TalentSkillUse':'characters','TimePause':'session','MaintenanceInfo':'session','ServerInfo':'session'}
    routes=[]
    for name in NAMES:
        path='/'+name;item=inventory[path];evidence=audit['routes'][path]
        samples=[r for r in audit['sessions'] if r['path']==path]
        versions=sorted({r['app_version'] for r in samples if r['app_version']})
        compatible=all(r['request'].get('decoded') and not r['request'].get('wire_issues')
            and r['response'].get('decoded') and not r['response'].get('wire_issues') for r in samples)
        routes.append(dict(name=name,path=path,method='PUT',python_method=re.sub(r'(?<!^)(?=[A-Z])','_',name).lower(),
            module=modules[name],request=item['request'],response=item['response_candidate'],
            wire='public-base64' if name in ('MaintenanceInfo','ServerInfo') else 'session-aes',
            request_fields=item['request_fields'],response_fields=item['response_fields'],
            observed_in_batch=False,captured_sessions=evidence['sessions'],
            builder_tokens=[e['token'] for e in item['evidence']],captured_versions=versions,
            evidence_kind='archived SAZ bodies plus installed current-client descriptors/builders',
            current_wire_compatible=compatible,validation=dict(capture_pairs=len(samples),
                request_parsed=evidence['request_decoded'],response_parsed=evidence['response_decoded'],
                business_codes=evidence['business_codes'],wire_issues=evidence['wire_issues']),
            preconditions=['current server/table-backed parameters; archived IDs and costs are not defaults',
                'old capture compatibility is not current online validation; send once and verify current state'],
            defaults='No archived IDs, materials, outcome or payment are reused as defaults.'))
    report=dict(client_version='2.38.11',scope='Additional older SAZ paths; distinct from the 149 current-window paths',routes=routes)
    (ROOT/'backend/archived_routes.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'archive_routes':len(routes),'current_wire_compatible':[r['name'] for r in routes if r['current_wire_compatible']],
        'requires_review':[r['name'] for r in routes if not r['current_wire_compatible']]},ensure_ascii=False))


if __name__=='__main__':main()
