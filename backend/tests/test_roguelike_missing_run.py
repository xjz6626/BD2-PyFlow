"""Raw-bound local incomplete closure; never a successful or repeated run."""
import json
from pathlib import Path
import sys
import tempfile
from datetime import datetime,timezone
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_permanent_combat import ModeLedger
from assistant_permanent_recovery import reconcile_permanent
from assistant_roguelike_loss import STABLE,audit_missing_run_proof,original_lost_initial_selection
from backend.tests.test_roguelike_initial_party import CONTEXT,VALUE,states
from webui_support import permanent_daily_outcome


def packet(root,rows,route,response,params=None):
    seq=1000+len(rows)+1;prefix=f'{len(rows)+1:03d}-{route}'
    if route=='LoginUser':prefix=f'wallet-refresh-{1+sum(r["path"]=="/LoginUser"for r in rows):04d}/login'
    (root/prefix).parent.mkdir(parents=True,exist_ok=True)
    request=getattr(pb,route+'Request')(seq=seq,**(params or{}))
    for kind,message in (('request',request),('response',response)):
        if route=='LoginUser'and kind=='request':continue
        (root/f'{prefix}.{kind}.private.pb').write_bytes(message.SerializeToString(deterministic=True))
    wire=dict(errorType=0,errorMessage='',packetCode=279,serverNowTime=10000+len(rows),length=1,data='source-wire')
    (root/f'{prefix}.wire-response.private.txt').write_text(json.dumps(wire),'utf8')
    (root/f'{prefix}.wire-request.private.txt').write_text('source-wire','utf8')
    row=dict(path='/'+route,prefix=prefix,status='returned',decoded=True,time=datetime.fromtimestamp(seq,timezone.utc).isoformat(),
        transport=dict(http_status=200,error_type=0,request_seq=seq,packet_code=279,
            server_now_time=wire['serverNowTime'],response_bytes=len(response.SerializeToString(deterministic=True))))
    if route=='LoginUser':
        row['transport']=dict(path='/LoginUser',credential_source='game_client',request_seq=seq,http_status=200,error_type=0)
        folder=(root/prefix).parent
        (folder/'login-result.private.json').write_text(json.dumps(row['transport']),'utf8')
        (folder/'session-before.private.json').write_text(json.dumps(dict(owner_index=response.user_info.owner_index)),'utf8')
        (folder/'login-response.private.pb').write_bytes(response.SerializeToString(deterministic=True))
    rows.append(row);(root/'ledger.private.json').write_text(json.dumps(rows),'utf8')
    return row


