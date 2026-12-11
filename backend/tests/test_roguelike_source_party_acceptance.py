"""Independent new-run labels never turn a missing old run into completion."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from permanent_combat_rules import signature

SCRIPT=Path(__file__).resolve().parents[2]/'local-validation/2026-11-17/todo-completion/accept-roguelike-source-default-party.py'


class NewSourcePartyAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec=importlib.util.spec_from_file_location('strict_new_source_party_acceptance',SCRIPT)
        cls.module=importlib.util.module_from_spec(spec)
        with patch('requests.sessions.Session.request',side_effect=AssertionError('No HTTP')):
            spec.loader.exec_module(cls.module)

    def setup_run(self,directory,actions):
        m=self.module;root=Path(directory)
        def save(name,value):(root/name).write_text(json.dumps(value),'utf8')
        progress=dict(label_prefix=m.PREFIX,new_entry_limit=1,actions=actions,
            battle_completed=False,reward_after_battle=False,complete=False)
        save(m.PROGRESS,progress)
        empty=pb.EvilCastleRogueLikeInfoResponse(state_info={},season=32,regular_season=5,max_try_level=7)
        after=dict(last_after_signature=signature(empty),last_after_season=32,last_after_level=0,
            actions=actions,battle_completed=False,reward_after_battle=False,complete=False)
        fresh=dict(states=dict(EvilCastleRogueLikeInfo=m.M.payload(empty)))
        return NS(DIRECTORY=root,save=save),after,fresh,dict(closure_proof=dict(current_empty_sha256=signature(empty)))

    def test_reappearing_empty_state_cannot_send_a_second_enter_or_append_an_intent(self):
        m=self.module
        with tempfile.TemporaryDirectory()as d:
            actions=[dict(label=m.PREFIX+'001',name='roguelike_enter',parameters=dict(level=1),finished=True)]
            api,audited,fresh,predecessor=self.setup_run(d,actions)
            frozen=(Path(d)/m.PROGRESS).read_bytes()
            with patch.object(m,'A',api),patch.object(m,'NameCatalog',return_value=NS(tables=NS())),\
                    patch.object(m,'frozen_predecessor',return_value=predecessor),\
                    patch.object(m.P,'rescue_progress',return_value=audited),\
                    patch.object(m.C,'panel',return_value=fresh),patch.object(m.C,'go')as send,\
                    patch.object(m.M,'rogue_next',return_value=('roguelike_enter',dict(level=1),'enter')):
                with self.assertRaisesRegex(AssertionError,'Enter only once'):m.run(25)
            send.assert_not_called()
            stored=json.loads((Path(d)/m.PROGRESS).read_text('utf8'))
            self.assertEqual(stored['actions'],actions)
            self.assertFalse((Path(d)/m.OLD_PROGRESS).exists())

    def test_new_finite_progress_requires_the_distinct_allowlisted_prefix_and_one_enter(self):
        m=self.module;api=NS()
        for prefix in ('permanent-rogue-source-default-party-',):
            result=m.P.rescue_progress(api,dict(label_prefix=prefix,actions=[]),NS())
            self.assertFalse(result['complete'])
        for prefix in ('permanent-rogue-source-',m.PREFIX+'extra-'):
            with self.subTest(prefix=prefix),self.assertRaisesRegex(AssertionError,'Unknown rescue'):
                m.P.rescue_progress(api,dict(label_prefix=prefix,actions=[]),NS())
        with self.assertRaisesRegex(AssertionError,'replacement run'):
            m.P.rescue_progress(api,dict(label_prefix=m.PREFIX,actions=[dict(name='roguelike_enter')]*2),NS())

    def test_missing_old_closure_cannot_authorize_any_new_live_sync(self):
        m=self.module
        with patch.object(m,'frozen_predecessor',side_effect=AssertionError('No exact old closure')),\
                patch.object(m.C,'panel')as panel,patch.object(m.C,'go')as send:
            with self.assertRaisesRegex(AssertionError,'No exact old closure'):m.run(25)
        panel.assert_not_called();send.assert_not_called()

    def test_cancelled_battle_retains_failed_intent_without_claiming_battle_or_reward(self):
        m=self.module
        entry=dict(label=m.PREFIX+'001',name='roguelike_battle',parameters={},finished=False)
        cancelled=dict(cancelled=True,battle=False,battle_completed=False,run_preserved=True,
            cancellation_job_id='cancel-job',before_signature='room',after_signature='room',
            after_season=32,after_level=1)
        with patch.object(m.P,'cancelled_rescue_battle',return_value=cancelled),\
                patch.object(m.P,'completed')as completed:
            progress=m.P.rescue_progress(NS(),dict(label_prefix=m.PREFIX,actions=[entry]),NS())
        completed.assert_not_called()
        self.assertFalse(progress['battle_completed']);self.assertFalse(progress['reward_after_battle'])
        self.assertFalse(progress['complete']);self.assertFalse(entry['finished'])
        self.assertTrue(entry['cancelled']);self.assertEqual(entry['cancelled_by'],'cancel-job')
        self.assertEqual(progress['last_after_signature'],'room')

    def test_source_cancel_only_permits_contiguous_new_room_battle_and_actual_reward(self):
        m=self.module
        entries=[dict(label=m.PREFIX+str(n).zfill(3),name=name,parameters={})for n,name in
                 ((1,'roguelike_battle'),(2,'roguelike_battle'),(3,'roguelike_select'))]
        cancelled=dict(cancelled=True,battle=False,cancellation_job_id='cancel-job',
            before_signature='room',after_signature='room',after_season=32,after_level=1)
        battle=dict(battle=True,explicit_reward=False,after_pending_choice=True,
            before_signature='room',after_signature='choice',after_season=32,after_level=1)
        reward=dict(battle=False,explicit_reward=True,after_pending_choice=False,
            before_signature='choice',after_signature='reward',after_season=32,after_level=1)
        with patch.object(m.P,'cancelled_rescue_battle',side_effect=[cancelled,None,None]),\
                patch.object(m.P,'completed',side_effect=[battle,reward]):
            progress=m.P.rescue_progress(NS(),dict(label_prefix=m.PREFIX,actions=entries),NS())
        self.assertTrue(progress['complete']);self.assertFalse(entries[0]['finished'])
        self.assertTrue(entries[1]['finished']);self.assertTrue(entries[2]['finished'])
        changed=dict(battle,before_signature='another-room')
        with patch.object(m.P,'cancelled_rescue_battle',side_effect=[cancelled,None]),\
                patch.object(m.P,'completed',return_value=changed):
            with self.assertRaisesRegex(AssertionError,'intervened'):
                m.P.rescue_progress(NS(),dict(label_prefix=m.PREFIX,actions=entries[:2]),NS())


if __name__=='__main__':unittest.main()
