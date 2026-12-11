"""Trap collection, daily scheduling and receipt-loss recovery; no network."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from captured_api import CapturedAPI
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure
from assistant_service import AssistantService, DAILY_DEFAULTS, normalize, settings
from assistant_fishing import fishing_details
from assistant_daily import build_daily_plan, resolve_daily_step, validate_daily_resume, load_daily_checkpoint, _save
from assistant_event_recovery import reconcile_received
from assistant_recovery import recovery_descriptor, RecoveryCondition
from webui import READ_ONLY


class Client:
    def __init__(self, values, directory=None):
        self.values=iter(values); self.calls=[]; self.rows=[]; self.last_result={}
        self.state_context={}; self.login_context={}; self.directory=directory
    def send_request(self,path,request,response_type,**kwargs):
        assert kwargs['retries']==1
        name,value=next(self.values)
        assert path=='/'+name,(path,name)
        self.calls.append((path,request))
        prefix=str(len(self.rows))
        row=dict(path=path,prefix=prefix,status='sent',decoded=False,transport={})
        self.rows.append(row)
        if self.directory:
            (self.directory/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
        if isinstance(value,Exception):
            self.save(); raise value
        row.update(status='returned',decoded=True,transport=dict(http_status=200,error_type=0))
        if self.directory:
            (self.directory/(prefix+'.response.private.pb')).write_bytes(value.SerializeToString())
        self.save()
        return value
    def save(self):
        if self.directory:
            (self.directory/'ledger.private.json').write_text(json.dumps(self.rows),encoding='utf-8')


class FishingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog=NameCatalog()
        cls.boat=next(r for r in cls.catalog.tables.rows('FishingBoatTable').values() if r.fishTrapFrequency>0)
    def info(self,exp=10):
        return pb.FishingInfoResponse(fish_info=dict(level=10,exp=exp,boat_level=self.boat.id))
    def fish(self,index=9007199254740993,ident=18):
        return pb.FishingFishDBInfo(inven_index=index,id=ident,size=203,time_value=1000)
    def prefix(self):
        self.now=1000+self.boat.fishTrapFrequency*1000+10
        return [('FishingInfo',self.info()),('FishingTrapInfo',pb.FishingTrapInfoResponse(
            trap_reward_receipt_time=1000,fish_trap_info=[dict(fish_id=18,size=203)],total_add_exp=3,after_level=10,after_exp=13)),
            ('FishingItemInfo',pb.FishingItemInfoResponse(fish_info=[self.fish()])),
            ('ServerNowTime',pb.ServerNowTimeResponse(server_time=self.now))]
    def receipt(self):
        return ('FishingTrapCumulativeReward',pb.FishingTrapCumulativeRewardResponse(
            trap_reward_receipt_time=self.now,level=10,exp=13,total_add_exp=3,
            reward_info=dict(fish_info=[self.fish(9007199254740994)])))
    def post(self):
        return [('FishingTrapInfo',pb.FishingTrapInfoResponse(trap_reward_receipt_time=self.now)),
            ('FishingInfo',self.info(13)),
            ('FishingItemInfo',pb.FishingItemInfoResponse(fish_info=[self.fish(),self.fish(9007199254740994)])),
            ('ServerNowTime',pb.ServerNowTimeResponse(server_time=self.now+10))]
    def sale_receipt(self):
        return ('FishingTrapCumulativeReward',pb.FishingTrapCumulativeRewardResponse(
            trap_reward_receipt_time=self.now,level=10,exp=13,total_add_exp=3,
            reward_info=dict(item_info=[dict(type=54,item_count=123)])))
    def sale_post(self):
        post=self.post();del post[2][1].fish_info[1]
        return post
    def service(self,values,directory=None):
        self.client=Client(values,directory)
        return AssistantService(CapturedAPI(self.client),self.catalog)
    def test_single_claim_preserves_fish_int64_and_confirms_inventory_exp_and_time(self):
        prefix=self.prefix();s=self.service(prefix+[self.receipt()]+self.post())
        result=s.run('fishing_claim',normalize('fishing_claim',{}))
        self.assertFalse(s.pending);self.assertEqual(result['collected_fish'],1)
        requests=[r for path,r in self.client.calls if path=='/FishingTrapCumulativeReward']
        self.assertEqual(len(requests),1);self.assertFalse(requests[0].is_auto_sell_enabled)
        self.assertEqual(result['response']['reward_info']['fish_info'][0]['inven_index'],'9007199254740994')
    def test_empty_trap_or_short_accumulation_or_locked_boat_sends_no_mutation(self):
        for kind in ('empty','short','locked','clock','future'):
            with self.subTest(kind=kind):
                values=self.prefix()
                if kind=='empty':values[1][1].ClearField('fish_trap_info')
                if kind=='short':values[3][1].server_time=1001
                if kind=='locked':values[0][1].fish_info.boat_level=0
                if kind=='clock':values[3][1].server_time=0
                if kind=='future':values[1][1].trap_reward_receipt_time=self.now+1
                s=self.service(values);self.assertTrue(s.run('fishing_claim',{})['skipped'])
                self.assertFalse(s.mutation_started)
    def test_full_inventory_skips_without_selling_or_blocking_daily(self):
        s=self.service(self.prefix());self.client.fishing_capacity=1
        result=s.run('fishing_claim',{})
        self.assertTrue(result['skipped']);self.assertIn('鱼仓已满',result['reason']);self.assertFalse(s.pending)
    def test_explicit_auto_sale_collects_with_full_inventory_and_preserves_every_stored_fish(self):
        prefix=self.prefix();s=self.service(prefix+[self.sale_receipt()]+self.sale_post())
        self.client.fishing_capacity=1
        result=s.run('fishing_claim',normalize('fishing_claim',dict(auto_sell=True)))
        self.assertTrue(result['auto_sell']);self.assertEqual(result['fishing_coin'],123)
        self.assertIn('trap_sale_reward_and_existing_inventory_preserved',result['verification']['checks'])
        self.assertFalse(s.pending);self.assertEqual(result['collected_fish'],0)
        request=next(r for p,r in self.client.calls if p=='/FishingTrapCumulativeReward')
        self.assertTrue(request.is_auto_sell_enabled)
    def test_auto_sale_requires_positive_server_sale_reward(self):
        prefix=self.prefix();receipt=self.sale_receipt();receipt[1].reward_info.ClearField('item_info')
        s=self.service(prefix+[receipt]+self.sale_post())
        with self.assertRaisesRegex(WorkflowFailure,'auto-sale'):s.run('fishing_claim',dict(auto_sell=True))
        self.assertTrue(s.pending)
    def test_auto_sale_setting_accepts_only_real_booleans(self):
        for value in (1,'true',None):
            with self.subTest(value=value),self.assertRaises(ValueError):normalize('fishing_claim',dict(auto_sell=value))
            p=deepcopy(DAILY_DEFAULTS);p['fishing_auto_sell']=value
            with self.assertRaises(ValueError):normalize('daily_run',p)
    def test_current_tables_determine_frequency_and_24_hour_cap(self):
        values=self.prefix();info,trap,items,_=[v for _,v in values]
        cap=next(iter(self.catalog.tables.rows('FishingDefaultTable').values())).fishTrapMaxTime
        gate=fishing_details(info,trap,items,self.catalog.tables,1000+(cap+600)*1000)
        self.assertEqual(gate['frequency_seconds'],self.boat.fishTrapFrequency)
        self.assertTrue(gate['full']);self.assertEqual(gate['accumulated_seconds'],cap)
    def test_real_receipt_can_differ_from_prequery_preview_at_production_boundary(self):
        prefix=self.prefix();prefix[1][1].fish_trap_info[0].fish_id=23
        s=self.service(prefix+[self.receipt()]+self.post())
        self.assertEqual(s.run('fishing_claim',{})['collected_fish'],1)
    def test_bad_postcheck_never_retries_or_clears_pending(self):
        for kind in ('timestamp','level','fish','existing','duplicate','clock'):
            with self.subTest(kind=kind):
                prefix=self.prefix();post=self.post()
                if kind=='timestamp':post[0][1].trap_reward_receipt_time=1000
                if kind=='level':post[1][1].fish_info.exp=12
                if kind=='fish':del post[2][1].fish_info[1]
                if kind=='existing':post[2][1].fish_info[0].size=100
                if kind=='duplicate':post[2][1].fish_info.add().CopyFrom(post[2][1].fish_info[0])
                if kind=='clock':post[3][1].server_time=0
                s=self.service(prefix+[self.receipt()]+post)
                with self.assertRaises(WorkflowFailure):s.run('fishing_claim',{})
                self.assertTrue(s.pending)
                self.assertEqual(sum(p=='/FishingTrapCumulativeReward' for p,_ in self.client.calls),1)
    def test_network_error_does_not_resend(self):
        s=self.service(self.prefix()+[('FishingTrapCumulativeReward',OSError('offline'))])
        with self.assertRaises(OSError):s.run('fishing_claim',{})
        self.assertTrue(s.pending)
        self.assertEqual(sum(p=='/FishingTrapCumulativeReward' for p,_ in self.client.calls),1)
    def test_second_click_without_new_production_is_a_skip(self):
        prefix=self.prefix();s=self.service(prefix+[self.receipt()]+self.post())
        s.run('fishing_claim',{})
        second=self.prefix();second[1][1].trap_reward_receipt_time=self.now
        second[1][1].ClearField('fish_trap_info')
        s=self.service(second);self.assertTrue(s.run('fishing_claim',{})['skipped']);self.assertFalse(s.mutation_started)
    def test_recovery_reuses_success_receipt_and_only_refreshes_four_reads(self):
        with tempfile.TemporaryDirectory() as temp:
            directory=Path(temp);prefix=self.prefix()
            s=self.service(prefix+[self.receipt(),('FishingTrapInfo',OSError('offline'))],directory)
            with self.assertRaises(OSError):s.run('fishing_claim',{})
            original={p.name:p.read_bytes() for p in directory.iterdir()}
            current=self.service(self.post())
            result=reconcile_received(current.api,dict(name='fishing_claim',parameters={},evidence=temp),self.catalog,READ_ONLY)
            self.assertTrue(result['resolved']);self.assertEqual(result['mutation_requests_sent'],0)
            self.assertEqual([p for p,_ in self.client.calls],['/'+n for n,_ in self.post()])
            self.assertEqual(original,{p.name:p.read_bytes() for p in directory.iterdir()})
    def test_lost_receipt_refreshes_authoritative_state_and_recovers_daily_without_resending(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);original=root/'original';original.mkdir();recovery=root/'recovery';recovery.mkdir()
            s=self.service(self.prefix()+[('FishingTrapCumulativeReward',OSError('offline'))],original)
            with self.assertRaises(OSError):s.run('fishing_claim',{})
            parameters=deepcopy(DAILY_DEFAULTS);parameters['steps']=['fishing_claim']
            cp=build_daily_plan(parameters);cp['_checkpoint_path']=str(original/'daily-checkpoint.private.json')
            cp['steps'][0].update(status='uncertain',ledger_start=0);_save(cp)
            case=dict(name='daily_run',evidence=str(original),parameters=parameters)
            self.assertEqual(recovery_descriptor(case,READ_ONLY)['action'],'events_check')
            before={p.name:p.read_bytes() for p in original.iterdir()}
            current=self.service(self.post(),recovery)
            result=reconcile_received(current.api,case,self.catalog,READ_ONLY)
            self.assertTrue(result['resolved']);self.assertEqual(result['mutation_requests_sent'],0)
            self.assertEqual(before,{p.name:p.read_bytes() for p in original.iterdir()})
            resolve_daily_step(original,evidence=recovery,outcome='completed',result=result)
            resolved=load_daily_checkpoint(original)
            self.assertEqual(resolved['steps'][0]['status'],'completed')
            self.assertTrue(all(p.lstrip('/') in READ_ONLY for p,_ in self.client.calls))
    def test_lost_receipt_cannot_be_cleared_by_unchanged_time_or_missing_fish(self):
        for kind in ('time','inventory'):
            with self.subTest(kind=kind),tempfile.TemporaryDirectory() as temp:
                directory=Path(temp)
                s=self.service(self.prefix()+[('FishingTrapCumulativeReward',OSError('offline'))],directory)
                with self.assertRaises(OSError):s.run('fishing_claim',{})
                post=self.post()
                if kind=='time':post[0][1].trap_reward_receipt_time=1000
                else:post[2][1].ClearField('fish_info')
                current=self.service(post)
                with self.assertRaises(RecoveryCondition):
                    reconcile_received(current.api,dict(name='fishing_claim',parameters={},evidence=temp),self.catalog,READ_ONLY)
                self.assertEqual(len(self.client.calls),4)
    def test_lost_auto_sale_receipt_uses_advanced_time_and_preserved_inventory_without_inventing_coins(self):
        with tempfile.TemporaryDirectory() as temp:
            directory=Path(temp)
            s=self.service(self.prefix()+[('FishingTrapCumulativeReward',OSError('offline'))],directory)
            with self.assertRaises(OSError):s.run('fishing_claim',dict(auto_sell=True))
            current=self.service(self.sale_post())
            result=reconcile_received(current.api,dict(name='fishing_claim',parameters=dict(auto_sell=True),evidence=temp),self.catalog,READ_ONLY)
            self.assertTrue(result['resolved']);self.assertEqual(result['mutation_requests_sent'],0)
            self.assertNotIn('fishing_coin',result['result'])
    def test_daily_run_honors_explicit_sale_setting_at_final_collection_step(self):
        with tempfile.TemporaryDirectory() as temp:
            prefix=self.prefix();s=self.service(prefix+[self.sale_receipt()]+self.sale_post(),Path(temp))
            s.panel=lambda feature:dict(checklist={})
            p=deepcopy(DAILY_DEFAULTS);p.update(steps=['fishing_claim'],fishing_auto_sell=True)
            s.run('daily_run',p)
            self.assertEqual(s.daily_checkpoint['steps'][0]['status'],'completed')
            self.assertTrue(next(r for path,r in self.client.calls if path=='/FishingTrapCumulativeReward').is_auto_sell_enabled)
    def test_daily_default_and_migrated_settings_include_fishing_at_final_claim_phase(self):
        self.assertIn('fishing_claim',DAILY_DEFAULTS['steps'])
        plan=build_daily_plan(DAILY_DEFAULTS);step=next(s for s in plan['steps'] if s['name']=='fishing_claim')
        for activity in ('daily_hunt','arena','daily_event_mini'):self.assertIn(activity,step['after'])
        old=deepcopy(DAILY_DEFAULTS);old['steps'].remove('fishing_claim')
        migrated=settings(dict(routine_steps=[],daily=old,daily_events_version=1))
        self.assertIn('fishing_claim',migrated['daily']['steps'])
        migrated['daily']['steps'].remove('fishing_claim')
        self.assertNotIn('fishing_claim',settings(migrated)['daily']['steps'])
    def test_old_schema3_checkpoint_hashes_remain_compatible(self):
        parameters=deepcopy(DAILY_DEFAULTS);parameters['steps'].remove('fishing_claim')
        parameters.pop('fishing_auto_sell')
        plan=build_daily_plan(parameters,schema=3,account='offline-fishing-test',data_version='test-data')
        validated=validate_daily_resume(plan,parameters,account='offline-fishing-test',data_version='test-data')
        self.assertEqual(plan['graph_hash'],validated['graph_hash'])
        self.assertNotIn('fishing_claim',[s['name'] for s in validated['steps']])


if __name__=='__main__':unittest.main()
