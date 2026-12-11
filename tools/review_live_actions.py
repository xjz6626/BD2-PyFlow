"""Summarize confirmed free pulls and no-cost claims without exposing account data."""
import json
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'local-validation/2026-11-15/startup-validation'
reviews = {}
free_file = BASE / 'free-gacha/summary.json'
if free_file.exists():
    free = json.loads(free_file.read_text(encoding='utf-8'))
    success = bool(free['actions']) and not free['failures'] and all(
        a['error_type'] == 0 and a['decoded'] and a['free_count_confirmed'] and a['reward_present'] for a in free['actions'])
    reviews['/GachaBuy'] = {
        'implementation_scope': 'existing ticket paths plus guarded current free single workflow; not all paid/bonus branches',
        'status': {'discovered': True, 'reversed': True, 'implemented': True, 'offline_verified': True,
                   'online_success_this_run': success},
        'preconditions': ['live schedule group mapped to client single product', 'one_free_pick_count below verified FreeCountDay'],
        'call_order': ['LoginUser + wallet/item snapshot', 'GachaInfo', 'base free eligibility', 'GachaBuy buy_type=0, no ticket entries',
                       'GachaInfo confirms count +1', 'post ItemInfo and wallet reconciliation'],
        'resource_effect': 'four free allowances consumed; no ticket/jewelry cost; rewards added',
        'review_evidence': {'client_free_rule': '0x060074E5', 'builder': '0x0600748D',
                            'source': 'local-validation/2026-11-15/startup-validation/gacha-manager.cs'},
        'validation': [{'kind': 'online-free', 'result': 'reward and free-count transition confirmed' if success else 'incomplete',
                        'checked_at': free['finished'], 'evidence': str(free_file.relative_to(ROOT)).replace('\\', '/'),
                        'ticket_delta': free['ticket_delta'], 'wallet_delta': free['wallet_delta']}],
    }
rewards = BASE / 'rewards/action-ledger.private.json'
if rewards.exists():
    ledger = json.loads(rewards.read_text(encoding='utf-8'))
    for path in ('/DispatchReward', '/CafeteriaCumulativeReward', '/MissionClear'):
        actions = [a for a in ledger['actions'] if a['path'] == path]
        success = bool(actions) and all(a.get('decoded') and a.get('transport', {}).get('error_type') == 0
                                       and any(a.get('reward_field_counts', {}).values()) for a in actions)
        reviews[path] = {'implementation_scope': 'existing no-cost reward implementation; current claim branch verified',
            'status': {'discovered': True, 'reversed': True, 'implemented': True, 'offline_verified': True,
                       'online_success_this_run': success},
            'resource_effect': 'reward acquisition; no intentional asset removal',
            'preconditions': ['fresh account state; completed dispatches or accrued cafeteria/mission rewards'],
            'call_order': ['query pre-state', 'one claim attempt', 'query post-state; no retry on uncertain result'],
            'validation': [{'kind': 'online-claim', 'result': 'business success with actual rewards' if success else 'incomplete',
                'checked_at': ledger['finished'], 'branches': [a['parameters'] for a in actions],
                'evidence': 'local-validation/2026-11-15/startup-validation/rewards/action-ledger.private.json'}]}
(ROOT / 'docs/interfaces/live-actions-reviewed.json').write_text(json.dumps(reviews, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
