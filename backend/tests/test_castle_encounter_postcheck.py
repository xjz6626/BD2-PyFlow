"""Real castle receipt shapes, max-HP ownership and settled-child continuation."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
import assistant_permanent_combat as combat
import assistant_permanent_recovery as recovery
from battle_engine.inputs import clone
from battle_engine.native_pve import encoded
from battle_engine.permanent import FieldPlan
from event_combat import CombatJournal,fingerprint
from permanent_combat_rules import signature
from assistant_castle_ping_rejection import (_bundle, register_castle_ping_rejection,
    castle_parent_actions)


CONTEXT=dict(account='offline-castle',data_version='offline-current')


class CastleService:
    def __init__(self,directory):
        self.api=NS(client=NS(directory=Path(directory),state_context=dict(CONTEXT)))
        self.row=NS(id=1,monsterId=[201,202],bossId=210)
        self.pack=NS(id=3003)
        self.tables=NS(get=lambda name,ident:self.row if name=='EvilCastleTable'else self.pack)
        self.progress=pb.EvilCastleInfoResponse(season=58,evil_castle_info=[
            dict(stage_index=1,point=100000,season_highest_point=100000,is_rewarded=True)])
        self.characters=pb.CharInfoResponse(char_info=[dict(inven_index=10,id=100,
            level=100,hp=8000,use_costume=11,connect_potential_costume=1001)])
        self.idle=pb.BattleVerifyStateResponse(state=3)
        self.reads=[];self.sent=[]
    def read(self,name,**parameters):
        self.reads.append((name,parameters))
        if name=='EvilCastleInfo':return clone(self.progress)
        if name=='CharInfo':return clone(self.characters)
        if name=='BattleVerifyState':return clone(self.idle)
        return getattr(pb,name+'Response')()
    def mutation(self,name,*,request):
        self.sent.append((name,clone(request)))
        if name=='EvilCastleEnter':return pb.EvilCastleEnterResponse(monster_info=[
            dict(monster_id=i,battle_deck=101+n,active_flag=True)
            for n,i in enumerate(self.row.monsterId+[self.row.bossId])])
        if name=='EvilCastlePing':return pb.EvilCastlePingResponse(point=6689)
        raise AssertionError('Unexpected mutation '+name)
    def stopped(self):return False
    def export(self,value):return value
    def verified(self,name,value,checks):return value


class CastleEncounterPostcheckTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.service=CastleService(self.root)
        self.before=clone(self.service.progress);self.characters=clone(self.service.characters)
        self.plan=FieldPlan(7,101,3003,0,201,1)
        # This is the real ordinary-encounter shape: score only, no stage ID,
        # no MonsterDBInfo, and the old 078C summary can contain a summon.
        self.ended=pb.BattleEndResponse(battle_result=1,evil_castle_info=dict(point=6689),
            char_info=[dict(inven_index=10,id=100,level=1,hp=9000,costume_id=1001),
                       dict(id=5025,level=1,hp=3000,costume_id=50251)])
    def check(self,**kwargs):
        return combat.castle_battle_postcheck(self.service,self.plan,self.before,self.ended,
            characters=kwargs.get('characters',self.characters))

    def test_ordinary_score_only_receipt_does_not_require_floor_or_monster_commit(self):
        result=self.check()
        self.assertTrue(result['verified'],result['checks'])
        self.assertNotIn('boss_progress',result['checks'])
        self.assertEqual([n for n,_ in self.service.reads],
            ['EvilCastleInfo','CharInfo','BattleVerifyState'])
        self.assertEqual(self.service.sent,[])

    def test_boss_requires_its_actual_floor_receipt_and_persisted_score(self):
        self.plan=FieldPlan(7,103,3003,0,210,1)
        self.assertFalse(self.check()['verified'])
        self.ended.evil_castle_info.CopyFrom(pb.EvilCastleDBInfo(stage_index=1,point=90000,season_highest_point=100000))
        self.assertTrue(self.check()['verified'])
        self.service.progress.evil_castle_info[0].point=80000
        self.assertFalse(self.check()['checks']['boss_progress'])

    def test_lower_repeat_score_keeps_previous_season_best(self):
        self.plan=FieldPlan(7,103,3003,0,210,1)
        self.ended.evil_castle_info.CopyFrom(pb.EvilCastleDBInfo(stage_index=1,point=90000,season_highest_point=100000))
        self.service.progress.evil_castle_info[0].point=90000
        self.assertTrue(self.check()['verified'])
        self.service.progress.evil_castle_info[0].season_highest_point=90000
        self.assertFalse(self.check()['checks']['previous_preserved'])

    def test_account_snapshot_is_exact_and_never_compared_to_display_summary(self):
        for field,value in [('hp',7999),('level',1),('use_costume',12)]:
            with self.subTest(field=field):
                self.service.characters.CopyFrom(self.characters)
                setattr(self.service.characters.char_info[0],field,value)
                self.assertFalse(self.check()['checks']['max_hp_party_unchanged'])
        self.assertFalse(self.check(characters=None)['checks']['max_hp_party_unchanged'])

    def test_duplicate_roster_monsters_wrong_season_or_nonidle_fail(self):
        self.service.characters.char_info.add().CopyFrom(self.characters.char_info[0])
        self.assertFalse(self.check()['checks']['max_hp_party_unchanged'])
        self.service.characters.CopyFrom(self.characters)
        self.ended.monster_info.extend([pb.MonsterDBInfo(monster_id=202)]*2)
        self.assertFalse(self.check()['checks']['receipt_monsters_unique'])
        del self.ended.monster_info[:]
        self.service.progress.season+=1
        self.assertFalse(self.check()['checks']['season'])
        self.service.progress.CopyFrom(self.before);self.service.idle.state=0
        self.assertFalse(self.check()['checks']['battle_idle'])

    def test_defeat_is_settled_but_cannot_require_a_boss_win(self):
        self.ended.battle_result=2
        self.assertTrue(self.check()['verified'])
        self.assertNotIn('boss_progress',self.check()['checks'])

    def test_active_castle_progress_ignores_only_live_leaderboard_ranks(self):
        after=clone(self.before);after.evil_castle_info[0].rank=123
        # Presence of the total record is still progress context, not rank.
        self.before.evil_castle_total_info.point=100000
        after.evil_castle_total_info.point=100000;after.evil_castle_total_info.rank=456
        self.assertTrue(recovery._castle_progress_unchanged(self.before,after))
        for target,field,value in[(after,'season',59),(after,'regular_season',2),
                (after.evil_castle_info[0],'point',99999),
                (after.evil_castle_info[0],'season_highest_point',99999),
                (after.evil_castle_info[0],'is_rewarded',False),
                (after.evil_castle_total_info,'point',99999)]:
            with self.subTest(field=field):
                old=getattr(target,field);setattr(target,field,value)
                self.assertFalse(recovery._castle_progress_unchanged(self.before,after))
                setattr(target,field,old)

    def original_child(self):
        parent=self.root/'original';parent.mkdir()
        child=parent/'event-battle-0001';child.mkdir()
        initial=CastleService(parent)
        ledger=combat.ModeLedger(initial,'castle_battle')
        parameters=dict(pack_id=3003,stage_index=1)
        ledger.context_file(dict(parameters=parameters));ledger.observe('castle-before',self.before)
        ledger.send('EvilCastleEnter',**parameters,is_retry=False)
        data=dict(runtime=dict(mode=7),party=dict(raw_messages=dict(CharInfo=encoded(self.characters))))
        (child/'native-input.private.json').write_text(json.dumps(data),'utf8')
        (child/'permanent-field-context.private.json').write_text(json.dumps(dict(
            plan=self.plan.__dict__,context=CONTEXT,before=encoded(self.before),native_input_sha256=signature(data))),'utf8')
        journal=CombatJournal(NS(directory=child,state_context=CONTEXT),self.plan)
        entered=pb.BattleEnterResponse(battle_deck=101,engine_type=pb.BATTLE_ENGINE_V2)
        start=pb.BattleStartRequest(battle_index=101);started=pb.BattleStartResponse(battle_random_seed=-7)
        for phase,request,response in [
            ('enter',pb.BattleEnterRequest(**self.plan.enter_parameters()),entered),
            ('turn-1',start,started),
            ('end',pb.BattleEndRequest(pack_id=3003,battle_result=1,char_info=self.ended.char_info),self.ended),
            ('exit',pb.BattleExitRequest(),pb.BattleExitResponse())]:
            journal.claim(phase,request);journal.receive(phase,response)
        snapshot=dict(turn=1,result=1,teams=dict(
            blue=dict(units=[dict(unique_index=1,char=100,inventory=10,position=0,hp=9000)]),
            red=dict(units=[dict(unique_index=2,char=80060,inventory=0,position=0,hp=0)])))
        (child/'native-boundary.private.json').write_text(json.dumps(dict(request_sha256=fingerprint(start),
            response_sha256=fingerprint(started),snapshot=snapshot)),'utf8')
        verified=pb.BattleVerifyStateResponse(state=3,team_type=1,
            blue_char_info=[dict(unique_index=1,id=100,inven_index=10,grid_index=0,hp=9000)],
            red_char_info=[dict(unique_index=2,id=80060,grid_index=0,hp=0)])
        (child/'permanent-final-verified.private.pb').write_bytes(verified.SerializeToString())
        case=dict(name='castle_battle',parameters=parameters,evidence=str(parent),**CONTEXT)
        return parent,child,case

    def test_readonly_partial_reconcile_proves_settled_child_without_clearing_floor(self):
        parent,child,case=self.original_child()
        result=recovery.reconcile_permanent(self.service,case)
        self.assertFalse(result['resolved'])
        self.assertTrue(result['can_resume'])
        self.assertTrue(all(result['checks'].values()))
        self.assertEqual(self.service.sent,[])

    def test_resume_never_replays_settled_summary_end_or_sends_unused_ping(self):
        parent,child,case=self.original_child()
        original={p:hashlib.sha256(p.read_bytes()).hexdigest()for p in parent.rglob('*')if p.is_file()}
        with patch.object(combat,'continue_castle',return_value=dict(stage_cleared=False)) as continued,\
                patch.object(recovery,'resume_field',side_effect=AssertionError('settled End must not replay')):
            result=recovery.resume_permanent(self.service,case)
            self.assertTrue(result['resumed'])
            self.assertEqual(self.service.sent,[])
            self.assertEqual(continued.call_args.kwargs['completed'][0]['field_plan']['monster_id'],201)
            recovery.resume_permanent(self.service,case)
            self.assertEqual(self.service.sent,[])
        self.assertTrue(all(hashlib.sha256(p.read_bytes()).hexdigest()==digest for p,digest in original.items()))

    def test_failed_fresh_max_hp_check_prevents_ping_or_new_battle(self):
        _,_,case=self.original_child();self.service.characters.char_info[0].level=1
        with patch.object(combat,'continue_castle') as continued:
            with self.assertRaisesRegex(ValueError,'后查尚未一致'):recovery.resume_permanent(self.service,case)
            continued.assert_not_called()
        self.assertEqual(self.service.sent,[])

    def rejected_ping_attempt(self):
        parent,child,case=self.original_child()
        moved=parent.with_name('original-0123456789abcdef');parent.rename(moved)
        parent=moved;child=parent/child.name;case['evidence']=str(parent)
        old=CastleService(parent)
        with patch.object(old,'mutation',side_effect=RuntimeError('HTTP 404')):
            with self.assertRaises(RuntimeError):
                combat.ModeLedger(old,'castle_battle',resume=True).send('EvilCastlePing',stage_index=1)
        ident='abcdef0123456789';attempt=self.root/('attempt-'+ident);attempt.mkdir()
        rows=[];external=[]
        snapshots={'EvilCastleInfo':self.before,'CharInfo':self.characters,
            'BattleVerifyState':self.service.idle}
        for n,name in enumerate(('EvilCastleInfo','CharInfo','BattleVerifyState','EvilCastlePing'),1):
            prefix=f'{n:03d}-{name}';rejected=n==4;seq=100+n
            request=getattr(pb,name+'Request')(seq=seq,**({'pack_id':3003}if n==1 else{'stage_index':1}if rejected else{}))
            (attempt/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
            transport=dict(path='/'+name,request_seq=seq,http_status=404 if rejected else 200)
            if rejected:
                transport['transport_error']='HTTPError'
                (attempt/(prefix+'.wire-response.private.txt')).write_bytes(b'404 Not found')
            else:
                transport['error_type']=0
                (attempt/(prefix+'.response.private.pb')).write_bytes(snapshots[name].SerializeToString())
            row=dict(path='/'+name,prefix=prefix,status='returned',decoded=not rejected,transport=transport)
            rows.append(row);external.append(dict(path='/'+name,prefix=prefix,decoded=not rejected,
                http_status=transport['http_status'],request_seq=seq))
        def save(path,value):path.write_text(json.dumps(value),'utf8')
        save(attempt/'ledger.private.json',rows)
        save(attempt/'web-result.private.json',dict(state='failed',error_type='WorkflowFailure',
            failure_category='network_unknown',reconciliation_required=True,network_requests_sent=4,
            mutation_requests_sent=1,completed_mutations=[],evidence=str(attempt),requests=external))
        metadata=self.root/'metadata';metadata.mkdir();label='resume'
        paths={k:metadata/(label+'-'+k+'.private.json')for k in
            ('submission','summary','job','before-state','before-meta')}
        save(paths['submission'],dict(name='permanent_resume',parameters={},status='finished',job_id=ident))
        save(paths['summary'],dict(name='permanent_resume',job_id=ident,state='failed',evidence=str(attempt),
            requests=4,mutation_requests=1,recovery=True,reconciliation_required=True,
            failed_requests=[dict(path='/EvilCastlePing',http=404,code=None)]))
        save(paths['job'],dict(id=ident,name='permanent_resume',state='failed',evidence=str(attempt),requests=external))
        save(paths['before-state'],dict(reconciliation_required=True,recovery=dict(operation='permanent',
            can_resume=True,action='permanent_check',resume_action='permanent_resume',evidence=str(child)),
            jobs=[dict(name='castle_battle',id='0123456789abcdef',evidence=str(parent))]))
        save(paths['before-meta'],dict(data_version=CONTEXT['data_version']))
        return parent,child,case,attempt,paths

    def test_exact_legacy_404_requires_bound_original_context_then_resumes_without_ping_or_end(self):
        parent,child,case,attempt,paths=self.rejected_ping_attempt()
        originals={p:hashlib.sha256(p.read_bytes()).hexdigest()for base in(parent,attempt)
            for p in base.rglob('*')if p.is_file()}
        self.assertFalse(recovery.permanent_recovery_status(case)['can_resume'])
        with self.assertRaisesRegex(ValueError,'完整绑定'):
            recovery.resume_permanent(self.service,case)
        with patch('socket.socket.connect',side_effect=AssertionError('No HTTP')):
            bound=register_castle_ping_rejection(case,paths['submission'])
            self.assertEqual(bound['status'],'explicit_http_route_rejection')
            self.assertFalse(bound['typed_response_present'])
            self.assertTrue(recovery.permanent_recovery_status(case)['can_resume'])
            result=recovery.reconcile_permanent(self.service,case)
            self.assertFalse(result['resolved']);self.assertTrue(all(result['checks'].values()))
            with patch.object(combat,'continue_castle',return_value=dict(stage_cleared=False))as continued,\
                    patch.object(recovery,'resume_field',side_effect=AssertionError('No End replay')):
                result=recovery.resume_permanent(self.service,case)
                self.assertEqual(result['legacy_ping_rejections'][0]['http_status'],404)
                continued.assert_called_once()
        self.assertEqual(self.service.sent,[])
        self.assertTrue((self.root/'permanent-castle-ping-recovery.private.json').is_file())
        self.assertFalse((parent/'permanent-002-EvilCastlePing-response.private.pb').exists())
        self.assertTrue(all(hashlib.sha256(p.read_bytes()).hexdigest()==h for p,h in originals.items()))

    def test_isolated_wrong_or_ambiguous_404_never_unlocks(self):
        parent,child,case,attempt,paths=self.rejected_ping_attempt()
        ledger=attempt/'ledger.private.json';baseline=ledger.read_bytes()
        for field,value in [('http_status',500),('http_status',400),('request_seq',100),
                ('path','/OtherPing'),('transport_error','Timeout'),('packet_code',125),('error_type',0)]:
            with self.subTest(field=field,value=value):
                rows=json.loads(baseline);rows[-1]['transport'][field]=value
                ledger.write_text(json.dumps(rows),'utf8')
                with self.assertRaises(ValueError):_bundle(case,paths['submission'])
                ledger.write_bytes(baseline)
        for path,data in [
            (attempt/'004-EvilCastlePing.wire-response.private.txt',b'404 other route'),
            (attempt/'004-EvilCastlePing.request.private.pb',pb.EvilCastlePingRequest(seq=104,stage_index=2).SerializeToString())]:
            with self.subTest(file=path.name):
                original=path.read_bytes();path.write_bytes(data)
                with self.assertRaises(ValueError):_bundle(case,paths['submission'])
                path.write_bytes(original)
        conflict=attempt/'004-EvilCastlePing.response.private.pb';conflict.write_bytes(b'')
        with self.assertRaisesRegex(ValueError,'冲突typed'):_bundle(case,paths['submission'])
        conflict.unlink()
        rows=json.loads(baseline);rows.append(rows[-1]);ledger.write_text(json.dumps(rows),'utf8')
        with self.assertRaisesRegex(ValueError,'请求链'):_bundle(case,paths['submission'])
        ledger.write_bytes(baseline)
        state=json.loads(paths['before-state'].read_text('utf8'));state['recovery']['evidence']=str(self.root/'unrelated')
        paths['before-state'].write_text(json.dumps(state),'utf8')
        with self.assertRaisesRegex(ValueError,'原恢复入口'):_bundle(case,paths['submission'])
        self.assertFalse(recovery.permanent_recovery_status(case)['can_resume'])
        self.assertEqual(self.service.sent,[])

    def test_registered_404_original_hash_change_stays_locked(self):
        parent,child,case,attempt,paths=self.rejected_ping_attempt()
        register_castle_ping_rejection(case,paths['submission'])
        path=paths['before-meta'];data=json.loads(path.read_text('utf8'));data['extra']='tamper'
        path.write_text(json.dumps(data),'utf8')
        self.assertFalse(recovery.permanent_recovery_status(case)['can_resume'])
        with self.assertRaisesRegex(ValueError,'原件已变化'):
            recovery.resume_permanent(self.service,case)
        self.assertEqual(self.service.sent,[])

    def test_historical_404_binding_survives_only_new_later_child_directories(self):
        parent,child,case,attempt,paths=self.rejected_ping_attempt()
        registered=register_castle_ping_rejection(case,paths['submission'])
        (parent/'event-battle-0002').mkdir()
        root,saved,actions=recovery._load(None,case)
        self.assertEqual(castle_parent_actions(case,root,saved,actions)[0]['binding'],registered['binding'])
        # A corrupt original protobuf remains locked; it is never explained
        # by the unrelated later directory or by an HTTP-only success flag.
        (attempt/'004-EvilCastlePing.request.private.pb').write_bytes(b'\xff')
        self.assertFalse(recovery.permanent_recovery_status(case)['can_resume'])

    def test_next_encounter_keeps_full_owned_roster_instead_of_carrying_old_summary(self):
        ledger=NS(directory=self.root,send=lambda *a,**kw:None)
        entered=pb.EvilCastleEnterResponse(monster_info=[dict(monster_id=i,battle_deck=101+n)
            for n,i in enumerate(self.service.row.monsterId+[self.service.row.bossId])])
        proof=dict(field_plan=self.plan.__dict__,end_response=self.ended,battle_result=1)
        def battle(service,plan,postcheck,*,messages,teams):
            self.assertEqual(plan.monster_id,202)
            self.assertEqual(messages['CharInfo'],self.characters)
            (Path(service.api.client.directory)/'combat-received-end.private.pb').write_bytes(
                pb.BattleEndResponse(battle_result=2).SerializeToString())
            return dict(battle_result=2)
        definitions={i:NS(battleDeckId=[101+n])for n,i in enumerate(self.service.row.monsterId+[self.service.row.bossId])}
        with patch('routine_design.PackDesign',return_value=NS(rows=lambda _:definitions)),\
                patch('assistant_event_combat.normal_team',return_value=[]),\
                patch.object(combat,'run_field_battle',side_effect=battle) as run:
            result=combat.continue_castle(self.service,ledger,self.service.pack,self.service.row,self.before,entered,completed=[proof])
        self.assertFalse(result['stage_cleared']);run.assert_called_once()

    def test_castle_local_resume_requires_parent_history_full_owned_inputs_and_deck(self):
        parent,child,case=self.original_child()
        saved=json.loads((child/'permanent-field-context.private.json').read_text('utf8'))
        data=json.loads((child/'native-input.private.json').read_text('utf8'))
        deck=pb.DeckInfoResponse(deck_info=[dict(char_inven_index=10,position=0,sequence=1)])
        for name in('CostumeInfo','EquipInfo','CharAwakeInfo'):
            data['party']['raw_messages'][name]=encoded(getattr(pb,name+'Response')())
        data['runtime']['teams']=[encoded(pb.MonsterHuntDeckDBInfo(team=1,deck_info=deck.deck_info))]
        saved['native_input_sha256']=signature(data)
        (child/'native-input.private.json').write_text(json.dumps(data),'utf8')
        (child/'permanent-field-context.private.json').write_text(json.dumps(saved),'utf8')
        (child/'008-DeckCostumeSettingInfo.response.private.pb').write_bytes(b'')
        (child/'ledger.private.json').write_text(json.dumps([dict(path='/BattleStart',
            prefix='013-BattleStart',transport=dict(request_seq=1234))]),'utf8')
        history=[dict(mutation_requests_sent=1,requests=[dict(path='/BattleStart',request_seq=1234,
            prefix=child.name+'/013-BattleStart')]),dict(mutation_requests_sent=0,
                requests=[dict(path='/BattleVerifyState')])]
        original_read_text=Path.read_text
        def read_text(path,*args,**kwargs):
            if path.name=='webui-history.private.json':return json.dumps(history)
            return original_read_text(path,*args,**kwargs)
        changed={}
        old_read=self.service.read
        def read(name,**params):
            if name in changed:return changed[name]
            if name=='DeckInfo':return clone(deck)
            return old_read(name,**params)
        def checked():return recovery._castle_original_resume(self.service,child,saved,self.plan,data)
        with patch.object(Path,'read_text',read_text),patch.object(self.service,'read',side_effect=read):
            self.assertTrue(checked())
            history[-1]['mutation_requests_sent']=1
            self.assertFalse(checked());history[-1]['mutation_requests_sent']=0
            history[-1]['requests']=[dict(path='/LoginUser')]
            self.assertFalse(checked());history[-1]['requests']=[dict(path='/BattleVerifyState')]
            changed['CostumeInfo']=pb.CostumeInfoResponse(costume_info=[dict(id=1,inven_index=2)])
            self.assertFalse(checked());changed.clear()
            changed['DeckInfo']=pb.DeckInfoResponse(deck_info=[dict(char_inven_index=10,position=1,sequence=1)])
            self.assertFalse(checked());changed.clear()
            changed['DeckCostumeSettingInfo']=pb.DeckCostumeSettingInfoResponse(costume_setting_info=[dict(char_inven_index=10)])
            self.assertFalse(checked())


if __name__=='__main__':unittest.main()
