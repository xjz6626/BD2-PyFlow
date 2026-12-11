"""Build credential-free runtime contracts for every observed business route."""
import json
import re
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--audit', type=Path, default=ROOT / 'local-validation/2026-11-15/implementation/capture-audit/capture-audit.json')
args = parser.parse_args()
audit = json.loads(args.audit.read_text(encoding='utf-8'))
inventory = {r['path']: r for r in json.loads((ROOT / 'docs/interfaces/client-inventory.json').read_text(encoding='utf-8'))['interfaces']}


def module(name):
    groups = {
        'mail': ('Mail', 'CashMail'), 'gacha': ('Gacha',),
        'equipment': ('Equip', 'Preset'), 'characters': ('Char', 'Costume', 'Deck', 'AllChar'),
        'battle': ('Battle', 'SupporterBattle'), 'pvp': ('Pvp',),
        'dispatch': ('Dispatch', 'HuntDispatch', 'HuntingGround'), 'cafeteria': ('Cafeteria',),
        'missions': ('Mission', 'Pass', 'Achievement'),
        'map': ('Pack', 'Field', 'MonsterInfo', 'Waypoint', 'TodayQuest', 'SaveUserPosition', 'Statue', 'Quest', 'ActiveMap'),
        'raids': ('MonsterHunt', 'TotalWar', 'EvilCastle'), 'guild': ('Guild',),
        'fishing': ('Fishing',), 'dating': ('Dating', 'Friendship'),
        'housing': ('MyRoom', 'Life'), 'minigames': ('MiniGame',),
        'events': ('Event', 'MiniEvent', 'FireWorks', 'SquareReward', 'CommunityReward'),
        'collection': ('Avatar', 'IdCard', 'PrestigeSkin', 'MyLike', 'SpineInteraction', 'PictorialBook'),
        'session': ('Login', 'Schedule', 'Server', 'Notice', 'BalanceVersion', 'ChargeCost', 'SaveTotalBattlePower'),
    }
    return next((key for key, prefixes in groups.items() if name.startswith(prefixes)), 'account')


def snake(name):
    return re.sub(r'(?<!^)(?=[A-Z])', '_', name).lower()


public = {'/MaintenanceInfo', '/ServerInfo', '/ServerNowTime', '/NoticeInfo'}
fixed = {'/LoginUser', '/JoinUser'}
routes = []
preceding = {}
previous = None
for parent in audit['sessions']:
    children = parent.get('children', [parent])
    children = sorted(children, key=lambda r: r.get('request_index', 0) or 0)
    for row in children:
        if previous and previous != row['path']:
            preceding.setdefault(row['path'], set()).add(previous)
        previous = row['path']

