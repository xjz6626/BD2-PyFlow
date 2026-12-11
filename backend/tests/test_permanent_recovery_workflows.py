"""Durable original-stage recovery without game network or real consumption."""
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_permanent_combat import ModeLedger,run_totalwar,run_colosseum,_roguelike
from assistant_permanent_recovery import permanent_recovery_status,resume_permanent
from battle_engine.inputs import clone
from battle_engine.native_pve import encoded,decode
from game_workflows import WorkflowFailure

CONTEXT=dict(account='offline-account',data_version='offline-version')
START=pb.TotalWarBattleStartRequest(battle_index=1,
    blue_char_info=[dict(unique_index=2,inven_index=10,id=100,costume_id=1001,hp=100)],
    red_char_info=[dict(unique_index=1,id=96000,hp=1000000)])
FINAL=pb.BattleVerifyStateResponse(state=3,team_type=1,
    blue_char_info=START.blue_char_info,red_char_info=START.red_char_info)


class FakeDriver:
    """Only substitutes native IO; business send/order/postcheck stay real."""
    def __init__(self,data,directory):self.data=data;self.directory=Path(directory)
    def plan_deck(self):
        self.directory.mkdir(parents=True,exist_ok=True)
        total=decode(self.data['runtime']['totalwar_deck'],pb.TotalWarDeckInfoResponse)
        value=dict(kind='deck_plan',source='TotalWarUI14425/1439D/1439E/143C5/143C3',
            needed=False,saved=encoded(total),desired=encoded(total),request=None)
        (self.directory/'native-input.private.json').write_text(json.dumps(self.data),'utf8')
        (self.directory/'deck-plan.private.json').write_text(json.dumps(value),'utf8')
        return dict(needed=False,request=None,desired=total,added_costumes=0)
    def preflight(self):
        (self.directory/'native-input.private.json').write_text(json.dumps(self.data),'utf8')
    def begin(self,collection):
        if not isinstance(collection,pb.AllCharRefreshResponse):raise ValueError('wrong collection refresh receipt')
    def start_request(self):return clone(START)
    def accept_start(self,response):pass
    def settlement(self,final):
        expected=clone(FINAL);expected.state=final.state
        if final.state not in(2,3) or final!=expected:raise ValueError('not the original terminal state')
        return pb.TotalWarBattleEndRequest()
    def close(self):pass


class Service:
    def __init__(self,directory,states):
        self.api=NS(client=NS(directory=Path(directory),state_context=dict(CONTEXT)))
        self.tables=Mock();self.tables.rows.return_value={1:NS(id=1,score=50)}
        self.sent=[];self.states=iter(states);self.stop=False
    def read(self,name,**params):
        if name=='BattleVerifyState':return clone(next(self.states))
        if name=='PackInfo':return pb.PackInfoResponse(pack_info=[dict(id=3005)])
        if name=='TotalWarInfo':
            return pb.TotalWarInfoResponse(engine_type=pb.BATTLE_ENGINE_V2,top_percent=12,
                score_info=[dict(value=100)] if self.sent and self.sent[-1][0]=='BattleExit'else [])
        return getattr(pb,name+'Response')()
    def mutation(self,name,**params):
        request=params.get('request')or getattr(pb,name+'Request')(**params)
        self.sent.append((name,clone(request)))
        if name=='AllCharRefresh':return pb.AllCharRefreshResponse()
        if name=='BattleEnter':return pb.BattleEnterResponse(battle_deck=1,engine_type=pb.BATTLE_ENGINE_V2)
        if name=='TotalWarBattleStart':return pb.TotalWarBattleStartResponse(battle_random_seed=-123)
        if name=='TotalWarBattleEnd':return pb.TotalWarBattleEndResponse(top_percent=12,score_info=[dict(value=100)])
        if name=='BattleExit':return pb.BattleExitResponse()
        raise AssertionError(name)
    def stopped(self):return self.stop
    def verified(self,name,result,checks):
        return dict(result,verification=dict(level='business_postconditions',checks=list(checks)))
    def export(self,value):return value


