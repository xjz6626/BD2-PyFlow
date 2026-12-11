"""Register source-reviewed shop/refinement/routine contracts without replacing routes."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAMES = {'EquipOptionReRoll': 'equipment', 'EquipOptionReRollConfirm': 'equipment',
         'MyRoomSearchRecommend': 'housing', 'MyRoomLike': 'housing', 'QuestAccept': 'map',
         'MissionUpdate': 'missions'}


def main():
    source = json.loads((ROOT / 'docs/interfaces/client-inventory.json').read_text(encoding='utf-8'))
    inventory = {r['path']: r for r in source['interfaces']}
    routes = []
    for name, module in NAMES.items():
        item = inventory['/' + name]
        routes.append(dict(name=name, path=item['path'], method='PUT',
            python_method=re.sub(r'(?<!^)(?=[A-Z])', '_', name).lower(), module=module,
            request=item['request'], response=item['response_candidate'], wire='session-aes',
            request_fields=item['request_fields'], response_fields=item['response_fields'],
            captured_sessions=[], observed_in_batch=False,
            builder_tokens=[e['token'] for e in item['evidence']], source_evidence=item['evidence'],
            evidence_kind='installed client source',
            preconditions=['current account state and versioned design tables',
                           'bounded reviewed workflow; single send and postcheck'], observed_preceding_paths=[]))
    (ROOT / 'backend/routine_routes.json').write_text(json.dumps(dict(client_version='2.38.11',
        assembly_sha256=source['assembly_sha256'], routes=routes), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('Registered', len(routes), 'additional reviewed routine contracts')


if __name__ == '__main__':
    main()
