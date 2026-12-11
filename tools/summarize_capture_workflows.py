"""Derive observed workflows from decoded captures; never synthesize game actions."""
import json
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'local-validation/2026-11-15/capture-audit'
audit = json.loads((BASE / 'capture-audit.json').read_text(encoding='utf-8'))


def data(row, direction):
    file = row[direction].get('artifact')
    return json.loads((ROOT / file).read_text(encoding='utf-8')) if file else {}


def reward_counts(value):
    return {name: {field: len(items) for field, items in bundle.items() if isinstance(items, list) and items}
            for name, bundle in value.items() if 'reward' in name and isinstance(bundle, dict)}


events = []
for top in audit['sessions']:
    for row in top.get('children', [top]):
        events.append({**row, 'source_session': top['id'], 'new_after_baseline': top['new_after_baseline']})
events.sort(key=lambda row: (row['source_session'], row['request'].get('selectors', {}).get('seq', 0)))
battle_paths = ['/BattleEnter', '/SupporterBattleInfo', '/BattleStart', '/BattleVerifyState', '/BattleEnd']
battle_events = [r for r in events if r['path'] in battle_paths]
ordinary = []
current = []
for row in battle_events:
    if row['path'] == '/BattleEnter':
        current = [row]
    elif current:
        current.append(row)
    if current and row['path'] == '/BattleEnd':
        request = data(row, 'request')
        response = data(row, 'response')
        ordinary.append({'sessions': [x['source_session'] for x in current], 'paths': [x['path'] for x in current],
            'request_sequences': [x['request']['selectors'].get('seq') for x in current],
            'expected_order_observed': [x['path'] for x in current] == battle_paths,
            'battle_mode': data(current[0], 'request').get('battle_mode', 0),
            'battle_index': data(current[2], 'request').get('battle_index') if len(current) >= 3 else None,
            'result_matches': request.get('battle_result', 0) == response.get('battle_result', 0),
            'request_battle_result': request.get('battle_result', 0), 'response_battle_result': response.get('battle_result', 0),
            'reward_counts': reward_counts(response)})
        current = []

pvp = []
for row in events:
    if row['path'] == '/PvpBattleMatching':
        start = row
        later = [x for x in events if x['source_session'] > row['source_session'] and x['path'] in
                 ('/BattleVerifyState', '/PvpBattleEnd', '/BattleExit')]
        end = next((x for x in later if x['path'] == '/PvpBattleEnd'), None)
        if end:
            req, res = data(end, 'request'), data(end, 'response')
            pvp.append({'matching_session': start['source_session'], 'ending_session': end['source_session'],
                'between_paths': [x['path'] for x in later if x['source_session'] <= end['source_session']],
                'boost_pvp_ticket': data(start, 'request').get('boost_pvp_ticket', 0),
                'result_matches': req.get('battle_result', 0) == res.get('battle_result', 0),
                'change_vp': res.get('change_vp', 0), 'item_reward_records': len(res.get('item_info', []))})

changes = []
for row in events:
    if row['path'] not in ('/EquipBreak', '/EquipUpgradeToBreakAuto', '/EquipSequenceSmelting', '/GachaBuy', '/HuntDispatch',
                           '/CostumeNodeActivation', '/CharGrowth', '/PresetUse', '/EquipBatchUse'):
        continue
    req, res = data(row, 'request'), data(row, 'response')
    result = {'session': row['source_session'], 'path': row['path'], 'error_type': row['response']['error_type'],
              'request_fields': list(req), 'response_fields': list(res), 'reward_counts': reward_counts(res)}
    for name in ('try_count', 'upgrade_used_gold', 'result_type'):
        if name in res:
            result[name] = res[name]
    if row['path'] == '/EquipBreak':
        result['selected_equipment_count'] = len(req.get('inven_index', []))
    if row['path'] == '/EquipSequenceSmelting':
        result['requested_attempts'] = req.get('smelting_count', 0)
        result['requested_equals_returned_attempts'] = req.get('smelting_count', 0) == res.get('try_count', 0)
    if row['path'] == '/GachaBuy':
        result['product_id'] = req.get('id', 0)
        result['buy_type'] = req.get('buy_type', 0)
        result['ticket_selection'] = [{name: item.get(name, 0) for name in ('id', 'type', 'count')}
                                      for item in req.get('use_gacha_ticket_info', [])]
    if row['path'] == '/HuntDispatch':
        result['parameters'] = {name: req.get(name, 0) for name in ('hunt_dispatch_group_id', 'hunt_dispatch_id', 'count')}
    changes.append(result)

mail = []
for row in events:
    if row['path'] not in ('/MailInfo', '/MailHistoryInfo', '/CashMailInfo'):
        continue
    req, res = data(row, 'request'), data(row, 'response')
    records = res.get('mail_info', [])
    mail.append({'session': row['source_session'], 'path': row['path'], 'request': req,
                 'records': len(records), 'total_count': res.get('total_count', 0),
                 'unopened_records': sum(not item.get('is_open', False) for item in records),
                 'attachment_slots': sum(len(item.get('item_count', [])) for item in records)})

captured = set(audit['routes'])
missing = [path for path in ('/MailOpen', '/EquipPresetSave', '/DeckCostumeSettingSave', '/BattleRetry', '/BattleGiveUp', '/BattleResume')
           if path not in captured]
summary = {'ordinary_battles': ordinary, 'pvp_battles': pvp, 'observed_changes': changes, 'mail_queries': mail,
    'not_observed': missing, 'network_game_requests_sent': 0,
    'limitations': ['Observed client requests and parsed responses are not Python implementation completion.',
                    'Empty mutation acknowledgements need subsequent state reads to prove their full effect.',
                    'No game actions were replayed and no actual battle-result generator has been implemented here.']}
(BASE / 'workflow-audit.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
print(json.dumps({'ordinary_battles': len(ordinary), 'ordinary_order_and_results_match': all(
    x['expected_order_observed'] and x['result_matches'] for x in ordinary), 'pvp_battles': len(pvp),
    'observed_change_requests': len(changes), 'not_observed': missing}, ensure_ascii=False))
