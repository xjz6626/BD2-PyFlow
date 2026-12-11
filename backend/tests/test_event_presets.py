"""Synthetic elemental presets and real typed preparation journals; no network."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_event_presets import (BEATS, RECORD, VERIFIED, RECOVERY,
    EventPresetPrecondition, enemy_elements, preset_state, select_preset,
    matches, prepare_team, load_preparation, verified_preparation_range,
    preparation_only, reconcile_preparation, verify_preparation_recovery)
from assistant_recovery import RecoveryCondition, recovery_descriptor
from battle_engine.inputs import clone
from event_combat import CombatPlan, EVENT_MODE
from event_preset_power import preset_power
from game_workflows import WorkflowFailure, WorkflowPrecondition, require
from test_event_start_rejection import CONTEXT, record

READONLY = frozenset(('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo','PresetInfo','DeckInfo','BattleVerifyState'))


class Tables:
    def __init__(self):
        self.data = dict(CharTable={}, CostumeTable={}, CostumeNodeTable={},
            EquipmentTable={7:NS(slotType=0,privateUniqueCharId=0,growthGroupId=10,rankGroupId=10)},
            EquipmentGrowthTable={(10,2):NS(growthPoint=50)},
            EquipmentRankTable={(10,i):NS(growthPoint=[5,10,15]) for i in range(1,4)},
            BattlePowerTable={100:NS(levelValuePower=10,costumePower=250,costumeGradePower=150,
                potentialSkillNodePower=100,potentialConnectionNodePower=20,potentialPublicNodePower=10,
                awakePower=200,imprintGradePower=10)},
            PackEventBattleTable={(1,1):NS(battleDeckId=900)})
        for i in range(5):self.add_character(10+i,i)
        self.data['CharTable'][900]=NS(element=0)
        self.enemy=NS(charId=[900]*9)

    def add_character(self, ident, element):
        self.data['CharTable'][ident]=NS(uniqueCharId=1000+ident,element=element,type=0,usePackTemporary=0)
        self.data['CostumeTable'][1000+ident]=NS(useUniqueCharId=1000+ident)

    def rows(self,name):return self.data[name]
    def get(self,name,key):return deepcopy(self.data[name][key])
    def pack_row(self,name,key,*,pack_id):
        assert name=='BattleDeckTable' and key==900 and pack_id=='common'
        return self.enemy


def inventory():
    return dict(CharInfo=pb.CharInfoResponse(char_info=[dict(id=i,inven_index=100+i,level=10,use_costume=200+i) for i in range(10,15)]),
        CostumeInfo=pb.CostumeInfoResponse(costume_info=[dict(id=1000+i,inven_index=200+i,level=2,use_char=100+i) for i in range(10,15)]),
        EquipInfo=pb.EquipInfoResponse(equip_info=[dict(inven_index=700,use_char=114,base_info=dict(id=7,level=2,rank=[1,0,3]))]),
        CharAwakeInfo=pb.CharAwakeInfoResponse())


def preset(slot=4, ids=(12,), name='水队（名称故意不符）'):
    return pb.PresetDBInfo(slot=slot,preset_name=name,deck_info=[dict(
        team=0,deck_base_info=dict(char_inven_index=100+i,position=n*2,sequence=n+1),
        costume_inven_index=200+i,equip_info=[dict(equip_type=0,equip_inven_index=700 if n==0 else 0)])
        for n,i in enumerate(ids)])


def choose(t, presets, messages=None):
    m=messages or inventory()
    return select_preset(t,t.enemy,pb.PresetInfoResponse(preset_info=presets),m['CharInfo'],m['CostumeInfo'],m['EquipInfo'])


class SelectionTests(unittest.TestCase):
    def setUp(self):self.t=Tables();self.m=inventory()

    def test_all_five_counters_use_actual_character_not_preset_name(self):
        choices=[preset(i,(10+i,),'误导名称') for i in range(5)]
        for enemy in range(5):
            self.t.data['CharTable'][900].element=enemy
            with self.subTest(enemy=enemy):
                selected,state,summary=choose(self.t,choices)
                self.assertEqual(BEATS[next(iter(state['elements']))],enemy)
                self.assertEqual(summary['enemy_elements'][0]['id'],enemy)

    def test_zero_is_water_and_nonpositive_empty_enemy_slots_ignored(self):
        self.t.enemy.charId=[0,-1,900]
        self.assertEqual(enemy_elements(self.t,self.t.enemy),{0:1})

    def test_unknown_or_empty_enemy_never_selects(self):
        for value in ([],[900]):
            self.t.enemy.charId=value;self.t.data['CharTable'][900].element=99
            with self.assertRaises(EventPresetPrecondition):choose(self.t,[preset()])

    def test_no_net_advantage_is_an_authored_local_error(self):
        for choices in ([],[preset(0,(11,))],[preset(0,(12,11))]):
            with self.assertRaises(EventPresetPrecondition) as error:choose(self.t,choices)
            self.assertIn('未换队或入场',error.exception.public_message)

    def test_ratio_then_advantage_count_then_earlier_slot(self):
        self.assertEqual(choose(self.t,[preset(0,(12,13)),preset(4,(12,))])[0].slot,4)
        self.assertEqual(choose(self.t,[preset(4),preset(0)])[0].slot,0)
        self.t.add_character(20,2)
        m=inventory();m['CharInfo'].char_info.add(id=20,inven_index=120,level=10,use_costume=220)
        m['CostumeInfo'].costume_info.add(id=1020,inven_index=220)
        self.assertEqual(choose(self.t,[preset(0),preset(4,(12,20))],m)[0].slot,4)

    def test_mixed_enemy_uses_all_enemies(self):
        self.t.data['CharTable'][901]=NS(element=1)
        self.t.enemy.charId=[900,901,901,901]
        self.assertEqual(choose(self.t,[preset(0,(10,)),preset(1,(12,))])[0].slot,0)

    def test_duplicate_preset_slots_rejected_even_if_one_is_invalid(self):
        with self.assertRaises(EventPresetPrecondition):choose(self.t,[preset(0),preset(0,())])

    def test_preset_costume_overrides_invalid_old_selected_costume(self):
        self.m['CharInfo'].char_info[2].use_costume=0
        _,state,_=choose(self.t,[preset()],self.m)
        self.assertEqual(state['costumes'],{112:212})
        self.assertEqual(self.m['CharInfo'].char_info[2].use_costume,0)

    def test_invalid_presets_are_skipped_with_a_safe_alternative(self):
        bad=preset(0);bad.deck_info[0].costume_inven_index=999
        self.assertEqual(choose(self.t,[bad,preset(4)])[2]['invalid_presets'],1)

    def test_missing_mismatched_or_temporary_members_rejected(self):
        for field,value in [('char_inven_index',999),('costume_inven_index',213),('position',12),('sequence',0)]:
            p=preset()
            setattr(p.deck_info[0] if field=='costume_inven_index' else p.deck_info[0].deck_base_info,field,value)
            with self.subTest(field=field),self.assertRaises(EventPresetPrecondition):choose(self.t,[p])
        for field in ('type','usePackTemporary'):
            setattr(self.t.data['CharTable'][12],field,1)
            with self.subTest(field=field),self.assertRaises(EventPresetPrecondition):choose(self.t,[preset()])
            setattr(self.t.data['CharTable'][12],field,0)
        self.m['CharInfo'].char_info[2].expiry_time=1
        with self.assertRaises(EventPresetPrecondition):choose(self.t,[preset()],self.m)

    def test_duplicate_positions_sequence_and_characters_rejected(self):
        for field in ('position','sequence','char_inven_index'):
            p=preset(ids=(12,13));setattr(p.deck_info[1].deck_base_info,field,getattr(p.deck_info[0].deck_base_info,field))
            with self.subTest(field=field),self.assertRaises(EventPresetPrecondition):choose(self.t,[p])

    def test_nonordinary_teams_are_not_used(self):
        p=preset();p.deck_info[0].team=1
        with self.assertRaises(EventPresetPrecondition):choose(self.t,[p])

    def test_absent_old_gear_is_empty_and_does_not_invent_a_replacement(self):
        p=preset();p.deck_info[0].equip_info[0].equip_inven_index=999
        _,state,summary=choose(self.t,[p])
        self.assertEqual(state['gear'],{112:[]})
        self.assertEqual(summary['unavailable_equipment_slots'],1)

    def test_duplicate_owned_gear_slot_wrong_type_or_exclusive_owner_rejected(self):
        p=preset(ids=(12,13));p.deck_info[1].equip_info[0].equip_inven_index=700
        with self.assertRaises(EventPresetPrecondition):choose(self.t,[p])
        p=preset();p.deck_info[0].equip_info.add(equip_type=0,equip_inven_index=0)
        with self.assertRaises(EventPresetPrecondition):choose(self.t,[p])
        for field,value in [('slotType',1),('privateUniqueCharId',1013)]:
            setattr(self.t.data['EquipmentTable'][7],field,value)
            with self.subTest(field=field),self.assertRaises(EventPresetPrecondition):choose(self.t,[preset()])
            setattr(self.t.data['EquipmentTable'][7],field,0)

    def test_duplicate_inventory_identifiers_rejected(self):
        for name,field in [('CharInfo','char_info'),('CostumeInfo','costume_info'),('EquipInfo','equip_info')]:
            m=inventory();getattr(m[name],field).add().CopyFrom(getattr(m[name],field)[0])
            with self.subTest(name=name),self.assertRaises(EventPresetPrecondition):choose(self.t,[preset()],m)


class PowerTests(unittest.TestCase):
    def setUp(self):self.t=Tables();self.m=inventory();self.p=preset()
    def power(self):return preset_power(self.t,self.p,self.m)['power']

    def test_level_all_costumes_gear_potentials_awake_and_imprints(self):
        costume=self.m['CostumeInfo'].costume_info[2]
        costume.potential_id[:]=list(range(1,9));costume.potential_lock_id[:]=[1,3]
        for i in range(1,9):self.t.data['CostumeNodeTable'][1012,i]=NS(nodeType=i)
        self.m['CharInfo'].char_info[2].connect_potential_costume=1012
        self.m['CharAwakeInfo'].char_awake_info.add(unique_char_id=1012,is_awake=True,
            imprint_slot_1_level=1,imprint_slot_2_level=2,imprint_slot_3_level=3)
        self.assertEqual(self.power(),1495)
        self.t.data['CostumeTable'][2012]=NS(useUniqueCharId=1012)
        self.m['CostumeInfo'].costume_info.add(id=2012,inven_index=312,level=5,potential_id=[1])
        self.t.data['CostumeNodeTable'][2012,1]=NS(nodeType=1)
        self.assertEqual(self.power(),2495)  # unconnected connection node contributes zero

    def test_rank_iteration_stops_at_zero_or_out_of_range(self):
        base=self.m['EquipInfo'].equip_info[0].base_info
        for ranks,expected in [([1,0,3],705),([1,99,3],705),([1,2,3],730),([],700)]:
            base.rank[:]=ranks
            with self.subTest(ranks=ranks):self.assertEqual(self.power(),expected)

    def test_absent_equipment_contributes_zero_and_empty_total_rejected(self):
        self.p.deck_info[0].equip_info[0].equip_inven_index=999
        self.assertEqual(self.power(),650)
        self.p.ClearField('deck_info')
        with self.assertRaises(ValueError):self.power()

    def test_unknown_active_potential_node_matches_client_skip(self):
        self.m['CostumeInfo'].costume_info[2].potential_id.append(999)
        self.assertEqual(self.power(),705)

    def test_missing_coefficient_or_growth_data_rejected(self):
        self.t.data['BattlePowerTable'].clear()
        with self.assertRaises(ValueError):self.power()
        self.t=Tables();self.t.data['EquipmentGrowthTable'].clear()
        with self.assertRaises(KeyError):self.power()


class Service:
    def __init__(self, directory, *, outcome='applied'):
        self.tables=Tables();self.catalog=NS(tables=self.tables)
        self.messages=inventory();self.messages['CharInfo'].char_info[2].use_costume=0
        self.messages['PresetInfo']=pb.PresetInfoResponse(preset_info=[preset()])
        self.messages['DeckInfo']=pb.DeckInfoResponse(deck_info=[dict(char_inven_index=113,sequence=1,position=0)])
        self.messages['BattleVerifyState']=pb.BattleVerifyStateResponse(state=3)
        self.directory=Path(directory);self.directory.mkdir(parents=True,exist_ok=True)
        self.rows=[];self.calls=[];self.pending=False;self.stop=False;self.outcome=outcome
        self.api=NS(client=NS(directory=self.directory,rows=self.rows,state_context=dict(CONTEXT),save=self.save),call=self.call)
        self.plan=CombatPlan(EVENT_MODE,900,50,event_uid=1001,group_id=1,stage_id=1)

    def save(self):(self.directory/'ledger.private.json').write_text(json.dumps(self.rows),encoding='utf8')
    def stopped(self):return self.stop
    def begin(self):self.pending=True
    def read(self,name):return require(self.call(name),name)
    def call(self,name,**params):
        self.calls.append((name,params))
        response=clone(self.messages[name]) if name!='PresetUse' else None
        if name=='PresetUse':
            assert (self.directory/RECORD).is_file(), 'Claim must precede any request'
            if self.outcome=='crash-before-journal':raise OSError('fixture before transport')
            p=self.messages['PresetInfo'].preset_info[0]
            if self.outcome in ('applied','missing-receipt','post-mismatch','post-query-fails'):
                self.messages['DeckInfo']=pb.DeckInfoResponse(deck_info=[r.deck_base_info for r in p.deck_info])
                self.messages['CharInfo'].char_info[2].use_costume=212
                self.messages['EquipInfo'].equip_info[0].use_char=112
            if self.outcome not in ('missing-receipt','unchanged'):
                response=pb.PresetUseResponse(deck_info=[r.deck_base_info for r in p.deck_info])
            if self.outcome=='post-mismatch':self.messages['CharInfo'].char_info[2].use_costume=0
        elif name=='DeckInfo' and any(n=='PresetUse' for n,_ in self.calls) and self.outcome=='post-query-fails':
            response=None
        record(self.directory,self.rows,name,getattr(pb,name+'Request')(**params),response)
        return response

    def prepare(self):return prepare_team(self,self.plan,self.tables.enemy)


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.s=Service(self.root/'original')
        self.catalog=patch('game_catalog.NameCatalog',return_value=NS(tables=self.s.tables));self.catalog.start()
    def tearDown(self):self.catalog.stop();self.tmp.cleanup()

    def recover(self):
        s=Service(self.root/'recovery');s.messages=deepcopy(self.s.messages)
        self.case=dict(name='event_battle',evidence=str(self.s.directory),parameters=dict(uid=1001,id=1),**CONTEXT)
        value=reconcile_preparation(s.api,self.case,READONLY)
        return s,value

    def test_single_send_then_actual_formation_costume_equipment_postqueries(self):
        value=self.s.prepare()
        self.assertTrue(value['changed']);self.assertTrue(self.s.pending)
        self.assertEqual([n for n,_ in self.s.calls],['CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo',
            'PresetInfo','DeckInfo','BattleVerifyState','PresetUse','DeckInfo','CharInfo','EquipInfo'])
        self.assertEqual(dict(self.s.calls)['PresetUse'],dict(slot=4,deck_power=705))
        bundle=load_preparation(self.s.directory,context=CONTEXT,verified=True)
        self.assertEqual(bundle['range'],(0,11))
        self.assertEqual(verified_preparation_range(self.s.directory,CONTEXT),(0,11))
        self.assertFalse(self.s.prepare()['changed'])
        self.assertEqual(sum(n=='PresetUse' for n,_ in self.s.calls),1)

    def test_same_formation_is_not_enough_if_costume_or_equipment_differs(self):
        self.s.messages['DeckInfo']=pb.DeckInfoResponse(deck_info=[r.deck_base_info for r in preset().deck_info])
        self.assertTrue(self.s.prepare()['changed'])

    def test_already_matching_configuration_never_reassigns(self):
        self.s.messages['DeckInfo']=pb.DeckInfoResponse(deck_info=[r.deck_base_info for r in preset().deck_info])
        self.s.messages['CharInfo'].char_info[2].use_costume=212
        self.s.messages['EquipInfo'].equip_info[0].use_char=112
        self.assertFalse(self.s.prepare()['changed'])
        self.assertFalse((self.s.directory/RECORD).exists())
        self.assertNotIn('PresetUse',[n for n,_ in self.s.calls])

    def test_live_battle_stop_and_bad_power_prevent_any_mutation(self):
        for mode in ('battle','stop','power'):
            s=Service(self.root/mode)
            if mode=='battle':s.messages['BattleVerifyState'].state=1
            if mode=='stop':s.stop=True
            if mode=='power':s.tables.data['BattlePowerTable'].clear()
            with self.subTest(mode=mode),self.assertRaises(WorkflowPrecondition):s.prepare()
            self.assertFalse(s.pending);self.assertNotIn('PresetUse',[n for n,_ in s.calls])

    def test_mismatched_postquery_keeps_claim_and_never_starts_battle(self):
        self.s.outcome='post-mismatch'
        with self.assertRaises(WorkflowFailure):self.s.prepare()
        self.assertTrue((self.s.directory/RECORD).is_file())
        self.assertFalse((self.s.directory/VERIFIED).exists())
        self.assertTrue(preparation_only(self.s.directory,self.s.rows,READONLY))
        with self.assertRaises(RecoveryCondition):self.recover()

    def test_missing_receipt_readonly_recovery_confirms_applied_without_resend_or_ap(self):
        self.s.outcome='missing-receipt'
        with self.assertRaises(WorkflowFailure):self.s.prepare()
        s,value=self.recover()
        self.assertTrue(value['resolved']);self.assertFalse(value['battle_completed'])
        self.assertEqual(value['configuration_outcome'],'applied');self.assertEqual(value['free_event_ap_spent'],0)
        self.assertEqual([n for n,_ in s.calls],['BattleVerifyState','DeckInfo','CharInfo','EquipInfo','BattleVerifyState'])
        self.assertTrue(verify_preparation_recovery(self.s.directory,s.directory,context=CONTEXT)['resolved'])
        descriptor=recovery_descriptor(self.case,READONLY)
        self.assertEqual(descriptor['action'],'events_check');self.assertFalse(descriptor['can_resume'])

    def test_rejected_assignment_can_confirm_unchanged_without_new_assignment(self):
        self.s.outcome='unchanged'
        with self.assertRaises(WorkflowFailure):self.s.prepare()
        _,value=self.recover();self.assertEqual(value['configuration_outcome'],'unchanged')

    def test_crash_after_claim_before_transport_has_observation_only_recovery(self):
        self.s.outcome='crash-before-journal'
        with self.assertRaises(OSError):self.s.prepare()
        self.assertEqual(len(self.s.rows),7)
        s,value=self.recover();self.assertEqual(value['configuration_outcome'],'unchanged')
        self.assertTrue(verify_preparation_recovery(self.s.directory,s.directory,context=CONTEXT)['resolved'])

    def test_failed_postquery_can_be_observed_without_replaying_configuration(self):
        self.s.outcome='post-query-fails'
        with self.assertRaises(WorkflowFailure):self.s.prepare()
        _,value=self.recover();self.assertEqual(value['configuration_outcome'],'applied')

    def test_pending_transport_with_initial_zero_sequence_is_observation_only(self):
        self.s.outcome='missing-receipt'
        with self.assertRaises(WorkflowFailure):self.s.prepare()
        row=self.s.rows[-1];row.pop('transport');row.update(status='pending')
        path=self.s.directory/(row['prefix']+'.request.private.pb')
        request=pb.PresetUseRequest.FromString(path.read_bytes());request.seq=0
        path.write_bytes(request.SerializeToString());self.s.save()
        _,value=self.recover();self.assertTrue(value['resolved'])

    def test_combat_send_claim_or_extra_mutation_never_routes_to_preparation_recovery(self):
        self.s.prepare()
        (self.s.directory/'combat-send-enter.private.json').write_text('{}')
        self.assertFalse(preparation_only(self.s.directory,self.s.rows,READONLY))
        (self.s.directory/'combat-send-enter.private.json').unlink()
        rows=self.s.rows+[dict(path='/BattleEnter')]
        self.assertFalse(preparation_only(self.s.directory,rows,READONLY))

    def test_different_account_or_version_cannot_reuse_preparation(self):
        self.s.prepare()
        for field in ('account','data_version'):
            with self.subTest(field=field),self.assertRaises(ValueError):
                load_preparation(self.s.directory,context=dict(CONTEXT,**{field:'other'}),verified=True)

    def test_modified_request_power_result_or_proof_is_not_trusted(self):
        self.s.prepare()
        for name in (RECORD,VERIFIED,'event-preset-power.private.json'):
            path=self.s.directory/name;old=path.read_text();value=json.loads(old)
            if name==RECORD:value['request']['deck_power']+=1
            elif name==VERIFIED:value['checks']['formation']=False
            else:value['power']+=1
            path.write_text(json.dumps(value))
            with self.subTest(file=name),self.assertRaises(ValueError):load_preparation(self.s.directory,context=CONTEXT,verified=True)
            path.write_text(old)

    def test_nonidle_recovery_never_resolves(self):
        self.s.outcome='missing-receipt'
        with self.assertRaises(WorkflowFailure):self.s.prepare()
        self.s.messages['BattleVerifyState'].state=1
        with self.assertRaises(RecoveryCondition):self.recover()

    def test_incomplete_claim_with_orphan_request_is_not_assumed_unsent(self):
        self.s.outcome='crash-before-journal'
        with self.assertRaises(OSError):self.s.prepare()
        (self.s.directory/'008-PresetUse.request.private.pb').write_bytes(pb.PresetUseRequest(slot=4).SerializeToString())
        with self.assertRaises(RecoveryCondition):self.recover()

    def test_recovery_proof_is_bound_to_observed_costume_equipment_and_source(self):
        self.s.outcome='missing-receipt'
        with self.assertRaises(WorkflowFailure):self.s.prepare()
        s,_=self.recover()
        path=s.directory/RECOVERY;value=json.loads(path.read_text())
        value['outcome']='unchanged';path.write_text(json.dumps(value))
        with self.assertRaises(ValueError):verify_preparation_recovery(self.s.directory,s.directory,context=CONTEXT)

    def test_verified_preparation_is_removed_only_from_combat_stable_baseline(self):
        import shutil
        import test_event_start_rejection as rejected
        from assistant_event_start_rejection import load_event_start_rejection
        from battle_engine.native_pve import encoded
        self.s.plan=CombatPlan(EVENT_MODE,7001,11006,event_uid=1001,group_id=2,stage_id=1)
        self.s.tables.data['PackEventBattleTable'][2,1]=NS(battleDeckId=7001)
        self.s.tables.pack_row=lambda *a,**k:self.s.tables.enemy
        self.s.prepare()
        other=self.root/'combat'
        case,baseline,wallet,oldrows=rejected.fixture(other,pack_context=True)
        # Keep the original game packets and claims, substituting only synthetic
        # post-selection inventory in this offline fixture.
        for p in other.glob('combat-*'):shutil.copyfile(p,self.s.directory/p.name)
        native=json.loads((other/'native-input.private.json').read_text())
        for name in rejected.STABLE[:4]:native['party']['raw_messages'][name]=encoded(self.s.messages[name])
        native['runtime']['teams']=[encoded(pb.MonsterHuntDeckDBInfo(team=1,deck_info=self.s.messages['DeckInfo'].deck_info))]
        raw=json.dumps(native,separators=(',',':')).encode()
        (self.s.directory/'native-input.private.json').write_bytes(raw)
        context=json.loads((self.s.directory/'combat-context.private.json').read_text())
        context['input_sha256']=rejected.digest(raw)
        (self.s.directory/'combat-context.private.json').write_text(json.dumps(context))
        for row in oldrows:
            name=row['path'].lstrip('/');prefix=row['prefix']
            if name=='LoginUser':request,response=None,wallet
            else:
                request=getattr(pb,name+'Request').FromString((other/(prefix+'.request.private.pb')).read_bytes());request.ClearField('seq')
                response=(clone(self.s.messages[name]) if name in rejected.STABLE[:4]+('DeckInfo',) else
                    getattr(pb,name+'Response').FromString((other/(prefix+'.response.private.pb')).read_bytes()) if name!='BattleStart' else None)
            record(self.s.directory,self.s.rows,name,request,response,rejected=name=='BattleStart')
        case['evidence']=str(self.s.directory)
        bundle=load_event_start_rejection(self.s.directory,context=CONTEXT)
        self.assertEqual(bundle['plan'],self.s.plan)
        self.assertTrue((self.s.directory/VERIFIED).is_file())

    def session_files(self, *, wrong_costume=False, wrong_plan=False):
        from battle_engine.native_pve import encoded
        from assistant_event_presets import _sha
        self.s.prepare()
        chars=clone(self.s.messages['CharInfo'])
        if wrong_costume:chars.char_info[2].use_costume=0
        data=dict(party=dict(raw_messages=dict(CharInfo=encoded(chars),EquipInfo=encoded(self.s.messages['EquipInfo']))),
            runtime=dict(teams=[encoded(pb.MonsterHuntDeckDBInfo(team=1,deck_info=self.s.messages['DeckInfo'].deck_info))]))
        raw=json.dumps(data).encode();root=self.s.directory
        (root/'native-input.private.json').write_bytes(raw)
        plan=dict(self.s.plan.__dict__)
        if wrong_plan:plan['stage_id']+=1
        (root/'combat-context.private.json').write_text(json.dumps(dict(plan=plan,input_sha256=_sha(raw))))
        for phase,request,response in [('enter',pb.BattleEnterRequest(),pb.BattleEnterResponse()),
            ('turn-1',pb.BattleStartRequest(),pb.BattleStartResponse(battle_random_seed=123))]:
            value=request.SerializeToString()
            (root/f'combat-request-{phase}.private.pb').write_bytes(value)
            (root/f'combat-received-{phase}.private.pb').write_bytes(response.SerializeToString())
            (root/f'combat-send-{phase}.private.json').write_text(json.dumps(dict(
                context=CONTEXT,plan=plan,phase=phase,request_sha256=_sha(value))))

    def test_original_session_restores_frozen_preset_without_reapplying(self):
        from battle_engine.pve_resume import saved_session
        self.session_files()
        with patch('assistant_event_presets.prepare_team',side_effect=AssertionError('No live selection while restoring')):
            _,plan,_,claims=saved_session(self.s.directory,CONTEXT)
        self.assertEqual(plan,self.s.plan);self.assertEqual(set(claims),{'enter','turn-1'})

    def test_original_session_rejects_wrong_frozen_team_or_stage(self):
        from battle_engine.pve_resume import saved_session
        self.session_files(wrong_costume=True)
        with self.assertRaises(RecoveryCondition):saved_session(self.s.directory,CONTEXT)

    def test_original_session_rejects_a_different_frozen_stage(self):
        from battle_engine.pve_resume import saved_session
        self.session_files(wrong_plan=True)
        with self.assertRaises(RecoveryCondition):saved_session(self.s.directory,CONTEXT)


class DailyPreparationIntegrationTests(unittest.TestCase):
    def test_readonly_assignment_recovery_preserves_budget_completed_steps_and_cursor(self):
        from test_daily_event_start_rejection import local_events
        from test_daily_resources_v2 import parameters
        from game_catalog import NameCatalog
        from assistant_daily import run_daily,load_daily_checkpoint,_save,_digest
        from assistant_daily_events import resolve_event_step,validate_event_state
        catalog=NameCatalog()
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);parent=root/'daily'
            initial=local_events(parent,catalog);initial.stop_after='event_battle'
            run_daily(initial,parameters('home','daily_event_battle','daily'))
            cp=load_daily_checkpoint(parent);step=next(s for s in cp['steps'] if s['name']=='daily_event_battle')
            previous=deepcopy(step['event_state']['completed']);budget=deepcopy(cp['budget'])
            state=step['event_state'];index=state['next_index'];state['next_index']+=1
            source=Service(parent/f'event-battle-{index:04d}',outcome='missing-receipt')
            with self.assertRaises(WorkflowFailure):source.prepare()
            state['current']=dict(index=index,evidence=str(source.directory),name='event_battle',
                parameters=dict(uid=1001,id=1),cost=1,mini_payment=None,root_ledger_start=len(initial.api.client.rows))
            step['operation_start']=len(initial.api.client.rows)
            for row in source.rows:initial.api.client.rows.append(dict(row,prefix=source.directory.name+'/'+row['prefix'],event_action_index=index))
            initial.save();step.update(status='uncertain',result=dict(error_type='WorkflowFailure'))
            step['result_hash']=_digest(step['result']);cp.update(status='reconciliation_required',phase='daily_event_battle');_save(cp)
            check=Service(root/'recovery');check.messages=deepcopy(source.messages)
            with patch('game_catalog.NameCatalog',return_value=NS(tables=source.tables)):
                result=reconcile_preparation(check.api,dict(name='event_battle',evidence=str(source.directory),parameters=dict(uid=1001,id=1)),READONLY)
                resolution=resolve_event_step(load_daily_checkpoint(parent),evidence=check.directory,
                    outcome='completed',result=result,battle_source=str(source.directory))
                updated=load_daily_checkpoint(parent);step=next(s for s in updated['steps'] if s['name']=='daily_event_battle')
                validate_event_state(step)
            self.assertEqual(resolution['outcome'],'prepared')
            self.assertEqual(updated['budget'],budget)
            self.assertEqual(step['event_state']['completed'],previous)
            self.assertEqual(step['event_state']['prepared_children'][0]['spent'],0)
            self.assertEqual(step['event_state']['next_index'],index+1)
            self.assertIsNone(step['event_state']['current'])
            self.assertEqual(step['status'],'partial');self.assertEqual(updated['status'],'paused')


class AdapterIntegrationTests(unittest.TestCase):
    def test_native_inputs_are_created_from_requeried_inventory_after_preset_use(self):
        from assistant_event_combat import CombatAdapter
        from contextlib import ExitStack
        with tempfile.TemporaryDirectory() as d, ExitStack() as stack:
            s=Service(d);s.messages.update(
                EventScheduleInfo=pb.EventScheduleInfoResponse(event_schedule_info=[dict(id=1001,event_type=pb.EVENT_BATTLE)]),
                ServerNowTime=pb.ServerNowTimeResponse(server_time=1000),
                EventHubInfo=pb.EventHubInfoResponse(event_hub_info=[dict(setting_info=[dict(event_uid=[1001])])]),
                PackEventBattleInfo=pb.PackEventBattleInfoResponse(),
                DeckCostumeSettingInfo=pb.DeckCostumeSettingInfoResponse())
            def read(name,**params):return require(s.call(name,**params),name)
            s.read=read;s.export=lambda v:v;s.verified=lambda n,v,checks=None:v
            adapter=CombatAdapter(s);adapter.stages=lambda *a:[dict(uid=1001,id=1,available=True)]
            for target,value in [('validate_host',None),('initialize_battle_charge_costs',pb.ChargeCostInfoResponse()),
                ('event_plan',(s.plan,NS(id=1,eventApCount=0),s.tables.enemy)),('event_pack_context',{}),('selected_queues',[])]:
                stack.enter_context(patch('assistant_event_combat.'+target,return_value=value))
            captured={}
            def native(tables,plan,deck,messages,teams,queues,**kw):
                captured.update(messages)
                return dict(offline=True)
            stack.enter_context(patch('assistant_event_combat.runtime_input',side_effect=native))
            stack.enter_context(patch('assistant_event_combat.NativePveDriver'))
            flow=stack.enter_context(patch('assistant_event_combat.EventCombatFlow'))
            flow.return_value.run.return_value=dict(postcheck=dict(checks=[]))
            result=adapter.run('event_battle',dict(uid=1001,id=1))
            self.assertTrue(result['team_selection']['changed'])
            self.assertEqual(captured['CharInfo'].char_info[2].use_costume,212)
            self.assertEqual(captured['EquipInfo'].equip_info[0].use_char,112)
            sent=[n for n,_ in s.calls];after=sent[sent.index('PresetUse')+1:]
            self.assertEqual(after,['DeckInfo','CharInfo','EquipInfo','CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo','DeckInfo','DeckCostumeSettingInfo'])

    def test_sweep_never_enters_auto_preset_selection(self):
        from assistant_event_combat import CombatAdapter
        adapter=CombatAdapter(NS(tables=Tables(),catalog=NS()))
        with patch('assistant_event_presets.prepare_team',side_effect=AssertionError('Must not select for sweep')),patch.object(adapter,'sweep',return_value='swept'):
            self.assertEqual(adapter.run('event_sweep',dict(uid=1001,id=1,count=1)),'swept')


if __name__=='__main__':unittest.main()
