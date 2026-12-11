"""Pure TotalWar identity/finality checks; no game IO or asset consumption."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from battle_engine.inputs import clone
from battle_engine.native_pve import encoded
from battle_engine.totalwar import NativeTotalWarDriver, verified_terminal, runtime_input,validate_deck_plan
from permanent_combat_rules import totalwar_roster_counts
from game_catalog import NameCatalog
from routine_design import PackDesign


class TotalWarNativeTests(unittest.TestCase):
    def setUp(self):
        self.start = pb.TotalWarBattleStartRequest(battle_index=1,
            red_char_info=[pb.BattleCharDBInfo(unique_index=1,id=96000,hp=1000000)],
            blue_char_info=[pb.BattleCharDBInfo(unique_index=2,inven_index=11,id=101,costume_inven_index=21,costume_id=1001,hp=100),
                            pb.BattleCharDBInfo(unique_index=3,inven_index=11,id=101,costume_inven_index=22,costume_id=1002,hp=100),
                            pb.BattleCharDBInfo(inven_index=12,id=102,costume_inven_index=23,costume_id=1003,total_war_play_type=1)])
        self.final = pb.BattleVerifyStateResponse(state=3,team_type=1,
            red_char_info=self.start.red_char_info,blue_char_info=self.start.blue_char_info[:2])
        self.total = pb.TotalWarDeckInfoResponse(deck_info=[
            pb.TotalWarDeckDBInfo(inven_index=r.costume_inven_index,char_inven_index=r.inven_index,play_type=r.total_war_play_type)
            for r in self.start.blue_char_info], contents_item_info=[
            pb.ContentsCharItemInfo(char_inven_index=11),pb.ContentsCharItemInfo(char_inven_index=12)])
        self.info = pb.TotalWarInfoResponse(engine_type=pb.BATTLE_ENGINE_V2)
        self.driver = NativeTotalWarDriver(dict(runtime=dict(totalwar_deck=encoded(self.total),totalwar_info=encoded(self.info))),'.')
        self.driver.action = dict(kind='ready',request=encoded(self.start))

    def test_same_character_multiple_costumes_and_cheer_are_preserved(self):
        request = self.driver.start_request()
        self.assertEqual(len(request.blue_char_info),3)
        self.assertTrue(verified_terminal(request,self.final))
    def test_pending_error_and_missing_states_are_not_terminal(self):
        for state in (0,1,4):
            self.final.state=state
            self.assertFalse(verified_terminal(self.start,self.final))
    def test_original_verified_state2_is_accepted(self):
        self.final.state=2
        self.assertTrue(verified_terminal(self.start,self.final))
    def test_wrong_winner_or_missing_roster_is_rejected(self):
        self.final.team_type=2;self.assertFalse(verified_terminal(self.start,self.final))
        self.final.team_type=1;del self.final.blue_char_info[:]
        self.assertFalse(verified_terminal(self.start,self.final))
    def test_character_or_costume_mismatch_is_rejected(self):
        self.final.blue_char_info[0].inven_index=999
        self.assertFalse(verified_terminal(self.start,self.final))
        self.final.blue_char_info[0].inven_index=11;self.final.blue_char_info[0].costume_id=999
        self.assertFalse(verified_terminal(self.start,self.final))
    def test_duplicate_unique_indexes_are_rejected(self):
        self.final.blue_char_info.append(self.final.blue_char_info[0])
        self.assertFalse(verified_terminal(self.start,self.final))
    def test_unknown_real_unit_is_rejected_but_summon_is_allowed(self):
        self.final.blue_char_info.append(pb.BattleCharDBInfo(unique_index=99,id=9))
        self.assertTrue(verified_terminal(self.start,self.final))
        self.final.blue_char_info[-1].inven_index=999
        self.assertFalse(verified_terminal(self.start,self.final))
    def test_changed_independent_equipment_is_rejected_before_send(self):
        self.total.contents_item_info[0].equip_info.append(pb.ContentsEquipDBInfo(equip_type=0,equip_inven_index=100))
        self.driver.data['runtime']['totalwar_deck']=encoded(self.total)
        with self.assertRaisesRegex(ValueError,'equipment'):self.driver.start_request()
    def test_changed_connection_or_cheer_type_is_rejected_before_send(self):
        self.total.contents_item_info[0].connect_potential_costume=1001
        self.driver.data['runtime']['totalwar_deck']=encoded(self.total)
        with self.assertRaisesRegex(ValueError,'potential'):self.driver.start_request()
        self.total.contents_item_info[0].connect_potential_costume=0;self.total.deck_info[-1].play_type=0
        self.driver.data['runtime']['totalwar_deck']=encoded(self.total)
        with self.assertRaisesRegex(ValueError,'type'):self.driver.start_request()
    def test_complete_runtime_uses_physical_pack_and_singleton_power_key(self):
        tables=NameCatalog().tables;deck=PackDesign(tables,3005).rows('BattleDeckTable')[1]
        messages={n:getattr(pb,n+'Response')()for n in ('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo')}
        value=runtime_input(tables,deck,messages,self.total,totalwar_info=self.info)
        self.assertEqual(value['runtime']['pack_id'],3005)
        self.assertEqual(value['cases'][0]['mode'],'TotalWar')
        self.assertEqual(value['tables']['BattlePowerTable'][0]['key'],[0])
        self.assertEqual(value['cases'][0]['deck']['type'],'Proto.Design.pack1.BattleDeckTable')
    def test_missing_current_owned_messages_are_not_filled_from_fixture(self):
        tables=NameCatalog().tables;deck=PackDesign(tables,3005).rows('BattleDeckTable')[1]
        with self.assertRaises(ValueError):runtime_input(tables,deck,{},self.total)
    def test_settlement_requires_real_accepted_start_and_verified_terminal(self):
        with self.assertRaises(ValueError):self.driver.settlement(self.final)
    def test_begin_requires_prepared_worker_and_actual_collection_response(self):
        with self.assertRaises(ValueError):self.driver.begin(pb.BattleEnterResponse(battle_deck=1))
        self.driver.action=dict(kind='prepared')
        with self.assertRaises(ValueError):self.driver.begin(pb.BattleEnterResponse(battle_deck=1,engine_type=1))
    def test_begin_rejects_unapplied_collection_buffs(self):
        self.driver.action=dict(kind='prepared')
        self.driver._write=lambda *a,**k:dict(kind='ready',mode=18,pack_id=3005,battle_deck=1,initialized=True,active=2,cheer=1,cheer_bonus=0,request=encoded(self.start),collection_buffs_applied=False,buff_count=0,engine_type=1)
        with self.assertRaisesRegex(RuntimeError,'buffs'):self.driver.begin(pb.AllCharRefreshResponse())
    def test_begin_binds_actual_collection_and_totalwar_info_engine(self):
        collection=pb.AllCharRefreshResponse(buff_stat_info=[dict(stat_type=1,stat_value=123)])
        ready=dict(kind='ready',mode=18,pack_id=3005,battle_deck=1,initialized=True,active=2,cheer=1,cheer_bonus=0,
            request=encoded(self.start),collection_buffs_applied=True,buff_count=1,engine_type=1,
            engine_source='TotalWarInfo',collection=encoded(collection))
        for tamper in ('engine','collection','source','count',None):
            with self.subTest(tamper=tamper):
                self.driver.action=dict(kind='prepared');value=dict(ready)
                if tamper=='engine':value['engine_type']=0
                elif tamper=='collection':value['collection']=encoded(pb.AllCharRefreshResponse())
                elif tamper=='source':value['engine_source']='BattleEnter'
                elif tamper=='count':value['buff_count']=0
                self.driver._write=lambda *a,**k:value
                if tamper:
                    with self.assertRaises(RuntimeError):self.driver.begin(collection)
                else:self.assertEqual(self.driver.begin(collection)['engine_type'],1)

    def deck_plan(self):
        desired=clone(self.total)
        desired.deck_info.add(inven_index=24,char_inven_index=13,play_type=1)
        desired.contents_item_info.add(char_inven_index=13,connect_potential_costume=1004,
            equip_info=[dict(equip_type=i)for i in range(5)])
        raw=dict(CharInfo=encoded(pb.CharInfoResponse(char_info=[dict(inven_index=13,connect_potential_costume=1004)])),
            CostumeInfo=encoded(pb.CostumeInfoResponse(costume_info=[dict(inven_index=i)for i in (21,22,23,24)])))
        data=dict(runtime=dict(totalwar_deck=encoded(self.total)),party=dict(raw_messages=raw))
        request=pb.TotalWarDeckSaveRequest(deck_info=desired.deck_info,contents_item_info=desired.contents_item_info)
        value=dict(kind='deck_plan',needed=True,source='TotalWarUI14425/1439D/1439E/143C5/143C3',
            saved=encoded(self.total),desired=encoded(desired),request=encoded(request))
        return data,value,desired,request

    def test_original_deck_plan_preserves_saved_and_adds_owned_cheer_with_default_contents(self):
        data,value,desired,request=self.deck_plan()
        result=validate_deck_plan(data,value)
        self.assertEqual(result['desired'],desired);self.assertEqual(result['request'],request)
        self.assertEqual(result['added_costumes'],1)
        stats=totalwar_roster_counts(self.total,pb.CostumeInfoResponse(costume_info=[dict(inven_index=i)for i in (21,22,23,24)]))
        self.assertEqual(stats,dict(saved_costumes=3,owned_costumes=4,active_costumes=2,saved_cheer_costumes=1,
            effective_cheer_costumes=2,missing_costumes=1,requires_sync=True))

    def test_deck_plan_rejects_missing_owned_changed_existing_or_active_new_costume(self):
        for tamper in ('missing','existing','active','contents','connection','sequence','needed'):
            with self.subTest(tamper=tamper):
                data,value,desired,request=self.deck_plan()
                if tamper=='missing':del desired.deck_info[-1]
                elif tamper=='existing':desired.deck_info[0].char_inven_index=99
                elif tamper=='active':desired.deck_info[-1].play_type=0
                elif tamper=='contents':desired.contents_item_info[0].connect_potential_costume=7
                elif tamper=='connection':desired.contents_item_info[-1].connect_potential_costume=7
                elif tamper=='sequence':request.seq=1
                elif tamper=='needed':value['needed']=False
                value['desired']=encoded(desired);value['request']=encoded(request)
                with self.assertRaises(ValueError):validate_deck_plan(data,value)

    def test_owned_costume_missing_from_start_is_rejected_before_send(self):
        data,_,_,_=self.deck_plan()
        self.driver.data['party']=data['party']
        with self.assertRaisesRegex(ValueError,'all currently owned'):self.driver.start_request()


if __name__=='__main__':unittest.main()
