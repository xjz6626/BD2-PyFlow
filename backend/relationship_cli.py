"""Current-state friendship/dating operations with durable single-send receipts.

Default `status` only queries. Mutations require their explicit subcommand.
All original protobuf evidence stays in the ignored local-validation directory.
"""
import argparse
import contextlib
import io
import json
import logging
import shlex
import sys
import time
from datetime import datetime
from pathlib import Path

import config
from battle_engine.tables import DesignTables
from captured_api import CapturedAPI
from game_workflows import WorkflowFailure
from relationship_journal import RelationshipJournalClient
from relationship_module import RelationshipService, RelationshipCondition

ROOT=Path(__file__).resolve().parents[1]
from game_catalog import DATA
EVIDENCE=ROOT/'local-validation/2026-11-15/relationships/live'


def connect(directory, *, refresh=False, existing_client=None):
    """Refresh a login wallet explicitly; preserve the prior session privately."""
    cache=Path(config.SESSION_CACHE_FILE)
    previous=cache.read_bytes() if cache.exists() else None
    session=json.loads(previous.decode('utf-8')) if previous else {}
    if existing_client is not None:
        session.update(user_key=existing_client.user_key,session_cookie=existing_client.session_cookie,
                       owner_index=existing_client.owner_index,timestamp=time.time())
    user=None
    login_response=None
    login_result=None
    refresh=refresh or not session.get('user_key') or time.time()-session.get('timestamp',0)>config.CACHE_DURATION_SECONDS
    if refresh:
        from login_module import perform_game_login
        with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
            key,cookie=perform_game_login()
        login_result=dict(perform_game_login.last_result)
        if not key or not cookie:
            directory.mkdir(parents=True,exist_ok=False)
            (directory/'login-failure.private.json').write_text(json.dumps(login_result,indent=2),encoding='utf-8')
            raise WorkflowFailure('Current login refresh', diagnostics=login_result)
        login_response=perform_game_login.last_response
        if login_response is None or not login_response.HasField('user_info'):
            raise WorkflowFailure('Current login wallet missing')
        user=login_response.user_info
        if existing_client is not None and str(user.owner_index)!=str(existing_client.owner_index):
            directory.mkdir(parents=True,exist_ok=False)
            (directory/'login-response.private.pb').write_bytes(login_response.SerializeToString())
            login_result.update(failure_type='AccountMismatch')
            (directory/'login-failure.private.json').write_text(json.dumps(login_result,indent=2),encoding='utf-8')
            raise WorkflowFailure('Current login refresh',diagnostics=login_result)
        session={'user_key':key,'session_cookie':cookie,'owner_index':perform_game_login.last_owner_index,'timestamp':time.time()}
        cache.parent.mkdir(parents=True,exist_ok=True)
        cache.write_text(json.dumps(session),encoding='utf-8')
        if existing_client is not None:
            existing_client.user_key=key;existing_client.session_cookie=cookie
            existing_client.owner_index=session['owner_index']
    api=CapturedAPI(RelationshipJournalClient(session,directory))
    api.client.login_response=login_response
    if refresh:
        if previous is not None:(directory/'session-before.private.json').write_bytes(previous)
        (directory/'login-response.private.pb').write_bytes(login_response.SerializeToString())
        (directory/'login-result.private.json').write_text(json.dumps(login_result,indent=2),encoding='utf-8')
    return api,user


def parser():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--refresh-login',action='store_true',help='Refresh the current session and full wallet; automatic for AP-consuming commands')
    p.add_argument('--tables-dir',type=Path,default=DATA/'design-db')
    p.add_argument('--descriptor',type=Path,default=DATA/'current-design-protocol.pb')
    commands=p.add_subparsers(dest='command')
    commands.add_parser('status',help='Query current availability; consumes no resources')
    c=commands.add_parser('counsel',help='One regular or unlocked quick counseling')
    c.add_argument('costume_id',type=int);c.add_argument('--quick',action='store_true')
    c.add_argument('--session',type=int);c.add_argument('--select',type=int)
    g=commands.add_parser('gift',help='Give explicitly selected owned inventory items')
    g.add_argument('costume_id',type=int)
    g.add_argument('--item',action='append',required=True,metavar='INVENTORY_INDEX:COUNT')
    s=commands.add_parser('story',help='Clear an unlocked unclaimed special story through the client skip path')
    s.add_argument('group_id',type=int);s.add_argument('episode_id',type=int)
    d=commands.add_parser('dating',help='Resume chat/choices/gifts and complete bounded episodes')
    d.add_argument('group_id',type=int);d.add_argument('--episodes',type=int,default=1)
    d.add_argument('--max-steps',type=int,default=500);d.add_argument('--choice',type=int,choices=(0,1),default=0)
    d.add_argument('--step',action='store_true',help='Only execute the next state-derived action')
    b=commands.add_parser('buy',help='Buy dating AP with an explicit table payment option; refreshes login wallet')
    b.add_argument('count',type=int);b.add_argument('--price-index',type=int,choices=(0,1),default=0)
    daily=commands.add_parser('friendship-daily',help='Use counseling AP on eligible costumes; never selects gifts or purchases')
    daily.add_argument('--max-counsel',type=int,default=3)
    daily.add_argument('--include-stories',action='store_true')
    partners=commands.add_parser('partner',help='List legacy partner claims, or explicitly claim eligible rewards')
    partners.add_argument('--claim',action='store_true');partners.add_argument('--max-claims',type=int,default=100)
    return p


