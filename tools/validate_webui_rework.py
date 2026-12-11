"""Explicit live UI integration using Flask's in-process HTTP test client.

No listener/background service. --live performs one explicit login, current
queries and (with --arena) one newly matched battle. Never replays captures.
"""
import argparse
import json
import logging
from pathlib import Path
import re
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from webui import WebController, create_app
from webui_support import public_request


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--live',action='store_true')
    p.add_argument('--arena',action='store_true')
    p.add_argument('--resume-arena',action='store_true',help='Resume the durable pending match, never match again')
    p.add_argument('--skip-panels',action='store_true')
    p.add_argument('--reconcile-daily',action='store_true',help='Read-only reconciliation of a confirmed task business rejection')
    p.add_argument('--daily-rewards-only',action='store_true',help='Continue unfinished reward steps only; do not repeat earlier activities')
    p.add_argument('--daily-passes-only',action='store_true',help='Continue only passes and totalwar; do not repeat completed activities or event claims')
    p.add_argument('--daily',action='store_true')
    p.add_argument('--previous-state',type=Path)
    p.add_argument('--reuse-explicit-login',type=Path,help='Evidence directory of this validation\'s successful explicit login; never logs in again')
    p.add_argument('--output',type=Path,default=ROOT/'local-validation/2026-11-16/webui-rework/live-integration')
    args=p.parse_args()
    if args.arena and args.resume_arena:p.error('A resumed match must not start a new match')
    if not args.live:raise SystemExit('No game calls: use --live to explicitly log in and query.')
    logging.disable(logging.CRITICAL)
    args.output.mkdir(parents=True,exist_ok=False)
    if args.previous_state:
        state=json.loads(args.previous_state.read_text(encoding='utf-8'))
        if state.get('active'):raise RuntimeError('Previous UI is active; no work performed')
        pending=ROOT/'local-validation/webui-pending.private.json'
        history=ROOT/'local-validation/webui-history.private.json'
        if state.get('reconciliation_required') and not pending.exists():
            job=next(j for j in state['jobs'] if j.get('reconciliation_required'))
            pending.write_text(json.dumps(dict(name=job['name'],kind='migration',evidence=str(ROOT/job['evidence']))),encoding='utf-8')
        for j in state['jobs']:
            ledger=ROOT/j.get('evidence','')/'ledger.private.json'
            if ledger.is_file():j['requests']=[public_request(r) for r in json.loads(ledger.read_text(encoding='utf-8'))]
        if not history.exists():history.write_text(json.dumps(list(reversed(state['jobs'])),ensure_ascii=False),encoding='utf-8')
    c=WebController()
    app=create_app(c);http=app.test_client();headers={'Host':'127.0.0.1:8772'}
    html=http.get('/',headers=headers).text
    headers['X-BD2-CSRF']=re.search(r'name="bd2-csrf" content="([^"]+)"',html).group(1)
    report=[]
    def run(kind,name,parameters):
        sent=http.post('/api/run',json=dict(kind=kind,name=name,parameters=parameters),headers=headers)
        if sent.status_code!=202:raise RuntimeError('Local submission failed '+str(sent.status_code)+' '+sent.text)
        ident=sent.json['id']
        c.pool.submit(lambda:None).result(timeout=300)
        job=c.jobs[ident]
        (args.output/(str(len(report))+'-'+name+'.private.json')).write_text(json.dumps(job,ensure_ascii=False,indent=2),encoding='utf-8')
        row={k:job[k] for k in ('id','name','state','evidence','error','error_type','reconciliation_required','failure_request') if k in job}
        row['requests']=len(job.get('requests',[]));report.append(row)
        print(json.dumps(row,ensure_ascii=False),flush=True)
        (args.output/'report.private.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        return job
    try:
        pre=http.post('/api/run',json=dict(kind='route',name='CharInfo',parameters={}),headers=headers)
        assert pre.status_code==400 and not c.jobs.get(pre.json.get('id'))
        if args.reuse_explicit_login:
            import config
            import protos_pb2 as pb
            login=pb.LoginUserResponse.FromString((args.reuse_explicit_login/'login-response.private.pb').read_bytes())
            session=json.loads(Path(config.SESSION_CACHE_FILE).read_text(encoding='utf-8'))
            if session.get('user_key')!=login.user_info.user_key or str(session.get('owner_index'))!=str(login.user_info.owner_index):
                raise RuntimeError('Current cache no longer belongs to the specified explicit login; no fallback login')
            c.session=session;c.user=None;c.wallet_current=False;c.logged_in_at='resumed-explicit-validation-login'
            c.login_context={'newbie_pass_step':login.user_info.newbie_pass_step}
        else:
            login=run('action','login',{})
            if login['state']!='succeeded':return
        for feature in [] if args.skip_panels else ['arena','adventure','equipment','routine','rewards','growth','gacha','dispatch','guild','life','system']:
            result=run('workflow','panel',dict(feature=feature))
            if result['state']!='succeeded':break
        if args.arena and not c.reconciliation_required:
            run('workflow','arena',dict(tickets=1))
        if args.resume_arena:
            run('action','arena_resume',{})
        if args.reconcile_daily:
            run('action','missions_check',{})
        if args.daily and not c.reconciliation_required:
            # No rice or paid resources in this validation; new rewards/free
            # activities run once against the current state.
            run('workflow','daily_run',dict(steps=['passes','totalwar'] if args.daily_passes_only else ['events','passes','totalwar'] if args.daily_rewards_only else ['mail','dispatch_claim','cafeteria','free_all','home','daily','weekly','events','passes','totalwar'],
                hunt_group_id=2,hunt_id=1,rice_budget=0))
        state=http.get('/api/state',headers=headers).json
        (args.output/'current-ui-state.private.json').write_text(json.dumps(state,ensure_ascii=False),encoding='utf-8')
        (args.output/'meta.private.json').write_text(json.dumps(http.get('/api/meta',headers=headers).json,ensure_ascii=False),encoding='utf-8')
        (args.output/'index.html').write_text(html,encoding='utf-8')
        print(json.dumps(dict(completed=len(report),reconciliation_required=c.reconciliation_required,login_count=sum(r.get('path')=='/LoginUser' for j in c.jobs.values() if j['id'] in {x['id'] for x in report} for r in j.get('requests',[]))),ensure_ascii=False))
    finally:c.close()


if __name__=='__main__':main()
