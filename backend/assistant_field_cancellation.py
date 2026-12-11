"""Explicit single-send abandonment of an exact 200-round tower watchdog.

This proves cancellation, never a win or a computed loss. Native input, every
acknowledged Start and the original nonterminal evidence stay read-only.
"""
import hashlib
import json
from pathlib import Path

import protos_pb2 as pb
from arena_rules import arena_idle
from battle_engine.native_pve import decode,encoded
from battle_engine.permanent import FieldPlan,TOWER_MODES,tower_source_boundary_matches
from event_combat import fingerprint
from permanent_combat_rules import signature

WATCHDOG='System.Management.Automation.RuntimeException: Original PvE controller watchdog exceeded without a computed terminal result'
PREFIX=('BattleVerifyState','EvilCastleTowerInfo','BattleVerifyState','PackInfo','PackInGameInfo',
    'CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo','DeckInfo','DeckCostumeSettingInfo',
    'EvilCastleTowerInfo','BattleVerifyState','BattleEnter','SupporterBattleInfo')
STABLE=('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo','DeckInfo','DeckCostumeSettingInfo','EvilCastleTowerInfo')


def watchdog_candidate(case):
    if case.get('name')!='tower_battle':return False
    path=Path(case.get('evidence',''))/'pve-rounds-failure.private.json'
    return path.is_file()and json.loads(path.read_text('utf8')).get('exception')==WATCHDOG


