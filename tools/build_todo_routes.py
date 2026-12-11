"""Build additive contracts for the reviewed TODO completion workflows."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAMES = {
    'PopularCostumeInfo': 'raids',
    'Alchemy': 'crafting',
    **dict.fromkeys(('EquipMainOptChange', 'EquipSequenceUpgrade', 'EquipUpgrade'), 'equipment'),
    **dict.fromkeys(('CharClassUp', 'CharLevelUp', 'CharHealing', 'CharAwakeActive', 'CharImprintLevelUp',
                     'CostumeUpgrade', 'CostumeBurst', 'CostumePotentialConnect',
                     'CostumeSkillPotentialLock', 'TalentSkillUpgrade'), 'characters'),
    **dict.fromkeys(('FieldObjectResearch', 'FieldObjectRewardList', 'FieldObjectPreview',
                     'WaypointUse', 'WaypointSave', 'FieldObjectPositionUpdate'), 'map'),
    **dict.fromkeys(('MiniGameSichuanInfo', 'MiniGameSichuanStart', 'MiniGameSichuanEnd',
                     'MiniGameSichuanUserRecordInfo'), 'minigames'),
}


def main():
    source = json.loads((ROOT/'docs/interfaces/client-inventory.json').read_text(encoding='utf-8'))
    inventory = {r['path'].lstrip('/'): r for r in source['interfaces']}
    names = dict(NAMES)
    # Each family has a distinct state machine. Registration supplies typed
    # contracts, and does not expose unmanaged mutation buttons in the UI.
    for name in inventory:
        if name.startswith(('TotalWar', 'Colosseum', 'EvilCastle', 'RogueLike')):
            names[name] = 'raids'
    existing = set()
    for filename in ('captured', 'relationship', 'archived', 'event', 'routine'):
        manifest = json.loads((ROOT/f'backend/{filename}_routes.json').read_text(encoding='utf-8'))
        existing.update(r['name'] for r in manifest['routes'])
    routes = []
    for name, module in sorted(names.items()):
        if name in existing:
            continue
        item = inventory[name]
        evidence = [e for e in item['evidence'] if e['type'] != 'PacketTest']
        if item['classification'] != 'production-send' or not evidence:
            continue
        routes.append(dict(name=name, path=item['path'], method='PUT',
            python_method=re.sub(r'(?<!^)(?=[A-Z])', '_', name).lower(), module=module,
            request=item['request'], response=item['response_candidate'], wire='session-aes',
            request_fields=item['request_fields'], response_fields=item['response_fields'],
            captured_sessions=[], observed_in_batch=False,
            builder_tokens=[e['token'] for e in evidence], source_evidence=evidence,
            evidence_kind='installed client source',
            preconditions=['current account state and versioned design tables',
                           'managed workflow; exact single-send payment and postcheck'],
            observed_preceding_paths=[]))
    (ROOT/'backend/todo_routes.json').write_text(json.dumps(dict(client_version='2.38.11',
        assembly_sha256=source['assembly_sha256'], routes=routes), ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print('Registered', len(routes), 'additional TODO contracts')


if __name__ == '__main__':
    main()
