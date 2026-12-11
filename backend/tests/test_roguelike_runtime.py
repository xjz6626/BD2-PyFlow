"""Pure current-run RogueLike identities; never contacts a game server."""
import base64
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from battle_engine.roguelike import RoguePlan, runtime_input
from battle_engine.permanent import FieldPlan
from game_workflows import WorkflowPrecondition


def physical_deck(package='Proto.Design.pack3003', ident=9000001):
    file=descriptor_pb2.FileDescriptorProto(name=package+'.proto',package=package,syntax='proto3')
    message=file.message_type.add(name='BattleDeckTable')
    message.field.add(name='id',number=1,label=1,type=5)
    pool=descriptor_pool.DescriptorPool();pool.Add(file)
    return message_factory.GetMessageClass(pool.FindMessageTypeByName(package+'.BattleDeckTable'))(id=ident)


class RogueLikeRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.plan=RoguePlan(21,9000001,stage_index=7)
        self.deck=physical_deck()
        self.info=pb.EvilCastleRogueLikeInfoResponse(level=3,battle_level=2,
            state_info=dict(floor=7,room=1,state=3),rogue_like_gold=123,
            char_info=[dict(inven_index=11,id=101,use_costume=21)],
            costume_info=[dict(inven_index=21,id=1001)],
            deck_info=[dict(char_inven_index=11,position=0,sequence=1)],
            relic_info=[dict(inven_index=31,id=1)],growth_info=[dict(type=1,level=1)])
        class Tables:
            def rows(self,name):return {}
            def get(self,name,key):
                return (NS(useUniqueCharId=1)if name=='CostumeTable'else
                        NS(uniqueCharId=1)if name=='CharTable'else pb.BattleEnterResponse(battle_deck=key))
        self.tables=Tables()
        self.messages=dict(
            CharInfo=pb.CharInfoResponse(char_info=[dict(inven_index=101,id=101,use_costume=201)]),
            CostumeInfo=pb.CostumeInfoResponse(costume_info=[
                dict(inven_index=201,id=1001,level=5,potential_id=[1,2]),
                dict(inven_index=202,id=1002,potential_id=[3])]),
            EquipInfo=pb.EquipInfoResponse(equip_info=[dict(inven_index=301,use_char=101)]),
            CharAwakeInfo=pb.CharAwakeInfoResponse(char_awake_info=[dict(unique_char_id=1,imprint_slot_1_level=5)]))

    def test_pending_lobby_enter_preserves_normal21_or_crystal27(self):
        for mode in (21,27):
            plan=RoguePlan(mode,9007600,stage_index=30)
            self.assertEqual(plan.enter_parameters(),dict(battle_mode=mode,battle_deck=9007600,group_id=0,monster_id=0))

    def test_pending_state_and_network_local_modes_cannot_cross(self):
        for mode,state in ((21,3),(27,9)):
            self.info.state_info.state=state
            plan=RoguePlan(mode,self.plan.battle_deck,stage_index=7)
            self.assertEqual(runtime_input(self.tables,plan,self.deck,self.info,self.messages)['runtime']['mode'],mode)
            self.info.state_info.state=9 if state==3 else 3
            with self.assertRaisesRegex(ValueError,'Lobby'):runtime_input(self.tables,plan,self.deck,self.info,self.messages)
        self.info.state_info.state=0
        with self.assertRaisesRegex(ValueError,'Lobby'):runtime_input(self.tables,self.plan,self.deck,self.info,self.messages)

    def test_original_floor_is_independent_of_room_deck_and_difficulty(self):
        value=runtime_input(self.tables,self.plan,self.deck,self.info,self.messages)
        self.assertEqual(value['runtime']['battle_index'],7)
        self.assertEqual(value['cases'][0]['level'],3)
        saved=pb.EvilCastleRogueLikeInfoResponse.FromString(base64.b64decode(value['runtime']['roguelike']['pb']))
        self.assertEqual((saved.state_info.floor,saved.level,saved.battle_level),(7,3,2))
        self.assertEqual((saved.rogue_like_gold,len(saved.relic_info),len(saved.growth_info)),(123,1,1))

    def test_ordinary_caches_preserve_connection_nodes_and_awakening(self):
        value=runtime_input(self.tables,self.plan,self.deck,self.info,self.messages)
        roster=pb.CharInfoResponse.FromString(base64.b64decode(value['party']['raw_messages']['CharInfo']['pb']))
        self.assertEqual([(r.inven_index,r.id)for r in roster.char_info],[(101,101)])
        for name,expected in self.messages.items():
            with self.subTest(name=name):
                saved=getattr(pb,name+'Response').FromString(base64.b64decode(value['party']['raw_messages'][name]['pb']))
                self.assertEqual(saved,expected)
        saved_run=pb.EvilCastleRogueLikeInfoResponse.FromString(base64.b64decode(value['runtime']['roguelike']['pb']))
        self.assertEqual(saved_run,self.info)
        self.assertEqual(saved_run.char_info[0].inven_index,11)
        self.assertEqual(saved_run.costume_info[0].inven_index,21)
        self.assertEqual(saved_run.costume_info[0].level,0)
        team=pb.MonsterHuntDeckDBInfo.FromString(base64.b64decode(value['runtime']['teams'][0]['pb']))
        self.assertEqual(list(team.deck_info),list(self.info.deck_info))
        self.assertEqual(value['party']['buffs'],[])

    def test_missing_or_wrong_ordinary_messages_cannot_fall_back_to_run(self):
        for name in self.messages:
            for operation in('missing','wrong_type'):
                messages=dict(self.messages)
                if operation=='missing':messages.pop(name)
                else:messages[name]=pb.EvilCastleRogueLikeInfoResponse()
                with self.subTest(name=name,operation=operation),self.assertRaisesRegex(ValueError,'ordinary'):
                    runtime_input(self.tables,self.plan,self.deck,self.info,messages)

    def test_live_workflow_reads_ordinary_caches_before_building_worker_input(self):
        from assistant_permanent_combat import run_roguelike_battle
        self.info.floor_info.add(number=7,room_info=[dict(number=1,group_id=8,id=9)])
        service=Mock()
        service.tables.get.return_value=NS(battleDeckId=self.plan.battle_deck)
        reads=[]
        def read(name):
            reads.append(name)
            return self.info if name=='EvilCastleRogueLikeInfo'else self.messages[name]
        service.read.side_effect=read
        class InputCaptured(RuntimeError):pass
        with patch('assistant_permanent_combat.initialize_battle_charge_costs',return_value=pb.ChargeCostInfoResponse()), \
             patch('assistant_permanent_combat._field_pack_context',return_value={}), \
             patch('routine_design.PackDesign')as design, \
             patch('battle_engine.roguelike.runtime_input',side_effect=InputCaptured)as build, \
             patch('battle_engine.roguelike.NativeRogueDriver')as driver:
            design.return_value.rows.return_value={self.plan.battle_deck:self.deck}
            with self.assertRaises(InputCaptured):run_roguelike_battle(service,{})
        self.assertEqual(reads,['EvilCastleRogueLikeInfo','CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo'])
        args=build.call_args.args
        self.assertIs(args[3],self.info)
        self.assertEqual(args[4],self.messages)
        driver.assert_not_called()
        service.mutation.assert_not_called()

    def test_missing_or_stale_floor_is_rejected_before_any_worker(self):
        for floor in (0,8):
            self.info.state_info.floor=floor
            with self.assertRaises(ValueError):runtime_input(self.tables,self.plan,self.deck,self.info,self.messages)
        with self.assertRaises(ValueError):RoguePlan(21,9000001)

    def test_other_pack_or_wrong_room_deck_is_never_a_fallback(self):
        for deck in (physical_deck('Proto.Design.pack1'),physical_deck(ident=9000002)):
            with self.assertRaises(ValueError):runtime_input(self.tables,self.plan,deck,self.info,self.messages)

    def test_missing_or_unowned_temporary_costume_is_rejected(self):
        self.info.char_info[0].use_costume=99
        with self.assertRaises(WorkflowPrecondition):runtime_input(self.tables,self.plan,self.deck,self.info,self.messages)

    def test_last_grid_cell_is_legal_and_out_of_grid_is_rejected(self):
        self.info.deck_info[0].position=11
        self.assertEqual(runtime_input(self.tables,self.plan,self.deck,self.info,self.messages)['runtime']['mode'],21)
        self.info.deck_info[0].position=12
        with self.assertRaisesRegex(WorkflowPrecondition,'0–11'):
            runtime_input(self.tables,self.plan,self.deck,self.info,self.messages)

    def test_runtime_requires_the_original_one_based_sequence(self):
        for sequence in (0,-1,2):
            self.info.deck_info[0].sequence=sequence
            with self.subTest(sequence=sequence),self.assertRaisesRegex(WorkflowPrecondition,'出手顺序'):
                runtime_input(self.tables,self.plan,self.deck,self.info,self.messages)

    def test_ordinary_field_and_tower_modes_keep_their_enter_modes(self):
        for mode in (4,7,16,19,20):
            plan=FieldPlan(mode,206,1,0,0,7)if mode in(16,19,20)else FieldPlan(mode,206,1,13,206)
            self.assertEqual(plan.enter_parameters()['battle_mode'],mode)
        for mode in (21,27):
            with self.assertRaises(ValueError):FieldPlan(mode,206,3003,0,0)