def tower_watchdog_bundle(directory,context=None):
    root=Path(directory).resolve();hashes={}
    def raw(name):
        value=(root/name).read_bytes();hashes[name]=hashlib.sha256(value).hexdigest();return value
    saved=json.loads(raw('permanent-field-context.private.json'));plan=FieldPlan(**saved['plan'])
    if plan.mode not in TOWER_MODES or plan.group_id or plan.monster_id:raise ValueError('Only an original three-tower watchdog may be abandoned here')
    if not all(saved.get('context',{}).get(k)for k in('account','data_version'))or context is not None and saved['context']!=context:
        raise ValueError('Original tower watchdog account or data version changed')
    data=json.loads(raw('native-input.private.json'))
    if(signature(data)!=saved.get('native_input_sha256')or data.get('runtime',{}).get('mode')!=plan.mode
        or data['runtime'].get('battle_enter_stage_id')!=plan.stage_index):raise ValueError('Original tower watchdog native input or stage changed')
    phases={'enter'}|{'turn-'+str(i)for i in range(1,201)}
    if {p.name for p in root.glob('combat-send-*.private.json')}!={'combat-send-'+p+'.private.json'for p in phases}:
        raise ValueError('Only exactly 200 acknowledged Starts without End or Exit may use this cancellation')
    if any((root/name).exists()for name in('permanent-final-verified.private.pb','permanent-terminal-source-link.private.json')):
        raise ValueError('An already verified terminal cannot use mid-battle watchdog cancellation')
    actions=[]
    for phase in ['enter']+['turn-'+str(i)for i in range(1,201)]:
        route='BattleEnter'if phase=='enter'else'BattleStart'
        claim=json.loads(raw('combat-send-'+phase+'.private.json'));payload=raw('combat-request-'+phase+'.private.pb')
        request=getattr(pb,route+'Request').FromString(payload)
        response=getattr(pb,route+'Response').FromString(raw('combat-received-'+phase+'.private.pb'))
        if(claim.get('phase')!=phase or claim.get('plan')!=plan.__dict__ or claim.get('context')!=saved['context']
            or request.seq or hashlib.sha256(payload).hexdigest()!=claim.get('request_sha256')):
            raise ValueError('An original tower watchdog single-send claim or typed receipt changed')
        if route=='BattleEnter':
            if(request!=pb.BattleEnterRequest(**plan.enter_parameters())or response.battle_deck!=plan.battle_deck
                or response.engine_type!=pb.BATTLE_ENGINE_V2):raise ValueError('Original tower watchdog Enter identity changed')
        elif request.battle_index!=plan.battle_deck:raise ValueError('Original tower watchdog Start deck changed')
        actions.append((route,request,response))
    rows=json.loads(raw('ledger.private.json'));names=PREFIX+('BattleStart',)*200
    if not isinstance(rows,list)or len(rows)!=len(names):raise ValueError('Original tower watchdog raw transport chain changed')
    baselines={};previous_seq=0;observed=[]
    for index,(route,row)in enumerate(zip(names,rows),1):
        prefix=f'{index:03d}-{route}';meta=row.get('transport')or{};seq=meta.get('request_seq')
        if(row.get('path')!='/'+route or row.get('prefix')!=prefix or row.get('status')!='returned'
            or row.get('decoded')is not True or meta.get('path')!='/'+route or meta.get('http_status')!=200
            or meta.get('error_type')!=0 or type(seq)is not int or seq<=previous_seq):
            raise ValueError('Original tower watchdog HTTP, business result or sequence changed')
        previous_seq=seq
        request=getattr(pb,route+'Request').FromString(raw(prefix+'.request.private.pb'))
        response=getattr(pb,route+'Response').FromString(raw(prefix+'.response.private.pb'))
        if request.seq!=seq:raise ValueError('Original tower watchdog typed sequence changed')
        request.ClearField('seq')
        if route in('BattleEnter','BattleStart'):observed.append((route,request,response))
        elif route=='BattleVerifyState':
            if not arena_idle(response):raise ValueError('Original tower watchdog did not enter from idle')
        elif route=='PackInGameInfo':
            if request.pack_id!=plan.pack_id or response.has_active_battle:raise ValueError('Original tower watchdog physical pack was not selected idle')
        elif route=='PackInfo':
            owned=[r for r in response.pack_info if r.id==plan.pack_id]
            if len(owned)!=1 or owned[0].is_retry:raise ValueError('Original tower watchdog did not own its physical pack')
        elif route=='SupporterBattleInfo':
            if request.battle_mode!=plan.mode:raise ValueError('Original tower watchdog supporter mode changed')
        if route in STABLE:
            if route in baselines and response!=baselines[route]:raise ValueError('Original tower watchdog pre-state was unstable')
            baselines[route]=response
    if observed!=actions:raise ValueError('Original tower watchdog raw wire differs from its immutable acknowledged claims')
    if decode(saved['before'],pb.EvilCastleTowerInfoResponse)!=baselines['EvilCastleTowerInfo']:
        raise ValueError('Original tower watchdog saved progress changed')
    for route in('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo'):
        if decode(data['party']['raw_messages'][route],getattr(pb,route+'Response'))!=baselines[route]:
            raise ValueError('Original tower watchdog native inventory differs from raw pre-state')
    failure=json.loads(raw('pve-rounds-failure.private.json'));observations=failure.get('observations')
    if(failure.get('exception')!=WATCHDOG or not isinstance(observations,list)or len(observations)!=201
        or observations[0].get('phase')!='display_initialized'):
        raise ValueError('Original tower did not stop at its exact 200-round native watchdog')
    for turn,item in enumerate(observations[1:],2):
        if(item.get('phase')!='turn_return'or item.get('ended')is not False
            or item.get('state',{}).get('turn')!=turn or item['state'].get('result')!=0):
            raise ValueError('Original tower watchdog contains an actual terminal or incomplete source round')
    boundary=json.loads(raw('native-boundary.private.json'));last=actions[-2]
    if(boundary.get('request_sha256')!=fingerprint(last[1])or boundary.get('response_sha256')!=fingerprint(last[2])
        or boundary.get('snapshot')!=observations[-2]['state']
        or not tower_source_boundary_matches(boundary,actions[0][2],plan)):
        raise ValueError('Original tower watchdog nonterminal source boundary changed')
    for side in('blue','red'):
        units=boundary['snapshot'].get('teams',{}).get(side,{}).get('units')
        if(not isinstance(units,list)or not units or any(not isinstance(u,dict)
            or any(type(u.get(k))is not int for k in('unique_index','char','inventory','position','hp'))
            or u['unique_index']<=0 or u['char']<=0 or u['inventory']<0 or u['hp']<0 for u in units)
            or len({u['unique_index']for u in units})!=len(units)):
            raise ValueError('Original tower watchdog complete source roster is invalid')
    return dict(root=root,saved=saved,plan=plan,hashes=hashes,baselines=baselines,acknowledged_rounds=200,
        actual_nonterminal_turn=observations[-1]['state']['turn'],source_roster=boundary['snapshot']['teams'])


def _original_cancel_state(state,bundle):
    """Resume popup is gated by active pack, including an unclaimed terminal.

    A complete terminal may identify the old pending battle for abandonment;
    its HP is never used as agreement with the known-bad native calculation.
    """
    if not isinstance(state,pb.BattleVerifyStateResponse):return False
    if arena_idle(state):return True
    if state.state!=3 or state.team_type not in(1,2):return False
    sides={}
    for side in('blue','red'):
        expected={(u['unique_index'],u['char'],u['inventory'],u['position'])for u in bundle['source_roster'][side]['units']}
        units=list(getattr(state,side+'_char_info'))
        identities={(u.unique_index,u.id,u.inven_index,u.grid_index)for u in units}
        if(len(units)!=len(expected)or len(identities)!=len(units)or identities!=expected
            or any(u.unique_index<=0 or u.id<=0 or u.hp<0 for u in units)):return False
        sides[side]=units
    winner,loser=('blue','red')if state.team_type==1 else('red','blue')
    return any(u.hp>0 for u in sides[winner])and all(u.hp==0 for u in sides[loser])


