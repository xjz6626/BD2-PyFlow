"""Daily defaults and public settings contracts; no game requests or spending."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from assistant_service import DAILY_DEFAULTS,ROUTINE_IDS,AssistantCondition,normalize,settings
from daily_resources import REWARDS
from game_catalog import NameCatalog
from webui import WebController,create_app


class DailyExpandedSettingsTests(unittest.TestCase):
    def config(self,**changes):
        value=deepcopy(DAILY_DEFAULTS);value.update(changes);return value

    def test_default_free_resources_and_optional_relationship_spending(self):
        value=normalize('daily_run',self.config())
        self.assertTrue({'daily_hunt','daily_torch','arena'}<=set(value['steps']))
        self.assertEqual([value[k] for k in ('rice_mode','torch_mode','arena_mode')],['all']*3)
        self.assertEqual((value['hunt_group_id'],value['hunt_id'],value['arena_tickets']),(2,1,1))
        self.assertTrue(value['torch_auto']);self.assertFalse(value['dating_buy_deco'])
        self.assertFalse({'daily_dating','daily_friendship'}&set(value['steps']))

    def test_old_workflow_stays_bounded_while_old_saved_defaults_upgrade(self):
        old=dict(steps=['home','daily_hunt'],hunt_group_id=2,hunt_id=2,rice_budget=30)
        self.assertEqual(normalize('daily_run',old),old)
        upgraded=settings(dict(routine_steps=[],daily=old))['daily']
        self.assertEqual(upgraded['hunt_id'],2);self.assertEqual(upgraded['rice_budget'],30)
        self.assertEqual(upgraded['rice_mode'],'all');self.assertIn('daily_torch',upgraded['steps']);self.assertIn('arena',upgraded['steps'])
        self.assertFalse(upgraded['dating_buy_deco'])

    def test_complete_explicit_budget_settings_are_preserved(self):
        value=self.config(rice_mode='budget',rice_budget='18',torch_mode='budget',torch_budget='10',
                          torch_auto=False,torch_group_id='2',torch_hunt_id='13',arena_mode='budget',
                          arena_ticket_budget='49',arena_tickets='40')
        normalized=settings(dict(routine_steps=[],daily=value))['daily']
        self.assertEqual((normalized['rice_budget'],normalized['torch_budget'],normalized['arena_ticket_budget'],normalized['arena_tickets']),(18,10,49,40))
        self.assertFalse(normalized['torch_auto']);self.assertEqual(normalized['torch_hunt_id'],13)

    def test_relationship_claim_auto_added_and_every_claim_is_last(self):
        value=normalize('daily_run',self.config(steps=['passes','daily_dating','mail','daily_hunt','daily_friendship'],dating_buy_deco=True))
        self.assertIn('relationship_claim',value['steps']);self.assertTrue(value['dating_buy_deco'])
        seen_claim=False
        for step in value['steps']:
            if step in REWARDS:seen_claim=True
            else:self.assertFalse(seen_claim,step)

    def test_invalid_budgets_currency_flags_and_credentials_are_rejected(self):
        for key,value in [('rice_budget',True),('torch_auto',1),('dating_buy_deco','true'),
                          ('arena_tickets',0),('arena_tickets',41),('arena_tickets',1.5),
                          ('rice_mode','persistent'),('torch_mode','buy'),('arena_mode','diamonds'),
                          ('torch_budget',-1),('arena_ticket_budget',100001),('user_key','never-accepted')]:
            with self.subTest(key=key,value=value),self.assertRaises(AssistantCondition):
                normalize('daily_run',self.config(**{key:value}))
        with self.assertRaises(AssistantCondition):normalize('daily_run',self.config(torch_auto=False,torch_hunt_id=0))

    def test_settings_round_trip_does_not_enable_coin_purchases(self):
        first=settings(dict(routine_steps=['mail'],daily=self.config()))
        second=settings(deepcopy(first))
        self.assertEqual(first,second);self.assertFalse(second['daily']['dating_buy_deco'])

    def test_public_empty_parameter_actions_remain_valid_but_internal_daily_steps_do_not(self):
        for name in ROUTINE_IDS|{'home'}:
            with self.subTest(name=name):self.assertEqual(normalize(name,{}),{})
        for name in ('daily_hunt','daily_torch','daily_dating','daily_friendship','relationship_claim'):
            with self.subTest(name=name),self.assertRaises(AssistantCondition):normalize(name,{})


class DailyMetadataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()

    def test_metadata_exposes_claim_phases_and_only_real_deco_purchase(self):
        with tempfile.TemporaryDirectory() as d:
            connector=Mock(side_effect=AssertionError('metadata must remain local'))
            controller=WebController(catalog=self.catalog,evidence=Path(d)/'evidence',connector=connector)
            try:
                client=create_app(controller).test_client();response=client.get('/api/meta')
                self.assertEqual(response.status_code,200)
                data=response.get_json();steps={s['id']:s for s in data['daily_steps']}
                for step in ('mail','dispatch_claim','cafeteria','totalwar','relationship_claim','daily','weekly','events','passes'):
                    self.assertEqual(steps[step]['phase'],'claim')
                for step in ('daily_hunt','daily_torch','arena','daily_dating','daily_friendship'):
                    self.assertEqual(steps[step]['phase'],'activity')
                options=data['daily_relationship_options']
                self.assertFalse(options['friendship_buy_deco_available'])
                self.assertTrue(all(row['type']==44 for row in options['dating_deco_prices']))
                self.assertFalse(data['daily_defaults']['dating_buy_deco'])
                connector.assert_not_called()
            finally:controller.close()


if __name__=='__main__':unittest.main()