class MissingRunTests(unittest.TestCase):
    def original(self,root):
        before,receipt,_,_=states();empty=pb.EvilCastleRogueLikeInfoResponse(
            state_info={},season=32,regular_season=5,max_try_level=7)
        service=Mock();service.api.client=NS(directory=root,state_context=dict(CONTEXT))
        service.mutation.return_value=receipt
        journal=ModeLedger(service,'roguelike_select');journal.context_file(dict(parameters=dict(VALUE)))
        journal.observe('roguelike-before',before);journal.send('EvilCastleRogueLikeSelectReward',**VALUE)
        rows=[]
        packet(root,rows,'EvilCastleRogueLikeInfo',before)
        packet(root,rows,'EvilCastleRogueLikeSelectReward',receipt,VALUE)
        packet(root,rows,'EvilCastleRogueLikeInfo',empty)
        public=[dict(path=r['path'],prefix=r['prefix'],decoded=True,
            **{k:r['transport'][k]for k in('http_status','error_type','request_seq')})for r in rows]
        (root/'web-result.private.json').write_text(json.dumps(dict(state='failed',network_requests_sent=3,
            mutation_requests_sent=1,completed_mutations=[],requests=public)),'utf8')
        return empty,dict(name='roguelike_select',parameters=dict(VALUE),evidence=str(root),**CONTEXT)

    def recovery(self,root,empty,*,active=False,drift=None,managed_login_clock=False):
        s=Mock();client=NS(directory=root,state_context=dict(CONTEXT),rows=[],owner_index=77)
        s.api.client=client;s.tables.rows.return_value={0:NS()};s.export.side_effect=lambda x:x
        messages={name:getattr(pb,name+'Response')()for name in STABLE}
        messages.update(BattleVerifyState=pb.BattleVerifyStateResponse(state=1 if active else 3),
            EvilCastleRogueLikeInfo=empty,ServerNowTime=pb.ServerNowTimeResponse(server_time=20000),
            ScheduleInfo=pb.ScheduleInfoResponse(schedule_info=[dict(content_id=5,
                current_season=dict(season=32,start_time=1,end_time=100000))],
                regular_season_info=[dict(content_id=5,regular_season=5)]))
        count={}
        def read(name,**params):
            response=getattr(pb,name+'Response')();response.CopyFrom(messages[name])
            count[name]=count.get(name,0)+1
            if drift=='items'and name=='ItemInfo'and count[name]>1:response.item_info.add(type=8,item_id=1,item_count=1)
            if drift=='season'and name=='ScheduleInfo':response.schedule_info[0].current_season.season=33
            packet(root,client.rows,name,response,params)
            return response
        def wallet(phase):
            user=pb.UserDBInfo(owner_index=77,gold=500)
            if drift=='wallet'and len([r for r in client.rows if r['path']=='/LoginUser']):user.gold=499
            packet(root,client.rows,'LoginUser',pb.LoginUserResponse(user_info=user))
            if managed_login_clock:
                # Source login clock is independent of the ordinary client's
                # incrementing counter, so it can duplicate the previous seq.
                row=client.rows[-1];row['transport']['request_seq']-=1
                row['time']=datetime.fromtimestamp(row['transport']['request_seq'],timezone.utc).isoformat()
                folder=(root/row['prefix']).parent
                (folder/'login-result.private.json').write_text(json.dumps(row['transport']),'utf8')
                (root/'ledger.private.json').write_text(json.dumps(client.rows),'utf8')
            return user
        s.read.side_effect=read;client.managed_refresh_wallet=Mock(side_effect=wallet)
        return s

    def test_closure_is_raw_bound_query_only_and_classified_skipped(self):
        with tempfile.TemporaryDirectory()as d:
            original=Path(d)/'original';target=Path(d)/'recovery';original.mkdir();target.mkdir()
            empty,case=self.original(original);s=self.recovery(target,empty)
            frozen={p.name:p.read_bytes()for p in original.iterdir()}
            result=reconcile_permanent(s,case)
            self.assertTrue(result['resolved']);self.assertTrue(result['cancelled'])
            self.assertFalse(result['battle_completed']);self.assertFalse(result['run_completed'])
            self.assertFalse(result['server_cancellation_sent']);self.assertEqual(result['mutation_requests_sent'],0)
            self.assertEqual(permanent_daily_outcome('permanent_check',result),'skipped')
            s.mutation.assert_not_called();self.assertEqual(s.api.client.managed_refresh_wallet.call_count,2)
            self.assertEqual(len(s.api.client.rows),31)
            self.assertEqual(frozen,{p.name:p.read_bytes()for p in original.iterdir()})
            audit=audit_missing_run_proof(target);self.assertTrue(audit['valid']);self.assertFalse(audit['run_completed'])
            # A changed raw observed response invalidates the independent gate.
            actual=next(target.glob('*-CharInfo.response.private.pb'))
            actual.write_bytes(pb.CharInfoResponse(char_info=[dict(inven_index=1,id=1)]).SerializeToString())
            with self.assertRaises(ValueError):audit_missing_run_proof(target)

    def test_active_battle_blocks_before_any_login_or_business_send(self):
        with tempfile.TemporaryDirectory()as d:
            original=Path(d)/'original';target=Path(d)/'recovery';original.mkdir();target.mkdir()
            empty,case=self.original(original);s=self.recovery(target,empty,active=True)
            with self.assertRaisesRegex(ValueError,'未刷新登录'):reconcile_permanent(s,case)
            s.api.client.managed_refresh_wallet.assert_not_called();s.mutation.assert_not_called()
            self.assertFalse((target/'permanent-roguelike-missing-run.private.json').exists())

    def test_managed_login_has_its_own_bound_clock_sequence_and_no_invented_request(self):
        with tempfile.TemporaryDirectory()as d:
            original=Path(d)/'original';target=Path(d)/'recovery';original.mkdir();target.mkdir()
            empty,case=self.original(original);s=self.recovery(target,empty,managed_login_clock=True)
            reconcile_permanent(s,case)
            self.assertTrue(audit_missing_run_proof(target)['valid'])
            self.assertFalse(list(target.glob('wallet-refresh-*/login.request.private.pb')))
            # Source Login result must still match its dedicated transport.
            path=target/'wallet-refresh-0001/login-result.private.json';value=json.loads(path.read_text())
            value['request_seq']+=1;path.write_text(json.dumps(value),'utf8')
            with self.assertRaisesRegex(ValueError,'Login原结果'):audit_missing_run_proof(target)

    def test_resource_or_season_drift_cannot_close_missing_run(self):
        for drift in ('wallet','items','season'):
            with self.subTest(drift=drift),tempfile.TemporaryDirectory()as d:
                original=Path(d)/'original';target=Path(d)/'recovery';original.mkdir();target.mkdir()
                empty,case=self.original(original);s=self.recovery(target,empty,drift=drift)
                with self.assertRaisesRegex(ValueError,'未闭合'):reconcile_permanent(s,case)
                s.mutation.assert_not_called();self.assertFalse((target/'permanent-roguelike-missing-run.private.json').exists())

    def test_wrong_raw_original_receipt_or_sequence_cannot_be_closed(self):
        for change in ('receipt','sequence','wire'):
            with self.subTest(change=change),tempfile.TemporaryDirectory()as d:
                original=Path(d)/'original';target=Path(d)/'recovery';original.mkdir();target.mkdir()
                empty,case=self.original(original);s=self.recovery(target,empty)
                if change=='receipt':
                    p=original/'002-EvilCastleRogueLikeSelectReward.response.private.pb'
                    bad=pb.EvilCastleRogueLikeSelectRewardResponse.FromString(p.read_bytes());bad.costume_info.id=102
                    p.write_bytes(bad.SerializeToString())
                elif change=='sequence':
                    p=original/'ledger.private.json';rows=json.loads(p.read_text());rows[2]['transport']['request_seq']=1001;p.write_text(json.dumps(rows),'utf8')
                else:
                    p=original/'002-EvilCastleRogueLikeSelectReward.wire-response.private.txt';wire=json.loads(p.read_text());wire['errorType']=2;p.write_text(json.dumps(wire),'utf8')
                with self.assertRaises(ValueError):reconcile_permanent(s,case)
                s.api.client.managed_refresh_wallet.assert_not_called();s.mutation.assert_not_called()


if __name__=='__main__':unittest.main()
