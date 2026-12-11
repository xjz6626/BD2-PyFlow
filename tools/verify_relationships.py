"""Offline protocol/table/state probes and inspection of saved live receipts.

Does not log in or send any request. Source-derived probes are deliberately
reported separately from tests, original-IL differential tests and live success.
"""
import argparse
import hashlib
import json
import sys
from collections import Counter,defaultdict
from pathlib import Path
from google.protobuf import descriptor_pb2

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
import protos_pb2 as pb
from battle_engine.tables import DesignTables
from captured_api import ROUTES
from relationship_module import RelationshipService,RelationshipSnapshot

DATA=ROOT/'local-validation/2026-11-15/all-interfaces'
BASE=ROOT/'local-validation/2026-11-15/relationships'
NAMES=('FriendshipInfo','FriendshipCounseling','FriendshipGift',
       'FriendshipSpecialEpisodeInfo','FriendshipSpecialEpisodeClear',
       'DatingInfo','DatingMessageUpdate','DatingMessageReward','DatingEpisodeClear',
       'DatingApBuy','CharPartnerInfo','CharPartnerReward','CharPartnerStoryReward')


def protocol_check():
    fds=descriptor_pb2.FileDescriptorSet.FromString((DATA/'current-client-protocol.pb').read_bytes())
    originals={}
    def walk(items):
        for item in items:
            originals[item.name]=item
            walk(item.nested_type)
    for file in fds.file:walk(file.message_type)
    checked=set();fields=0
    def check(name):
        nonlocal fields
        if name in checked:return
        checked.add(name)
        actual=getattr(pb,name).DESCRIPTOR
        expected=originals[name]
        assert {f.number for f in actual.fields}=={f.number for f in expected.field},name
        for f in expected.field:
            got=actual.fields_by_number[f.number]
            assert (got.type,got.is_repeated)==(f.type,f.label==3),(name,f.number)
            if f.type==11:
                assert got.message_type.name==f.type_name.rsplit('.',1)[-1],(name,f.number)
                check(got.message_type.name)
            if f.type==14:
                assert got.enum_type.name==f.type_name.rsplit('.',1)[-1],(name,f.number)
            fields+=1
    for name in NAMES:
        check(ROUTES[name]['request']);check(ROUTES[name]['response'])
    return {'routes':len(NAMES),'transitive_messages':len(checked),'field_contracts':fields,
            'descriptor_sha256':hashlib.sha256((DATA/'current-client-protocol.pb').read_bytes()).hexdigest()}


def table_probes():
    t=DesignTables(DATA/'design-db',DATA/'current-design-protocol.pb')
    episodes=t.rows('DatingEpisodeTable');messages=t.rows('DatingMessageTable')
    grouped=defaultdict(list)
    for (group,i),m in messages.items():
        assert (group,i)==(m.groupId,m.id)
        assert m.messageType in (1,2,3)
        assert m.triggerType in (0,1)
        if m.messageType==1 and m.speakerType==1:assert m.message1DatingTextId or m.message2DatingTextId
        grouped[group].append(i)
    for group,ids in grouped.items():assert sorted(ids)==list(range(1,max(ids)+1)),group
    owners={}
    for (group,i),e in episodes.items():
        for mid,is_pre in ((e.datingMessage1,True),(e.datingMessage2,False)):
            if not mid:continue
            assert mid in grouped,(group,i,mid)
            assert mid not in owners,mid
            owners[mid]=(group,i,is_pre)
            if is_pre:
                rows=[messages[mid,j] for j in sorted(grouped[mid])]
                # The implemented meeting boundary matches every current pre-chat:
                # its one trigger-0 meeting event is the terminal message.
                assert [m.id for m in rows if m.messageType==2 and m.triggerType==0]==[rows[-1].id],(group,i)
    assert set(owners)==set(grouped)
    class OfflineAPI:
        def call(self,*a,**kw):raise AssertionError('Offline probe attempted network')
    state=RelationshipSnapshot(pb.FriendshipInfoResponse(),pb.DatingInfoResponse(),
        pb.FriendshipSpecialEpisodeInfoResponse(),pb.CostumeInfoResponse(),pb.CharInfoResponse(),
        pb.CharAwakeInfoResponse(),pb.ItemInfoResponse(),pb.CharPartnerInfoResponse(),1794727451000,{41:3,42:3,71:3,72:0})
    state.costumes.costume_info.extend(pb.CostumeDBInfo(id=r.costumeId) for r in t.rows('DatingCostumeTable').values())
    state.dating.reward_info.extend(pb.DatingMessageRewardInfo(group_id=m.groupId,id=m.id) for m in messages.values() if m.messageType==3)
    service=RelationshipService(OfflineAPI(),t);service.state=state
    probe_count=0;actions=Counter();selection_cases=Counter()
    # Every actual table message, both choice policies, from the appropriate
    # pre/post server boundary. This is a configuration/state probe, NOT an IL oracle.
    for mid,(group,i,is_pre) in sorted(owners.items()):
        state.dating.ClearField('episode_info')
        e=state.dating.episode_info.add(group_id=group,last_clear_id=i-1 if is_pre else i,last_message_group_id=mid)
        assert e.last_clear_id>0,(group,i)
        for message_id in [0]+sorted(grouped[mid]):
            e.last_message_id=message_id
            for choice in (0,1):
                a=service.dating_next(group,choice=choice)
                assert a.name in ('DatingMessageUpdate','DatingEpisodeClear','done','blocked')
                if a.name=='DatingMessageUpdate':
                    row=messages[a.parameters['group_id'],a.parameters['id']]
                    selected=a.parameters['select_text_id']
                    real_choice=row.messageType==1 and row.speakerType==1 and row.message1DatingTextId and row.message2DatingTextId
                    assert selected==(getattr(row,'message'+str(choice+1)+'DatingTextId') if real_choice else 0)
                    selection_cases['two_answers' if real_choice else 'zero_wire_choice']+=1
                actions[a.name]+=1;probe_count+=1
    return {'episodes':len(episodes),'messages':len(messages),'message_groups':len(grouped),
            'source_derived_state_probes':probe_count,'actions':dict(actions),'selection_cases':dict(selection_cases),
            'original_il_differential_comparisons':0}