special = {
    'MailOpen': ['fresh MailInfo selection; nonempty unclaimed, unexpired attachment IDs', 'query MailInfo again after submission'],
    'GachaBuy': ['current product table and schedule', 'explicit buy_type and owned ticket selection when applicable'],
    'BattleStart': ['successful current BattleEnter and SupporterBattleInfo', 'current deck/rosters and table-backed battle index'],
    'BattleEnd': ['current BattleStart seed/state and BattleVerifyState', 'computed current battle result/statistics; never a captured default'],
    'PvpBattleEnd': ['current PvpBattleMatching response and verified battle state', 'computed PvP result'],
    'EquipBreak': ['fresh owned equipment selection; not equipped/protected/locked', 'client chunk size at most 100 per call; verify post inventory'],
    'EquipSequenceSmelting': ['fresh owned target equipment', 'explicit attempts/target; inspect try_count and consume_item_info; reread inventory'],
    'EquipUpgradeToBreakAuto': ['fresh owned unprotected equipment indices', 'explicit target level; inspect result_type and reported cost'],
    'HuntDispatch': ['current design-table group/hunt and available resource state', 'explicit sweep count and table-backed AP cost'],
    'CharGrowth': ['fresh owned character inventory index', 'explicit current material selection with correct type/id/count'],
    'CostumeNodeActivation': ['owned character and costume', 'current node prerequisites and explicit material selection'],
    'MiniGameRouletteDraw': ['current MiniGameRouletteInfo schedule and draw allowance', 'explicit draw type/count and current consume_item selection'],
    'MiniGameRouletteInfo': ['explicit nonempty current event_schedule_id list; omitted IDs returned business -3 during live verification'],
    'DeckSave': ['fresh owned deck entries with current position/sequence', 'deck_power computed from current client state; do not reuse historical computed power'],
    'ActiveMap': ['current owned/unlocked pack and map', 'verify PackInGameInfo map_active_info after submission'],
    'PackJamEvent': ['current unlocked pack and its event state', 'query PackInGameInfo before and after; do not assume event replay is available'],
    'QuestUpdate': ['current active quest and client-observed objective progress', 'quest_value must come from current objective events, not fabricated completion'],
    'QuestClear': ['current quest objectives actually completed', 'QuestUpdate acknowledgement precedes QuestClear; read PackInGameInfo after'],
    'FieldObjectReward': ['current pack and server/table-backed object group/id', 'object must still be reward eligible; read field/pack state after claim'],
    'SaveUserPosition': ['current actual position JSON for the matching pack', 'PackInGameInfo may return {}; empty object is not a valid position and returned business -3'],
    'MonsterInfo': ['load the matching pack using PackInGameInfo before requesting current monster group IDs', 'missing/mismatched current pack context returned business -9; proper order retested successfully'],
    'SaveTotalBattlePower': ['current client-computed total battle power; do not reuse historical computed totals'],
}
for path, evidence in sorted(audit['routes'].items()):
    source = inventory[path]
    name = path[1:]
    fields = source['request_fields'] or []
    samples = [r for parent in audit['sessions'] for r in parent.get('children', [parent]) if r['path'] == path]
    tokens = [b['token'] for b in source['evidence'] if b['type'] != 'PacketTest']
    conditions = (['public client configuration/version'] if path in public else
                  ['valid provider access token; fixed client login encryption'] if path in fixed else
                  ['valid current account cookie and dynamic key; shared monotonically increasing seq'])
    conditions += special.get(name, ['supply current server/table-backed parameters for this route; no captured IDs are defaults'])
    routes.append({'name': name, 'path': path, 'method': 'PUT', 'python_method': snake(name), 'module': module(name),
        'request': name + 'Request', 'response': name + 'Response',
        'wire': 'public-base64' if path in public else 'fixed-login' if path in fixed else 'session-aes',
        'request_fields': fields, 'response_fields': source['response_fields'],
        'observed_request_fields': sorted({f for r in samples for f in r['request'].get('populated_fields', [])}),
        'observed_response_fields': sorted({f for r in samples for f in r['response'].get('populated_fields', [])}),
        'captured_sessions': sorted(set(evidence['sessions'])), 'builder_tokens': tokens,
        'observed_in_batch': any('batch_index' in r for r in samples),
        'preconditions': conditions,
        'call_order_evidence': source.get('call_order', ['see captured session order']),
        'observed_preceding_paths': sorted(preceding.get(path, [])),
        'precedence_scope': 'observed submission order, not a declaration that all predecessors are mandatory',
        'validation': {'capture_pairs': len(samples), 'request_parsed': evidence['request_decoded'],
                       'response_parsed': evidence['response_decoded'], 'business_codes': evidence['business_codes']},
        'defaults': 'No captured account IDs, item IDs, battle results or material selections are used as defaults.'})
artifact = {'client_version': '2.38.11', 'assembly_sha256': '35D67A3F7C420D8975A49A84AB08B35FF055E91CCAEC20C797D9E5EB7C4AFE50',
            'scope': 'all observed api-cf business routes plus separately implemented BatchRequest', 'routes': routes}
(ROOT / 'backend/captured_routes.json').write_text(json.dumps(artifact, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
print(json.dumps({'business_routes': len(routes), 'modules': len(set(r['module'] for r in routes))}))