@unittest.skipUnless(shutil.which('pwsh'),'PowerShell 7 is required by the original native host')
class RogueLikeCandidateSkillTests(unittest.TestCase):
    def run_host_guard(self,*,run_rate=1.0,include_run_design=True):
        source=(Path(__file__).resolve().parents[2]/'tools/native_roguelike_rounds.ps1').read_text('utf-8-sig')
        function=source.split('function Assert-CandidateSkills{',1)[1].split('function Snapshot(',1)[0]
        rows=[dict(row=dict(Id=i,SkillGroupId=i))for i in(2001,3001,9999)]
        if include_run_design:rows.append(dict(row=dict(Id=1001,SkillGroupId=1001)))
        data=dict(inputData=dict(runtime=dict(roguelike=dict(CostumeInfo=[dict(Id=1001)]))),
            raw=dict(CostumeInfo=dict(CostumeInfo=[dict(Id=9999)])),
            selected=dict(deck=dict(CostumeId=[2001],CostumeId2=[0],CharId=[20100])),
            hostData=dict(nativeRows=dict(CostumeTable=rows,
                CharTable=[dict(row=dict(Id=20100,DefaultCostumeId=3001))],
                SkillTable=[dict(row=dict(GroupId=i,SkillUseRate=(run_rate if i==1001 else .5 if i==9999 else 1.0)))
                            for i in(1001,2001,3001,9999)])))
        payload=base64.b64encode(json.dumps(data).encode('utf8')).decode('ascii')
        script=("$ErrorActionPreference='Stop'\nfunction Parse-NativeRow($value){return $value}\n"
                +"function Assert-CandidateSkills{"+function+"\n"
                +"$fixture=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('"+payload+"'))|ConvertFrom-Json\n"
                +"$inputData=$fixture.inputData;$raw=$fixture.raw;$selected=$fixture.selected;$hostData=$fixture.hostData\n"
                +"$selected.deck.CharId=[Collections.Generic.List[int]]::new();$selected.deck.CharId.Add(20100)\n"
                +"try{[Console]::WriteLine((Assert-CandidateSkills));exit 0}catch{[Console]::Error.WriteLine($_.Exception.Message);exit 17}")
        encoded=base64.b64encode(script.encode('utf-16-le')).decode('ascii')
        return subprocess.run([shutil.which('pwsh'),'-NoProfile','-NonInteractive','-EncodedCommand',encoded],
            text=True,capture_output=True,encoding='utf8',timeout=30)

    def test_unowned_run_and_enemy_candidates_are_checked_without_global_outfits(self):
        result=self.run_host_guard()
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout.strip(),'3')

    def test_unguaranteed_unowned_run_skill_is_rejected(self):
        result=self.run_host_guard(run_rate=.5)
        self.assertEqual(result.returncode,17)
        self.assertIn('Non-guaranteed Unity auto-skill RNG',result.stderr)

    def test_unowned_run_missing_design_cannot_be_ignored(self):
        result=self.run_host_guard(include_run_design=False)
        self.assertEqual(result.returncode,17)
        self.assertIn('Missing current candidate costume design',result.stderr)


if __name__=='__main__':unittest.main()
