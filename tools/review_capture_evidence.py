"""Create reviewable capture evidence without calling observed paths implemented."""
import json
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import protos_pb2 as pb
BASE = ROOT / 'local-validation/2026-11-15/capture-audit'
audit = json.loads((BASE / 'capture-audit.json').read_text(encoding='utf-8'))
flows = json.loads((BASE / 'workflow-audit.json').read_text(encoding='utf-8'))
inventory = json.loads((ROOT / 'docs/interfaces/client-inventory.json').read_text(encoding='utf-8'))
existing = {row['path']: row for row in inventory['interfaces']}
leaves = []
for top in audit['sessions']:
    for row in top.get('children', [top]):
        leaves.append({**row, 'capture_session': top['id'], 'new_after_baseline': top['new_after_baseline']})
evidence = {}
for path, result in audit['routes'].items():
    samples = [row for row in leaves if row['path'] == path]
    evidence[path] = {
        'session_ids': sorted(set(result['sessions'])), 'message_pairs': len(samples),
        'request_type': samples[0]['request'].get('message'), 'response_type': samples[0]['response'].get('message'),
        'request_fields': sorted({field for row in samples for field in row['request'].get('populated_fields', [])}),
        'response_fields': sorted({field for row in samples for field in row['response'].get('populated_fields', [])}),
        'request_parsed': result['request_decoded'], 'response_parsed': result['response_decoded'],
        'business_codes': result['business_codes'], 'response_results': result['response_results'],
        'wire_issues': result['wire_issues'], 'client_observed': True,
        'capture_payload_verified': result['request_decoded'] == len(samples) and result['response_decoded'] == len(samples) and not result['wire_issues'],
        'python_implementation_completed_by_this_capture': False,
        'project_request_schema_present': hasattr(pb, samples[0]['request'].get('message', '')),
        'project_response_schema_present': hasattr(pb, samples[0]['response'].get('message', '')),
        'evidence': 'local-validation/2026-11-15/capture-audit/capture-audit.json',
    }
