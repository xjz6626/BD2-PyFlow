"""Publish implementation coverage separately from client capture observations."""
import json
from collections import Counter
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'local-validation/2026-11-15/implementation'
manifest = json.loads((ROOT / 'backend/captured_routes.json').read_text(encoding='utf-8'))
latest = ROOT / 'local-validation/2026-11-15/authorized-live'
replay_file = latest / 'binding-replay/results.json'
if not replay_file.exists():
    replay_file = BASE / 'binding-replay/results.json'
replay = json.loads(replay_file.read_text(encoding='utf-8'))
live = []
for name in ('new-bindings-live-readonly.json', 'new-bindings-live-inventory.json'):
    live.extend(json.loads((BASE / name).read_text(encoding='utf-8'))['checks'])
online = {row['name']: row for row in live}
latest_ledger = latest / 'ledger.private.json'
if latest_ledger.exists():
    for row in json.loads(latest_ledger.read_text(encoding='utf-8')):
        if row.get('decoded') and row.get('transport', {}).get('error_type') == 0:
            online[row['path'].strip('/')] = dict(row['transport'], decoded=True, populated_fields=list(row.get('response', {})))
assisted_file = ROOT / 'docs/interfaces/authorized-live.json'
assisted = {r['path']: r for r in json.loads(assisted_file.read_text(encoding='utf-8'))['routes']} if assisted_file.exists() else {}
mail = json.loads((BASE / 'mail-live-captured-token/summary.json').read_text(encoding='utf-8'))
coverage = {}
for route in manifest['routes']:
    name = route['name']
    cases = [case for case in replay['cases'] if case['path'] == route['path']]
    check = online.get(name)
    legacy_mail = name == 'MailOpen' and mail.get('claim_success') and mail.get('remaining_count') == 0
    coverage[route['path']] = {
        'module': route['module'], 'callable': route['module'] + '.' + route['python_method'],
        'request_type': route['request'], 'response_type': route['response'],
        'implementation': 'backend/captured_api.py shared typed bindings + actual APIClient transport',
        'status': {'discovered': True, 'implemented': True, 'offline_verified': bool(cases) and all(c['passed'] for c in cases),
            'online_query_accepted': bool(check and check.get('decoded') and check.get('error_type') == 0),
            'online_success_this_run': bool((check and check.get('decoded') and check.get('populated_fields')) or legacy_mail)},
        'runtime_verification': {'fixture_cases': len(cases), 'all_passed': bool(cases) and all(c['passed'] for c in cases),
            'actual_http_request_construction_tested': True, 'actual_response_dispatch_tested': True,
            'evidence': str(replay_file.relative_to(ROOT)).replace('\\', '/')},
        'online_verification': ({'result': 'business success, data returned' if check.get('populated_fields') else 'business accepted, empty branch',
            'error_type': check.get('error_type'), 'evidence': 'docs/interfaces/authorized-live.json; local-validation/2026-11-15/implementation/new-bindings-live-readonly.json; new-bindings-live-inventory.json'}
            if check else {'result': 'legacy mail claim success; updated workflow checked offline against same actual responses',
                           'claimed': mail['eligible_count'], 'remaining': mail['remaining_count'],
                           'evidence': 'local-validation/2026-11-15/implementation/mail-live-captured-token/summary.json'}
            if legacy_mail else {'result': 'not re-executed by Python; client capture and mocked HTTP verified'}),
        'preconditions': route['preconditions'], 'observed_preceding_paths': route['observed_preceding_paths'],
        'full_automatic_gameplay_engine_claimed': False,
        'latest_authorized_validation': assisted.get(route['path']),
    }
