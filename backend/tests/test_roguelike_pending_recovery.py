"""Lobby pending 3/9 entry, immutable recovery context and exact Start deck."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_permanent_recovery import _field_session, field_recovery_status, field_terminal_proof
from battle_engine.native_pve import encoded
from battle_engine.roguelike import RoguePlan
from event_combat import fingerprint
from permanent_combat_rules import signature


class RogueLikePendingRecoveryTests(unittest.TestCase):
    def create(self, root, mode=27, *, enter_mode=None, state=None, start_index=9007600, settled=False):
        plan=RoguePlan(mode,9007600,stage_index=30)
        before=pb.EvilCastleRogueLikeInfoResponse(level=10,battle_level=1,
            state_info=dict(state=(9 if mode==27 else 3)if state is None else state,floor=30,room=1))
        data=dict(runtime=dict(mode=mode,battle_index=30,roguelike=encoded(before)))
        context=dict(account='offline-account',data_version='offline-version')
        saved=dict(plan=plan.__dict__,before=encoded(before),context=context,native_input_sha256=signature(data))
        (root/'native-input.private.json').write_text(json.dumps(data),'utf8')
        (root/'permanent-field-context.private.json').write_text(json.dumps(saved),'utf8')
        def phase(name, request, response):
            raw=request.SerializeToString(deterministic=True)
            (root/('combat-request-'+name+'.private.pb')).write_bytes(raw)
            (root/('combat-received-'+name+'.private.pb')).write_bytes(response.SerializeToString())
            claim=dict(phase=name,plan=plan.__dict__,context=context,request_sha256=hashlib.sha256(raw).hexdigest())
            (root/('combat-send-'+name+'.private.json')).write_text(json.dumps(claim),'utf8')
        enter=pb.BattleEnterRequest(**plan.enter_parameters())
        if enter_mode is not None:enter.battle_mode=enter_mode
        phase('enter',enter,pb.BattleEnterResponse(battle_deck=plan.battle_deck,engine_type=pb.BATTLE_ENGINE_V2))
        start=pb.BattleStartRequest(battle_index=start_index)
        response=pb.BattleStartResponse(battle_random_seed=-7)
        phase('turn-1',start,response)
        if settled:
            phase('end',pb.BattleEndRequest(pack_id=3003,battle_result=1),pb.BattleEndResponse(battle_result=1))
            phase('exit',pb.BattleExitRequest(),pb.BattleExitResponse())
            snapshot=dict(result=1,teams=dict(
                blue=dict(units=[dict(unique_index=1,char=100,inventory=10,position=0,hp=10)]),
                red=dict(units=[dict(unique_index=2,char=80060,inventory=0,position=0,hp=0)])))
            boundary=dict(request_sha256=fingerprint(start),response_sha256=fingerprint(response),snapshot=snapshot)
            (root/'native-boundary.private.json').write_text(json.dumps(boundary),'utf8')
            final=pb.BattleVerifyStateResponse(state=3,team_type=1,blue_char_info=[
                dict(unique_index=1,id=100,inven_index=10,grid_index=0,hp=10)],red_char_info=[
                dict(unique_index=2,id=80060,grid_index=0,hp=0)])
            (root/'permanent-final-verified.private.pb').write_bytes(final.SerializeToString())
        return plan,data,saved

    def test_normal_and_crystal_pending_sessions_keep_their_own_mode(self):
        for mode in (21,27):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory()as temporary:
                root=Path(temporary);plan,_,_=self.create(root,mode)
                self.assertEqual(_field_session(root)[2],plan)
                self.assertTrue(field_recovery_status(root)['can_resume'])

    def test_old_crystal_network21_cannot_be_reinterpreted_or_rewritten(self):
        with tempfile.TemporaryDirectory()as temporary:
            root=Path(temporary);self.create(root,enter_mode=21)
            original={p.name:p.read_bytes()for p in root.iterdir()}
            self.assertFalse(field_recovery_status(root)['can_resume'])
            self.assertEqual({p.name:p.read_bytes()for p in root.iterdir()},original)

    def test_legacy_plan21_with_state9_also_refuses_resume(self):
        with tempfile.TemporaryDirectory()as temporary:
            root=Path(temporary);self.create(root,mode=21,state=9)
            with self.assertRaisesRegex(ValueError,'Lobby'):_field_session(root)

    def test_native_mode_floor_and_original_run_snapshot_must_all_match(self):
        for field in ('mode','battle_index','roguelike'):
            with self.subTest(field=field),tempfile.TemporaryDirectory()as temporary:
                root=Path(temporary);_,data,saved=self.create(root)
                data['runtime'][field]={'mode':21,'battle_index':31,'roguelike':encoded(pb.EvilCastleRogueLikeInfoResponse())}[field]
                saved['native_input_sha256']=signature(data)
                (root/'native-input.private.json').write_text(json.dumps(data),'utf8')
                (root/'permanent-field-context.private.json').write_text(json.dumps(saved),'utf8')
                with self.assertRaisesRegex(ValueError,'原输入'):_field_session(root)

    def test_network_start_uses_room_deck_and_never_local_floor(self):
        with tempfile.TemporaryDirectory()as temporary:
            root=Path(temporary);self.create(root,start_index=30)
            with self.assertRaisesRegex(ValueError,'网络回合索引'):_field_session(root)

    def test_terminal_proof_remains_bound_to_matching_entry_mode_and_deck(self):
        for mode in (21,27):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory()as temporary:
                root=Path(temporary);self.create(root,mode,settled=True)
                proof=field_terminal_proof(root)
                self.assertEqual((proof['field_plan']['mode'],proof['field_plan']['stage_index'],
                    proof['field_plan']['battle_deck'],proof['battle_result']),(mode,30,9007600,1))

    def test_settled_files_do_not_bypass_wrong_original_network_mode(self):
        with tempfile.TemporaryDirectory()as temporary:
            root=Path(temporary);self.create(root,enter_mode=21,settled=True)
            with self.assertRaisesRegex(ValueError,'进入关卡'):
                field_terminal_proof(root)

    def test_pending_room_rejects_field_monster_identity(self):
        for field in ('group_id','monster_id'):
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,'field monster'):
                RoguePlan(27,9007600,stage_index=30,**{field:1})


if __name__=='__main__':unittest.main()
