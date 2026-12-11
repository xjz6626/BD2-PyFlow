"""Offline behavior tests for the human-facing assistant adapters. No sockets."""
from pathlib import Path
import json
import re
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from captured_api import CapturedAPI, ROUTES
from client_data import load_client_data
from game_catalog import NameCatalog, DATA
from game_workflows import WorkflowFailure
from assistant_service import (AssistantService, AssistantCondition, Stopped,
    normalize, feature_registry, settings, QUERY_ROUTES)
from webui import WebController, create_app


class Client:
    def __init__(self,responses):
        self.responses=iter(responses)
        self.calls=[]
        self.rows=[]
        self.last_result={}
    def send_request(self,path,request,response_type,**kwargs):
        self.calls.append((path,request,kwargs));self.rows.append({'path':path})
        value=next(self.responses)
        if isinstance(value,Exception):raise value
        return value
    def close(self):pass


@unittest.skipUnless((DATA/'current-design-protocol.pb').exists(),'Local current design snapshot required')
class AssistantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()

    def service(self,responses,**kwargs):
        self.client=Client(responses)
        return AssistantService(CapturedAPI(self.client),self.catalog,**kwargs)

    def gacha(self,used=0):
        data=load_client_data()
        group=next((int(k),v) for k,v in data['gacha_groups'].items()
            if data['gacha_products'].get(str(v['single_id']),{}).get('daily_free',0)>0
            and data['gacha_products'][str(v['single_id'])].get('ticket_ids'))
        info=pb.GachaInfoResponse(schedule_info=[pb.GachaScheduleDBInfo(id=group[0],start_date=1,end_date=9999999999999)],
            gacha_user_info=[pb.GachaUserDBInfo(group_id=group[0],one_free_pick_count=used)])
        product=data['gacha_products'][str(group[1]['single_id'])]
        return group,info,product

    def inventory(self):
        return [pb.ItemInfoResponse(item_info=[pb.ItemDBInfo(item_unique_id=9007199254740993,item_id=1000,type=8,item_count=3)]),
            pb.CharInfoResponse(char_info=[pb.CharDBInfo(inven_index=1,id=10)]),
            pb.CostumeInfoResponse(costume_info=[pb.CostumeDBInfo(inven_index=2,id=101)]),
            pb.EquipInfoResponse(equip_info=[pb.EquipDBInfo(inven_index=3,base_info=pb.EquipBaseInfo(id=101))])]

    def adventure_responses(self):
        return [pb.ChargeCostInfoResponse(),pb.HuntDispatchInfoResponse(),pb.HuntingGroundInfoListResponse(),
                pb.SkyWayInfoResponse(),pb.PackInfoResponse(),pb.SkyWayScheduleInfoResponse(),pb.ItemInfoResponse(),
                pb.ServerNowTimeResponse(server_time=1794787200000)]

    def test_every_registered_route_has_exactly_one_feature(self):
        routes=[n for f in feature_registry() for n in f['routes']]
        self.assertEqual(set(routes),set(ROUTES));self.assertEqual(len(routes),len(set(routes)))

    def test_all_panel_routes_are_explicitly_read_only(self):
        from webui import READ_ONLY
        self.assertTrue({n for names in QUERY_ROUTES.values() for n in names}<=READ_ONLY)

    def test_bounds_booleans_duplicate_selections_and_no_arbitrary_result(self):
        for n,v in [('arena',{'tickets':41}),('arena',{'tickets':1,'battle_result':1}),
            ('smelt',{'equipment':'1','attempts':101,'target_score':0}),
            ('equip_lock',{'equipment':1,'locked':1}),('dismantle',{'ids':[1,1]}),
            ('routine',{'steps':['mail','mail']}),('pull',{'group_id':1,'mode':'jewels'})]:
            with self.subTest(n=n),self.assertRaises(AssistantCondition):normalize(n,v)
        self.assertEqual(normalize('equip_use',{'character':'9007199254740993','ids':[0,0,0,0,0]})['character'],9007199254740993)

    def test_settings_cannot_store_credentials_or_auto_add_steps(self):
        with self.assertRaises(AssistantCondition):settings({'routine_steps':['mail'],'token':'hidden'})
        self.assertEqual(settings({'routine_steps':['mail']}),{'routine_steps':['mail']})

    def test_gacha_ticket_consumes_only_correct_type_unprotected_unexpired(self):
        group,info,product=self.gacha()
        ticket=product['ticket_ids'][0]
        inv=pb.ItemInfoResponse(item_info=[
            pb.ItemDBInfo(item_unique_id=1,type=19,item_id=ticket,item_count=100),
            pb.ItemDBInfo(item_unique_id=2,type=8,item_id=ticket,item_count=100,keep_flag=1),
            pb.ItemDBInfo(item_unique_id=3,type=8,item_id=ticket,item_count=100,expiry_time=1),
            pb.ItemDBInfo(item_unique_id=9007199254740993,type=8,item_id=ticket,item_count=2)])
        s=self.service([info,pb.ServerNowTimeResponse(server_time=1000),inv,pb.GachaBuyResponse(),info,inv])
        s.run('pull',{'group_id':group[0],'mode':'ticket1','ticket_id':ticket})
        req=self.client.calls[3][1]
        self.assertEqual(req.buy_type,1)
        self.assertEqual([(i.item_unique_id,i.item_count) for i in req.use_gacha_ticket_info],[(9007199254740993,1)])
        self.assertFalse(s.pending)

    def test_insufficient_tickets_never_fall_back_or_send(self):
        group,info,product=self.gacha();s=self.service([info,pb.ServerNowTimeResponse(server_time=1000),pb.ItemInfoResponse()])
        with self.assertRaises(AssistantCondition):s.run('pull',{'group_id':group[0],'mode':'ticket1','ticket_id':product['ticket_ids'][0]})
        self.assertEqual([p for p,_,_ in self.client.calls],['/GachaInfo','/ServerNowTime','/ItemInfo'])

    def test_free_exhausted_skips_without_buy(self):
        group,info,_=self.gacha(used=999)
        s=self.service([info,pb.ServerNowTimeResponse(server_time=1000)]);r=s.run('pull',{'group_id':group[0],'mode':'free'})
        self.assertTrue(r['skipped']);self.assertEqual(len(self.client.calls),2)

    def test_gacha_group_names_are_banner_names_not_product_button_text(self):
        group,info,_=self.gacha();s=self.service([])
        panel=s.pools(info,pb.ItemInfoResponse(),1000)
        self.assertEqual(panel[0]['name'],self.catalog.lookup('gacha_group',group[0])['display_name'])
        self.assertNotEqual(self.catalog.lookup('gacha_group',28)['name'],'抽1次')

    def test_ticket_kind_must_be_selected_in_preview(self):
        with self.assertRaises(AssistantCondition):normalize('pull',{'group_id':1,'mode':'ticket1'})
        self.assertEqual(normalize('pull',{'group_id':1,'mode':'ticket1','ticket_id':1000})['ticket_id'],1000)

    def test_durable_verification_failure_keeps_mutation_pending(self):
        group,info,_=self.gacha();s=self.service([info,pb.ServerNowTimeResponse(server_time=1000),pb.GachaBuyResponse(),info,pb.ItemInfoResponse()])
        def fail(_):raise OSError('receipt unavailable')
        self.client.record_verified=fail
        with self.assertRaises(OSError):s.run('pull',{'group_id':group[0],'mode':'free'})
        self.assertTrue(s.pending);self.assertEqual(s.completed,[])

    def test_mutation_timeout_never_retries_or_continues(self):
        group,info,_=self.gacha()
        s=self.service([info,pb.ServerNowTimeResponse(server_time=1000),None])
        with self.assertRaises(WorkflowFailure):s.run('pull',{'group_id':group[0],'mode':'free'})
        self.assertTrue(s.pending);self.assertEqual([p for p,_,_ in self.client.calls],['/GachaInfo','/ServerNowTime','/GachaBuy'])

    def test_ticket_response_followed_by_failed_query_is_pending(self):
        group,info,_=self.gacha();s=self.service([info,pb.ServerNowTimeResponse(server_time=1000),pb.GachaBuyResponse(),None])
        with self.assertRaises(WorkflowFailure):s.run('pull',{'group_id':group[0],'mode':'free'})
        self.assertTrue(s.pending)

    def test_panel_has_exact_inventory_strings_and_no_mutation(self):
        inv=self.inventory();s=self.service([inv[3],inv[1],inv[2],inv[0],
            pb.PresetInfoResponse(),pb.EquipPresetInfoResponse(),pb.PvpBattleDeckInfoResponse(),
            pb.ServerNowTimeResponse(server_time=1794787200000)])
        d=s.run('panel',{'feature':'equipment'})
        self.assertEqual(d['inventory']['items'][0]['item_unique_id'],'9007199254740993')
        self.assertEqual(len(d['recipes']),88);self.assertFalse(s.mutation_started)
        self.assertEqual([path for path,_,_ in self.client.calls],
            ['/EquipInfo','/CharInfo','/CostumeInfo','/ItemInfo','/PresetInfo','/EquipPresetInfo',
             '/PvpBattleDeckInfo','/ServerNowTime'])
        self.assertEqual(d['equipment_cleanup']['materials']['8:10'],'精炼粉末')
        self.assertEqual(d['crafting_options']['recipe_types'],['equipment','alchemy','alchemy_batch'])

    def test_potential_preconditions_are_lists_and_panel_is_json_serializable(self):
        inv=self.inventory()
        costume_id=next(iter(self.catalog.tables.rows('CostumeNodeTable').values())).groupId
        inv[2].costume_info[0].id=costume_id
        s=self.service([inv[1],inv[2],inv[0],pb.CharAwakeInfoResponse(),pb.CashShopInfoResponse(),
                        pb.CashShopPurchaseCountInfoResponse(),pb.ServerNowTimeResponse()])
        panel=s.panel('growth');json.dumps(panel)
        self.assertIsInstance(panel['potential']['2'][0]['prerequisite'],list)

    def test_adventure_lists_all_design_rows_without_claiming_unlocked(self):
        s=self.service(self.adventure_responses())
        d=s.run('panel',{'feature':'adventure'})
        self.assertEqual(len(d['hunts']),51)
        self.assertEqual({r['category'] for r in d['hunts']},{'狩猎','金币','经验','属性石'})
        self.assertTrue(all(not h['unlocked'] for h in d['hunts']))
        self.assertEqual({h['cost_type'] for h in d['hunts'] if h['category']=='属性石'},{32})

    def test_own_room_query_uses_current_owner_instead_of_zero(self):
        s=self.service([pb.FishingInfoResponse(),pb.FishingTrapInfoResponse(),pb.FishingItemInfoResponse(),
                        pb.ServerNowTimeResponse(server_time=1000),pb.MyRoomUserInfoResponse(),
                        pb.FishingShopBuyInfoResponse(),pb.LifeInfoResponse(),
                        pb.PackPreviewInfoResponse(),pb.PackPreviewInfoResponse()])
        self.client.owner_index='9007199254740993'
        s.panel('life')
        request=next(r for path,r,_ in self.client.calls if path=='/MyRoomUserInfo')
        self.assertEqual(request.target_owner_index,9007199254740993)
        self.assertTrue(request.all)

    def test_hunt_selected_composite_id_and_count_only(self):
        row=self.catalog.tables.rows('HuntDispatchTable')[(2,4)]
        costs=lambda n:pb.ChargeCostInfoResponse(cost_time_info=[pb.CostTimeDBInfo(cost_item_info=pb.ItemDBInfo(type=21,item_count=n))])
        s=self.service([costs(90),pb.HuntDispatchInfoResponse(),pb.PackInfoResponse(pack_info=[pb.PackDBInfo(id=row.packId,is_pack_complete=True)]),
            pb.SkyWayInfoResponse(sky_way_info=[pb.SkyWayDBInfo(group_id=row.typeGroupId,max_clear_level=2)]),pb.HuntingGroundInfoListResponse(),
            pb.ItemInfoResponse(),pb.ServerNowTimeResponse(server_time=1794787200000),pb.HuntDispatchResponse(),pb.HuntDispatchInfoResponse(),costs(72),pb.ItemInfoResponse()])
        r=s.run('hunt',{'group_id':2,'id':4,'count':3})
        req=self.client.calls[7][1]
        self.assertEqual((req.hunt_dispatch_group_id,req.hunt_dispatch_id,req.count),(2,4,3))
        self.assertEqual(r['requested_ap'],18)
        self.assertEqual(r['resource_changes'][0]['delta'],-18)

    def hunt_preflight(self,free=60,unlocked=True):
        row=self.catalog.tables.rows('HuntDispatchTable')[(2,21)]
        costs=pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=32,item_count=free))])
        return [costs,pb.HuntDispatchInfoResponse(),pb.PackInfoResponse(pack_info=[dict(id=row.packId,is_pack_complete=unlocked)]),
            pb.SkyWayInfoResponse(sky_way_info=[dict(group_id=row.typeGroupId,max_clear_level=2)]),pb.HuntingGroundInfoListResponse(),
            pb.ItemInfoResponse(),pb.ServerNowTimeResponse(server_time=1794787200000)]

    def test_torch_sweep_shortage_and_locked_dungeon_never_send_mutation(self):
        for free,unlocked in ((0,True),(60,False)):
            s=self.service(self.hunt_preflight(free,unlocked))
            with self.assertRaises(AssistantCondition):s.run('hunt',dict(group_id=2,id=21,count=1))
            self.assertFalse(any(path=='/HuntDispatch' for path,_,_ in self.client.calls))
            self.assertEqual(list(self.client.calls[0][1].element_type),[32])

    def test_hunt_business_rejection_only_clears_with_unchanged_post_state(self):
        before=self.hunt_preflight()
        for changed in (False,True):
            after_items=pb.ItemInfoResponse(item_info=[dict(type=8,item_id=115,item_count=1)]) if changed else before[5]
            s=self.service(before+[None,before[1],before[0],after_items])
            self.client.last_result=dict(http_status=200,error_type=-18)
            with self.assertRaises(WorkflowFailure) as e:s.run('hunt',dict(group_id=2,id=21,count=1))
            self.assertEqual(s.pending,changed)
            self.assertEqual(e.exception.reconciliation_required,changed)
            self.assertEqual(sum(path=='/HuntDispatch' for path,_,_ in self.client.calls),1)

    def test_event_groups_come_from_current_response_not_id_ranges(self):
        info=pb.EventMissionInfoResponse(event_mission_info=[pb.EventMissionDBInfo(event_id=6,group_id=201,id=2011,value=1)])
        schedule=pb.EventScheduleInfoResponse(event_schedule_info=[pb.EventScheduleDBInfo(event_type=4,event_id=6,is_active=True,start_date=1,end_date=9999999999999)])
        after=pb.EventMissionInfoResponse();after.CopyFrom(info);after.event_mission_info[0].is_complete=True
        s=self.service([info,schedule,pb.ServerNowTimeResponse(server_time=2),info,pb.MissionClearResponse(),after])
        s.run('events',{})
        req=self.client.calls[4][1]
        self.assertEqual((req.event_id,req.group_id,req.group_type),(6,201,2))

    def test_unknown_event_is_retained_exactly_but_never_claimed(self):
        info=pb.EventMissionInfoResponse(event_mission_info=[pb.EventMissionDBInfo(event_id=9007199254740993,group_id=201,id=2011,value=1)])
        s=self.service([info,pb.EventScheduleInfoResponse(),pb.ServerNowTimeResponse(server_time=2)])
        result=s.run('events',{})
        self.assertEqual(result['locked'][0]['event_id'],'9007199254740993')
        self.assertFalse(any(c[0]=='/MissionClear' for c in self.client.calls))

    def test_event_not_current_fails_before_send(self):
        s=self.service([pb.EventMissionInfoResponse()])
        with self.assertRaises(AssistantCondition):s.run('event',{'event_id':1,'group_id':1})
        self.assertEqual(len(self.client.calls),1)

    def test_no_totalwar_reward_is_a_valid_skip(self):
        s=self.service([pb.TotalWarRewardStateResponse()]);r=s.run('totalwar',{})
        self.assertTrue(r['skipped']);self.assertFalse(s.pending)

    def test_routine_stop_between_steps_retains_verified_results(self):
        stop=threading.Event();progress=[]
        def report(done,total,step,status):
            progress.append((done,total,step,status))
            if status=='completed':stop.set()
        s=self.service([pb.TotalWarRewardStateResponse()],progress=report,stopped=stop.is_set)
        with self.assertRaises(Stopped):s.run('routine',{'steps':['totalwar','attendance']})
        self.assertEqual(len(self.client.calls),1);self.assertEqual(progress[-1][-1],'completed')

    def test_locked_equipment_cannot_be_dismantled(self):
        inv=self.inventory();inv[3].equip_info[0].lock_flag=1;s=self.service(inv)
        with self.assertRaises(ValueError):s.run('dismantle',{'ids':[3]})
        self.assertNotIn('/EquipBreak',[p for p,_,_ in self.client.calls])

    def test_equipment_lock_exact_post_state(self):
        inv=self.inventory();after=pb.EquipInfoResponse(equip_info=[pb.EquipDBInfo(inven_index=3,lock_flag=1)])
        s=self.service(inv+[pb.EquipLockResponse(),after]);s.run('equip_lock',{'equipment':3,'locked':True})
        self.assertEqual(self.client.calls[4][1].lock_flag,1);self.assertFalse(s.pending)

    def test_wrong_character_costume_pair_never_activates_nodes(self):
        inv=self.inventory();inv[2].costume_info[0].id=1002;s=self.service(inv)
        with self.assertRaises(AssistantCondition):s.run('nodes',{'character':1,'costume':2,'ids':[1],'materials':{}})
        self.assertEqual(len(self.client.calls),4)

    def test_dispatch_requires_current_owned_talent(self):
        s=self.service([pb.CharInfoResponse(char_info=[pb.CharDBInfo(inven_index=1,id=10)])])
        with self.assertRaises(AssistantCondition):s.run('dispatch_start',{'character':1,'ids':[1]})
        self.assertEqual(len(self.client.calls),1)

    def test_owned_dispatch_talent_cannot_spend_against_stale_catalyst_wallet(self):
        row=next(r for r in self.catalog.tables.rows('CharTable').values()
                 if self.catalog.tables.rows('TalentTable').get(r.talentId) is not None
                 and self.catalog.tables.rows('TalentTable')[r.talentId].classType==18)
        chars=pb.CharInfoResponse(char_info=[dict(inven_index=1,id=row.id,talent_level=1)])
        talent=self.catalog.tables.rows('TalentTable')[row.talentId]
        skill=self.catalog.tables.rows('TalentSkillTable')[(talent.talentSkillGroupId,1)]
        ident=int(next(v for v in skill.valueList if v>0))
        s=self.service([chars,pb.DispatchInfoResponse(),pb.ServerNowTimeResponse(server_time=1794787200000)])
        with self.assertRaisesRegex(AssistantCondition,'催化剂余额'):
            s.run('dispatch_start',{'character':1,'ids':[ident]})
        self.assertEqual([p for p,_,_ in self.client.calls],['/CharInfo','/DispatchInfo','/ServerNowTime'])
        self.assertFalse(s.mutation_started)

    def test_cafeteria_below_client_minimum_skips_without_claim(self):
        s=self.service([pb.CafeteriaInfoResponse(cafeteria_info=dict(level=1,reward_receipt_time=1000)),
                        pb.ServerNowTimeResponse(server_time=1001),pb.CafeteriaRegularCostumeNoteInfoResponse()])
        result=s.run('cafeteria',{})
        self.assertTrue(result['skipped'])
        self.assertEqual([p for p,_,_ in self.client.calls],['/CafeteriaInfo','/ServerNowTime','/CafeteriaRegularCostumeNoteInfo'])
        self.assertFalse(s.mutation_started)

    def test_gacha_expiry_follows_current_server_clock(self):
        group,info,_=self.gacha();info.schedule_info[0].end_date=2000
        s=self.service([info,pb.ServerNowTimeResponse(server_time=3000)])
        with self.assertRaisesRegex(AssistantCondition,'开放时间'):
            s.run('pull',{'group_id':group[0],'mode':'free'})
        self.assertEqual([p for p,_,_ in self.client.calls],['/GachaInfo','/ServerNowTime'])
        self.assertFalse(s.mutation_started)

    def test_crafting_wrong_talent_never_spends_materials(self):
        s=self.service(self.inventory())
        with self.assertRaises(AssistantCondition):s.run('craft',{'character':1,'recipe_type':'equipment','recipe':1,'count':1})
        self.assertEqual(len(self.client.calls),4)

    def test_crafting_derives_exact_recipe_materials_from_owned_inventory(self):
        tables=self.catalog.tables
        row=next(iter(tables.rows('EquipmentMakingTable').values()))
        talents=tables.rows('TalentTable')
        char=next(c for c in tables.rows('CharTable').values() if c.talentId in talents and talents[c.talentId].classType==9)
        items=[pb.ItemDBInfo(item_unique_id=100+i,type=t,item_id=ident,item_count=n*3)
            for i,(t,ident,n) in enumerate(zip(row.materialItemType,row.materialItemId,row.materialItemCount))]
        inventory=[pb.ItemInfoResponse(item_info=items),pb.CharInfoResponse(char_info=[pb.CharDBInfo(inven_index=1,id=char.id,hp=100,talent_level=5)]),pb.CostumeInfoResponse(),pb.EquipInfoResponse()]
        s=self.service(inventory+[pb.ServerNowTimeResponse(server_time=1794787200000),pb.EquipMakingResponse(),pb.ItemInfoResponse(),pb.EquipInfoResponse()])
        s.run('craft',{'character':1,'recipe_type':'equipment','recipe':row.id,'count':2})
        req=self.client.calls[5][1]
        self.assertEqual(req.making_count,2)
        self.assertEqual([i.item_count for i in req.item_info],[n*2 for n in row.materialItemCount])


