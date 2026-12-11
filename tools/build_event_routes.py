"""Register current-client event contracts, keeping capture/source evidence separate."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAMES = {'GachaLog': 'gacha', 'PackEventStoryClear': 'events', 'EventReward': 'events',
         'CashShopBuy': 'events', 'CashShopPurchaseCountInfo': 'events',
         'MiniGameBingoPlay': 'minigames', 'MiniPuzzleInfo': 'minigames',
         'MiniPuzzleOpen': 'minigames', 'MiniPuzzleAllOpen': 'minigames',
         'MiniPuzzleRenew': 'minigames', 'CafeteriaRegularCostumeNoteAllReward': 'cafeteria',
          'MonsterHuntChangeTeam': 'raids', 'QuickBattle': 'events'}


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
            captured_sessions=[162] if name == 'GachaLog' else [], observed_in_batch=False,
            builder_tokens=[e['token'] for e in item['evidence']], source_evidence=item['evidence'],
            evidence_kind='2026-11-16 SAZ' if name == 'GachaLog' else 'installed client source',
            preconditions=['current schedule, design data and account state', 'single send and operation-specific postcheck'],
            observed_preceding_paths=[]))
    quick=next(r for r in routes if r['name']=='QuickBattle')
    quick.update(callback_tokens=['0x060191EC'],rule_tokens=['0x0600D2A5','0x060195D6'],
        preconditions=['current active event hub and schedule', 'QuickBattlePossible=1 and all challenge rewards completed',
                       'only current free event AP; no stacked AP or purchases', 'mode 17 and the current battle deck, group and stage',
                       '1–100 runs per request; receipt, AP, progress and reward inventory postchecks'])
    (ROOT / 'backend/event_routes.json').write_text(json.dumps(dict(client_version='2.38.11',
        assembly_sha256=source['assembly_sha256'], routes=routes), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('Registered', len(routes), 'additional event contracts')


if __name__ == '__main__':
    main()
