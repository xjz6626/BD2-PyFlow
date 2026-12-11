"""Add source-reversed relationship routes without relabeling them as captures."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAMES = ('FriendshipGift', 'FriendshipSpecialEpisodeClear', 'DatingMessageReward',
         'DatingApBuy', 'CharPartnerReward', 'CharPartnerStoryReward')


def main():
    source = json.loads((ROOT / 'docs/interfaces/client-inventory.json').read_text(encoding='utf-8'))
    inventory = {r['path']: r for r in source['interfaces']}
    routes = []
    for name in NAMES:
        item = inventory['/' + name]
        routes.append({'name': name, 'path': item['path'], 'method': 'PUT',
            'python_method': re.sub(r'(?<!^)(?=[A-Z])', '_', name).lower(),
            'module': 'characters' if name.startswith('CharPartner') else 'dating',
            'request': item['request'], 'response': item['response_candidate'],
            'wire': 'session-aes', 'request_fields': item['request_fields'],
            'response_fields': item['response_fields'], 'captured_sessions': [],
            'observed_in_batch': False, 'builder_tokens': [e['token'] for e in item['evidence']],
            'evidence_kind': 'installed client request builder and protocol descriptors; not a captured route',
            'preconditions': ['current server state and design tables; no captured IDs or costs',
                              'single mutation followed by fresh state verification'],
            'observed_preceding_paths': [], 'source_evidence': item['evidence']})
    output = {'client_version': '2.38.11', 'assembly_sha256': source['assembly_sha256'],
              'scope': 'additional source-reversed relationship routes; capture coverage is separate', 'routes': routes}
    (ROOT / 'backend/relationship_routes.json').write_text(json.dumps(output, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'additional_source_routes': len(routes)}))


if __name__ == '__main__':
    main()