def live_receipts():
    accepted=Counter();rejected=[];uncertain=[];verified=Counter();runs=[]
    for directory in sorted((BASE/'live').glob('*')):
        ledger=directory/'ledger.private.json'
        if not ledger.exists():continue
        for row in json.loads(ledger.read_text(encoding='utf-8')):
            name=row['path'].strip('/')
            if name not in NAMES:continue
            transport=row.get('transport',{})
            if row.get('decoded') and transport.get('error_type')==0:
                accepted[name]+=1
                payload=directory/(row['prefix']+'.response.private.pb')
                assert payload.exists(),payload
                getattr(pb,ROUTES[name]['response']).FromString(payload.read_bytes())
            elif transport.get('error_type') is not None:
                rejected.append({'run':directory.name,'prefix':row['prefix'],'business_code':transport['error_type']})
            else:uncertain.append({'run':directory.name,'prefix':row['prefix'],'status':row['status']})
        result=directory/'result.private.json'
        if result.exists():
            data=json.loads(result.read_text(encoding='utf-8'))
            for event in data.get('completed_mutations',[]):
                if event.get('verified'):verified[event['name']]+=1
            if data.get('completed_mutations'):
                runs.append({'run':directory.name,'command':data['command'],'success':data['success'],
                             'verified_mutations':len(data['completed_mutations'])})
    return {'accepted_responses':dict(accepted),'post_state_verified_mutations':dict(verified),
            'rejected_requests':rejected,'transport_failures_or_pending':uncertain,'mutation_runs':runs,
            'routes_without_live_success':[n for n in NAMES if not accepted[n]]}


