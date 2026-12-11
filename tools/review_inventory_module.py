"""Persist human-reviewed module facts and read-only verification references."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / 'local-validation/2026-11-15/client-audit'
reviews = {}
builders = {'ItemInfo': ('0x06019332', '0x06019333'), 'CharInfo': ('0x060192C5', '0x060192C6'),
            'CostumeInfo': ('0x06006F25', '0x06006F26'), 'EquipInfo': ('0x06007094', '0x06007095'),
            'EquipLock': ('0x060070B7', '0x060070B8'), 'ItemLock': ('0x060077E5', '0x060077EE'),
            'EquipBreak': ('0x060070B9', '0x060070BA')}
for name, (builder, callback) in builders.items():
    query = name.endswith('Info')
    reviews['/' + name] = {
        'response_mapping': 'reviewed client callback and/or successful decoded query',
        'review_evidence': {'builder_token': builder, 'callback_token': callback,
                            'local_source_directory': 'local-validation/2026-11-15/client-audit'},
        'auth_encryption': 'valid session cookie + dynamic user key; base64(protobuf) -> AES-CBC/PKCS7/zero-IV -> base64; PUT',
        'preconditions': ['successful LoginUser session'] + ([] if query else ['fresh owned inventory snapshot', 'explicit action selection']),
        'call_order': (['IntroUI.SetData 0x0601082F batches ItemInfo -> CostumeInfo -> CharInfo (other requests interleaved)',
                        'IntroUI callbacks 0x0601086E/0x06010871 request EquipInfo afterward'] if query else
                       ['refresh inventory', 'construct offline plan', 'obtain specific authorization before removing assets',
                        'execution and post-state reconciliation remain pending']),
        'resource_effect': 'query only; no intentional asset change' if query else
                           'EquipBreak removes selected equipment; lock operations change flags',
        'implementation_scope': 'callable query and inventory workflow' if query else 'offline request/plan only; no execution wrapper',
        'status': {'discovered': True, 'reversed': True, 'implemented': True,
                   'offline_verified': True, 'online_success_this_run': False},
        'validation': [{'kind': 'offline', 'result': 'passed', 'evidence': 'backend/tests/test_account_inventory.py'}],
    }
for name in ('EquipLock', 'ItemLock', 'EquipBreak'):
    reviews['/' + name]['validation'].append({'kind': 'online', 'result': 'not executed',
        'reason': 'offline scope this run; no new asset-removal authorization'})
reviews['/EquipBreak']['business_details'] = {
    'chunk_size': 100, 'parameters': 'repeated int64 inven_index field 2; seq field 1 allocated only at send time',
    'local_selection_checks': 'positive unique owned indices; reject use_char/keep_flag/lock_flag nonzero (conservative Python checks)',
    'not_completed': 'client UI eligibility, server conditions and reward reconciliation; no delete success claimed'}
reviews['/EquipLock']['business_details'] = {'parameters': 'inven_index int64 field 2; lock_flag int32 field 3 = bool ? 1 : 0'}
reviews['/ItemLock']['business_details'] = {'parameters': 'repeated ItemLockInfo field 2; keep_flag = old == 0 ? 1 : 0; actual inventory IDs'}
for file in [directory / name for directory in (LOCAL, ROOT / 'local-validation/2026-11-15/fresh-login-validation')
             for name in ('inventory-results.json', 'inventory-batch-results.json')]:
    name = file.name
    if not file.exists():
        continue
    report = json.loads(file.read_text(encoding='utf-8'))
    for check in report['checks']:
        for item in check.get('checks', [check]):
            path = item['path']
            if path not in reviews:
                continue
            success = item.get('error_type') == 0 and item.get('decoded') is True
            reviews[path]['status']['online_success_this_run'] |= success
            reviews[path]['validation'].append({'kind': 'online', 'result': 'business success and parsed nonempty inventory' if success else 'failed',
                'checked_at': report['checked_at'], 'evidence': str(file.relative_to(ROOT)).replace('\\', '/'),
                'flow': report.get('flow', 'sequential-queries'), 'error_type': item.get('error_type')})
locks = ROOT / 'local-validation/2026-11-15/fresh-login-validation/lock-roundtrip.private.json'
if locks.exists():
    ledger = json.loads(locks.read_text(encoding='utf-8'))
    for row in ledger['roundtrips']:
        path = row['path']
        success = row.get('observed_locked_flag') == 1 and row.get('restored') is True
        reviews[path]['status']['online_success_this_run'] = success
        reviews[path]['implementation_scope'] = 'callable lock wrapper; online lock/read/restore/read verified'
        reviews[path]['validation'].append({'kind': 'online', 'result': 'flag transition and restoration verified' if success else 'incomplete',
            'checked_at': ledger['checked_at'], 'evidence': 'local-validation/2026-11-15/fresh-login-validation/lock-roundtrip.private.json',
            'observed_locked_flag': row.get('observed_locked_flag'), 'restored': row.get('restored'),
            'consuming_actions': []})
(ROOT / 'docs/interfaces/reviewed-interfaces.json').write_text(json.dumps(reviews, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
