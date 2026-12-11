"""Offline warehouse rules and finite mutation/post-check sequences; no network."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from account_inventory_module import InventorySnapshot
from assistant_cache import INVALIDATIONS
from assistant_equipment import salvage
from assistant_metadata import equipment_details
from assistant_service import AssistantCondition, AssistantService, normalize
from captured_api import CapturedAPI
from equipment_cleanup import cleanup_option, cleanup_panel
from equipment_rules import equipment_fingerprint
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure


class FakeClient:
    def __init__(self, replies, directory=None):
        self.replies = iter(replies)
        self.calls = []
        self.last_result = {}
        self.directory = directory

    def send_request(self, path, request, response_type, **kwargs):
        self.calls.append((path, request, kwargs))
        return next(self.replies)


class WarehouseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = NameCatalog()

    def equipment(self, index, grade=2, exclusive=False, **fields):
        row = next(r for r in self.catalog.tables.rows('EquipmentTable').values()
                   if r.grade == grade and bool(r.privateUniqueCharId) == exclusive)
        return pb.EquipDBInfo(inven_index=index, base_info=pb.EquipBaseInfo(id=row.id), **fields)

    def snapshot(self, equipment):
        return InventorySnapshot(pb.ItemInfoResponse(), pb.CharInfoResponse(), pb.CostumeInfoResponse(),
                                 pb.EquipInfoResponse(equip_info=equipment))

    def parameters(self, equipment, mode='r', exclusive=False):
        return normalize('equipment_salvage', dict(ids=[str(e.inven_index) for e in equipment], mode=mode,
            expected={str(e.inven_index): equipment_fingerprint(e) for e in equipment}, include_exclusive=exclusive))

    def service(self, responses, directory=None, stopped=None):
        client = FakeClient(responses, directory)
        return AssistantService(CapturedAPI(client), self.catalog, stopped=stopped), client

    def cleanup_parameters(self, equipment, mode, max_grade=4, **overrides):
        duplicates = {e.inven_index for e in equipment} if overrides.get('include_exclusive') else set()
        options = [cleanup_option(e, self.catalog.tables, set(), duplicates).get('options', {}).get(mode, {})
                   for e in equipment]
        return normalize('equipment_salvage', dict(self.parameters(equipment, 'selected'), **{
            'mode': mode, 'max_grade': max_grade, 'gold_estimate': sum(o.get('gold', 0) for o in options),
            **overrides,
        }))

    def cleanup_queries(self, equipment, preset=None):
        return [pb.PresetInfoResponse(), pb.EquipPresetInfoResponse(),
                preset or pb.PvpBattleDeckInfoResponse(), self.snapshot(equipment).equipment]

    def cleanup_reward(self, powder, stone=0, crystal=0):
        return pb.RewardDBInfoBundle(item_info=[
            pb.ItemDBInfo(type=8, item_id=ident, item_count=count)
            for ident, count in ((10, powder), (16, stone), (17, crystal)) if count
        ])

    def test_cleanup_forecast_uses_actual_target_reward_and_bulk_gold(self):
        equipment = self.equipment(1, grade=4)
        equipment.base_info.id = 40011
        options = cleanup_option(equipment, self.catalog.tables, set())['options']
        self.assertEqual(options['cleanup_max'], dict(level=9, gold=163829, rewards={'8:10': 1368, '8:17': 15}))
        self.assertEqual(options['cleanup_efficient'], dict(level=7, gold=38115, rewards={'8:10': 1224, '8:17': 15}))
        self.assertEqual(options['cleanup_direct'], dict(level=0, gold=0, rewards={'8:10': 720, '8:17': 15}))
        equipment.base_info.level = 8
        options = cleanup_option(equipment, self.catalog.tables, set())['options']
        self.assertEqual(options['cleanup_efficient'], options['cleanup_direct'])
        self.assertEqual(options['cleanup_efficient']['level'], 8)
        self.assertEqual(options['cleanup_max']['gold'], 99200)

    def test_cleanup_panel_protects_marked_equipped_exclusive_and_all_preset_references(self):
        items = [self.equipment(i) for i in range(1, 8)]
        items[0].mark = 'keep'
        items[1].use_char = 15
        items[2] = self.equipment(3, grade=1, exclusive=True)
        team = pb.PresetInfoResponse()
        team.preset_info.add().deck_info.add().equip_info.add(equip_inven_index=4)
        character = pb.EquipPresetInfoResponse()
        character.char_info.add().preset_info.add().item_info.add(equip_inven_index=5)
        arena = pb.PvpBattleDeckInfoResponse()
        arena.defense_deck_item_info.add().equip_info.add(equip_inven_index=6)
        service, _ = self.service([team, character, arena])
        panel = cleanup_panel(service, self.snapshot(items).equipment)
        self.assertEqual([key for key, option in panel['equipment'].items() if 'options' in option], ['7'])
        self.assertEqual(panel['materials']['8:10'], '精炼粉末')
        for ident in (42011, 43011):
            gear = pb.EquipDBInfo(inven_index=15, base_info=pb.EquipBaseInfo(id=ident))
            self.assertEqual(cleanup_option(gear, self.catalog.tables, set())['reason'], 'UR III／IV')

    def test_cleanup_rechecks_fingerprint_scope_cost_and_preset_before_any_mutation(self):
        gear = self.equipment(1, grade=3)
        params = self.cleanup_parameters([gear], 'cleanup_max')
        used = pb.PvpBattleDeckInfoResponse()
        used.attack_deck_item_info.add().equip_info.add(equip_inven_index=1)
        locked = pb.EquipDBInfo()
        locked.CopyFrom(gear)
        locked.lock_flag = 1
        for fresh, plan, preset in ((gear, params, used), (locked, params, None),
                                    (gear, dict(params, max_grade=2), None),
                                    (gear, dict(params, gold_estimate=params['gold_estimate']-1), None)):
            service, client = self.service(self.cleanup_queries([fresh], preset))
            with self.assertRaises(AssistantCondition):
                salvage(service, self.snapshot([gear]), plan)
            self.assertNotIn('/EquipUpgradeToBreakAuto', [p for p, _, _ in client.calls])
            self.assertFalse(service.pending)

    def test_cleanup_panel_keeps_best_exclusive_and_protected_copies_for_each_character(self):
        designs = self.catalog.tables.rows('EquipmentTable')
        best = self.equipment(1, grade=4, exclusive=True)
        family = designs[best.base_info.id]
        best.base_info.id = next(r.id for r in designs.values() if
            r.uniqueEquipId == family.uniqueEquipId and r.grade == 4 and r.qualityType == 3)
        lower = self.equipment(2, grade=4, exclusive=True)
        lower.base_info.level = 9
        locked = self.equipment(3, grade=3, exclusive=True, lock_flag=1)
        preset_copy = self.equipment(4, grade=4, exclusive=True)
        other = pb.EquipDBInfo(inven_index=5, base_info=pb.EquipBaseInfo(id=next(
            r.id for r in designs.values() if r.grade == 4 and r.privateUniqueCharId not in (0, family.privateUniqueCharId))))
        preset = pb.PvpBattleDeckInfoResponse()
        preset.attack_deck_item_info.add().equip_info.add(equip_inven_index=4)
        service, _ = self.service(self.cleanup_queries([best, lower, locked, preset_copy, other], preset))
        rules = cleanup_panel(service, self.snapshot([best, lower, locked, preset_copy, other]).equipment)['equipment']
        self.assertTrue(rules['2']['exclusive_duplicate'])
        self.assertEqual(rules['2']['options']['cleanup_max']['level'], 9)
        for key in ('1', '3', '4', '5'):
            self.assertNotIn('options', rules[key])

    def test_cleanup_exclusive_opt_in_cannot_select_the_only_or_best_copy(self):
        best, copy = (self.equipment(i, grade=4, exclusive=True) for i in (1, 2))
        for owned, chosen, opt_in in (([best], best, True), ([best, copy], best, True),
                                      ([best, copy], copy, False), ([best, copy], copy, 'true')):
            with self.subTest(selected=chosen.inven_index, opt_in=opt_in, size=len(owned)):
                service, client = self.service(self.cleanup_queries(owned))
                with self.assertRaises(AssistantCondition):
                    plan = self.cleanup_parameters([chosen], 'cleanup_direct', max_grade=2, include_exclusive=opt_in)
                    salvage(service, self.snapshot(owned), plan)
                self.assertNotIn('/EquipBreak', [p for p, _, _ in client.calls])

    def test_cleanup_can_dismantle_ur_duplicate_independently_of_ordinary_rarity_scope(self):
        best, duplicate = (self.equipment(i, grade=4, exclusive=True) for i in (1, 2))
        reply = pb.EquipBreakResponse()
        forecast = cleanup_option(duplicate, self.catalog.tables, set(), {2})['options']['cleanup_direct']
        for key, count in forecast['rewards'].items():
            kind, ident = map(int, key.split(':'))
            reply.reward_info_bundle.item_info.add(type=kind, item_id=ident, item_count=count)
        owned = [best, duplicate]
        service, client = self.service(self.cleanup_queries(owned) + [reply, self.snapshot([best]).equipment])
        result = salvage(service, self.snapshot(owned), self.cleanup_parameters(
            [duplicate], 'cleanup_direct', max_grade=2, include_exclusive=True))
        requests = [list(r.inven_index) for p, r, _ in client.calls if p == '/EquipBreak']
        self.assertEqual(requests, [[2]])
        self.assertEqual(result['removed_ids'], ['2'])
        self.assertEqual(result['equipment_summary']['materials'], forecast['rewards'])

    def test_cleanup_keeps_last_exclusive_when_the_retained_copy_disappears_between_batches(self):
        kept = self.equipment(1, grade=4, exclusive=True)
        first, second = (self.equipment(i, grade=3, exclusive=True) for i in (2, 3))
        first.base_info.level = 9
        reply = pb.EquipBreakResponse()
        forecast = cleanup_option(first, self.catalog.tables, set(), {2})['options']['cleanup_direct']
        for key, count in forecast['rewards'].items():
            kind, ident = map(int, key.split(':'))
            reply.reward_info_bundle.item_info.add(type=kind, item_id=ident, item_count=count)
        owned = [kept, first, second]
        service, client = self.service(self.cleanup_queries(owned) + [reply, self.snapshot([kept, second]).equipment]
                                       + self.cleanup_queries([second]))
        result = salvage(service, self.snapshot(owned), self.cleanup_parameters(
            [first, second], 'cleanup_max', max_grade=2, include_exclusive=True))
        self.assertTrue(result['equipment_summary']['stopped'])
        self.assertEqual(result['remaining_ids'], ['3'])
        self.assertNotIn('/EquipUpgradeToBreakAuto', [p for p, _, _ in client.calls])

    def test_cleanup_sends_plus_seven_and_direct_for_already_enhanced_gear(self):
        first, already = self.equipment(1, grade=4), self.equipment(2, grade=4)
        first.base_info.id = already.base_info.id = 40011
        already.base_info.level = 9
        service, client = self.service(self.cleanup_queries([first, already]) + [
            pb.EquipBreakResponse(reward_info_bundle=self.cleanup_reward(1368, crystal=15)),
            self.snapshot([first]).equipment,
        ] + self.cleanup_queries([first]) + [
            pb.EquipUpgradeToBreakAutoResponse(result_type=6, try_count=24, upgrade_used_gold=38115,
                                               reward_info_bundle=self.cleanup_reward(1224, crystal=15)),
            self.snapshot([]).equipment,
        ])
        plan = self.cleanup_parameters([first, already], 'cleanup_efficient')
        result = salvage(service, self.snapshot([first, already]), plan)
        sent = [(p, r) for p, r, _ in client.calls if p in ('/EquipBreak', '/EquipUpgradeToBreakAuto')]
        self.assertEqual(list(sent[0][1].inven_index), [2])
        self.assertEqual(list(sent[1][1].equip_inven_index), [1])
        self.assertEqual(sent[1][1].upgrade_target_level, 7)
        self.assertEqual(result['equipment_summary']['materials'], {'8:10': 2592, '8:17': 30})
        self.assertEqual(result['equipment_summary']['upgrade_gold'], 38115)
        self.assertEqual(result['remaining_ids'], [])

    def test_cleanup_partial_max_batch_preserves_below_target_without_retry(self):
        first, second = self.equipment(1, grade=4), self.equipment(2, grade=4)
        first.base_info.id = second.base_info.id = 40011
        incomplete = pb.EquipDBInfo()
        incomplete.CopyFrom(second)
        incomplete.base_info.level = 7
        service, client = self.service(self.cleanup_queries([first, second]) + [
            pb.EquipUpgradeToBreakAutoResponse(equip_info=[incomplete], result_type=4, try_count=100,
                                               upgrade_used_gold=180000,
                                               reward_info_bundle=self.cleanup_reward(1368, crystal=15)),
            self.snapshot([incomplete]).equipment,
        ])
        result = salvage(service, self.snapshot([first, second]), self.cleanup_parameters([first, second], 'cleanup_max'))
        sent = [r for p, r, _ in client.calls if p == '/EquipUpgradeToBreakAuto']
        self.assertEqual([r.upgrade_target_level for r in sent], [9])
        self.assertNotIn('/EquipBreak', [p for p, _, _ in client.calls])
        self.assertTrue(result['equipment_summary']['stopped'])
        self.assertEqual(result['removed_ids'], ['1'])
        self.assertEqual(result['remaining_ids'], ['2'])
        self.assertEqual(result['equipment_summary']['materials'], {'8:10': 1368, '8:17': 15})
        self.assertFalse(service.pending)

    def test_cleanup_requires_expected_reward_for_removed_gear(self):
        gear = self.equipment(1)
        service, client = self.service(self.cleanup_queries([gear]) + [
            pb.EquipBreakResponse(reward_info_bundle=self.cleanup_reward(1)),
            self.snapshot([]).equipment,
        ])
        with self.assertRaises(WorkflowFailure) as caught:
            salvage(service, self.snapshot([gear]), self.cleanup_parameters([gear], 'cleanup_direct'))
        self.assertTrue(caught.exception.reconciliation_required)
        self.assertEqual([p for p, _, _ in client.calls].count('/EquipBreak'), 1)

    def test_score_uses_per_stage_rank_values_not_rank_indices(self):
        e = self.equipment(1, grade=4)
        e.base_info.rank.extend([2, 3, 4])
        row = self.catalog.tables.rows('EquipmentTable')[e.base_info.id]
        expected = [self.catalog.tables.rows('EquipmentRankTable')[(row.rankGroupId, i)].rankValue[r-1]
                    for i, r in enumerate(e.base_info.rank, 1)]
        m = equipment_details(e, self.catalog)
        self.assertEqual(m['score'], sum(expected))
        self.assertEqual(m['score_parts'], expected)
        self.assertTrue(m['score_complete'])
        self.assertNotEqual(m['score'], sum(e.base_info.rank))
        self.assertEqual(m['max_level'], row.maxLevel)

    def test_monster_equipment_is_rejected_before_any_upgrade_and_break_send(self):
        gear=self.equipment(1,grade=4)
        gear.base_info.id=next(r.id for r in self.catalog.tables.rows('EquipmentTable').values()
                               if r.grade==4 and r.isMonsterHunt)
        ordinary=self.equipment(2,grade=4)
        self.assertTrue(equipment_details(gear,self.catalog)['monster_hunt'])
        snapshot=self.snapshot([ordinary,gear])
        service,client=self.service([])
        with self.assertRaisesRegex(AssistantCondition,'魔兽'):
            salvage(service,snapshot,self.parameters([ordinary,gear],'upgrade'))
        service.snapshot=Mock(return_value=snapshot)
        with self.assertRaisesRegex(AssistantCondition,'魔兽'):
            service.run('upgrade_break',{'ids':[1,2],'target_level':9})
        self.assertEqual(client.calls,[])
        self.assertFalse(service.pending)

    def test_pending_attribute_candidate_blocks_other_equipment_mutations(self):
        owned=self.equipment(1)
        snapshot=self.snapshot([owned])
        snapshot.equipment.equip_option_re_roll_info.CopyFrom(owned)
        for name in ('equipment_salvage','equip_lock','equip_upgrade','smelt','dismantle','upgrade_break','equip_use'):
            with self.subTest(name=name):
                service,client=self.service([])
                service.snapshot=Mock(return_value=snapshot)
                with self.assertRaisesRegex(AssistantCondition,'候选'):service.run(name,{})
                self.assertEqual(client.calls,[])
                self.assertFalse(service.pending)

    def test_incomplete_and_invalid_ranks_never_become_full_scores(self):
        for ranks in ([], [0, 0, 0], [2, 0, 0], [1, 2], [1, 2, 99]):
            e = self.equipment(1);e.base_info.rank.extend(ranks)
            self.assertFalse(equipment_details(e, self.catalog)['score_complete'])
        self.assertIsNone(equipment_details(e, self.catalog)['score'])

    def test_fingerprint_tracks_selection_fields_but_ignores_transient_sort(self):
        e = self.equipment(9007199254740993)
        before = equipment_fingerprint(e);e.sort_id = 200
        self.assertEqual(before, equipment_fingerprint(e))
        e.base_info.level = 1
        self.assertNotEqual(before, equipment_fingerprint(e))
        self.assertEqual(len(equipment_details(e, self.catalog)['fingerprint']), 64)

    def test_normalize_keeps_int64_and_accepts_more_than_one_batch(self):
        items = [self.equipment(9007199254740993 + i) for i in range(101)]
        p = self.parameters(items)
        self.assertEqual(p['ids'][0], 9007199254740993)
        self.assertEqual(len(p['ids']), 101)
        self.assertIn('equipment_salvage', INVALIDATIONS)

    def test_invalid_plan_inputs_rejected(self):
        p = self.parameters([self.equipment(1)])
        cases = [dict(ids=[]), dict(ids=[1, 1]), dict(ids=[True]), dict(ids=['9223372036854775808']),
                 dict(ids=list(range(1,10002))), dict(expected={}), dict(expected={'1':'x'*64}),
                 dict(expected={'01':'a'*64}), dict(expected={'1':'a'*64,'2':'a'*64}),
                 dict(mode='all'), dict(include_exclusive=1), dict(unexpected=True)]
        for patch in cases:
            with self.subTest(patch=list(patch)):
                with self.assertRaises(AssistantCondition):normalize('equipment_salvage', {**p, **patch})

    def test_r_batches_verify_removal_and_do_not_include_new_equipment(self):
        items = [self.equipment(i) for i in range(1, 102)]
        fresh = self.equipment(200)
        service, client = self.service([pb.EquipBreakResponse(),pb.EquipInfoResponse(equip_info=[items[-1],fresh]),
                                      pb.EquipBreakResponse(),pb.EquipInfoResponse(equip_info=[fresh])])
        result = salvage(service, self.snapshot(items), self.parameters(items))
        self.assertEqual([p for p,_,_ in client.calls], ['/EquipBreak','/EquipInfo','/EquipBreak','/EquipInfo'])
        self.assertEqual([len(r.inven_index) for p,r,_ in client.calls if p=='/EquipBreak'], [100,1])
        self.assertEqual(result['equipment_summary']['dismantled'], 101)
        self.assertEqual(result['remaining_ids'], [])
        self.assertNotIn('200', result['removed_ids'])
        self.assertFalse(service.pending)

    def test_sr_and_ur_upgrade_to_design_max_then_verify_removed(self):
        items = [self.equipment(i,grade=3 if i%2 else 4) for i in range(1,102)]
        service, client = self.service([pb.EquipUpgradeToBreakAutoResponse(result_type=6,try_count=800,upgrade_used_gold=1000),
                                      pb.EquipInfoResponse(equip_info=[items[-1]]),
                                      pb.EquipUpgradeToBreakAutoResponse(result_type=6,try_count=9,upgrade_used_gold=100),pb.EquipInfoResponse()])
        result = salvage(service,self.snapshot(items),self.parameters(items,'upgrade'))
        sent = [r for p,r,_ in client.calls if p=='/EquipUpgradeToBreakAuto']
        self.assertEqual([r.upgrade_target_level for r in sent],[9,9])
        self.assertEqual([len(r.equip_inven_index) for r in sent],[100,1])
        self.assertEqual(result['equipment_summary']['upgrade_gold'],1100)
        self.assertEqual(result['equipment_summary']['upgrade_attempts'],809)
        self.assertEqual(result['equipment_summary']['dismantled'],101)

    def test_stale_or_protected_selection_stops_before_mutation(self):
        for change in ('level','missing','locked','keep','owner','mark'):
            e = self.equipment(1);params = self.parameters([e]);items = [e]
            if change=='missing':items=[]
            elif change=='level':e.base_info.level=3
            elif change=='locked':e.lock_flag=1
            elif change=='keep':e.keep_flag=1
            elif change=='owner':e.use_char=99
            else:e.mark='保留'
            service,client=self.service([])
            with self.subTest(change=change),self.assertRaises(AssistantCondition):salvage(service,self.snapshot(items),params)
            self.assertEqual(client.calls,[])

    def test_existing_protection_is_checked_even_with_current_fingerprint(self):
        for field in ('lock_flag','keep_flag','use_char'):
            e=self.equipment(1,**{field:1});service,client=self.service([])
            with self.assertRaises(AssistantCondition):salvage(service,self.snapshot([e]),self.parameters([e]))
            self.assertFalse(service.pending);self.assertEqual(client.calls,[])

    def test_modes_and_exclusive_permission_are_checked_server_side(self):
        for e,mode,allow in [(self.equipment(1,3),'r',False),(self.equipment(1),'upgrade',False),
                             (self.equipment(1,2,True),'r',False)]:
            service,client=self.service([])
            with self.assertRaises(AssistantCondition):salvage(service,self.snapshot([e]),self.parameters([e],mode,allow))
            self.assertEqual(client.calls,[])
        e=self.equipment(1,2,True);service,client=self.service([pb.EquipBreakResponse(),pb.EquipInfoResponse()])
        self.assertEqual(salvage(service,self.snapshot([e]),self.parameters([e],exclusive=True))['removed_ids'],['1'])

    def test_selected_mode_preserves_manual_direct_dismantle(self):
        items=[self.equipment(1,1),self.equipment(2,4)]
        service,client=self.service([pb.EquipBreakResponse(),pb.EquipInfoResponse()])
        result=salvage(service,self.snapshot(items),self.parameters(items,'selected'))
        self.assertEqual(result['equipment_summary']['dismantled'],2)

    def test_resource_exhaustion_is_reported_as_partial_without_next_batch(self):
        items=[self.equipment(i,3) for i in range(1,102)]
        remaining=items[50:];response=pb.EquipUpgradeToBreakAutoResponse(result_type=4,try_count=20,upgrade_used_gold=10,equip_info=remaining[:50])
        service,client=self.service([response,pb.EquipInfoResponse(equip_info=remaining)])
        result=salvage(service,self.snapshot(items),self.parameters(items,'upgrade'))
        self.assertTrue(result['equipment_summary']['stopped'])
        self.assertEqual(result['equipment_summary']['dismantled'],50)
        self.assertEqual(result['equipment_summary']['remaining'],51)
        self.assertIn('不足',result['validation']);self.assertFalse(service.pending)
        self.assertEqual(len(client.calls),2)

    def test_success_without_removal_does_not_report_completion(self):
        e=self.equipment(1,3);service,client=self.service([pb.EquipUpgradeToBreakAutoResponse(result_type=6),pb.EquipInfoResponse(equip_info=[e])])
        with self.assertRaises(WorkflowFailure) as caught:salvage(service,self.snapshot([e]),self.parameters([e],'upgrade'))
        self.assertTrue(caught.exception.reconciliation_required);self.assertTrue(service.pending)
        self.assertEqual(len(client.calls),2)

    def test_ambiguous_mutation_never_retries_even_if_equipment_disappeared(self):
        e=self.equipment(1);service,client=self.service([None,pb.EquipInfoResponse()])
        with self.assertRaises(WorkflowFailure) as caught:salvage(service,self.snapshot([e]),self.parameters([e]))
        self.assertTrue(caught.exception.reconciliation_required)
        self.assertEqual([p for p,_,_ in client.calls],['/EquipBreak','/EquipInfo'])

    def test_post_query_failure_keeps_pending(self):
        e=self.equipment(1);service,client=self.service([pb.EquipBreakResponse(),None])
        with self.assertRaises(WorkflowFailure):salvage(service,self.snapshot([e]),self.parameters([e]))
        self.assertTrue(service.pending)

    def test_unselected_removal_is_a_mismatch(self):
        items=[self.equipment(i) for i in range(1,102)]
        service,client=self.service([pb.EquipBreakResponse(),pb.EquipInfoResponse()])
        with self.assertRaises(WorkflowFailure) as caught:salvage(service,self.snapshot(items),self.parameters(items))
        self.assertTrue(caught.exception.reconciliation_required);self.assertEqual(len(client.calls),2)

    def test_changed_future_batch_stops_without_sending_it(self):
        items=[self.equipment(i) for i in range(1,102)];changed=pb.EquipDBInfo();changed.CopyFrom(items[-1]);changed.lock_flag=1
        service,client=self.service([pb.EquipBreakResponse(),pb.EquipInfoResponse(equip_info=[changed])])
        result=salvage(service,self.snapshot(items),self.parameters(items))
        self.assertEqual(result['equipment_summary']['dismantled'],100)
        self.assertTrue(result['equipment_summary']['stopped']);self.assertEqual(len(client.calls),2)

    def test_user_stop_between_batches_retains_verified_results(self):
        items=[self.equipment(i) for i in range(1,102)]
        service,client=self.service([pb.EquipBreakResponse(),pb.EquipInfoResponse(equip_info=[items[-1]])],stopped=Mock(side_effect=[False,True]))
        result=salvage(service,self.snapshot(items),self.parameters(items))
        self.assertEqual(result['equipment_summary']['dismantled'],100)
        self.assertEqual(result['remaining_ids'],['101']);self.assertFalse(service.pending)

    def test_journal_keeps_verified_batch_when_second_is_ambiguous(self):
        items=[self.equipment(i) for i in range(1,102)]
        with tempfile.TemporaryDirectory() as root:
            service,client=self.service([pb.EquipBreakResponse(),pb.EquipInfoResponse(equip_info=[items[-1]]),None,pb.EquipInfoResponse()],root)
            with self.assertRaises(WorkflowFailure):salvage(service,self.snapshot(items),self.parameters(items))
            data=json.loads((Path(root)/'equipment-batch.private.json').read_text(encoding='utf8'))
        self.assertEqual(data['summary']['dismantled'],100)
        self.assertEqual([b['status'] for b in data['batches']],['verified','unverified'])


if __name__=='__main__':unittest.main()