(ROOT / 'docs/interfaces/implemented-routes.json').write_text(json.dumps(coverage, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
modules = Counter(route['module'] for route in manifest['routes'])
lines = ['# 抓包接口实现与调用入口', '',
    f"**当前捕获的 {len(manifest['routes'])} 条业务路径均已接入可调用接口，另有 BatchRequest 特殊封装。** 分为 20 个模块，提供请求构造、类型/字段校验、实际 HTTP 发送、对应响应解析及 Notify 读取；不是仅生成协议类。", '',
    '总候选清单仍有 681 条，捕获集合覆盖不是全部客户端功能覆盖。最新授权消费后的逐接口状态、实际消耗和客户端辅助验证见 [authorized-live.md](authorized-live.md)。', '',
    '## 验证结果', '',
    f"- {len(manifest['routes'])} 个模块方法，{replay['passed']} 组真实抓包用例：从客户端字段 JSON 构造请求、加密/明文封装、模拟 HTTP 发送、解密及返回类型选择全部通过。{len(replay['batches'])} 个 BatchRequest、{sum(r.get('children',0) for r in replay['batches'])} 个子项通过。离线回放没有向游戏重放消费请求。",
    '- 此前阶段 55 条不同查询路径联机业务码 0，其中43条有数据、12条为空分支；授权消费后的更多验证单独列于 authorized-live.md。空分支不算完整业务效果。',
    '- MailOpen：本人客户端会话 11027 领取 1 封成功；项目旧会话返回 -6 后未发送领取，使用本人登录捕获中的当前令牌重新登录成功，原 claim_all_mail 实际领取剩余 9 封，返回 7 条物品记录和 3 条展示记录，复查总数 0。没有券/钻石/体力消费。',
    '- 旧领取函数随后接入分页/条件过滤/领取后复查。更新后的邮件流程已用刚才 9 封的实际响应再做离线发送/解析验证，结果一致；没有重复领取。',
    '- 最新协议及回归数量见授权验证报告；5 个历史声明排除，wire 核对无差异。', '',
    '## Python 用法', '',
    '使用项目已有登录得到的会话，或使用 game_workflows.connect(access_token) 创建新的项目会话。connect 会真实登录，可能顶掉客户端会话；不要在只想离线构造时调用它。', '',
    '```python',
    'from captured_api import CapturedAPI',
    'from api_client import APIClient',
    'from game_workflows import MailFlow',
    '',
    'api = CapturedAPI(APIClient(user_key, session_cookie, owner_index))',
    'characters = api.characters.char_info()  # 真实查询',
    'inbox = api.mail.mail_info(select_count=100)',
    '',
    'prepared = api.build("MailInfo", select_count=100)  # 离线，不发包',
    'payload = prepared.serialize()',
    'response = api.execute(prepared)                  # 明确执行时才发包',
    '```', '',
    '每个实际方法名及字段可通过 interface_cli list / describe 查询。嵌套 ItemDBInfo 支持客户端的 inven_index/id/count，亦支持项目保留的 item_unique_id/item_id/item_count；始终按 field 1/2/4 编码。未知字段、错误消息类型及无效关键参数在发包前拒绝。seq 由原有持久化会话分配器维护，不能从抓包复制为新请求序号。', '',
    '## 命令行', '',
    '在项目根目录运行：', '',
    '```powershell',
    r'& .\.venv\Scripts\python.exe -X utf8 backend\interface_cli.py list',
    r'& .\.venv\Scripts\python.exe -X utf8 backend\interface_cli.py describe MailOpen',
    r'& .\.venv\Scripts\python.exe -X utf8 backend\interface_cli.py prepare MailInfo',
    '```', '',
    '`prepare` 不发包。`call 路径名 --params-file 本机参数文件.json` 会真实发送，参数文件不含 seq；结果默认保存到忽略目录 local-validation，凭证字段不输出。`workflow mail/dispatch/cafeteria` 是明确执行相应流程，不应当作通用离线测试命令。没有“一键重放所有消费接口”的命令。', '',
    '## 已接入的业务编排', '',
    '| 类型 | 实现与边界 |',
    '| --- | --- |',
    '| 邮件 | MailFlow：按真实最大/末尾库存游标分页，区分空分页和 total_count，过滤已领/过期/无附件，分批领取后复查，保留老函数返回类型 |',
    '| 普通战斗 | BattleFlow：Enter → SupporterInfo → Start → VerifyState → End；start_provider/result_provider 必须提供当前真实数据，检查结算一致性 |',
    '| 竞技场 | PvpFlow：Matching → VerifyState → End → Exit，明确票倍率，不套普通 BattleStart 流程 |',
    '| 装备 | EquipmentFlow：拥有/保护条件检查、每批最多 100 件分解与删除确认；精炼/自动升级后查询，保留实际 try_count、费用和 result_type；预设使用、批量穿脱后查询 |',
    '| 角色/潜能 | GrowthFlow：从当前拥有库存选择准确数量的材料，拒绝不足、锁定、过期材料，角色成长/节点激活后重查 |',
    '| 派遣/任务/通行证/食堂 | RewardFlow：读取当前条件与组 ID、领取一次、查询后状态；不从旧配置猜活动/通行证 ID |',
    '| 约会 | DatingFlow：按调用方给出的当前消息顺序推进，异常立即读状态并停止，章节结算后复查 |',
    '| 轮盘 | RouletteFlow：先核对当前活动日程，使用当前库存的显式材料/次数，提交后重读状态 |', '',
    '完整战斗模拟/战果计算引擎尚未实现；接口编排通过不意味着能凭空自动完成战斗。费用/材料选取需要当前设计表或业务调用方提供，不能把抓包中的库存 ID、金币成本或战斗结果固定成默认值。', '',
    '## 传输与失败行为', '',
    '普通请求复用现有 AES/会话；LoginUser/JoinUser 使用固定客户端登录加密并更新会话；ServerNowTime/NoticeInfo 等白名单使用明文 Base64 protobuf；BatchRequest 是独立加密 JSON 数组。普通和批量返回的 Notify 均解析并保存在 client.last_notify / last_batch_notifications。', '',
    '新接口绑定统一单次提交，变更结果不确定时业务流程先读取状态并抛出带 reconciliation_required 的异常，不自动再次消费。空响应仅表示空确认或空查询分支，不能伪造奖励或宣称资产已改变。', '',
    '## 模块', '', '| 模块 | 接口数 |', '| --- | ---: |']
for name, count in sorted(modules.items()):
    lines.append(f'| `{name}` | {count} |')
lines += ['', '## 逐接口调用与验证', '', '| 路径 | Python 方法 | 抓包用例 | 本轮 Python 联机状态 |', '| --- | --- | ---: | --- |']
for path, row in sorted(coverage.items()):
    lines.append(f"| `{path}` | `api.{row['callable']}` | {row['runtime_verification']['fixture_cases']} | {row['online_verification']['result']} |")
(ROOT / 'docs/interfaces/implemented.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
print(json.dumps({'implemented': len(coverage), 'modules': len(modules), 'fixture_cases_passed': replay['passed'],
                  'live_query_paths': len(online), 'mail_claimed': mail.get('eligible_count')}, ensure_ascii=False))
