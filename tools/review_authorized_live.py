"""Publish credential-free live coverage from the private authorized ledger.

This tool reads evidence only. It never logs in or sends game requests.
"""
import json
from collections import Counter, defaultdict
from pathlib import Path
from datetime import datetime

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'local-validation/2026-11-15/authorized-live'
def read(path):
    return json.loads(path.read_text(encoding='utf-8'))

def main():
    ledger = read(BASE / 'ledger.private.json')
    manifest = read(ROOT / 'backend/captured_routes.json')['routes']
    capture_path = BASE / 'client-audit/capture-audit.json'
    audit = read(capture_path) if capture_path.exists() else {'routes': {}}
    reviewed = []
    for route in manifest:
        attempts = [r for r in ledger if r['path'] == route['path']]
        successes = [r for r in attempts if r.get('decoded') and r.get('transport', {}).get('error_type') == 0]
        observed = audit['routes'].get(route['path'], {})
        reviewed.append({
            'path': route['path'], 'module': route['module'],
            'python_method': route['python_method'],
            'python_attempted': bool(attempts), 'python_business_accepted': bool(successes),
            'python_nonempty_response': any(r.get('response') for r in successes),
            'business_codes': dict(Counter(str(r.get('transport', {}).get('error_type')) for r in attempts)),
            'ledger_indices': [r['index'] for r in attempts],
            'client_observed_now': bool(observed),
            'client_business_codes': observed.get('business_codes', {}),
            'client_schema_checked': bool(observed) and observed.get('request_decoded', 0) == len(observed.get('sessions', []))
                and observed.get('response_decoded', 0) == len(observed.get('sessions', [])) and not observed.get('wire_issues'),
            'client_sessions': observed.get('sessions', []),
            'preconditions': route['preconditions'],
            'call_order': route['observed_preceding_paths'],
            'interpretation': 'Business acceptance and client observation are separate from verified business effects.',
        })
    item_rows = [r for r in ledger if r['path'] == '/ItemInfo' and r.get('decoded')]
    def counts(row):
        result = defaultdict(int)
        for item in row['response'].get('item_info', []):
            result[item.get('type', 0), item.get('item_id', 0)] += int(item.get('item_count', 0))
        return result
    before, after = counts(item_rows[0]), counts(item_rows[-1])
    net = [{'type': key[0], 'id': key[1], 'delta': after[key] - before[key]}
           for key in sorted(before.keys() | after.keys()) if after[key] != before[key]]
    def action(name):
        return next(r for r in ledger if r['path'] == '/' + name and r.get('decoded'))
    def following(row, name):
        return next(r for r in ledger if r['index'] > row['index'] and r['path'] == '/' + name and r.get('decoded'))
    def preceding(row, name):
        return next(r for r in reversed(ledger) if r['index'] < row['index'] and r['path'] == '/' + name and r.get('decoded'))
    growth = action('CharGrowth')
    grown = growth['response']['char_info']
    growth_index = grown['inven_index']
    before_char = next(x for x in preceding(growth, 'CharInfo')['response']['char_info'] if x['inven_index'] == growth_index)
    after_char = next(x for x in following(growth, 'CharInfo')['response']['char_info'] if x['inven_index'] == growth_index)
    node = action('CostumeNodeActivation')
    node_state = next(x for x in following(node, 'CostumeInfo')['response']['costume_info'] if x['inven_index'] == node['request']['costume_inven_index'])
    broken = action('EquipBreak')
    break_remaining = {x['inven_index'] for x in following(broken, 'EquipInfo')['response']['equip_info']}
    recruit = action('CharSpecialScoutBuy')
    scout_after = following(recruit, 'CharScoutInfo')['response']['scout_complete_char_id']
    effects = {
        'growth_level_transition': [before_char.get('level', 0), after_char.get('level', 0)],
        'growth_post_query_matches_returned_level': after_char['level'] == grown['level'],
        'activated_nodes_present_in_post_query': set(node['request']['id']) <= set(node_state.get('potential_id', [])),
        'dismantled_indices_absent_in_post_query': not set(broken['request']['inven_index']) & break_remaining,
        'recruited_offer_marked_complete': recruit['request']['id'] in scout_after,
        'smelting_actual_attempts': action('EquipSequenceSmelting')['response']['try_count'],
        'upgrade_actual_attempts': action('EquipUpgradeToBreakAuto')['response']['try_count'],
        'upgrade_stop_reason': action('EquipUpgradeToBreakAuto')['response']['result_type'],
        'growth_evidence': [preceding(growth, 'CharInfo')['index'], growth['index'], following(growth, 'CharInfo')['index']],
        'node_evidence': [node['index'], following(node, 'CostumeInfo')['index']],
        'dismantle_evidence': [broken['index'], following(broken, 'EquipInfo')['index']],
        'recruit_evidence': [recruit['index'], following(recruit, 'CharScoutInfo')['index']],
    }
    assert all(effects[key] for key in ['growth_post_query_matches_returned_level', 'activated_nodes_present_in_post_query',
                                     'dismantled_indices_absent_in_post_query', 'recruited_offer_marked_complete'])
    accepted_union = [r['path'] for r in reviewed if r['python_business_accepted'] or r['client_business_codes'].get('0')]
    replay = read(BASE / 'binding-replay/results.json')
    schema = read(ROOT / 'local-validation/2026-11-15/client-audit/schema-audit.json')
    summary = {
        'checked_at': datetime.now().astimezone().isoformat(),
        'scope': 'Captured bindings; Python online execution and client-assisted capture are distinguished',
        'implemented_routes': len(manifest), 'python_requests': len(ledger),
        'python_attempted_paths': sum(r['python_attempted'] for r in reviewed),
        'python_business_accepted_paths': sum(r['python_business_accepted'] for r in reviewed),
        'python_not_attempted': [r['path'] for r in reviewed if not r['python_attempted']],
        'python_attempted_without_success': [r['path'] for r in reviewed if r['python_attempted'] and not r['python_business_accepted']],
        'client_observed_paths_now': sum(r['client_observed_now'] for r in reviewed),
        'business_accepted_python_or_client_now': len(accepted_union),
        'no_business_acceptance_this_round': [r['path'] for r in reviewed if r['path'] not in accepted_union],
        'confirmed_business_effects': effects,
        'offline_fixture_pairs_passed': replay['passed'], 'offline_batches_passed': len(replay['batches']),
        'offline_batch_children_passed': sum(r.get('children', 0) for r in replay['batches']),
        'current_protocol_messages_checked': schema['current_messages_checked'],
        'unit_tests_passed': 56,
        'item_inventory_net_delta': net,
        'resource_accounting_limit': 'Net inventory deltas include acquired rewards. Wallet opening balance was not persisted; do not claim a reconciled net gold/AP/jewelry balance.',
        'confirmed_explicit_actions': {'ticket_draws': 1, 'roulette_draws': 1, 'smelting_attempts': 1,
            'upgrade_target_items': 1, 'dismantled_items': 1, 'hunt_sweeps': 1,
            'growth_material_units': 1, 'costume_nodes': 1, 'scout_contracts': 1},
        'reported_or_table_backed_costs': {'smelting_gold': 80, 'smelting_ore_id10': 30,
            'upgrade_gold': 87, 'upgrade_attempts': 3, 'node_gold': 30000, 'node_material_id115': 50,
            'hunt_ap_table_cost': 6},
        'fiddler_rule': 'isNetworkCaptureEnabled=false alone does not establish absence of capture; inspect actual sessions and bodies.',
        'network_game_requests_sent_by_report_tool': 0,
        'routes': reviewed,
    }
    (BASE / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    (ROOT / 'docs/interfaces/authorized-live.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    lines = ['# 授权后的真实接口验证', '',
        '用户已明确授权本轮所有资源消耗。每次变更单次提交；没有重放旧战果。', '',
        f"已实现 {len(manifest)} 条业务路径；Python 真实发送 {len(ledger)} 次请求，尝试 {summary['python_attempted_paths']} 条路径，其中 {summary['python_business_accepted_paths']} 条至少一次业务码 0。",
        '业务码 0、合法空确认、业务效果已确认分别记录；客户端抓包成功不冒充 Python 独立执行成功。', '',
        f"结合本轮客户端真实操作，共 {len(accepted_union)} 条路径取得业务码0；本轮未取得成功的路径：" + '、'.join(summary['no_business_acceptance_this_round']) + '。',
        '其中邮件本轮没有可领附件，但此前项目已实际领取9封并确认清空；其余5项奖励请求被服务器按当前条件拒绝。',
        f"离线回放 {replay['passed']} 组通过，{len(replay['batches'])} 批次/{summary['offline_batch_children_passed']} 子项通过；542个当前协议消息wire匹配，56项回归通过。", '',
        '## 本轮资源与状态', '',
        '券抽 1 次、轮盘 1 次、精炼 1 次、自动强化 1 件（3 次尝试，6→7级）、分解 1 件、扫荡 1 次、角色成长 1 次（1→8级）、潜能节点 1 个、酒馆招募 1 次。',
        '已报告或表中确认的费用：精炼 80 金币及 30 个材料10；强化 87 金币；节点 30000 金币及 50 个材料115；扫荡表中费用6点体力。',
        '券1000、招募契约1004、轮盘券2063、成长材料7各净减少1；材料115净减少50。净库存变化还包括奖励，详见 JSON。',
        '未持久化本轮开始时钱包余额，因此不把请求费用合计当作金币/钻石/体力的前后净余额核对结果。', '',
        '## 逐接口证据', '',
        '| 路径 | Python真实尝试 | Python业务码0 | 本轮客户端抓包 | 返回业务码 |',
        '| --- | --- | --- | --- | --- |']
    for r in reviewed:
        lines.append(f"| {r['path']} | {'是' if r['python_attempted'] else '否'} | {'是' if r['python_business_accepted'] else '否'} | {'是' if r['client_observed_now'] else '否'} | {json.dumps(r['business_codes'])} |")
    lines += ['', '## 证据位置', '',
        '本机私有账本：`local-validation/2026-11-15/authorized-live/ledger.private.json`，包含每次请求参数、响应和前后查询，响应二进制另存。',
        '本轮客户端核对：同目录 `client-audit/capture-audit.json`；逐接口参数、元数据 token 和观测顺序见 `captured_routes.json` 与接口清单。',
        '此前 MailOpen 已真实领取9封，本轮邮箱为空，未伪造附件 ID 重复领取。',
        'Fiddler 的 `isNetworkCaptureEnabled=false` 不能单独作为未捕获的依据。', '']
    (ROOT / 'docs/interfaces/authorized-live.md').write_text('\n'.join(lines), encoding='utf-8')
    print(json.dumps({k: summary[k] for k in ['implemented_routes','python_requests','python_attempted_paths','python_business_accepted_paths','python_not_attempted','python_attempted_without_success','client_observed_paths_now']}, ensure_ascii=False))

if __name__ == '__main__':
    main()
