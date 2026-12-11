"""Boundaries between new workflows, current UI queries and daily scheduling."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_daily import _mutations,build_daily_plan
from assistant_service import AssistantService,DAILY_DEFAULTS,feature_registry,normalize
from game_catalog import NameCatalog
from game_workflows import material_selection
from webui import READ_ONLY


class TodoIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()

    def test_dispatch_panel_exposes_real_execution_capability_without_refreshing_login(self):
        calls=[]
        messages={'DispatchInfo':pb.DispatchInfoResponse(),'CharInfo':pb.CharInfoResponse(),
                  'ServerNowTime':pb.ServerNowTimeResponse(server_time=1000)}
        def read(name,**params):calls.append(name);return messages[name]
        client=SimpleNamespace(managed_refresh_wallet_available=True,rows=[])
        service=AssistantService(SimpleNamespace(client=client,call=read),self.catalog)
        panel=service.panel('dispatch')
        self.assertTrue(panel['manage_available'])
        self.assertEqual(calls,['DispatchInfo','CharInfo','ServerNowTime'])
        self.assertFalse(service.mutation_started)
        self.assertFalse(hasattr(client,'managed_refresh_wallet'))

    def test_daily_arcade_reads_are_never_counted_as_resource_mutations(self):
        names=['MiniGameHubInfo','MiniGameSichuanInfo','MiniGameSichuanUserRecordInfo','MissionInfo']
        self.assertEqual(_mutations([{'path':'/'+n}for n in names]),[])
        self.assertEqual([r['path']for r in _mutations([{'path':'/MiniGameSichuanStart'},
            {'path':'/MiniGameSichuanEnd'}])],['/MiniGameSichuanStart','/MiniGameSichuanEnd'])

    def test_exploration_queries_remain_reads_but_scene_updates_remain_mutations(self):
        names=['PackPreviewInfo','FieldObjectInfo','FieldTrapInfo','PackInGameInfo','MonsterInfo','WaypointInfo','FieldDeckInfo']
        self.assertEqual(_mutations([{'path':'/'+n}for n in names]),[])
        self.assertEqual(len(_mutations([{'path':'/SaveUserPosition'},{'path':'/FieldObjectPositionUpdate'},{'path':'/QuestUpdate'}])),3)

    def test_daily_arcade_is_scheduled_before_claims_and_preserves_existing_choice(self):
        params=deepcopy(DAILY_DEFAULTS);params['steps']=['weekly','daily_arcade','daily_arcade_menu']
        normalized=normalize('daily_run',params);plan=build_daily_plan(normalized)
        self.assertEqual([s['name']for s in plan['steps']],['daily_arcade_menu','daily_arcade','weekly'])
        self.assertIn('daily_arcade',plan['steps'][-1]['after'])

    def test_new_permanent_page_is_queryable_and_routes_are_not_duplicated(self):
        registry=feature_registry();page=next(f for f in registry if f['id']=='permanent')
        self.assertTrue(page['query']);self.assertIn('TotalWarDeckInfo',page['routes'])
        routes=[n for f in registry for n in f['routes']]
        self.assertEqual(len(routes),len(set(routes)))

    def test_permanent_matching_and_rewards_are_not_misclassified_as_queries(self):
        for n in ('TotalWarInfo','TotalWarDeckInfo','ColosseumDeckInfo','EvilCastleRogueLikeInfo'):
            self.assertIn(n,READ_ONLY)
        for n in ('ColosseumBattleMatching','EvilCastleRewardInfo','TotalWarBattleStart',
                  'TotalWarBattleEnd','FieldObjectResearch','FieldObjectPositionUpdate'):
            self.assertNotIn(n,READ_ONLY)

    def test_existing_material_workflows_accept_negative_permanent_expiry_without_rewriting_it(self):
        item=pb.ItemDBInfo(item_unique_id=9007199254740993,type=8,item_id=7,item_count=2,expiry_time=-32400000)
        snapshot=SimpleNamespace(items=pb.ItemInfoResponse(item_info=[item]))
        selected=material_selection(snapshot,{item.item_unique_id:1},now_ms=1000)
        self.assertEqual(selected[0].expiry_time,-32400000)
        self.assertEqual(snapshot.items.item_info[0].item_count,2)
        snapshot.items.item_info[0].expiry_time=999
        with self.assertRaises(ValueError):material_selection(snapshot,{item.item_unique_id:1},now_ms=1000)


if __name__=='__main__':unittest.main()