def completion_checks():
    """Independent offline assertions over the original current-state evidence."""
    directories=sorted((BASE/'live').glob('*'))
    def result(d):
        f=d/'result.private.json'
        return json.loads(f.read_text(encoding='utf-8')) if f.exists() else {}
    statuses=[d for d in directories if result(d).get('command')=='status' and result(d).get('success')]
    if len(statuses)<2:return {'available':False,'reason':'Need both initial and final successful status evidence'}
    before,after=statuses[0],statuses[-1]
    def read(d,name):
        rows=json.loads((d/'ledger.private.json').read_text(encoding='utf-8'))
        row=next(r for r in reversed(rows) if r['path']=='/'+name and r.get('decoded'))
        return getattr(pb,ROUTES.get(name,{}).get('response',name+'Response')).FromString(
            (d/(row['prefix']+'.response.private.pb')).read_bytes())
    checks=[]
    def check(name,condition):
        assert condition,name
        checks.append(name)
    tables=DesignTables(DATA/'design-db',DATA/'current-design-protocol.pb')
    first_friend,last_friend=read(before,'FriendshipInfo'),read(after,'FriendshipInfo')
    gains=Counter();gift_usage=Counter();purchases=0;episode_clears=Counter();currency=Counter()
    for d in directories:
        data=result(d)
        if not data.get('completed_mutations'):continue
        verified=list(data['completed_mutations'])
        rows=json.loads((d/'ledger.private.json').read_text(encoding='utf-8'))
        for row in rows:
            name=row['path'].strip('/')
            if name not in NAMES or not row.get('decoded') or name in ('FriendshipInfo','DatingInfo','CharPartnerInfo','FriendshipSpecialEpisodeInfo'):continue
            # A successful HTTP response is counted as workflow verified only
            # when the service also wrote a post-query receipt for that action.
            if not any(e['name']==name for e in verified):continue
            req=getattr(pb,ROUTES[name]['request']).FromString((d/(row['prefix']+'.request.private.pb')).read_bytes())
            resp=getattr(pb,ROUTES[name]['response']).FromString((d/(row['prefix']+'.response.private.pb')).read_bytes())
            if name in ('FriendshipCounseling','FriendshipGift'):gains[req.costume_id]+=resp.gained_exp
            if name=='FriendshipGift':
                for i in req.item_info:gift_usage[i.item_unique_id]+=i.item_count
            if name=='DatingApBuy':
                purchases+=req.buy_count
                currency[req.use_item_info.type]-=req.use_item_info.item_count
            if name=='DatingEpisodeClear':episode_clears[req.group_id]+=1
            if hasattr(resp,'reward_info_bundle'):
                for i in resp.reward_info_bundle.item_info:
                    if i.type in (2,3,4,44):currency[i.type]+=i.item_count
    for costume,gain in gains.items():
        start=next(v for v in first_friend.friendship_info if v.friendship_costume_id==costume)
        finish=next(v for v in last_friend.friendship_info if v.friendship_costume_id==costume)
        level,exp=start.level,start.exp+gain
        while exp>=tables.get('FriendshipLevelTable',(costume,level)).requiredExpNextLevel:
            need=tables.get('FriendshipLevelTable',(costume,level)).requiredExpNextLevel
            assert need>0,'Unexpected max-level boundary in saved validation'
            exp-=need;level+=1
        check('friendship experience independently recomputed '+str(costume),(finish.level,finish.exp)==(level,exp))
    first_items={v.item_unique_id:v.item_count for v in read(before,'ItemInfo').item_info}
    last_items={v.item_unique_id:v.item_count for v in read(after,'ItemInfo').item_info}
    for index,used in gift_usage.items():check('gift inventory exact decrease',first_items[index]-last_items.get(index,0)==used)
    first_dating,last_dating=read(before,'DatingInfo'),read(after,'DatingInfo')
    for group,count in episode_clears.items():
        start=next(v for v in first_dating.episode_info if v.group_id==group)
        end=next(v for v in last_dating.episode_info if v.group_id==group)
        episode=tables.get('DatingEpisodeTable',(group,end.last_clear_id))
        last=max(v.id for v in tables.rows('DatingMessageTable').values() if v.groupId==episode.datingMessage2)
        check('dating chapter advancement '+str(group),end.last_clear_id-start.last_clear_id==count)
        check('dating post-chat fully drained '+str(group),(end.last_message_group_id,end.last_message_id)==(episode.datingMessage2,last))
    check('dating purchase daily count',last_dating.daily_purchase_count-first_dating.daily_purchase_count==purchases)
    check('message gift persisted',any((v.group_id,v.id)==(125,12) for v in last_dating.reward_info))
    check('special clear persisted',any((v.group_id,v.id)==(501,1) for v in read(after,'FriendshipSpecialEpisodeInfo').info))
    login_files=[d/'login-response.private.pb' for d in directories if (d/'login-response.private.pb').exists()]
    first_user=pb.LoginUserResponse.FromString(login_files[0].read_bytes()).user_info
    last_user=pb.LoginUserResponse.FromString(login_files[-1].read_bytes()).user_info
    for kind,attr in ((2,'jewelry'),(3,'free_jewelry'),(4,'gold'),(44,'my_room_deco_coin')):
        check('fresh login wallet exact delta type '+str(kind),getattr(last_user,attr)-getattr(first_user,attr)==currency[kind])
    before_balances=result(before)['result']['balances'];after_balances=result(after)['result']['balances']
    free_spent=before_balances['41']-after_balances['41']
    check('purchased stack exhausted exactly',last_user.dating_ap_stack==first_user.dating_ap_stack+purchases-sum(episode_clears.values())+free_spent)
    return {'available':True,'initial_status':before.name,'final_status':after.name,'checks_passed':len(checks),
            'checks':checks,'currency_deltas':dict(currency),'dating_episodes':dict(episode_clears),
            'gifts_consumed':sum(gift_usage.values()),'purchased_ap':purchases}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,default=BASE/'offline-and-live-verification.private.json')
    args=p.parse_args()
    report={'network_requests_sent':0,'protocol':protocol_check(),'tables':table_probes(),
            'saved_live_evidence':live_receipts(),'complete_workflow_checks':completion_checks()}
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
