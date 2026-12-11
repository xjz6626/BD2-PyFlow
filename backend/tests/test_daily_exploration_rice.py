"""Offline shared rice-budget orchestration; battle execution is a local fake."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from backend.tests.test_daily_resources_v2 import LocalDailyV2,parameters
from assistant_daily import (run_daily,load_daily_checkpoint,validate_daily_resume,
    DailyExecutionFailure,DailyPlanError,_save,_mutations)
from game_catalog import NameCatalog
import protos_pb2 as pb


class ExplorationDaily(LocalDailyV2):
    wanted=3
    chunk=3
    pause=False
    wrong_result=False

    def run(self,name,params):
        if name!='daily_explore':return super().run(name,params)
        self.executed.append((name,dict(params)))
        cp=self.daily_checkpoint;step=next(s for s in cp['steps'] if s['name']==name)
        before=step.get('exploration_rice_spent',0)
        remaining=max(0,cp['budget']['free_rice_limit']-cp['budget']['free_rice_spent']) if cp['budget'].get('exploration_rice_included') is True else 0
        amount=min(self.chunk,max(0,self.wanted-before),remaining,self.balances[21])
        if amount:
            self.emit('BattleEnd',pb.BattleEndResponse(),pb.BattleEndRequest())
            self.balances[21]-=amount
            step['exploration_rice_spent']=before+amount
            cp['budget']['free_rice_spent']=sum(s.get('rice_spent',0)+s.get('exploration_rice_spent',0) for s in cp['steps'])
            _save(cp)
        return dict(actual_free_rice=(before+amount+1 if self.wrong_result else before+amount),
            skipped=not(before+amount),partial=self.pause,
            reason='Offline bounded exploration rice fixture')


class DailyExplorationRiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()

    def test_exploration_alone_freezes_its_own_free_rice_baseline(self):
        with tempfile.TemporaryDirectory() as temp:
            service=ExplorationDaily(Path(temp),self.catalog,rice=12)
            result=run_daily(service,parameters('daily_explore',rice_mode='budget',rice_budget=3))
            self.assertEqual(result['summary']['free_rice_budget'],3)
            self.assertEqual(result['summary']['free_rice_spent'],3)
            self.assertEqual(result['summary']['exploration_free_rice_spent'],3)
            self.assertEqual(service.balances[21],9)
            cp=load_daily_checkpoint(temp)
            self.assertIs(cp['budget']['exploration_rice_included'],True)
            self.assertEqual(cp['initial_free_resources']['21'],12)
            validate_daily_resume(cp,cp['parameters'],account='test-a',data_version='v1')

    def test_exploration_and_sweep_share_one_cap_before_claims(self):
        with tempfile.TemporaryDirectory() as temp:
            service=ExplorationDaily(Path(temp),self.catalog,rice=20);service.reward_rice=100
            result=run_daily(service,parameters('mail','daily_hunt','daily_explore',rice_mode='budget',rice_budget=9))
            self.assertEqual([n for n,_ in service.executed],['daily_explore','hunt','mail'])
            self.assertEqual(result['summary']['free_rice_spent'],9)
            self.assertEqual(result['summary']['exploration_free_rice_spent'],3)
            self.assertEqual(service.balances[21],111)
            cp=load_daily_checkpoint(temp)
            validate_daily_resume(cp,cp['parameters'],account='test-a',data_version='v1')

    def test_zero_budget_never_spends_current_or_later_claimed_rice(self):
        with tempfile.TemporaryDirectory() as temp:
            service=ExplorationDaily(Path(temp),self.catalog,rice=20);service.reward_rice=100
            result=run_daily(service,parameters('daily_explore','mail',rice_mode='budget',rice_budget=0))
            self.assertEqual(result['summary']['free_rice_spent'],0)
            self.assertEqual(result['steps'][0]['status'],'skipped')
            self.assertEqual(service.balances[21],120)
            self.assertFalse(any(r['path']=='/BattleEnd' for r in service.api.client.rows))

    def test_partial_continuation_keeps_previous_spend_without_double_counting(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);first=ExplorationDaily(root/'first',self.catalog,rice=20)
            first.chunk=2;first.pause=True
            p=parameters('daily_explore','mail',rice_mode='budget',rice_budget=6)
            initial=run_daily(first,p)
            self.assertEqual(initial['steps'][0]['status'],'partial')
            self.assertEqual(initial['summary']['free_rice_spent'],2)
            self.assertNotIn('mail',[n for n,_ in first.executed])
            second=ExplorationDaily(root/'second',self.catalog,rice=18)
            result=run_daily(second,p,resume_from=root/'first')
            self.assertEqual(result['summary']['free_rice_spent'],3)
            self.assertEqual(result['steps'][0]['exploration_rice_spent'],3)
            self.assertEqual(second.balances[21],17)

    def test_inconsistent_result_does_not_mark_step_completed(self):
        with tempfile.TemporaryDirectory() as temp:
            service=ExplorationDaily(Path(temp),self.catalog,rice=20);service.wrong_result=True
            with self.assertRaises(DailyExecutionFailure):
                run_daily(service,parameters('daily_explore','mail',rice_mode='budget',rice_budget=3))
            cp=load_daily_checkpoint(temp)
            self.assertEqual(cp['budget']['free_rice_spent'],3)
            self.assertEqual(cp['steps'][0]['status'],'uncertain')
            self.assertNotIn('mail',[n for n,_ in service.executed])

    def test_old_frozen_checkpoint_does_not_gain_an_exploration_allowance(self):
        with tempfile.TemporaryDirectory() as temp:
            service=ExplorationDaily(Path(temp),self.catalog,rice=20)
            run_daily(service,parameters('daily_explore',rice_mode='budget',rice_budget=0))
            cp=load_daily_checkpoint(temp);cp['budget'].pop('exploration_rice_included')
            validate_daily_resume(cp,cp['parameters'],account='test-a',data_version='v1')
            cp['steps'][0]['exploration_rice_spent']=1;cp['budget']['free_rice_spent']=1
            with self.assertRaises(DailyPlanError):
                validate_daily_resume(cp,cp['parameters'],account='test-a',data_version='v1')

    def test_changed_marker_counter_or_total_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            service=ExplorationDaily(Path(temp),self.catalog,rice=20)
            run_daily(service,parameters('daily_explore',rice_mode='budget',rice_budget=3))
            original=load_daily_checkpoint(temp)
            for change in ('false_marker','integer_marker','bool_counter','negative_counter','wrong_total','over_cap'):
                with self.subTest(change=change):
                    cp=deepcopy(original)
                    if change=='false_marker':cp['budget']['exploration_rice_included']=False
                    elif change=='integer_marker':cp['budget']['exploration_rice_included']=1
                    elif change=='bool_counter':cp['steps'][0]['exploration_rice_spent']=True
                    elif change=='negative_counter':cp['steps'][0]['exploration_rice_spent']=-1
                    elif change=='wrong_total':cp['budget']['free_rice_spent']=2
                    else:cp['steps'][0]['exploration_rice_spent']=4;cp['budget']['free_rice_spent']=4
                    with self.assertRaises(DailyPlanError):
                        validate_daily_resume(cp,cp['parameters'],account='test-a',data_version='v1')

    def test_missing_free_balance_stops_before_exploration(self):
        with tempfile.TemporaryDirectory() as temp:
            service=ExplorationDaily(Path(temp),self.catalog,rice=None)
            with self.assertRaises(DailyExecutionFailure):run_daily(service,parameters('daily_explore'))
            self.assertEqual(service.executed,[])

    def test_hunting_ground_read_is_not_a_mutation(self):
        self.assertEqual(_mutations([dict(path='/HuntingGroundInfo')]),[])


if __name__=='__main__':unittest.main()
