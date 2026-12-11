"""Id-only board quest IO keeps authored pack ownership and raw recovery."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_exploration import (JOURNAL,_current,_enc,_verify,quest_options,run_exploration,
    reconcile_exploration,resume_quest)
from exploration_rules import World,ready,quest_pack_id,UnsupportedExploration
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure
from test_exploration_workflow import Service
from test_exploration_manual import parameters
import test_exploration_battle as battle_fixture


class OmittedPackMixin:
    def record(self,name,params,response):
        wire=deepcopy(response)
        field=wire.DESCRIPTOR.fields_by_name.get('quest_info')
        if field is not None:
            quests=wire.quest_info if field.is_repeated else[wire.quest_info]if wire.HasField('quest_info')else[]
            for quest in quests:quest.ClearField('pack_id')
        return super().record(name,params,wire)

    def mutation(self,name,**params):
        result=super().mutation(name,**params)
        for quest in self.quests.quest_info:quest.ClearField('pack_id')
        return result


class IdOnlyService(OmittedPackMixin,Service):pass
class IdOnlyHuntService(OmittedPackMixin,battle_fixture.HuntService):pass


class ExplorationWirePackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()

    def setUp(self):
        guard=patch('socket.socket',side_effect=AssertionError('Wire-pack tests cannot access the game'))
        guard.start();self.addCleanup(guard.stop)

    def test_only_exact_type2_design_can_supply_an_omitted_pack_without_changing_message(self):
        row=self.catalog.tables.rows('TodayQuestTable')[100041]
        for wire_pack in(0,row.packId):
            quest=pb.QuestDBInfo(id=row.id,pack_id=wire_pack,value=row.conditionCount)
            raw=quest.SerializeToString();self.assertEqual(quest_pack_id(quest,row,row.packId),row.packId)
            self.assertEqual(quest.SerializeToString(),raw)
        for change in('wire_pack','table_pack','unknown_id','wrong_type','missing_row'):
            quest=pb.QuestDBInfo(id=row.id);source=deepcopy(row);expected=row.packId
            if change=='wire_pack':quest.pack_id=row.packId+1
            elif change=='table_pack':source.packId+=1
            elif change=='unknown_id':quest.id=999999999
            elif change=='wrong_type':source.type=0
            else:source=None
            with self.subTest(change=change),self.assertRaises(UnsupportedExploration):quest_pack_id(quest,source,expected)
        board=pb.TodayQuestInfoResponse(quest_info=[dict(id=row.id),dict(id=row.id)])
        with self.assertRaisesRegex(ValueError,'重复'):_current(board,row.id)

    def test_id_only_accept_update_and_next_stages_send_the_authored_pack_for_complete_chain(self):
        with tempfile.TemporaryDirectory()as temp:
            service=IdOnlyService(self.catalog,Path(temp)/'original');params=parameters(service)
            result=run_exploration(service,params);self.assertFalse(result['incomplete'])
            self.assertEqual([p['quest_id']for n,p in service.calls if n=='QuestAccept'],[100001])
            self.assertEqual([p['quest_id']for n,p in service.calls if n=='QuestClear'],[100001,100002,100003,100004])
            self.assertTrue(all(p['pack_id']==1 for n,p in service.calls if n in('QuestAccept','QuestUpdate','QuestClear')))
            journal=json.loads((service.api.client.directory/JOURNAL).read_text('utf8'))
            for action in journal['actions']:
                if 'quest'in action['context']:
                    self.assertEqual(pb.QuestDBInfo.FromString(__import__('base64').b64decode(action['context']['quest'])).pack_id,0)

    def test_received_id_only_accept_recovers_readonly_and_resume_never_accepts_again(self):
        with tempfile.TemporaryDirectory()as temp:
            base=Path(temp);source=IdOnlyService(self.catalog,base/'original');params=parameters(source)
            source.fail_route='QuestAccept'
            with self.assertRaises(WorkflowFailure):run_exploration(source,params)
            source.fail_after=None;original={p.name:p.read_bytes()for p in source.api.client.directory.iterdir()if p.is_file()}
            current=IdOnlyService(self.catalog,base/'recovery')
            for name in('position','quests','missions','packs','objects'):setattr(current,name,deepcopy(getattr(source,name)))
            case=dict(name='exploration_quest',evidence=str(source.api.client.directory),parameters=params,**source.api.client.state_context)
            checked=reconcile_exploration(current,case)
            self.assertTrue(checked['resolved']);self.assertTrue(checked['incomplete']);self.assertEqual(current.writes,0)
            result=resume_quest(current,case);self.assertTrue(result['resumed']);self.assertFalse(result['incomplete'])
            self.assertFalse(any(n=='QuestAccept'for n,_ in current.calls))
            self.assertEqual(original,{p.name:p.read_bytes()for p in source.api.client.directory.iterdir()if p.is_file()})

    def test_explicit_wrong_post_or_receipt_pack_is_still_rejected(self):
        for change in('post','receipt','duplicate','unknown'):
            with self.subTest(change=change),tempfile.TemporaryDirectory()as temp:
                service=Service(self.catalog,Path(temp));row=self.catalog.tables.rows('TodayQuestTable')[100041]
                service.quests.quest_info.add(id=row.id)
                response=pb.QuestAcceptResponse(quest_info=dict(id=row.id))
                if change=='post':service.quests.quest_info[0].pack_id=2
                elif change=='receipt':response.quest_info.pack_id=2
                elif change=='duplicate':service.quests.quest_info.add(id=row.id)
                else:service.quests.quest_info[0].id=999999999
                record=dict(route='QuestAccept',parameters=dict(quest_id=row.id,pack_id=1),context={},response=_enc(response))
                with self.assertRaises((ValueError,WorkflowFailure)):_verify(service,dict(period=[100000,100000]),record)
                self.assertEqual(service.writes,0)


class ExplorationWirePackBattleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()
    battle=battle_fixture.ExplorationBattleTests.battle
    def test_id_only_real_source_hunt_and_report_finish_one_fixed_chain(self):
        with tempfile.TemporaryDirectory()as temp:
            service=IdOnlyHuntService(self.catalog,Path(temp)/'original');self.proofs={}
            with patch('socket.socket',side_effect=AssertionError('Offline only')),\
                 patch('assistant_permanent_combat.run_quest_battle',side_effect=self.battle),\
                 patch('assistant_permanent_recovery.field_terminal_proof',side_effect=lambda directory:self.proofs[str(Path(directory).resolve())]):
                result=run_exploration(service,parameters(service))
            self.assertFalse(result['incomplete']);self.assertEqual(service.battle_calls,1)
            self.assertEqual([p['quest_value']for n,p in service.calls if n=='QuestUpdate'and p['quest_id']==100042],[[1]])
            self.assertTrue(all(p['pack_id']==1 for n,p in service.calls if n in('QuestUpdate','QuestClear')))


if __name__=='__main__':unittest.main()
