"""A settled original Rogue battle resumes only read-only postconditions."""
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch,call

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_permanent_recovery import resume_permanent
from battle_engine.native_pve import encoded
from battle_engine.roguelike import RoguePlan


class SettledRoguePostcheckTests(unittest.TestCase):
    def run_postcheck(self,state):
        before=pb.EvilCastleRogueLikeInfoResponse(season=32,rogue_like_gold=100,
            state_info=dict(floor=1,room=1,state=3))
        after=pb.EvilCastleRogueLikeInfoResponse(season=32,rogue_like_gold=120,
            state_info=dict(floor=1,room=1,state=1))
        ended=pb.BattleEndResponse(battle_result=1,rogue_like_gold=20,
            evile_castle_rogue_like_state_info=after.state_info)
        service=NS(api=NS(client=NS(state_context={})),export=lambda value:value,
            verified=lambda name,value,checks:dict(value,verification=dict(
                level='business_postconditions',checks=list(checks))),
            read=Mock(side_effect=[after,state]),mutation=Mock())
        plan=RoguePlan(21,9001128,stage_index=1)
        case=dict(name='roguelike_battle',evidence='original',parameters={})
        with patch('assistant_permanent_recovery.permanent_recovery_case',return_value=case),\
                patch('assistant_permanent_recovery._field_session',return_value=(
                    Path('original'),dict(before=encoded(before)),plan,{},dict(end={},exit={}))),\
                patch('assistant_permanent_recovery.field_terminal_proof',return_value=dict(end_response=ended)),\
                patch('assistant_permanent_recovery.resume_field')as native:
            try:
                return resume_permanent(service,case)
            finally:
                native.assert_not_called();service.mutation.assert_not_called()
                self.assertEqual(service.read.call_args_list,[call('EvilCastleRogueLikeInfo'),call('BattleVerifyState')])

    def test_accepted_end_exit_need_only_current_info_and_idle(self):
        result=self.run_postcheck(pb.BattleVerifyStateResponse(state=3))
        self.assertTrue(result['verified']);self.assertTrue(result['resumed'])
        self.assertTrue(result['checks']['idle'])

    def test_complete_old_end_does_not_authorize_closing_a_new_active_battle(self):
        with self.assertRaisesRegex(ValueError,'后查尚未一致'):
            self.run_postcheck(pb.BattleVerifyStateResponse(state=1))


if __name__=='__main__':unittest.main()
