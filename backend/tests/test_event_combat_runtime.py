"""Offline production-adapter and interrupted-session contracts; no game IO."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_event_combat import CombatAdapter, combat_postcheck, normal_team, event_pack_context
from assistant_recovery import RecoveryCondition, recovery_descriptor
from assistant_service import normalize, AssistantCondition
from battle_engine.native_pve import encoded, decode, selected_queues, state_matches_snapshot
from battle_engine.pve_resume import saved_session, recovery_status, boundary_matches
from event_combat import CombatPlan, CombatJournal, EventCombatFlow, EVENT_MODE, HUNT_MODE, PRACTICE_MODE, validate_hunt_teams
from game_catalog import NameCatalog, DATA
from game_workflows import WorkflowFailure, WorkflowPrecondition, BattleTeamPrecondition
from test_event_combat import FakeAPI, ContractDriver


def snapshot():
    return dict(teams=dict(
        blue=dict(units=[dict(unique_index=1,char=10,inventory=9007199254740993,position=0,hp=70)]),
        red=dict(units=[dict(unique_index=2,char=20,inventory=0,position=8,hp=0)])))


def server_state(value=None):
    value = value or snapshot()
    state = pb.BattleVerifyStateResponse(state=3)
    for side in ('blue', 'red'):
        for row in value['teams'][side]['units']:
            getattr(state, side+'_char_info').add(unique_index=row['unique_index'],id=row['char'],
                inven_index=row['inventory'],grid_index=row['position'],hp=row['hp'])
    return state


class SnapshotTests(unittest.TestCase):
    def test_computed_state_matches_and_preserves_int64_inventory(self):
        self.assertTrue(state_matches_snapshot(server_state(),snapshot()))

    def test_start_input_is_not_the_server_computed_state(self):
        state=server_state();state.red_char_info[0].hp=100
        self.assertFalse(state_matches_snapshot(state,snapshot()))

    def test_every_identity_hp_and_position_field_is_checked(self):
        for field in ('unique_index','id','inven_index','grid_index','hp'):
            state=server_state();setattr(state.blue_char_info[0],field,getattr(state.blue_char_info[0],field)+1)
            with self.subTest(field=field):self.assertFalse(state_matches_snapshot(state,snapshot()))

    def test_only_dead_noninventory_blue_summons_may_be_omitted(self):
        for side,inventory,hp,allowed in [('blue',0,0,True),('blue',0,1,False),('blue',12,0,False),('red',0,0,False)]:
            value=snapshot();value['teams'][side]['units'].append(dict(unique_index=3,char=30,inventory=inventory,position=2,hp=hp))
            with self.subTest(side=side,inventory=inventory,hp=hp):self.assertEqual(state_matches_snapshot(server_state(),value),allowed)

    def test_duplicate_or_unexpected_units_and_pending_state_are_rejected(self):
        state=server_state();state.blue_char_info.add().CopyFrom(state.blue_char_info[0])
        self.assertFalse(state_matches_snapshot(state,snapshot()))
        value=snapshot();value['teams']['blue']['units']*=2
        self.assertFalse(state_matches_snapshot(server_state(),value))
        state=server_state();state.blue_char_info.add(unique_index=4,id=40,hp=1)
        self.assertFalse(state_matches_snapshot(state,snapshot()))
        state=server_state();state.state=2
        self.assertFalse(state_matches_snapshot(state,snapshot()))


class ReplayDriver(ContractDriver):
    def next_round(self):
        turn,request=super().next_round()
        request.blue_char_info[0].hp=100-self.count
        return self.count+1,request
    def verify_round_state(self,state):return state.state==3


class ResumeTests(unittest.TestCase):
    def setUp(self):self.plan=CombatPlan(EVENT_MODE,99,100,event_uid=200,group_id=1,stage_id=1)
    def enter(self):return pb.BattleEnterResponse(battle_deck=99,engine_type=pb.BATTLE_ENGINE_V2)
    def save(self,d,*,turns=1,end=False,exit=False):
        api=FakeAPI([],d);journal=CombatJournal(api.client,self.plan)
        journal.read_once('initial',pb.BattleVerifyStateResponse,lambda:pb.BattleVerifyStateResponse(state=3))
        journal.read_once('supporter',pb.SupporterBattleInfoResponse,pb.SupporterBattleInfoResponse)
        driver=ReplayDriver(self.plan)
        def record(phase,req,response):journal.claim(phase,req);journal.receive(phase,response)
        record('enter',pb.BattleEnterRequest(**self.plan.enter_parameters()),self.enter())
        for _ in range(turns):
            turn,request=driver.next_round();started=pb.BattleStartResponse(battle_random_seed=-90+turn)
            record('turn-'+str(turn),request,started);driver.accept_round(started)
        if end:record('end',driver.settlement(),pb.BattleEndResponse(battle_result=1))
        if exit:record('exit',pb.BattleExitRequest(),pb.BattleExitResponse())
        raw=b'{"offline":true}'
        Path(d,'native-input.private.json').write_bytes(raw)
        Path(d,'combat-context.private.json').write_text(json.dumps(dict(plan=self.plan.__dict__,input_sha256=hashlib.sha256(raw).hexdigest(),
            before=encoded(pb.PackEventBattleInfoResponse()),wallet=None)),encoding='utf-8')
        return api.client.state_context

    def tail(self):
        return [('BattleStart',pb.BattleStartResponse(battle_random_seed=99)),
            ('BattleVerifyState',server_state()),('BattleVerifyState',server_state()),
            ('BattleEnd',pb.BattleEndResponse(battle_result=1)),('BattleExit',pb.BattleExitResponse()),
            ('BattleVerifyState',pb.BattleVerifyStateResponse(state=3))]

    def test_recompute_history_does_not_query_history_or_resend_it(self):
        with tempfile.TemporaryDirectory() as d:
            context=self.save(d);saved_session(d,context)
            guarded=[];api=FakeAPI(self.tail(),d);driver=ReplayDriver(self.plan)
            result=EventCombatFlow(api,self.plan,driver,restore_directory=d,restore_guard=lambda:guarded.append(True) or True).run(lambda _:dict(verified=True))
            self.assertEqual([r['turn'] for r in result['rounds']],[1,2])
            self.assertEqual([n for n,_ in api.calls].count('BattleStart'),1)
            self.assertNotIn('BattleEnter',[n for n,_ in api.calls]);self.assertEqual(guarded,[True])

    def test_failed_guard_never_sends_unconfirmed_new_round(self):
        with tempfile.TemporaryDirectory() as d:
            self.save(d);api=FakeAPI([],d)
            with self.assertRaises(WorkflowFailure):EventCombatFlow(api,self.plan,ReplayDriver(self.plan),restore_directory=d,restore_guard=lambda:False).run(lambda _:dict(verified=True))
            self.assertFalse(api.calls)

    def test_complete_end_and_exit_replay_performs_only_idle_and_postcheck(self):
        with tempfile.TemporaryDirectory() as d:
            self.save(d,turns=2,end=True,exit=True);api=FakeAPI([('BattleVerifyState',pb.BattleVerifyStateResponse(state=3))],d)
            EventCombatFlow(api,self.plan,ReplayDriver(self.plan),restore_directory=d,restore_guard=lambda:False).run(lambda _:dict(verified=True))
            self.assertEqual([n for n,_ in api.calls],['BattleVerifyState'])

    def test_end_acknowledged_only_exit_is_sent(self):
        with tempfile.TemporaryDirectory() as d:
            self.save(d,turns=2,end=True);api=FakeAPI([('BattleExit',pb.BattleExitResponse()),('BattleVerifyState',pb.BattleVerifyStateResponse(state=3))],d)
            EventCombatFlow(api,self.plan,ReplayDriver(self.plan),restore_directory=d,restore_guard=lambda:True).run(lambda _:dict(verified=True))
            self.assertEqual([n for n,_ in api.calls],['BattleExit','BattleVerifyState'])

    def test_unknown_receipt_input_tampering_context_drift_and_gaps_stay_locked(self):
        for error in ('receipt','input','context','gap'):
            with tempfile.TemporaryDirectory() as d:
                context=self.save(d,turns=2)
                if error=='receipt':Path(d,'combat-received-turn-2.private.pb').unlink()
                elif error=='input':Path(d,'native-input.private.json').write_text('{}')
                elif error=='context':context=dict(context,data_version='new')
                else:
                    for p in Path(d).glob('combat-*-turn-1.private.*'):p.unlink()
                with self.subTest(error=error),self.assertRaises(RecoveryCondition):saved_session(d,context)

    def test_a_missing_old_phase_cannot_be_sent_as_a_new_phase(self):
        with tempfile.TemporaryDirectory() as d:
            self.save(d,turns=2)
            for p in Path(d).glob('combat-*-turn-1.private.*'):p.unlink()
            api=FakeAPI([],d)
            with self.assertRaises(WorkflowFailure):EventCombatFlow(api,self.plan,ReplayDriver(self.plan),restore_directory=d,restore_guard=lambda:True).run(lambda _:dict(verified=True))
            self.assertFalse(api.calls)

    def test_boundary_uses_computed_snapshot_and_missing_proof_explains_lock(self):
        with tempfile.TemporaryDirectory() as d:
            self.save(d);_,_,_,claims=saved_session(d)
            api=FakeAPI([('BattleVerifyState',server_state())])
            with self.assertRaisesRegex(RecoveryCondition,'检查点'):boundary_matches(api,d,claims)
            proof=dict(snapshot=snapshot(),request_sha256=hashlib.sha256(Path(d,'combat-request-turn-1.private.pb').read_bytes()).hexdigest(),
                response_sha256=hashlib.sha256(Path(d,'combat-received-turn-1.private.pb').read_bytes()).hexdigest())
            Path(d,'native-boundary.private.json').write_text(json.dumps(proof))
            self.assertTrue(boundary_matches(FakeAPI([('BattleVerifyState',server_state())]),d,claims))
            proof['response_sha256']='wrong';Path(d,'native-boundary.private.json').write_text(json.dumps(proof))
            self.assertFalse(boundary_matches(FakeAPI([('BattleVerifyState',server_state())]),d,claims))

    def test_event_exit_recovery_never_routes_to_arena(self):
        with tempfile.TemporaryDirectory() as d:
            self.save(d,turns=2,end=True,exit=True)
            descriptor=recovery_descriptor(dict(name='event_battle',evidence=d),set())
            self.assertEqual((descriptor['action'],descriptor['resume_action']),('combat_check','combat_resume'))
            self.assertTrue(descriptor['can_resume'])

    def test_only_reads_poll_while_the_last_state_three_is_still_stale(self):
        driver=ReplayDriver(self.plan,rounds=1)
        driver.verify_round_state=lambda state:bool(state.blue_char_info and state.blue_char_info[0].hp==70)
        stale=server_state();stale.blue_char_info[0].hp=100
        api=FakeAPI([('BattleVerifyState',pb.BattleVerifyStateResponse(state=3)),('BattleEnter',self.enter()),
            ('SupporterBattleInfo',pb.SupporterBattleInfoResponse()),('BattleStart',pb.BattleStartResponse(battle_random_seed=1)),
            ('BattleVerifyState',stale),('BattleVerifyState',server_state()),('BattleVerifyState',server_state()),
            ('BattleEnd',pb.BattleEndResponse(battle_result=1)),('BattleExit',pb.BattleExitResponse()),
            ('BattleVerifyState',pb.BattleVerifyStateResponse(state=3))])
        with patch('event_combat.time.sleep') as sleep:
            EventCombatFlow(api,self.plan,driver).run(lambda _:dict(verified=True))
        self.assertEqual(sleep.call_count,1);self.assertEqual(sum(n=='BattleStart' for n,_ in api.calls),1)

    def test_monster_team_change_is_sent_once_before_the_next_start(self):
        plan=CombatPlan(HUNT_MODE,99,100,season=1,monster_hunt_id=77)
        driver=ReplayDriver(plan)
        changed=[]
        driver.next_team_change=lambda:pb.MonsterHuntChangeTeamRequest(battle_mode=HUNT_MODE,
            monster_hunt_deck_info=dict(team=2,deck_info=[dict(char_inven_index=10,position=0,sequence=1)])) if driver.count==1 and not changed else None
        driver.accept_team_change=lambda response:changed.append(response)
        api=FakeAPI([('BattleVerifyState',pb.BattleVerifyStateResponse(state=3)),('BattleEnter',self.enter()),
            ('SupporterBattleInfo',pb.SupporterBattleInfoResponse()),('BattleStart',pb.BattleStartResponse(battle_random_seed=1)),
            ('BattleVerifyState',server_state()),('MonsterHuntChangeTeam',pb.MonsterHuntChangeTeamResponse())]+self.tail())
        EventCombatFlow(api,plan,driver).run(lambda _:dict(verified=True))
        mutations=[n for n,_ in api.calls if n!='BattleVerifyState' and n!='SupporterBattleInfo']
        self.assertEqual(mutations,['BattleEnter','BattleStart','MonsterHuntChangeTeam','BattleStart','BattleEnd','BattleExit'])


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tables=NS(get=lambda name,ident:NS(uniqueCharId=101) if name=='CharTable' else NS(useUniqueCharId=101) if name=='CostumeTable' else NS(monsterId=9))
        self.chars=pb.CharInfoResponse(char_info=[dict(inven_index=11,id=1,use_costume=21)])
        self.costumes=pb.CostumeInfoResponse(costume_info=[dict(inven_index=21,id=101),dict(inven_index=22,id=102)])
        self.plan=CombatPlan(HUNT_MODE,99,100,season=1,monster_hunt_id=77)
    def settings(self,**kwargs):
        row=dict(char_inven_index=11,battle_mode=HUNT_MODE,monster_id=9,
                 costume_seq=[dict(costume_inven_index=22,burst_level=5),dict(costume_inven_index=-1),dict(costume_inven_index=0)])|kwargs
        return pb.MonsterHuntDeckInfoResponse(deck_costume_setting_info=[row])
    def queues(self,settings,schedule=None):return selected_queues(self.tables,self.plan,settings,self.chars,self.costumes,schedule)

    def test_queue_keeps_selected_costume_and_negative_empty_basic_slots(self):
        result=self.queues(self.settings())
        self.assertEqual([r.costume_inven_index for r in result[0].costume_seq],[22,-1,0])
    def test_costume_ban_removes_entire_saved_character_queue(self):
        self.assertFalse(self.queues(self.settings(),pb.MonsterHuntScheduleInfo(costume_ban_id=[102])))
    def test_burst_ban_zeros_burst_without_mutating_observed_settings(self):
        settings=self.settings();result=self.queues(settings,pb.MonsterHuntScheduleInfo(burst_ban_id=[102]))
        self.assertEqual(result[0].costume_seq[0].burst_level,0);self.assertEqual(settings.deck_costume_setting_info[0].costume_seq[0].burst_level,5)
    def test_hunt_and_practice_queues_and_monster_are_distinct(self):
        self.assertFalse(self.queues(self.settings(battle_mode=PRACTICE_MODE)))
        self.assertFalse(self.queues(self.settings(monster_id=8)))
    def test_missing_wrong_owner_and_repeated_character_are_rejected(self):
        bad=self.settings();bad.deck_costume_setting_info[0].costume_seq[0].costume_inven_index=999
        with self.assertRaises(WorkflowPrecondition):self.queues(bad)
        bad=self.settings();bad.deck_costume_setting_info.add().CopyFrom(bad.deck_costume_setting_info[0])
        with self.assertRaises(WorkflowPrecondition):self.queues(bad)


@unittest.skipUnless((DATA/'current-design-protocol.pb').exists(),'Current design tables required')
class AdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog();cls.tables=cls.catalog.tables
    def service(self):return NS(tables=self.tables,catalog=self.catalog,read=lambda *a,**k:(_ for _ in ()).throw(WorkflowFailure('offline unavailable')))
    def schedules(self):
        return pb.EventScheduleInfoResponse(event_schedule_info=[dict(id=gid+100,event_type=pb.EVENT_BATTLE,event_id=gid,
            is_active=True,start_date=1,end_date=2000) for gid in (1,2)])
    def hubs(self):return pb.EventHubInfoResponse(event_hub_info=[dict(hub_id=1,start_time=1,play_end_time=1500,setting_info=[dict(event_uid=[101,102])])])

    def test_normal_stage_eleven_and_real_challenge_stage_one_are_separate_groups(self):
        stages=CombatAdapter(self.service()).stages(self.schedules(),self.hubs(),pb.PackEventBattleInfoResponse(),1000)
        normal=next(r for r in stages if r['group_id']==1 and r['id']==11)
        hard=next(r for r in stages if r['group_id']==2 and r['id']==1)
        self.assertNotEqual(normal['group_name'],hard['group_name']);self.assertFalse(normal['available']);self.assertTrue(hard['available'])
        self.assertEqual(len(stages),30)

    def test_hidden_event_pack_loads_owned_pack_before_battle(self):
        calls=[]
        def read(name,**params):
            calls.append((name,params))
            return pb.PackInfoResponse(pack_info=[dict(id=11006)]) if name=='PackInfo' else getattr(pb,name+'Response')()
        context=event_pack_context(NS(read=read),CombatPlan(EVENT_MODE,61112001,11006,1748,2,1))
        self.assertEqual(calls,[('PackInfo',{}),('FieldObjectInfo',dict(pack_id=11006)),
                               ('FieldTrapInfo',dict(pack_id=11006,map_id=0)),('PackInGameInfo',dict(pack_id=11006))])
        self.assertEqual(context['pack_id'],11006)
        self.assertEqual(decode(context['pack_state'],pb.PackInGameInfoResponse),pb.PackInGameInfoResponse())

    def test_hidden_event_pack_rejects_unknown_retry_duplicate_or_active_entry(self):
        for entries,active in (([],False),([dict(id=11006,is_retry=True)],False),
                               ([dict(id=11006),dict(id=11006)],False),([dict(id=11006)],True)):
            with self.subTest(entries=entries,active=active):
                calls=[]
                def read(name,**params):
                    calls.append(name)
                    if name=='PackInfo':return pb.PackInfoResponse(pack_info=entries)
                    return pb.PackInGameInfoResponse(has_active_battle=active) if name=='PackInGameInfo' else getattr(pb,name+'Response')()
                with self.assertRaises(WorkflowPrecondition):
                    event_pack_context(NS(read=read),CombatPlan(EVENT_MODE,61112001,11006,1748,2,1))
                self.assertNotIn('BattleEnter',calls)

    def test_combat_query_failure_preserves_noncombat_panel_contract(self):
        with patch('assistant_event_combat.validate_host',return_value={}):
            panel=CombatAdapter(self.service()).panel(self.schedules(),self.hubs(),1000)
        self.assertEqual(panel['stages'],[]);self.assertEqual(panel['hunts'],[]);self.assertEqual(len(panel['errors']),2)

    def test_continuous_hunt_teams_and_unique_character_ownership(self):
        hunt=self.tables.get('MonsterHuntTable',77)
        chars=pb.CharInfoResponse(char_info=[dict(inven_index=11,id=101,use_costume=21),dict(inven_index=12,id=101,use_costume=22)])
        costumes=pb.CostumeInfoResponse(costume_info=[dict(inven_index=21,id=101),dict(inven_index=22,id=101)])
        decks=pb.MonsterHuntDeckInfoResponse(monster_hunt_deck_info=[dict(team=1,deck_info=[dict(char_inven_index=11,position=0,sequence=1)]),
            dict(team=2,deck_info=[dict(char_inven_index=12,position=0,sequence=1)])])
        tables=NS(get=lambda name,ident:NS(uniqueCharId=1001) if name=='CharTable' else NS(useUniqueCharId=1001))
        with self.assertRaises(WorkflowPrecondition):validate_hunt_teams(decks,chars,costumes,pb.MonsterHuntScheduleInfo(),hunt,5,tables=tables)
        decks.monster_hunt_deck_info[1].team=3
        with self.assertRaises(WorkflowPrecondition):validate_hunt_teams(decks,chars,costumes,pb.MonsterHuntScheduleInfo(),hunt,5)

    def test_practice_postcheck_does_not_accept_changed_formal_progress(self):
        plan=CombatPlan(PRACTICE_MODE,10077,10001,season=20,monster_hunt_id=77)
        before=pb.MonsterHuntUserDBInfo(season=20,monster_hunt_id=77,level=5)
        after=pb.MonsterHuntUserInfoResponse();after.monster_hunt_user_info.CopyFrom(before);after.monster_hunt_user_info.daily_highest_damage=1
        service=NS(read=lambda _:after,export=lambda x:{})
        self.assertFalse(combat_postcheck(service,plan,before,None,pb.BattleEndResponse())['verified'])

    def test_event_payment_exact_on_win_and_free_on_defeat(self):
        plan=CombatPlan(EVENT_MODE,61111001,10001,event_uid=101,group_id=1,stage_id=1)
        after=pb.PackEventBattleInfoResponse(info=[dict(event_uid=101,group_id=1,id=1,battle_challenge_index=[0])])
        for result,free,stack,expected in ((1,9,20,True),(1,10,20,False),(2,10,20,True),(2,9,20,False),(1,9,19,False)):
            client=NS(event_refresh_wallet=lambda _:pb.UserDBInfo(event_ap_free=free,event_ap_stack=stack))
            service=NS(tables=self.tables,read=lambda *a,**k:after,api=NS(client=client),export=lambda x:{})
            ended=pb.BattleEndResponse(battle_result=result,pack_event_battle_info=after.info[0])
            with self.subTest(result=result,free=free,stack=stack):
                self.assertEqual(combat_postcheck(service,plan,pb.PackEventBattleInfoResponse(),dict(free=10,stack=20),ended)['verified'],expected)

    def test_challenge_text_parameters_are_filled(self):
        stage=self.tables.get('PackEventBattleTable',(2,1))
        deck=self.tables.pack_row('BattleDeckTable',stage.battleDeckId,pack_id='common')
        goals=CombatAdapter(self.service()).challenge_goals(deck)
        self.assertTrue(all('{0}' not in s for s in goals));self.assertIn('在8回合内获胜',goals)

    def test_hidden_pack_team_accepts_characters_downed_in_story(self):
        tables=NS(get=lambda name,ident:NS(uniqueCharId=1001) if name=='CharTable' else NS(useUniqueCharId=1001))
        team=normal_team(tables,pb.DeckInfoResponse(deck_info=[dict(char_inven_index=11,position=0,sequence=1)]),
            pb.CharInfoResponse(char_info=[dict(inven_index=11,id=101,use_costume=21,hp=0)]),
            pb.CostumeInfoResponse(costume_info=[dict(inven_index=21,id=101)]))
        self.assertEqual(team[0].deck_info[0].char_inven_index,11)

    def test_lost_previous_challenges_or_unconfirmed_computed_challenges_fail_postcheck(self):
        plan=CombatPlan(EVENT_MODE,61111001,10001,event_uid=101,group_id=1,stage_id=1)
        before=pb.PackEventBattleInfoResponse(info=[dict(event_uid=101,group_id=1,id=1,battle_challenge_index=[0,1])])
        after=pb.PackEventBattleInfoResponse(info=[dict(event_uid=101,group_id=1,id=1,battle_challenge_index=[0])])
        service=NS(tables=self.tables,read=lambda *a,**k:after,export=lambda x:{})
        ended=pb.BattleEndResponse(battle_result=1,pack_event_battle_info=after.info[0])
        checks=combat_postcheck(service,plan,before,None,ended,expected_achievements=[0,2])
        self.assertFalse(checks['verified']);self.assertFalse(checks['checks']['previous_progress_preserved'])
        self.assertFalse(checks['checks']['computed_achievements_confirmed'])

    def test_payload_does_not_accept_desired_result_seed_or_string_practice(self):
        self.assertEqual(normalize('event_battle',dict(uid='9007199254740993',id='1'))['uid'],9007199254740993)
        for value in (dict(id=77,season=20,practice='false'),dict(id=77,season=20,practice=False,seed=1)):
            with self.assertRaises(AssistantCondition):normalize('monster_hunt',value)


class NormalTeamDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.tables=NS(get=lambda name,ident:NS(uniqueCharId=1001) if name=='CharTable' else NS(useUniqueCharId=1001))
        self.deck=pb.DeckInfoResponse(deck_info=[dict(char_inven_index=11,position=5,sequence=1)])
        self.chars=pb.CharInfoResponse(char_info=[dict(inven_index=11,id=101,use_costume=0,expiry_time=1)])
        self.costumes=pb.CostumeInfoResponse()

    def test_temporary_story_member_has_actionable_cause_without_changing_saved_input(self):
        # Real story guests can carry an expiry sentinel rather than a future
        # timestamp. Design ownership identifies them, not bool(expiry_time).
        self.chars.char_info[0].expiry_time=-1
        self.tables=NS(get=lambda name,ident:NS(uniqueCharId=1001,type=1,usePackTemporary=2007)
                       if name=='CharTable' else NS(useUniqueCharId=1001))
        messages=(self.deck,self.chars,self.costumes)
        before=[m.SerializeToString(deterministic=True) for m in messages]
        with self.assertRaises(BattleTeamPrecondition) as caught:
            normal_team(self.tables,*messages)
        self.assertIn('剧情／试用临时角色',caught.exception.public_message)
        self.assertIn('常驻角色',caught.exception.public_message)
        self.assertIn('继续剩余日常',caught.exception.public_message)
        self.assertEqual(before,[m.SerializeToString(deterministic=True) for m in messages])

    def test_missing_owned_costume_is_distinct_from_duplicate_character(self):
        self.chars.char_info[0].expiry_time=0
        with self.assertRaisesRegex(BattleTeamPrecondition,'所选服装不在当前库存'):
            normal_team(self.tables,self.deck,self.chars,self.costumes)
        self.chars.char_info[0].use_costume=21
        self.costumes.costume_info.add(inven_index=21,id=201)
        self.deck.deck_info.add(char_inven_index=12,position=6,sequence=2)
        self.chars.char_info.add(inven_index=12,id=101,use_costume=21)
        with self.assertRaisesRegex(BattleTeamPrecondition,'重复使用同一角色'):
            normal_team(self.tables,self.deck,self.chars,self.costumes)

    def test_unknown_diagnostic_code_cannot_expose_raw_values(self):
        error=BattleTeamPrecondition('synthetic-private-value')
        self.assertNotIn('synthetic-private',str(error))
        self.assertEqual(str(error),error.public_message)


if __name__=='__main__':unittest.main()