class GoldenService(Service):
    def __init__(self,directory,states):
        super().__init__(directory,states);self.settled=0
        self.tables.rows.side_effect=lambda name:{
            'ColosseumDefaultTable':{0:NS(VP_Min=0,costDefault=30)},
            'ColosseumSeasonTable':{4:NS(ruleGroupId=1)},
            'ColosseumRuleGroupTable':{},
        }[name]
        self.tables.get.side_effect=lambda name,key:NS(uniqueCharId=1)if name=='CharTable'else NS(useUniqueCharId=1)
        self.enemy=pb.ColosseumMatchEnemyInfo(enemy_owner_index=77,
            enemy_deck_info=[dict(char_inven_index=20,costume_inven_index=21,position=0)],enemy_char_info=[dict(inven_index=20,id=200)],
            enemy_costume_info=[dict(inven_index=21,id=201)])
    def read(self,name,**params):
        if name=='ColosseumUserInfo':return pb.ColosseumUserInfoResponse(season=4,base_info=dict(vp=100+20*self.settled,win_count=self.settled))
        if name=='ChargeCostInfo':return (pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=52,item_count=2-self.settled))])
            if params.get('element_type')==[52]else pb.ChargeCostInfoResponse())
        if name=='ColosseumDeckInfo':return pb.ColosseumDeckInfoResponse(deck_info=[dict(char_inven_index=10,costume_inven_index=11,position=0,sequence=1)])
        if name=='CharInfo':return pb.CharInfoResponse(char_info=[dict(inven_index=10,id=100)])
        if name=='CostumeInfo':return pb.CostumeInfoResponse(costume_info=[dict(inven_index=11,id=101)])
        return super().read(name,**params)
    def mutation(self,name,**params):
        request=params.get('request')or getattr(pb,name+'Request')(**params);self.sent.append((name,clone(request)))
        if name=='ColosseumBattleMatching':return pb.ColosseumBattleMatchingResponse(enemyInfo=[self.enemy])
        if name=='ColosseumBattleStart':return pb.ColosseumBattleStartResponse(enemy_info=self.enemy)
        if name=='ColosseumBattleEnd':
            self.settled+=1;return pb.ColosseumBattleEndResponse(battle_result=1,change_vp=20)
        if name=='BattleExit':return pb.BattleExitResponse()
        raise AssertionError(name)