(ROOT / 'docs/interfaces/capture-reviewed.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
lines = ['# 本轮 Fiddler 请求与响应核对', '',
    '本报告只核对用户在客户端执行的操作；分析期间没有向游戏服务器重放请求，也没有重新登录或修改用户会话。', '',
    f"核对时间：{audit['checked_at']}。192 条 HTTP 会话，6 个 BatchRequest 含 79 个子项，展开为 265 组业务请求/响应，覆盖 142 条业务路径；其中新增 160 条 HTTP 会话，展开 172 组、69 条路径。其余会话是同一次登录的初始化基线，不能全算新增。", '',
    '所有捕获请求的客户端版本头为 2.38.11。265 组业务码均为 0，请求与响应全部解密解析，顶层和嵌套字段均未发现未知字段或 wire 类型冲突；265 个 Notify 也已解析。222 组响应有非默认数据，43 组为空/默认值或空确认。', '',
    '响应外层 length 核对为解密后 protobuf 的 Base64 字符数，不能直接当 protobuf 字节数。已处理 MCP 资源内仍保留的 HTTP chunked 传输编码。', '',
    'MCP 原先把 JSON data 脱敏为 !!!sanitized!!!；用户关闭 MCP 输出脱敏后已重新读取全部会话。脱敏版本与未脱敏版本分目录保留，原始文件均有 SHA-256 清单。解密后的 Token、Cookie、动态密钥不写入审计报告。', '',
    '## 发现并修复', '',
    '`/LoginUser` 的实际类型是 LoginUserResponse，而旧项目使用 PlatformLoginResponse。后者只能读取部分兼容字段，会静默丢失登录奖励及部分公会/显示设置。', '',
    '客户端正式发送方法 0x06019279 的真实回调 0x0601927D 明确使用 LoginUserResponse.Parser。已修复本机 login_module.py、可提交的 login_module.example.py 及清单映射，新增当前响应与依赖协议。对 6211 的实际响应进行了离线 handler 验证，未发送新的登录请求。回归测试同时证明旧类型会漏字段，新类型完整解析。', '',
    '## 已观察到的业务流程', '',
    '- 普通战斗共 5 条完整链：BattleEnter → SupporterBattleInfo → BattleStart → BattleVerifyState → BattleEnd。模式值为 17，每条请求 seq 连续，结算请求和响应 battle_result 均为 1，每次 reward_bundle 含 2 项物品记录及 1 项展示记录；其他空奖励容器不算实际奖励。',
    '- 竞技场：7391 PvpBattleMatching → 7424 BattleVerifyState → 7425 PvpBattleEnd → 7434 BattleExit。匹配请求 boost_pvp_ticket=5，结算结果一致，返回 change_vp=16 与物品奖励记录。本次链没有使用普通 BattleStart，不能强行统一两套流程。',
    '- 7334 EquipBreak 选中 32 件装备，返回奖励；7343 EquipUpgradeToBreakAuto 的目标等级为 9，返回 try_count=564、upgrade_used_gold=252336、UPGRADE_STOP_TARGET_LEVEL 及奖励。',
    '- 7475–7479 EquipSequenceSmelting 共 5 次，请求 smelting_count=1000，响应 try_count 均为 1000，并有 consume_item_info 和奖励数据。记录的是实际尝试次数，不能把 5 次请求写成只精炼了 5 次。',
    '- 6861、6868 的 GachaBuy 是商品 40、buy_type=1，每次提交物品 1106 一张；这是用户在客户端进行的券抽，并非前一轮脚本执行的免费抽。不能把客户端消耗计入本轮分析脚本消费，也不能把它记作免费抽。',
    '- 7292、7297、7299 HuntDispatch 的参数分别为 group/id/count：1/21/1、2/3/1、2/12/1，均有奖励响应。',
    '- PresetUse、EquipBatchUse、CharGrowth、DatingEpisodeClear、各类任务/活动领奖均有成功业务响应；业务参数及原始返回字段按会话保留在私有分析文件中。空的 CostumeNodeActivation、SaveUserPosition、BattleExit 等响应仅证明服务端接受，完整状态效果仍需后续读回确认。', '',
    '## 邮件与未捕获分支', '',
    '7494 MailInfo 返回 10 封未打开的带附件邮件，随后 7498 是空分页但 total_count=10；不能把这个分页响应写成邮箱为空。7496 MailHistoryInfo 返回 20 条历史，7500 是其空分页。', '',
    '当前快照没有 MailOpen、EquipPresetSave、DeckCostumeSettingSave、BattleRetry、BattleGiveUp、BattleResume。只说明未观察到这些路径，不能据此断定客户端一定有对应按钮或某次点击必然发送该路径；后续应继续按客户端调用点核实。', '',
    '## 覆盖边界', '',
    '客户端抓包成功、协议解密解析成功、Python 离线构造成功、Python 联机业务成功是不同维度。下表仅是客户端抓包的已观察证据，未实现的 Python 接口不会因抓到数据自动标为完成。142 条路径中，74 对请求/响应已有项目内协议声明，68 对使用独立的客户端全量描述动态解析；协议声明也不等于可调用业务封装。完整战斗计算、付费/材料选择、异常恢复和 TCP/UDP 协议仍需要继续实现与验证。', '',
    '## 逐接口索引', '',
    '| 路径 | 请求 / 响应 | 组数 | 响应有数据 / 空默认 | Session（批次使用父 Session） |',
    '| --- | --- | ---: | --- | --- |']
for path, result in sorted(evidence.items()):
    ids = ', '.join(map(str, result['session_ids']))
    nonempty = result['response_results'].get('schema-match-data', 0)
    empty = result['response_results'].get('schema-match-empty', 0)
    lines.append(f"| `{path}` | {result['request_type']} / {result['response_type']} | {result['message_pairs']} | {nonempty} / {empty} | {ids} |")
(ROOT / 'docs/interfaces/capture-review.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
print(json.dumps({'captured_business_paths': len(evidence), 'not_in_candidate_inventory': sorted(set(evidence) - set(existing))}, ensure_ascii=False))