def _observe(service,bundle,*,allow_original_terminal=False):
    initial=service.read('BattleVerifyState')
    if not(_original_cancel_state(initial,bundle)if allow_original_terminal else arena_idle(initial)):
        raise ValueError('Original tower cancellation verifier is neither idle nor its exact bound unclaimed terminal')
    plan=bundle['plan'];owned=[r for r in service.read('PackInfo').pack_info if r.id==plan.pack_id]
    if len(owned)!=1 or owned[0].is_retry:raise ValueError('Original tower cancellation physical pack ownership changed')
    active=service.read('PackInGameInfo',pack_id=plan.pack_id).has_active_battle
    checks={route:service.read(route)==bundle['baselines'][route]for route in STABLE}
    final=service.read('BattleVerifyState')
    checks['original_verifier_stable']=initial==final
    checks['idle_verifier']=arena_idle(final)
    if allow_original_terminal and not checks['idle_verifier']:
        checks.pop('idle_verifier');checks['original_unclaimed_terminal_bound']=_original_cancel_state(final,bundle)
    if not all(checks.values()):raise ValueError('Original tower cancellation inventory, party or tower progress changed')
    return active,checks


def cancel_tower_watchdog(service,case):
    if case.get('name')!='tower_battle':raise ValueError('Only an explicit pending tower watchdog can be cancelled')
    context=dict(getattr(service.api.client,'state_context',{})or{})
    if any(not context.get(k)or case.get(k)!=context[k]for k in('account','data_version')):
        raise ValueError('Original tower cancellation account or data version changed')
    bundle=tower_watchdog_bundle(case['evidence'],context);root=bundle['root'];plan=bundle['plan']
    if case.get('parameters')!=dict(mode=plan.mode,stage_index=plan.stage_index):raise ValueError('Original tower cancellation selected stage changed')
    target=Path(service.api.client.directory).resolve()
    if target==root or target.is_relative_to(root)or target.parent!=root.parent:
        raise ValueError('Original tower cancellation needs a separate sibling evidence directory')
    from assistant_permanent_combat import _save_once
    key=signature(dict(root=str(root),context=context,source_sha256=bundle['hashes']))[:24]
    journal=root.parent/('tower-midbattle-cancel-'+key);request=pb.BattleExitRequest(is_resume_cancel=True)
    descriptor=dict(schema=1,original_evidence=str(root),context=context,plan=plan.__dict__,route='BattleExit',
        request_sha256=signature(request),source_sha256=bundle['hashes'],source='06008FB0_0601912F_true',acknowledged_rounds=200)
    claim=journal/'cancel-claim.private.json';receipt=journal/'cancel-response.private.pb'
    if claim.exists()and json.loads(claim.read_text('utf8'))!=descriptor:raise ValueError('Original tower cancellation claim changed')
    if receipt.exists()and not claim.exists():raise ValueError('Original tower cancellation receipt has no send claim')
    if receipt.exists():pb.BattleExitResponse.FromString(receipt.read_bytes())
    active,checks=_observe(service,bundle,allow_original_terminal=True);sent=0
    if active:
        if claim.exists():raise ValueError('Original tower abandonment is already claimed; only postcheck is allowed, never resend')
        if callable(getattr(service,'stopped',None))and service.stopped():raise ValueError('Original tower abandonment stopped before its sole send')
        _save_once(claim,descriptor)
        _save_once(journal/'cancel-request.private.pb',request.SerializeToString(deterministic=True),binary=True)
        response=service.mutation('BattleExit',request=request)
        if not isinstance(response,pb.BattleExitResponse):raise ValueError('Original tower abandonment has no typed Exit receipt')
        _save_once(receipt,response.SerializeToString(deterministic=True),binary=True);sent=1
        active,checks=_observe(service,bundle)
        if active:raise ValueError('Original tower abandonment is not yet confirmed idle; keep the claim and never resend')
    elif not claim.exists():raise ValueError('Original tower is no longer active without this cancellation claim; nothing was sent')
    if not checks.get('idle_verifier'):
        active,checks=_observe(service,bundle)
        if active:raise ValueError('Original tower cancellation must be independently idle before completion')
    checks.update(original_all_200_starts_acknowledged=True,original_source_nonterminal=True,
        correct_pack_no_active_battle=not active,progress_unchanged=True,single_source_cancel_claim=True)
    result=dict(resolved=True,cancelled=True,status='cancelled_in_progress',stage_completed=False,battle_completed=False,
        battle_result=None,remaining_not_resumed=True,can_resume=False,can_cancel=False,acknowledged_rounds=200,
        original_evidence=str(root),cancellation_evidence=str(journal),mutation_requests_sent=sent,checks=checks,
        typed_cancel_receipt=receipt.is_file())
    _save_once(target/'permanent-tower-cancellation.private.json',dict(schema=1,context=context,source_sha256=bundle['hashes'],**result))
    return service.verified('tower_cancel',service.export(result),list(checks))