@unittest.skipUnless((DATA/'current-design-protocol.pb').exists(),'Local current design snapshot required')
class AssistantHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.sent=Client([])
        def connect(directory,**kwargs):
            directory.mkdir(parents=True);return CapturedAPI(self.sent),None
        self.c=WebController(self.catalog,connect,Path(self.temp.name))
        self.c.logged_in_at='test-session'
        self.app=create_app(self.c);self.http=self.app.test_client()
        self.headers={'Host':'127.0.0.1:8768'}
        html=self.http.get('/',headers=self.headers).text
        self.headers['X-BD2-CSRF']=re.search(r'name="bd2-csrf" content="([^"]+)"',html).group(1)
    def tearDown(self):self.c.close();self.temp.cleanup()
    def post(self,path,data):return self.http.post(path,json=data,headers=self.headers)
    def run_job(self,name,params):
        r=self.post('/api/prepare',dict(kind='workflow',name=name,parameters=params))
        self.assertEqual(r.status_code,200,r.text)
        r=self.post('/api/execute',{'intent':r.json['intent']});self.assertEqual(r.status_code,202,r.text)
        self.c.pool.submit(lambda:None).result(10)
        return list(self.c.jobs.values())[-1]
    def test_preview_settings_and_all_static_routes_do_not_connect(self):
        for name,params in [('routine',{'steps':['mail','daily']}),('arena',{'tickets':1}),('hunt',{'group_id':2,'id':4,'count':3})]:
            r=self.post('/api/prepare',dict(kind='workflow',name=name,parameters=params));self.assertEqual(r.status_code,200)
            self.assertEqual(r.json['network_requests_sent'],0)
        for path in ('/api/meta','/api/state','/static/assistant.js','/static/assistant.css'):
            with self.http.get(path,headers=self.headers) as response:self.assertEqual(response.status_code,200)
        self.assertEqual(self.post('/api/settings',{'routine_steps':['mail']}).status_code,200)
        self.assertEqual(len(self.sent.calls),0)
        self.assertEqual(self.c.preferences,{'routine_steps':['mail']})
    def test_panel_task_updates_cached_view(self):
        self.sent.responses=iter(AssistantTests.adventure_responses(self))
        j=self.run_job('panel',{'feature':'adventure'})
        self.assertEqual(j['state'],'succeeded');self.assertEqual(len(self.c.panels['adventure']['hunts']),51)
    def test_query_failure_before_mutation_does_not_lock(self):
        self.sent.responses=iter([None]);j=self.run_job('totalwar',{})
        self.assertEqual(j['state'],'failed');self.assertFalse(self.c.reconciliation_required)
    def test_gacha_history_is_readonly_and_preserves_duplicate_record_multiplicity(self):
        from assistant_gacha import gacha_details
        row=pb.GachaLogDBInfo(gacha_group_id=211,gacha_count=1,log_time=2000)
        old=pb.GachaLogResponse(gacha_log=[row,row])
        self.c.panels['gacha']={'history':gacha_details(self.catalog,[],old)}
        self.c.panels['gacha']['history']['statistics']=[dict(type=0,total=42)]
        self.sent.responses=iter([pb.GachaLogResponse(gacha_log=[row,row,row,pb.GachaLogDBInfo(gacha_group_id=211,gacha_count=10,log_time=1000)])])
        j=self.run_job('gacha_history',{'cursor':'2000'})
        self.assertEqual(j['state'],'succeeded');self.assertFalse(self.c.reconciliation_required)
        history=self.c.panels['gacha']['history']
        self.assertEqual(len(history['rows']),4);self.assertEqual(history['next_cursor'],'1000')
        self.assertTrue(history['has_more']);self.assertEqual([p for p,_,_ in self.sent.calls],['/GachaLog'])
        self.assertEqual(history['statistics'],[dict(type=0,total=42)])
        self.assertIsNone(self.c.pending_case)
    def test_empty_history_page_stops_pagination_without_mutation_lock(self):
        self.c.panels['gacha']={'history':{'rows':[]}}
        self.sent.responses=iter([pb.GachaLogResponse()])
        j=self.run_job('gacha_history',{'cursor':'1000'})
        self.assertEqual(j['state'],'succeeded');self.assertFalse(self.c.panels['gacha']['history']['has_more'])
        self.assertFalse(self.c.reconciliation_required)
    def test_pending_mutation_locks_even_if_last_query_succeeded(self):
        self.sent.responses=iter([pb.EventScheduleInfoResponse(),pb.ServerNowTimeResponse(server_time=1000),
            pb.AttendanceInfoResponse(),pb.EventRewardHistoryResponse(),None]);j=self.run_job('attendance',{})
        self.assertEqual(j['state'],'failed');self.assertTrue(self.c.reconciliation_required)
        self.assertEqual(len(self.sent.calls),5)
        self.assertEqual(self.sent.calls[-1][0],'/Attendance')
    def test_successful_mutation_invalidates_cached_feature_snapshots(self):
        self.c.panels['gacha']={'queried_at':'old'}
        self.sent.responses=iter([pb.TotalWarRewardStateResponse(is_obtainable_daily_reward=True),pb.TotalWarRewardResponse(),pb.TotalWarRewardStateResponse()])
        j=self.run_job('totalwar',{})
        self.assertEqual(j['state'],'succeeded');self.assertTrue(self.c.panels['gacha']['stale'])
    def test_config_and_stop_still_require_csrf(self):
        for path in ('/api/settings','/api/stop'):
            self.assertEqual(self.http.post(path,json={},headers={'Host':'127.0.0.1'}).status_code,403)


if __name__=='__main__':unittest.main()
