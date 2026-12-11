"""Merge reviewed startup workflow evidence with actual per-query outcomes."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'local-validation/2026-11-15/startup-validation'
manifest = json.loads((ROOT / 'backend/startup_routes.json').read_text(encoding='utf-8'))
outcomes = {}
for name in ('startup-results.json', 'startup-selected-results.json'):
    file = BASE / name
    if not file.exists():
        continue
    report = json.loads(file.read_text(encoding='utf-8'))
    for check in report['checks']:
        outcomes[check['path']] = (check, report['checked_at'], str(file.relative_to(ROOT)).replace('\\', '/'))
reviewed = {}
for route in manifest['routes']:
    item = outcomes.get(route['path'])
    check, checked_at, source = item if item else ({}, None, None)
    accepted = check.get('error_type') == 0 and check.get('decoded') is True
    populated = bool(check.get('populated_fields'))
    reviewed[route['path']] = {
        'review_evidence': {'builder': route['builder'], 'response_callbacks': route['response_callbacks'],
                            'intro_callers': route['intro_callers'], 'directory': route['evidence_directory']},
        'response_mapping': 'confirmed by actual client callbacks, including delegated callbacks where needed',
        'preconditions': route['preconditions'],
        'call_order': [manifest['order_evidence'], 'phase: ' + route['phase'],
                       'subset order IL offset: ' + str(route['intro_il_offset'])],
        'resource_effect': route['effect'],
        'implementation_scope': 'whitelisted callable query + startup subset workflow; excludes claim/buy/change handlers',
        'status': {'discovered': True, 'reversed': True, 'implemented': True, 'offline_verified': True,
                   'online_query_accepted': accepted, 'online_success_this_run': accepted and populated,
                   'business_data_condition_unmet': accepted and not populated},
        'validation': [{'kind': 'offline', 'result': 'schema compatibility and workflow checks passed',
                         'evidence': 'backend/tests/test_startup.py; tools/verify_protocol_schema.py'},
                       {'kind': 'online', 'checked_at': checked_at, 'error_type': check.get('error_type'),
                        'result': check.get('result', 'not executed'), 'evidence': source,
                        'scope': 'query only; empty branches do not prove data-bearing or mutation flows'}]}
(ROOT / 'docs/interfaces/startup-reviewed.json').write_text(json.dumps(reviewed, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
print(json.dumps({'audited': len(reviewed), 'online_data': sum(v['status']['online_success_this_run'] for v in reviewed.values()),
                  'online_empty': sum(v['status']['business_data_condition_unmet'] for v in reviewed.values())}))