class PermanentRecoveryWorkflowTests(unittest.TestCase):
    def patches(self):
        stack=ExitStack()
        stack.enter_context(patch('battle_engine.totalwar.NativeTotalWarDriver',FakeDriver))
        stack.enter_context(patch('battle_engine.totalwar.runtime_input',side_effect=lambda tables,deck,messages,total,**kw:
            dict(runtime=dict(totalwar_info=encoded(kw['totalwar_info']),totalwar_deck=encoded(total),world_buff=None),
                 party=dict(raw_messages={n:encoded(m)for n,m in messages.items()}))))
        stack.enter_context(patch('routine_design.PackDesign',return_value=NS(rows=lambda _: {1:NS()})))
        for name in ('validate_totalwar_deck','validate_contents','validate_connections'):
            stack.enter_context(patch('assistant_permanent_combat.'+name))
        return stack

    def case(self,root):return dict(name='totalwar_battle',evidence=str(root),parameters={},**CONTEXT)

    def test_totalwar_real_business_order_and_score_tier_postcheck(self):
        with tempfile.TemporaryDirectory()as root,self.patches():
            service=Service(root,[pb.BattleVerifyStateResponse(state=3),FINAL,FINAL,pb.BattleVerifyStateResponse(state=3)])
            result=run_totalwar(service,{})
            self.assertEqual([n for n,_ in service.sent],['AllCharRefresh','TotalWarBattleStart','TotalWarBattleEnd','BattleExit'])
            self.assertEqual(result['highest_score'],'100')
            self.assertEqual(result['reward_tiers'],[dict(id=1,score='50',reached=True)])
            self.assertTrue(result['official_verified_skip'])
            self.assertTrue(all(result['checks'].values()))
            self.assertEqual(len(list(Path(root).glob('permanent-*-claim.private.json'))),4)

    def test_totalwar_resume_replays_native_only_and_never_resends_refresh_start(self):
        with tempfile.TemporaryDirectory()as original,tempfile.TemporaryDirectory()as recovery,self.patches():
            first=Service(original,[pb.BattleVerifyStateResponse(state=3),pb.BattleVerifyStateResponse(state=1)])
            stops=iter([False,False,True]);first.stopped=lambda:next(stops)
            with self.assertRaises(WorkflowFailure):run_totalwar(first,{})
            self.assertEqual([n for n,_ in first.sent],['AllCharRefresh','TotalWarBattleStart'])
            self.assertTrue(permanent_recovery_status(self.case(original))['can_resume'])
            second=Service(recovery,[FINAL,FINAL,pb.BattleVerifyStateResponse(state=3)])
            result=resume_permanent(second,self.case(original))
            self.assertEqual([n for n,_ in second.sent],['TotalWarBattleEnd','BattleExit'])
            self.assertTrue(result['resumed'])
            self.assertTrue(all(result['checks'].values()))
            self.assertEqual(len(list(Path(original).glob('permanent-*-claim.private.json'))),4)

    def test_totalwar_resume_after_refresh_only_never_repeats_refresh_or_enters(self):
        idle=pb.BattleVerifyStateResponse(state=3)
        with tempfile.TemporaryDirectory()as original,tempfile.TemporaryDirectory()as recovery,self.patches():
            first=Service(original,[idle]);stops=iter([False,True]);first.stopped=lambda:next(stops)
            with self.assertRaises(WorkflowFailure):run_totalwar(first,{})
            self.assertEqual([n for n,_ in first.sent],['AllCharRefresh'])
            self.assertTrue(permanent_recovery_status(self.case(original))['can_resume'])
            second=Service(recovery,[idle,FINAL,FINAL,idle])
            result=resume_permanent(second,self.case(original))
            self.assertTrue(result['resumed'])
            self.assertEqual([n for n,_ in second.sent],['TotalWarBattleStart','TotalWarBattleEnd','BattleExit'])

    def test_totalwar_refresh_only_resume_rejects_changed_team_or_missing_receipt(self):
        idle=pb.BattleVerifyStateResponse(state=3)
        for missing in (False,True):
            with self.subTest(missing=missing),tempfile.TemporaryDirectory()as original,tempfile.TemporaryDirectory()as recovery,self.patches():
                first=Service(original,[idle]);stops=iter([False,True]);first.stopped=lambda:next(stops)
                with self.assertRaises(WorkflowFailure):run_totalwar(first,{})
                second=Service(recovery,[idle,FINAL,FINAL,idle]);read=second.read
                if missing:
                    (Path(original)/'permanent-001-AllCharRefresh-response.private.pb').unlink()
                    self.assertFalse(permanent_recovery_status(self.case(original))['can_resume'])
                else:
                    second.read=lambda name,**params:pb.TotalWarDeckInfoResponse(deck_info=[dict(inven_index=999)])if name=='TotalWarDeckInfo'else read(name,**params)
                with self.assertRaises(ValueError):resume_permanent(second,self.case(original))
                self.assertEqual(second.sent,[])

    def test_unknown_sent_phase_cannot_be_resumed_or_reissued(self):
        with tempfile.TemporaryDirectory()as original,tempfile.TemporaryDirectory()as recovery:
            service=Service(original,[]);ledger=ModeLedger(service,'totalwar_battle')
            ledger.context_file(dict(parameters={}))
            ledger.send('BattleEnter',battle_mode=18,battle_deck=1)
            (Path(original)/'permanent-001-BattleEnter-response.private.pb').unlink()
            case=self.case(original)
            self.assertFalse(permanent_recovery_status(case)['can_resume'])
            second=Service(recovery,[])
            with self.assertRaises(ValueError):resume_permanent(second,case)
            self.assertEqual(second.sent,[])

    def test_original_authoritative_state2_also_settles_without_waiting(self):
        with tempfile.TemporaryDirectory()as root,self.patches():
            final=clone(FINAL);final.state=2
            service=Service(root,[pb.BattleVerifyStateResponse(state=3),final,final,pb.BattleVerifyStateResponse(state=3)])
            result=run_totalwar(service,{})
            self.assertTrue(result['official_verified_skip'])
            self.assertEqual([n for n,_ in service.sent],['AllCharRefresh','TotalWarBattleStart','TotalWarBattleEnd','BattleExit'])

    def test_recovery_identity_and_input_fingerprint_are_bound(self):
        with tempfile.TemporaryDirectory()as original,tempfile.TemporaryDirectory()as recovery,self.patches():
            first=Service(original,[pb.BattleVerifyStateResponse(state=3),pb.BattleVerifyStateResponse(state=1)])
            stops=iter([False,False,True]);first.stopped=lambda:next(stops)
            with self.assertRaises(WorkflowFailure):run_totalwar(first,{})
            second=Service(recovery,[]);second.api.client.state_context['account']='another-account'
            with self.assertRaises(ValueError):resume_permanent(second,self.case(original))
            second.api.client.state_context=dict(CONTEXT)
            (Path(original)/'native-input.private.json').write_text('{"tampered":true}','utf8')
            self.assertFalse(permanent_recovery_status(self.case(original))['can_resume'])
            with self.assertRaises(ValueError):resume_permanent(second,self.case(original))
            self.assertEqual(second.sent,[])

    def test_golden_recovery_finishes_original_then_only_remaining_authorized_match(self):
        idle=pb.BattleVerifyStateResponse(state=3)
        final=pb.BattleVerifyStateResponse(state=3,team_type=1,
            blue_char_info=[dict(inven_index=10,id=100,costume_inven_index=11,costume_id=101,hp=1)],
            red_char_info=[dict(inven_index=20,id=200,costume_inven_index=21,costume_id=201)])
        with tempfile.TemporaryDirectory()as original,tempfile.TemporaryDirectory()as recovery:
            first=GoldenService(original,[idle,pb.BattleVerifyStateResponse(state=1)])
            stops=iter([False,True]);first.stopped=lambda:next(stops)
            with self.assertRaises(WorkflowFailure):run_colosseum(first,dict(count=2))
            case=dict(name='colosseum_battle',evidence=original,parameters=dict(count=2),**CONTEXT)
            self.assertTrue(permanent_recovery_status(case)['can_resume'])
            second=GoldenService(recovery,[final,final,idle,idle,final,final,final,idle])
            result=resume_permanent(second,case)
            self.assertTrue(result['resumed'])
            self.assertEqual(second.settled,2)
            self.assertEqual([n for n,_ in second.sent],['ColosseumBattleEnd','BattleExit',
                'ColosseumBattleMatching','ColosseumBattleStart','ColosseumBattleEnd','BattleExit'])
            self.assertEqual(len(list(Path(original).glob('permanent-*-claim.private.json'))),8)

    def test_missing_original_phase_number_disables_recovery(self):
        with tempfile.TemporaryDirectory()as original:
            service=GoldenService(original,[]);ledger=ModeLedger(service,'colosseum_battle')
            ledger.context_file(dict(parameters=dict(count=1)))
            ledger.send('ColosseumBattleMatching',is_reload=False);ledger.send('ColosseumBattleStart',enemy_owner_index=77)
            (Path(original)/'permanent-001-ColosseumBattleMatching-claim.private.json').unlink()
            case=dict(name='colosseum_battle',evidence=original,parameters=dict(count=1),**CONTEXT)
            status=permanent_recovery_status(case)
            self.assertFalse(status['can_resume']);self.assertIn('编号',status['reason'])

    def test_roguelike_relic_change_remove_use_event_choice_not_reward_route(self):
        for state in(6,7):
            with self.subTest(state=state),tempfile.TemporaryDirectory()as directory:
                before=pb.EvilCastleRogueLikeInfoResponse(season=1,state_info=dict(state=state),relic_info=[dict(inven_index=20,id=55)])
                after=pb.EvilCastleRogueLikeInfoResponse(season=1,state_info=dict(state=0))
                service=Mock();service.api.client=NS(directory=Path(directory),state_context=CONTEXT)
                service.tables.rows.return_value={1:NS()}
                service.read.side_effect=[before,after]
                service.mutation.return_value=pb.EvilCastleRogueLikeEventChoiceResponse(state_info=after.state_info,
                    event_reward_info=dict(remove_relic_info=before.relic_info))
                service.export.side_effect=lambda v:v;service.verified.side_effect=lambda n,v,c:dict(v,checks=c)
                result=_roguelike(service,'roguelike_choice',dict(type=2,id=55))
                self.assertIn('event_removed_relics',result['checks'])
                self.assertEqual(service.mutation.call_args.args,('EvilCastleRogueLikeEventChoice',))
                self.assertEqual(service.mutation.call_args.kwargs['request'],pb.EvilCastleRogueLikeEventChoiceRequest(type=2,id=55))

    def test_roguelike_event_target_requires_correct_phase_type_and_owned_relic(self):
        for state,kind,ident in((5,2,55),(6,1,55),(7,2,99)):
            with self.subTest(state=state,kind=kind,ident=ident),tempfile.TemporaryDirectory()as directory:
                service=Mock();service.api.client=NS(directory=Path(directory),state_context=CONTEXT)
                service.tables.rows.return_value={1:NS()}
                service.read.return_value=pb.EvilCastleRogueLikeInfoResponse(state_info=dict(state=state),relic_info=[dict(inven_index=20,id=55)])
                with self.assertRaises(ValueError):_roguelike(service,'roguelike_choice',dict(type=kind,id=ident))
                service.mutation.assert_not_called()


if __name__=='__main__':unittest.main()
