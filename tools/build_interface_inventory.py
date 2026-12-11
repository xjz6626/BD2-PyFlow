"""Build an evidence inventory, never equating descriptor presence with reachability."""
import json
import re
import csv
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from google.protobuf import descriptor_pb2 as pb

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'local-validation/2026-11-15'


def build():
    index = json.loads((BASE / 'client-audit/il-index.json').read_text(encoding='utf-8-sig'))
    schema = pb.FileDescriptorSet.FromString((BASE / 'all-interfaces/current-client-protocol.pb').read_bytes())
    messages = {m.name: m for f in schema.file for m in f.message_type}
    enums = {e.name: {v.name: v.number for v in e.value} for f in schema.file for e in f.enum_type}
    builders = {}
    callers = json.loads((BASE / 'client-audit/caller-index.json').read_text(encoding='utf-8-sig')) if (BASE / 'client-audit/caller-index.json').exists() else []
    for method in index['methods']:
        if method['type'].startswith('Proto.'):
            continue
        for call in method['calls']:
            match = re.search(r'Proto.Net\.(\w+Request)::\.ctor\(', call)
            if match:
                builders.setdefault(match[1], []).append({
                    'type': method['type'], 'method': method['method'], 'token': method['token'],
                    'sends_directly': any('BDNetwork.NetworkManager::Send(' in c for c in method['calls']),
                    'setters': [c for c in method['calls'] if match[1] + '::set_' in c],
                    'callers': [c for c in callers if c['builder_token'] == method['token']],
                })
    old = json.loads((BASE / 'all-interfaces/final-summary.json').read_text(encoding='utf-8-sig'))
    historical = {row['path']: row for row in old['interfaces']}
    captures = {}
    capture_index = ROOT / 'captures/sessions.csv'
    if capture_index.exists():
        with capture_index.open(encoding='utf-8-sig', newline='') as handle:
            for session in csv.DictReader(handle):
                if session['host'] not in ('api-cf.bd2.pmang.cloud', 'api.bd2.pmang.cloud') or session['method'] == 'CONNECT':
                    continue
                captures.setdefault(session['path_without_query'], []).append({
                    key: session[key] for key in ('capture', 'session', 'method', 'status', 'request_file', 'response_file')})

    def fields(message):
        return [{'name': f.name, 'number': f.number, 'wire_type': pb.FieldDescriptorProto.Type.Name(f.type),
                 'repeated': f.label == f.LABEL_REPEATED, 'type_name': f.type_name or None}
                for f in messages[message].field] if message in messages else None

    def module(name):
        groups = {
            'account-inventory': ('Login', 'Join', 'User', 'Item', 'Charge', 'Leave', 'Nickname'),
            'character-equipment': ('Char', 'Equip', 'Costume', 'Deck', 'Preset', 'Talent'),
            'missions-rewards': ('Mission', 'EventMission', 'Achievement', 'Attendance', 'Mail'),
            'map': ('Pack', 'Field', 'Monster', 'Waypoint', 'TodayQuest', 'ActiveMap'),
            'battle': ('Battle',), 'gacha-shop': ('Gacha', 'Cash', 'Shop', 'Market'),
            'public-config': ('Maintenance', 'Server', 'BalanceVersion'),
        }
        return next((k for k, prefixes in groups.items() if name.startswith(prefixes)), 'other-content')

    routes = []
    for name in sorted(set(builders) | {n for n in messages if n.endswith('Request')}):
        path = '/' + name.replace('Request', '').replace('Response', '')
        evidence = builders.get(name, [])
        production = [b for b in evidence if b['type'] != 'PacketTest']
        direct = [b for b in production if b['sends_directly']]
        classification = ('production-send' if direct else 'production-construction-unconfirmed-send'
                          if production else 'test-only' if evidence else 'schema-only')
        response = name.replace('Request', 'Response')
        routes.append({
            'path': path, 'method': 'PUT' if direct else None, 'module': module(name),
            'request': name, 'response_candidate': response if response in messages else None,
            'response_mapping': 'requires callback audit', 'classification': classification,
            'admin_or_cheat_name': bool(re.search('Cheat|Test|Admin', name)),
            'evidence': evidence, 'request_fields': fields(name), 'response_fields': fields(response),
            'transport_evidence': ['0x06019059', '0x06018FC6', '0x06018FC9'],
            'auth_encryption': 'see transport.md; special public/login paths require separate handling',
            'preconditions': ['not yet audited'], 'call_order': ['not yet audited'],
            'resource_effect': 'unknown; do not execute based on naming',
            'status': {'discovered': True, 'reversed': False, 'implemented': path in historical,
                       'offline_verified': False, 'online_success_this_run': False},
            'implementation_scope': 'existing module; full flow review pending' if path in historical else 'none',
            'historical_validation': historical.get(path), 'validation': [],
            'historical_capture_sessions': captures.get(path, []),
        })
    artifact = {'assembly_sha256': index['sha256'], 'scope': 'Proto.Net HTTP request candidates; TCP/CDN/telemetry tracked separately',
                'limitations': ['production-send proves a non-PacketTest send method exists, not UI reachability',
                                'scanner proves constructor and Send co-location; exact argument dataflow requires module audit',
                                'callback response candidates and business preconditions require per-module review',
                                'no claim that every constructed request is a live server endpoint'],
                'counts': dict(Counter(r['classification'] for r in routes)), 'enums': enums, 'interfaces': routes}
    tcp = {}
    literals = []
    for method in index['methods']:
        if method['type'].startswith(('Proto.', 'Network.TCP.')):
            continue
        evidence = {k: method[k] for k in ('type', 'method', 'token')}
        for call in method['calls']:
            match = re.search(r'Network.TCP\.(CS\w+Request)::\.ctor\(', call)
            if match:
                tcp.setdefault(match[1], []).append(evidence)
        for value in method['strings']:
            if not value.startswith(('https://', 'http://')):
                continue
            url = urlsplit(value)
            clean = urlunsplit((url.scheme, url.netloc.split('@')[-1], url.path, '', ''))
            category = ('telemetry' if 'LiveLogger' in method['type'] else
                        'public-config' if 'StateCheckInfoJson' in clean else
                        'test-sample' if 'Test' in method['type'] or 'Sample' in method['type'] else
                        'connectivity-probe' if clean == 'http://google.com' else 'external-link-or-tooling')
            literals.append({'url_without_query': clean, 'category': category, 'evidence': evidence,
                             'status': 'discovered; not counted as a game business endpoint'})
    artifact['other_surfaces'] = {
        'tcp_udp_requests': [{'request': name, 'transport': 'TCP/UDP; per-message framing not yet audited',
                              'evidence': evidence, 'status': 'discovered; not implemented'} for name, evidence in sorted(tcp.items())],
        'url_literals': literals,
        'cdn': [{'path': '/release/common-dbdata.info', 'token': '0x06018FC0'},
                {'path': '/release/common-dbdata.bin', 'token': '0x06018FC1'}],
        'special_envelopes': [{'path': '/BatchRequest', 'method': 'PUT', 'format': 'encrypted JSON array',
                               'evidence': 'BDNetwork.NetworkManager.BatchRequest; network-manager.cs'}],
        'gaps': ['dynamic CDN/API URLs from StateCheckInfo/config must be followed separately',
                 'TCP request constructors are not individual HTTP routes; message IDs/framing/session transitions pending']}
    types = {}
    def describe(message, prefix=''):
        full = prefix + message.name
        types[full] = {'fields': [{'name': f.name, 'number': f.number, 'type': pb.FieldDescriptorProto.Type.Name(f.type),
                                  'repeated': f.label == f.LABEL_REPEATED, 'type_name': f.type_name or None}
                                 for f in message.field],
                       'enums': {e.name: {v.name: v.number for v in e.value} for e in message.enum_type}}
        for nested in message.nested_type:
            describe(nested, full + '.')
    for message in messages.values():
        describe(message)
    (ROOT / 'docs/interfaces/protocol-types.json').write_text(json.dumps(
        {'assembly_sha256': index['sha256'], 'messages': types, 'enums': enums}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    reviewed = ROOT / 'docs/interfaces/reviewed-interfaces.json'
    baseline = BASE / 'client-audit/readonly-baseline.json'
    if baseline.exists():
        report = json.loads(baseline.read_text(encoding='utf-8'))
        checks = {c['path']: c for c in report['checks']}
        for route in routes:
            check = checks.get(route['path'])
            if check:
                route['status']['online_query_accepted'] = check.get('passed') is True
                route['status']['online_success_this_run'] = check.get('passed') is True and bool(check.get('populated_fields'))
                route['validation'].append({'kind': 'online-readonly-baseline', 'checked_at': report['checked_at'],
                    'error_type': check.get('error_type'), 'decoded': check.get('passed'),
                    'evidence': 'local-validation/2026-11-15/client-audit/readonly-baseline.json',
                    'scope': 'query response; empty data does not prove dependent reward/interaction branches'})
    if reviewed.exists():
        reviews = json.loads(reviewed.read_text(encoding='utf-8'))
        for route in routes:
            if route['path'] in reviews:
                route.update(reviews[route['path']])
    startup = ROOT / 'docs/interfaces/startup-reviewed.json'
    if startup.exists():
        reviews = json.loads(startup.read_text(encoding='utf-8'))
        for route in routes:
            if route['path'] in reviews:
                route.update(reviews[route['path']])
    actions = ROOT / 'docs/interfaces/live-actions-reviewed.json'
    if actions.exists():
        reviews = json.loads(actions.read_text(encoding='utf-8'))
        for route in routes:
            if route['path'] in reviews:
                route.update(reviews[route['path']])
    captures_reviewed = ROOT / 'docs/interfaces/capture-reviewed.json'
    if captures_reviewed.exists():
        captured = json.loads(captures_reviewed.read_text(encoding='utf-8'))
        for route in routes:
            if route['path'] in captured:
                route['current_client_capture'] = captured[route['path']]
    implementations = ROOT / 'docs/interfaces/implemented-routes.json'
    if implementations.exists():
        implemented = json.loads(implementations.read_text(encoding='utf-8'))
        for route in routes:
            if route['path'] in implemented:
                runtime = implemented[route['path']]
                route['runtime_implementation'] = runtime
                route['status']['implemented'] = runtime['status']['implemented']
                route['status']['offline_verified'] = runtime['status']['offline_verified']
                route['implementation_scope'] = 'callable captured API binding; business automation scope in implemented.md'
    out = ROOT / 'docs/interfaces/client-inventory.json'
    out.write_text(json.dumps(artifact, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'candidates': len(routes), **artifact['counts']}, ensure_ascii=False))


if __name__ == '__main__':
    build()
