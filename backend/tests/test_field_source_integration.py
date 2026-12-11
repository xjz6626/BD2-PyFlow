"""Source policy integration, immutable replay and mode4 proof dispatch."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import protos_pb2 as pb
from battle_engine.initialization import INITIALIZATION_PROOF
from battle_engine.native_pve import encoded
from battle_engine.permanent import (FieldPlan,NativeFieldDriver,SOURCE_TERMINAL_MODES,source_terminal_policy,
    source_terminal_state_matches,source_boundary_matches,field_terminal_boundary,verified_death_events)
from battle_engine.roguelike import RoguePlan
from field_source_deaths import DEATH_POLICY
from test_field_source_deaths import Fixture,snapshot,remote


class FieldSourceIntegrationTests(unittest.TestCase):
    def setUp(self):
        guard=patch('socket.socket',side_effect=AssertionError('Source integration tests cannot access the game'))
        guard.start();self.addCleanup(guard.stop)
    def driver(self,mode,directory='.'):
        plan=RoguePlan(mode,206,stage_index=1)if mode in(21,27)else FieldPlan(mode,206,1,1,206,1)
        return NativeFieldDriver(plan,{},directory)
    def test_exact_source_modes_and_terminal_poll_count_preserve_other_modes(self):
        self.assertEqual(SOURCE_TERMINAL_MODES,frozenset((2,4,5,7,16,19,20,21,27)))
        for mode in SOURCE_TERMINAL_MODES:
            driver=self.driver(mode);self.assertFalse(driver.requires_round_verification)
            self.assertEqual(driver.terminal_verification_attempts,30)
            self.assertTrue(source_terminal_policy(mode).startswith('tower_'if mode in(16,19,20)else'field_'))
        other=NativeFieldDriver(SimpleNamespace(mode=6),{},'.')
        self.assertTrue(other.requires_round_verification);self.assertEqual(other.terminal_verification_attempts,1)
        with self.assertRaises(ValueError):source_terminal_policy(6)
    def test_true_terminal_only_and_any_provided_side_remain_strict(self):
        terminal=snapshot(2,0,1)
        self.assertTrue(source_terminal_state_matches(pb.BattleVerifyStateResponse(state=3),terminal))
        for state in(0,1,2,4):self.assertFalse(source_terminal_state_matches(pb.BattleVerifyStateResponse(state=state),terminal))
        self.assertFalse(source_terminal_state_matches(pb.BattleVerifyStateResponse(state=3,team_type=1),terminal))
        for change in('partial','hp','duplicate'):
            value=remote(terminal)
            if change=='partial':del value.red_char_info[:]
            elif change=='hp':value.red_char_info[0].hp+=1
            else:value.red_char_info.append(value.red_char_info[0])
            self.assertFalse(source_terminal_state_matches(value,terminal))
        terminal['result']=0;self.assertFalse(source_terminal_state_matches(pb.BattleVerifyStateResponse(state=3),terminal))
    def test_legacy_complete_hp_proof_does_not_invent_a_missing_native_turn(self):
        terminal=snapshot(2,0,1);state=remote(terminal);terminal.pop('turn')
        self.assertTrue(source_terminal_state_matches(state,terminal))
        self.assertFalse(source_terminal_state_matches(pb.BattleVerifyStateResponse(state=3),terminal))
    def test_native_initialization_metadata_is_exact_and_legacy_absence_is_preserved(self):
        driver=self.driver(7);entered=pb.BattleEnterResponse(battle_deck=206,engine_type=pb.BATTLE_ENGINE_V2)
        value=dict(source_enter=encoded(entered),source_entry_world_buff=None,verification_policy=source_terminal_policy(7))
        self.assertTrue(source_boundary_matches(value,entered,driver.plan))
        value['source_initialization']=dict(INITIALIZATION_PROOF)
        self.assertTrue(source_boundary_matches(value,entered,driver.plan))
        value['source_initialization']['is_battle_playing']=False
        self.assertFalse(source_boundary_matches(value,entered,driver.plan))
    def test_begin_uses_original_selection_directory_and_source_world_echo(self):
        with tempfile.TemporaryDirectory()as temp:
            f=Fixture(Path(temp));target=Path(temp)/'fresh';target.mkdir()
            driver=self.driver(4,target);driver.source_selection_directory=f.root
            entered=pb.BattleEnterResponse.FromString((f.root/'combat-received-enter.private.pb').read_bytes());seen={}
            def write(command,**kwargs):
                seen.update(kwargs);driver.action=dict(kind='round',entry_world_buff=encoded(entered.event_schedule_info))
            with patch.object(driver,'_write',side_effect=write):driver.begin(entered,pb.SupporterBattleInfoResponse())
            self.assertEqual(seen['selection_draws'],[49]);self.assertFalse(list(target.iterdir()))
            def wrong(*args,**kwargs):driver.action=dict(kind='round',entry_world_buff=None)
            with patch.object(driver,'_write',side_effect=wrong),self.assertRaisesRegex(ValueError,'world buff'):
                driver.begin(entered,pb.SupporterBattleInfoResponse())
    def test_changed_original_draws_fail_before_creating_new_trace(self):
        with tempfile.TemporaryDirectory()as temp:
            f=Fixture(Path(temp));target=Path(temp)/'fresh';target.mkdir()
            driver=self.driver(4,target);driver.source_selection_directory=f.root
            driver.action=dict(kind='round',turn=1,request=encoded(pb.BattleStartRequest(battle_index=206)),selection_draws=[50])
            with self.assertRaisesRegex(ValueError,'source auto-selection'):driver.next_round()
            self.assertFalse(list(target.iterdir()))
    def ready_terminal(self,f):
        driver=NativeFieldDriver(f.plan,{},f.target);driver.source_original_directory=f.root;driver.source_selection_directory=f.root
        driver.source_enter=pb.BattleEnterResponse.FromString((f.root/'combat-received-enter.private.pb').read_bytes())
        driver.source_entry_world_buff=encoded(driver.source_enter.event_schedule_info)
        driver.last_request=pb.BattleStartRequest.FromString((f.root/'combat-request-turn-2.private.pb').read_bytes())
        driver.last_response=pb.BattleStartResponse.FromString((f.root/'combat-received-turn-2.private.pb').read_bytes());driver.death_turn=2
        driver.action=dict(kind='terminal',state=deepcopy(f.boundary['snapshot']),death_event_schema=1,death_events=deepcopy(f.boundary['death_events']),
            entry_world_buff=driver.source_entry_world_buff,source_initialization=dict(INITIALIZATION_PROOF))
        driver._save_boundary()
        self.assertTrue(driver.verify_server_state(pb.BattleVerifyStateResponse(state=3)))
        return driver
    def test_live_driver_boundary_link_dispatches_mode4_source_death_proof_without_touching_legacy(self):
        with tempfile.TemporaryDirectory()as temp:
            f=Fixture(Path(temp));legacy=(f.root/'native-boundary.private.json').read_bytes();self.ready_terminal(f)
            location,boundary=field_terminal_boundary(f.root)
            self.assertEqual(location,f.target.resolve());self.assertEqual(boundary['death_verification_policy'],DEATH_POLICY)
            self.assertEqual(boundary['source_initialization'],INITIALIZATION_PROOF)
            self.assertEqual(verified_death_events(f.root,f.claims,boundary)['defeated_chars'],[80060])
            self.assertEqual((f.root/'native-boundary.private.json').read_bytes(),legacy)
    def test_normal_hunt_and_hunting_ground_native_boundaries_keep_confirmed_deaths_after_revival(self):
        for mode in(2,5):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory()as temp:
                f=Fixture(Path(temp),mode=mode);legacy=(f.root/'native-boundary.private.json').read_bytes();self.ready_terminal(f)
                location,boundary=field_terminal_boundary(f.root)
                self.assertEqual(location,f.target.resolve());self.assertEqual(boundary['death_verification_policy'],DEATH_POLICY)
                self.assertEqual(verified_death_events(f.root,f.claims,boundary)['defeated_chars'],[80060])
                self.assertEqual((f.root/'native-boundary.private.json').read_bytes(),legacy)
    def test_nested_exploration_and_castle_children_link_only_to_distinct_sibling_job(self):
        for prefix in('exploration-battle-0001','event-battle-0001'):
            with self.subTest(prefix=prefix),tempfile.TemporaryDirectory()as temp:
                base=Path(temp);f=Fixture(base);parent=base/'original-job';parent.mkdir();nested=parent/prefix
                f.root.rename(nested);f.root=nested;self.ready_terminal(f)
                location,boundary=field_terminal_boundary(f.root)
                self.assertEqual(location,f.target.resolve());self.assertEqual(verified_death_events(f.root,f.claims,boundary)['defeated_chars'],[80060])
    def test_changed_source_link_and_unknown_death_policy_fail_closed(self):
        with tempfile.TemporaryDirectory()as temp:
            f=Fixture(Path(temp));self.ready_terminal(f);location,boundary=field_terminal_boundary(f.root)
            wrong=dict(boundary,death_verification_policy='invented')
            with self.assertRaisesRegex(ValueError,'Unknown'):verified_death_events(f.root,f.claims,wrong)
            path=location/'native-boundary.private.json';changed=json.loads(path.read_text());changed['snapshot']['result']=2
            path.write_text(json.dumps(changed),'utf8')
            with self.assertRaisesRegex(ValueError,'boundary link'):field_terminal_boundary(f.root)
    def test_wrong_world_or_initialization_never_overwrites_a_valid_boundary(self):
        for change in('world','initialization'):
            with self.subTest(change=change),tempfile.TemporaryDirectory()as temp:
                f=Fixture(Path(temp));driver=self.ready_terminal(f);old=(f.target/'native-boundary.private.json').read_bytes()
                if change=='world':driver.action['entry_world_buff']=None
                else:driver.action['source_initialization']['is_battle_playing']=False
                with self.assertRaises(ValueError):driver._save_boundary()
                self.assertEqual((f.target/'native-boundary.private.json').read_bytes(),old)
    def test_replay_cannot_set_boundary_directory_to_original(self):
        with tempfile.TemporaryDirectory()as temp:
            f=Fixture(Path(temp));driver=self.ready_terminal(f);driver.boundary_directory=f.root
            old=(f.root/'native-boundary.private.json').read_bytes()
            with self.assertRaisesRegex(ValueError,'overwrite original'):driver._save_boundary()
            self.assertEqual((f.root/'native-boundary.private.json').read_bytes(),old)


if __name__=='__main__':unittest.main()