def execute(service,args):
    command=args.command or 'status'
    if command=='status':return service.summary()
    if command=='counsel':
        return service.counsel(args.costume_id,quick=args.quick,session_id=args.session,select_index=args.select)
    if command=='gift':
        selection={}
        for entry in args.item:
            index,count=(int(v) for v in entry.split(':'))
            if index in selection:raise ValueError('Duplicate gift inventory index')
            selection[index]=count
        return service.gift(args.costume_id,selection)
    if command=='story':return service.clear_special(args.group_id,args.episode_id)
    if command=='dating':
        if args.step:return service.dating_step(args.group_id,choice=args.choice)
        return service.run_dating(args.group_id,choice=args.choice,max_steps=args.max_steps,max_episodes=args.episodes)
    if command=='buy':return service.buy_dating_ap(args.count,price_index=args.price_index)
    if command=='friendship-daily':
        if not 0<=args.max_counsel<=100:raise ValueError('max-counsel must be 0..100')
        events=[]
        for _ in range(args.max_counsel):
            service._prepare('FriendshipInfo')
            candidates=[r for r in service.summary()['friendship'] if 'normal' in r and r['level']<r['max_level']]
            if not candidates:break
            events.append(service.counsel(candidates[0]['costume_id']))
        if args.include_stories:
            for group,episode in sorted(service.available_specials()):
                events.append(service.clear_special(group,episode))
        return {'events':events,'count':len(events)}
    if command=='partner':
        if not 1<=args.max_claims<=100:raise ValueError('max-claims must be 1..100')
        if not args.claim:
            return {'plans':[{'name':a.name,'parameters':a.parameters} for a in service.partner_plans()]}
        events=[]
        for _ in range(args.max_claims):
            service._prepare('CharInfo','CharPartnerInfo')
            plans=service.partner_plans()
            if not plans:break
            events.append(service.claim_partner(plans[0]))
        return {'events':events,'remaining':len(service.partner_plans())}
    raise ValueError('Unknown command')


def main(argv=None,existing_client=None):
    args=parser().parse_args(argv)
    directory=EVIDENCE/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    print(json.dumps({'evidence':str(directory.relative_to(ROOT))},ensure_ascii=False),flush=True)
    service=None
    api=None
    previous_logging=logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        tables=DesignTables(args.tables_dir,args.descriptor)
        api,user=connect(directory,refresh=args.refresh_login or args.command in ('buy','dating','counsel','friendship-daily'),existing_client=existing_client)
        service=RelationshipService(api,tables,user)
        service.refresh()
        result=execute(service,args)
        payload={'command':args.command or 'status','success':True,'result':result,'completed_mutations':service.completed}
        (directory/'result.private.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(payload,ensure_ascii=False,indent=2),flush=True)
        return 0
    except (RelationshipCondition,WorkflowFailure,ValueError,RuntimeError) as exc:
        payload={'command':args.command or 'status','success':False,'error_type':type(exc).__name__,
                 'error':str(exc),'reconciliation_required':getattr(exc,'reconciliation_required',False),
                 'completed_mutations':service.completed if service else []}
        if directory.exists():(directory/'result.private.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(payload,ensure_ascii=False,indent=2),flush=True)
        return 1
    finally:
        if api is not None:api.client.close()
        logging.disable(previous_logging)


def show_relationship_menu(api_client):
    print('\n好感度与约会：status / counsel 服装ID [--quick] / gift 服装ID --item 库存索引:数量')
    print('story 组ID 剧情ID / dating 组ID [--episodes 1] / buy 次数 [--price-index 0或1]')
    print('friendship-daily [--include-stories] / partner [--claim]；输入 help 查看帮助，0 返回。')
    while True:
        command=input('\n好感度与约会> ').strip()
        if command in ('0','exit','quit'):return
        try:
            main(['--help'] if command=='help' else shlex.split(command) or ['status'],existing_client=api_client)
        except (SystemExit,ValueError) as exc:
            if isinstance(exc,ValueError):print(str(exc))


if __name__=='__main__':raise SystemExit(main())
