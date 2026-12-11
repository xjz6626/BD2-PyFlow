"""Offline real-table/real-scene exploration and interrupted-send checks."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_exploration import run_exploration,reconcile_exploration,resolve_exploration_step,JOURNAL
from exploration_rules import World,ready,UnsupportedExploration,_range
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure
from routine_design import PackDesign,SceneCatalog


class Service:
    def __init__(self,catalog,directory,board=100001):
        self.catalog=catalog;self.tables=catalog.tables;self.calls=[];self.pending=False
        self.api=NS(client=NS(directory=Path(directory),rows=[],owner_index=1,
            state_context=dict(account='exploration-offline',data_version='current-offline')))
        self.api.client.directory.mkdir(parents=True,exist_ok=True)
        (self.api.client.directory/'ledger.private.json').write_text('[]',encoding='utf8')
        self.quests=pb.TodayQuestInfoResponse(today_end_time=50000,today_quest_id=[board])
        self.missions=pb.MissionInfoResponse(daily_mission_reset_time=100000,weekly_mission_reset_time=100000,
            mission_info=[dict(group_type=1,group_id=2,id=202)])
        row=self.tables.rows('TodayQuestTable')[board]
        self.packs=pb.PackInfoResponse(pack_info=[dict(id=row.packId,is_pack_complete=True,is_buy=True,active_time=1)])
        self.position=dict(MapId=next(r.id for r in self.tables.rows('MapTable').values()if r.packId==row.packId and r.mapType==0),
            PlayerPosition=dict(x=0.,y=0.,z=0.))
        self.objects=pb.FieldObjectInfoResponse();self.fail_after=None;self.fail_route=None;self.fail_quest_id=None;self.writes=0
    def stopped(self):return False
    def export(self,value):return None
    def verified(self,*args):self.pending=False;return args[1]
    def record(self,name,params,response):
        root=self.api.client.directory;prefix=str(len(self.api.client.rows))
        (root/(prefix+'.request.private.pb')).write_bytes(getattr(pb,name+'Request')(**params).SerializeToString())
        (root/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
        self.api.client.rows.append(dict(path='/'+name,prefix=prefix,status='returned',decoded=True,transport=dict(http_status=200,error_type=0)))
        (root/'ledger.private.json').write_text(json.dumps(self.api.client.rows),encoding='utf8')
        return response
    def read(self,name,**params):
        self.calls.append((name,deepcopy(params)))
        if self.fail_after is not None and self.writes>=self.fail_after:raise WorkflowFailure('offline injected postcheck')
        if name=='MissionInfo':response=deepcopy(self.missions)
        elif name=='TodayQuestInfo':response=deepcopy(self.quests)
        elif name=='PackInfo':response=deepcopy(self.packs)
        elif name=='PackInGameInfo':response=pb.PackInGameInfoResponse(position=json.dumps(self.position),quest_info=self.quests.quest_info,clear_quest_ids=self.quests.clear_quest_ids)
        elif name=='FieldObjectInfo':response=deepcopy(self.objects)
        elif name=='PackPreviewInfo':response=pb.PackPreviewInfoResponse(quest_info=self.quests.quest_info)
        elif name=='ServerNowTime':response=pb.ServerNowTimeResponse(server_time=10000)
        else:response=getattr(pb,name+'Response')()
        return self.record(name,params,response)
    def mutation(self,name,**params):
        self.calls.append((name,deepcopy(params)));self.pending=True;self.writes+=1
        if name=='SaveUserPosition':self.position=json.loads(params['pack_position']);response=pb.SaveUserPositionResponse()
        elif name=='QuestAccept':
            if params['quest_id']not in self.quests.today_quest_id:raise AssertionError('invented board quest')
            q=self.quests.quest_info.add(id=params['quest_id'],pack_id=params['pack_id']);response=pb.QuestAcceptResponse(quest_info=q)
        elif name=='QuestUpdate':
            q=next(q for q in self.quests.quest_info if q.id==params['quest_id']);row=self.tables.rows('TodayQuestTable')[q.id]
            if row.conditionType in(2,9,18):
                for value in params['quest_value']:
                    if value in q.object_id:raise AssertionError('duplicate local objective')
                    q.object_id.append(value)
            else:q.value=params['quest_value'][0]
            response=pb.QuestUpdateResponse(update_quest_id=q.id)
        elif name=='QuestClear':
            q=next(q for q in self.quests.quest_info if q.id==params['quest_id']);row=self.tables.rows('TodayQuestTable')[q.id]
            if not ready(q,row)or params['is_quick_play']:raise AssertionError('unearned clear')
            self.quests.clear_quest_ids.append(q.id);self.quests.quest_info.remove(q);response=pb.QuestClearResponse(clear_quest_id=q.id)
            if row.nextQuestId:self.quests.quest_info.add(id=row.nextQuestId,pack_id=row.packId)
            else:self.missions.mission_info[0].value+=1
        elif name=='FieldObjectPositionUpdate':
            found=next((r for r in self.objects.field_action_object_info if r.id==params['object_id']),None)
            if found is None:found=self.objects.field_action_object_info.add(id=params['object_id'])
            found.position.CopyFrom(pb.FieldObjectPositionDBInfo(**params['position']));response=pb.FieldObjectPositionUpdateResponse()
        else:raise AssertionError(name)
        result=self.record(name,params,response)
        if name==self.fail_route and(self.fail_quest_id is None or params.get('quest_id')==self.fail_quest_id):self.fail_after=self.writes
        return result


class ExplorationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog();cls.scenes=SceneCatalog(cls.catalog.tables)
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.s=Service(self.catalog,self.temp.name)
    def test_source_pack_identity_is_unique_for_all_21_exploration_packs(self):
        ids={q.packId for q in self.catalog.tables.rows('TodayQuestTable').values()}
        self.assertEqual(len(ids),21)
        for ident in ids:
            with self.subTest(pack=ident):self.assertTrue(PackDesign(self.catalog.tables,ident).path.is_file())
        self.assertEqual(PackDesign(self.catalog.tables,1001).path.name,'784498D9C08BE5A276F569306A8C4EF5FE97A08F.db')
        self.assertEqual(PackDesign(self.catalog.tables,1006).path.name,'40EB458074B44ADE9A8133123B95E8CBB8E6E255.db')
    def test_all_authored_nonbattle_stages_resolve_against_their_real_scene(self):
        worlds={};count=0
        for row in self.catalog.tables.rows('TodayQuestTable').values():
            if row.type!=2 or row.conditionType not in (2,9,18,19):continue
            with self.subTest(quest=row.id):
                if row.packId not in worlds:worlds[row.packId]=World(self.catalog.tables,row.packId,scenes=self.scenes)
                commands=worlds[row.packId].interactions(pb.QuestDBInfo(id=row.id,pack_id=row.packId),row)
                self.assertEqual(len(commands),row.conditionCount)
            count+=1
        self.assertEqual(count,372)
    def test_pack1006_object_chains_execute_with_the_corroborated_pack_database(self):
        for board,stages in ((1006021,4),(1006031,3),(1006041,3),(1006051,3)):
            with self.subTest(board=board):
                service=Service(self.catalog,Path(self.temp.name)/str(board),board=board)
                result=run_exploration(service)
                self.assertFalse(result['incomplete']);self.assertEqual(len(result['completed']),stages)
                self.assertFalse(service.pending)
                self.assertTrue(all(not p['is_quick_play']for n,p in service.calls if n=='QuestClear'))
    def test_server_object_list_is_readiness_not_only_numeric_value(self):
        row=self.catalog.tables.rows('TodayQuestTable')[100002]
        self.assertTrue(ready(pb.QuestDBInfo(id=row.id,pack_id=1,object_id=row.magicValue),row))
        self.assertFalse(ready(pb.QuestDBInfo(id=row.id,pack_id=1,object_id=[row.magicValue[0]]),row))
    def test_authored_noncontiguous_quest_ids_are_not_an_expanded_range(self):
        row=PackDesign(self.catalog.tables,3).rows('FieldQuestObjectTable')[10020104]
        self.assertEqual(list(row.questRange),[100201,100203]);self.assertEqual(row.rangeType,2)
        self.assertTrue(_range(row,100201));self.assertTrue(_range(row,100203));self.assertFalse(_range(row,100202))
    def test_visual_range_type_zero_still_accepts_its_exact_authored_quest(self):
        row=PackDesign(self.catalog.tables,1).rows('FieldQuestObjectTable')[221]
        self.assertEqual(row.rangeType,0);self.assertEqual(list(row.questRange),[22])
        self.assertTrue(_range(row,22));self.assertFalse(_range(row,23))
        copied=deepcopy(row);copied.ClearField('questRange')
        self.assertTrue(_range(copied,23));copied.questRange.append(0);self.assertTrue(_range(copied,23))
    def test_real_gate_warp_and_all_authored_dialogue_lines(self):
        world=World(self.catalog.tables,1,scenes=self.scenes)
        path=world.path(1,8,pb.PackDBInfo(id=1,is_pack_complete=True),pb.PackInGameInfoResponse())
        self.assertEqual((path[0]['gate'],path[0]['from_map'],path[0]['map_id']),(4,1,8))
        row=self.catalog.tables.rows('TodayQuestTable')[100001]
        command=world.interactions(pb.QuestDBInfo(id=row.id,pack_id=1),row)[0]
        self.assertEqual((command['object']['id'],command['dialogue_group'],len(command['transcript'])),(3,1000011,7))
        self.assertIn('风铃',command['transcript'][0]['text']);self.assertEqual(command['quest_value'],1)
    def test_board_to_dialogue_two_collections_and_final_dialogue_closes_weekly(self):
        result=run_exploration(self.s)
        self.assertFalse(result['incomplete']);self.assertEqual(len(result['completed']),4)
        writes=[(n,p)for n,p in self.s.calls if n in('QuestAccept','QuestUpdate','QuestClear')]
        self.assertEqual(sum(n=='QuestAccept'for n,_ in writes),1)
        self.assertEqual([p['quest_value']for n,p in writes if n=='QuestUpdate'],[[1],[10000202],[10000203],[10000101],[1]])
        self.assertEqual([p['quest_id']for n,p in writes if n=='QuestClear'],[100001,100002,100003,100004])
        self.assertTrue(all(not p['is_quick_play']for n,p in writes if n=='QuestClear'))
        self.assertFalse(self.s.pending)
    def test_carry_uses_actual_pickup_and_real_drop_wire(self):
        self.s=Service(self.catalog,Path(self.temp.name)/'carry',board=100011)
        result=run_exploration(self.s)
        self.assertFalse(result['incomplete'])
        drops=[p for n,p in self.s.calls if n=='FieldObjectPositionUpdate']
        self.assertEqual(len(drops),1);self.assertEqual((drops[0]['pack_id'],drops[0]['object_id'],drops[0]['group_id']),(1,6011,601))
        target=self.scenes.object(1,1,'quest',10001101)['position'];self.assertEqual(drops[0]['position'],dict(map_id=1,**target))
        j=json.loads((self.s.api.client.directory/JOURNAL).read_text('utf8'))
        update=next(a for a in j['actions']if a['route']=='QuestUpdate'and a['parameters']['quest_id']==100013)
        self.assertTrue(update['context']['interaction']['picked_up']);self.assertEqual(update['context']['interaction']['carry']['id'],6011)
    def test_quest_research_reports_the_actual_quest_object_without_spending_talent(self):
        self.s=Service(self.catalog,Path(self.temp.name)/'research',board=100321)
        result=run_exploration(self.s)
        self.assertFalse(result['incomplete'])
        update=next(p for n,p in self.s.calls if n=='QuestUpdate'and p['quest_id']==100322)
        self.assertEqual(update['quest_value'],[501]);self.assertNotIn('TalentSkillUse',[n for n,_ in self.s.calls])
    def test_completed_weekly_does_no_writes(self):
        self.s.missions.mission_info[0].value=1
        self.assertTrue(run_exploration(self.s)['skipped']);self.assertEqual(self.s.writes,0)
    def test_stale_magic_value_uses_exact_bound_real_scene_object_for_the_complete_chain(self):
        row=self.catalog.tables.rows('TodayQuestTable')[1005023]
        self.assertEqual(list(row.magicValue),[100502202])
        self.s=Service(self.catalog,Path(self.temp.name)/'pack1005',board=1005021)
        result=run_exploration(self.s)
        self.assertFalse(result['incomplete']);self.assertEqual(len(result['completed']),4)
        updates=[p for n,p in self.s.calls if n=='QuestUpdate']
        self.assertEqual([(p['quest_id'],p['quest_value'])for p in updates],
            [(1005021,[1]),(1005022,[100502201]),(1005023,[100502301]),(1005024,[1])])
        self.assertNotIn(100502202,[v for p in updates for v in p['quest_value']])
        drops=[p for n,p in self.s.calls if n=='FieldObjectPositionUpdate']
        target=self.scenes.object(1005,10051,'quest',100502301)
        self.assertEqual(drops,[dict(pack_id=1005,object_id=5101,group_id=502,
            position=dict(map_id=10051,**target['position']))])
        journal=json.loads((self.s.api.client.directory/JOURNAL).read_text('utf8'))
        pickup=next(a for a in journal['actions']if a['route']=='SaveUserPosition'
            and a['context'].get('interaction',{}).get('kind')=='pickup')
        self.assertEqual(pickup['context']['interaction']['object']['id'],5101)
        self.assertEqual(json.loads(pickup['parameters']['pack_position'])['PlayerPosition'],
            self.scenes.object(1005,10051,'action',5101)['position'])
        self.assertTrue(all(not p['is_quick_play']for n,p in self.s.calls if n=='QuestClear'))
        self.assertEqual(list(row.magicValue),[100502202]);self.assertFalse(self.s.pending)

    def test_quest_scene_selection_requires_exact_positive_binding_and_supported_interaction(self):
        world=World(self.catalog.tables,1005,scenes=self.scenes)
        row=deepcopy(self.catalog.tables.rows('TodayQuestTable')[1005023]);quest=pb.QuestDBInfo(id=row.id,pack_id=row.packId)
        # Even an otherwise correct MagicValue must not authorize a prop
        # without the source controller's explicit quest association.
        row.ClearField('magicValue');row.magicValue.append(100502301)
        original=world.design.rows;baseline=deepcopy(original('FieldQuestObjectTable'))
        for change in('empty','zero','different_quest','disabled','timeline','simple_talk'):
            with self.subTest(change=change):
                definitions=deepcopy(baseline);target=definitions[100502301]
                if change in('empty','zero','different_quest'):
                    target.ClearField('questRange')
                    if change!='empty':target.questRange.append(0 if change=='zero'else 1005022)
                elif change=='disabled':target.isDisableInteraction=1
                elif change=='timeline':target.questTimeline='unimplemented_scene'
                else:target.questSimpleTalkGroupId=100022
                with patch.object(world.design,'rows',side_effect=lambda name:definitions if name=='FieldQuestObjectTable'else original(name)):
                    with self.assertRaises(UnsupportedExploration):world.interactions(quest,row)

    def test_duplicate_actual_destination_is_not_arbitrarily_selected(self):
        scenes=SceneCatalog(self.catalog.tables);scenes.data=deepcopy(self.scenes.data)
        scene=scenes.data['scenes']['1005:10051']
        target=deepcopy(next(o for o in scene['objects']if o['kind']=='quest'and o['id']==100502301))
        target['scene_object_id']+=100000;scene['objects'].append(target)
        world=World(self.catalog.tables,1005,scenes=scenes);row=self.catalog.tables.rows('TodayQuestTable')[1005023]
        with self.assertRaisesRegex(UnsupportedExploration,'不唯一'):
            world.interactions(pb.QuestDBInfo(id=row.id,pack_id=row.packId),row)
    def test_received_object_update_recovery_reads_only_and_no_duplicate(self):
        self.s.fail_after=3
        with self.assertRaises(WorkflowFailure):run_exploration(self.s)
        self.s.fail_after=None
        b=Service(self.catalog,Path(self.temp.name)/'recovery');b.position=deepcopy(self.s.position);b.quests=deepcopy(self.s.quests);b.missions=deepcopy(self.s.missions)
        result=reconcile_exploration(b,dict(name='daily_explore',evidence=self.temp.name,account='exploration-offline',data_version='current-offline'))
        self.assertTrue(result['resolved']);self.assertTrue(result['incomplete']);self.assertEqual(b.writes,0)

    def interrupted(self,route,board=100001,quest_id=None):
        root=Path(self.temp.name)/route;source=Service(self.catalog,root,board=board);source.fail_route=route
        source.fail_quest_id=quest_id
        with self.assertRaises(WorkflowFailure):run_exploration(source)
        source.fail_after=None
        current=Service(self.catalog,root/'recovery',board=board)
        for name in('position','quests','missions','packs','objects'):setattr(current,name,deepcopy(getattr(source,name)))
        case=dict(name='daily_explore',evidence=str(root),account='exploration-offline',data_version='current-offline')
        return source,current,case

    def test_each_atomic_family_recovers_raw_receipt_and_fresh_poststate(self):
        for route in('QuestAccept','SaveUserPosition','QuestUpdate','QuestClear','FieldObjectPositionUpdate'):
            with self.subTest(route=route):
                source,current,case=self.interrupted(route,100011 if route=='FieldObjectPositionUpdate'else 100001)
                result=reconcile_exploration(current,case)
                self.assertTrue(result['resolved']);self.assertEqual(current.writes,0);self.assertFalse(current.pending)

    def test_actual_bound_carry_update_recovers_in_a_separate_directory_without_resending(self):
        source,current,case=self.interrupted('QuestUpdate',1005021,1005023)
        journal=json.loads((source.api.client.directory/JOURNAL).read_text('utf8'))
        self.assertEqual(journal['current']['parameters']['quest_value'],[100502301])
        result=reconcile_exploration(current,case)
        self.assertTrue(result['resolved']);self.assertTrue(result['incomplete'])
        self.assertEqual(current.writes,0);self.assertFalse(current.pending)

    def test_missing_magic_value_cannot_replace_actual_bound_carry_recovery_evidence(self):
        source,current,case=self.interrupted('QuestUpdate',1005021,1005023)
        path=source.api.client.directory/JOURNAL;journal=json.loads(path.read_text('utf8'))
        interaction=journal['current']['context']['interaction']
        interaction['object']['id']=100502202;interaction['quest_value']=100502202
        path.write_text(json.dumps(journal),encoding='utf8')
        with self.assertRaisesRegex(ValueError,'实际对象'):reconcile_exploration(current,case)
        self.assertEqual(current.writes,0)

    def checkpoint(self,source):
        from assistant_daily import _digest,_save
        root=source.api.client.directory;rows=source.api.client.rows
        j=json.loads((root/JOURNAL).read_text('utf8'));last=j['current']or j['actions'][-1]
        step=dict(name='daily_explore',status='uncertain',ledger_start=0,operation_start=last['ledger_start'],result=dict(error_type='offline_failure'))
        step['result_hash']=_digest(step['result']);step['proof']=dict(evidence=str(root),start=0,end=len(rows),ledger_hash=_digest(rows))
        cp=dict(schema=2,account='exploration-offline',data_version='current-offline',steps=[step],status='uncertain',
            budget=dict(free_rice_limit=0,free_rice_spent=0),_checkpoint_path=str(root/'daily-checkpoint.private.json'))
        _save(cp);return cp

    def test_daily_resolution_independently_replays_source_and_raw_protobuf(self):
        from assistant_daily import _step_proof
        source,current,case=self.interrupted('QuestUpdate');cp=self.checkpoint(source);case['name']='daily_run'
        result=reconcile_exploration(current,case)
        resolved=resolve_exploration_step(cp,evidence=current.api.client.directory,outcome='completed',result=result)
        self.assertTrue(resolved['incomplete']);self.assertEqual(cp['steps'][0]['status'],'partial');_step_proof(cp['steps'][0])

    def test_changed_source_event_or_original_request_cannot_resolve(self):
        source,current,case=self.interrupted('QuestUpdate')
        root=source.api.client.directory;path=root/JOURNAL;j=json.loads(path.read_text('utf8'))
        j['current']['context']['interaction']['transcript'][0]['text']='fabricated';path.write_text(json.dumps(j),encoding='utf8')
        with self.assertRaisesRegex(ValueError,'实际对象'):reconcile_exploration(current,case)

    def test_daily_completion_flag_cannot_replace_real_current_progress(self):
        from assistant_daily import DailyPlanError
        source,current,case=self.interrupted('QuestUpdate');cp=self.checkpoint(source);case['name']='daily_run'
        result=reconcile_exploration(current,case);result.update(incomplete=False,remaining=0)
        with self.assertRaises(DailyPlanError):resolve_exploration_step(cp,evidence=current.api.client.directory,outcome='completed',result=result)


if __name__=='__main__':unittest.main()
