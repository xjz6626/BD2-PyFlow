# 竞技场资格、结算与同场恢复改造（2026-11-16）

本次交付范围是普通竞技场的资格、协议闭环、持久单发保护和恢复。战斗效果算法由战斗引擎主线单独记录。恢复 agent 的诊断与回归阶段为离线、游戏请求 0；整合主流程随后完成下述 seed3603 的有界真实同场恢复。浏览器点击仍未验收。

## 已定位的问题

1. 原 `PvpFlow.run` 仅在使用默认 Python provider 时检查空闲状态、免费券和引擎类型；传入自定义计算器会绕过资格前查。
2. 正常路径的最终检查由 UI 服务补做，未统一核对胜负计数；调用工作流本身不足以证明支付和业务结果正确。
3. 原续战将“存在任意 End 或 Exit 记录”全部拒绝，无法处理已确认结算但尚未退出、已退出但后查失败两种可恢复状态。
4. 旧恢复入口只检查原任务目录，未完整考虑之前续战的持久账本；按钮可能仍显示继续，而另一目录已经尝试过结算。

## 统一资格接口

`arena_rules.arena_eligibility(responses, tickets=1, context=None)` 同时供展示与执行端使用。输入是 `BattleVerifyState`、`ChargeCostInfo` 和 `PvpBattleUserInfo` 的当前观察；返回 `status / available / reason / missing_state / expected_cost / freshness / recovery_action`。

|结果|含义|允许行为|
|---|---|---|
|available|空闲、引擎类型支持、已确认免费券足够|执行端实时再核实后匹配|
|unavailable|已确认免费券不足或输入参数无效|不匹配，显示具体原因|
|missing_state|响应、免费券字段缺失或事实已过期|只读补查，不把缺失当作零|
|unsupported|已取得的引擎类型未支持|不匹配，说明机制边界|
|reconciliation_required|已有进行中对局或此前操作待核对|处理原操作，不新匹配|

可选 context 原样保留账号摘要、数据版本、来源、观察时间、服务器时间和有效性。只有类型 15 的当前免费券参与此入口支付；不会自动使用类型 24 堆叠券或购买。

## 正常调用顺序

1. `BattleVerifyState`：防止覆盖已有对局。
2. `ChargeCostInfo[15]`：刷新已知要求的免费券恢复时钟，取得支付基线。
3. `PvpBattleUserInfo`：确认引擎类型，冻结 VP、胜负计数基线。
4. 默认计算器冻结当前 `PvpBattleDeckInfo / CharInfo / CostumeInfo / EquipInfo / CharAwakeInfo`。
5. 单次 `PvpBattleMatching`，随后 `BattleVerifyState` 确认双方队伍存在；失败不得开始新匹配。
6. 使用本场战前输入和匹配响应独立计算终局；计算后再查 `BattleVerifyState`，必须与计算前冻结字节一致，防止长计算期间状态漂移。
7. 在原证据目录原子写入 End 发送占位；单次 `PvpBattleEnd`，核对接受结果与提交结果一致。
8. 查询并记录结算后的 `BattleVerifyState`，作为中断后退出的同场检查点。
9. 原子写入 Exit 发送占位，单次 `BattleExit(false)`。
10. 后查 `BattleVerifyState / PvpBattleUserInfo / ChargeCostInfo[15]`：空闲且无队伍；免费券扣除等于请求；VP 增量等于接受响应；胜场或负场准确增加一次。

正常流程的 `post_state / post_user / post_costs / postcheck / resource_changes` 已作为 `PvpFlow` 属性提供，UI 服务直接使用，不需要再次重复后查。

## 同场恢复决策

`resume_pvp` 汇总原目录、`resume-attempts.private.json` 中的续战目录，以及 `arena-end-claim.private.json / arena-exit-claim.private.json` 指向的目录。确认成功必须同时具备 returned、decoded、HTTP 200、整数业务码 0，执行时还要求相应请求和响应 protobuf 文件。

|持久事实|恢复行为|不会执行|
|---|---|---|
|匹配已成功，End 从未尝试|用同场战前数据重新计算，当前战斗须与冻结状态完全相同，再单次 End、Exit 和完整后查|新匹配、采用旧胜负作为计算输入|
|End 明确成功，Exit 从未尝试|只读核对支付、VP、胜负；若已空闲直接完成；仍在场时必须与结算检查点完全一致，才单次 Exit|重新计算、再次 End|
|Exit 已尝试，无论成功或结果不明|只读核对空闲、券、VP、胜负；全部满足才完成|再次 Exit|
|End 结果不明、重复 End/Exit、缺失账本、缺失支付基线|保持锁，保留原证据|自动重发或凭空闲状态单独解锁|
|账户计数或队伍漂移|保持锁，显示需要进一步核对|对其他对局执行退出|

旧记录没有结算后检查点时，只允许与原冻结队伍/状态完全一致的退出；无法满足时保留锁，不猜测 state 枚举转换。已确认结算及退出的恢复仅做结果核对，不将其胜负或存活名单用于任何新对局。

### 发送占位的保证范围

`arena_claim_send` 用排他创建并 flush/fsync 保存不可变占位，然后才发送变更。占位固定原对局与本次证据目录；进程重启后仍可找到已发送步骤，两个执行者不能为同一原对局同时取得同一 End/Exit 发送资格。已有完整步骤无需重新取得占位，只能继续后续阶段或只读后查。

这是本地单发保护，不是服务端幂等。若进程在写入占位后、写入请求账本前崩溃，缺乏完整发送证据时保守锁住，不自动删除占位或重发。UI 调度仍必须串行执行，并核对 pending 所属账号。

## 验证

- 新增 `test_arena_recovery.py` 18 项通过：缺数据与零余额、共享 JSON/protobuf 规则、过期/未支持/待核对区别、自定义 provider 不绕过支付、胜负后查、结算成功只退出、退出不明只读核对、计算期间/恢复期间状态漂移保护、跨目录占位、首次发送不被占位误阻断、三类重启故障恢复。
- 更新并通过 `test_battle_resume.py` 5 项、`test_captured_api.py` 25 项、`test_webui_rework.py` 27 项；这些均为模拟协议调用。
- `tools/verify_arena_recovery_offline.py` 对 seed 4372 的已完成原场和续战原始 protobuf 做副本回放，4 项检查通过：识别完整链、选择纯后查模式、恰好 3 次本地只读、6 项业务断言全部满足。原始证据未改写，游戏请求 0。
- 回放确认的是历史场的 52→51 免费券、1616→1632 VP 和胜场增量；不是当前余额，也不是新实战。

私有证据目录：`local-validation/2026-11-16/webui-logic-replan/arena-recovery/`。全项目测试与浏览器/HTTP 验收由整合交付报告记录，不由本文件越界宣称通过。

## 15:58 新场状态门禁修正

新场 seed 3603 已成功匹配，但 `PvpFlow` 在计算前错误拒绝了匹配后的 `state=3`。这不是双方队伍缺失：原始 protobuf 为 `state=3 / team_type=TT_BLUE / blue=5 / red=5`；此前完成的 seed 4372 及客户端捕获 7424 同样如此。

安装目录客户端原始枚举 `Proto.Net.Define_BattleVerifyState`（`0x02004676`）定义 None=0、InProgress=1、Success=3、Error=4。响应回调 `0x060191EA` 将 State、TeamType、双方角色列表传给 `BattleProcessManager`；处理方法 `0x06000AC9` 对 0/4 报错、对 1 等待，成功后保存队伍与角色列表并允许结算。因此，`state=3` 表示验证成功，本身不能证明当前空闲。

已在 `arena_rules.py` 统一两项判断，并由正常流程和同场恢复使用：

- 已验证对局：state=3、team_type 为 TT_BLUE 或 TT_RED、双方队伍均存在。缺队、未知状态、None、InProgress 和 Error 均阻止计算/结算。
- 空闲：state=3、team_type=TT_NONE、双方队伍均为空。只有该状态可以开始新匹配或通过退出后检查。

计算后提交前的完整 protobuf 字节一致性检查、原场支付基线、End/Exit 单发占位和未知结果锁保持生效。测试样本已改用客户端真实语义；新增真实旧场/新场状态回归，以及不完整状态禁止结算的故障覆盖。

本次仅从新场自己的战前输入与匹配响应离线独立计算 seed 3603：蓝胜、1 个行动回合、51 个事件、3 次随机抽取。计算 SHA-256 为 `6978021beb40a7bbaecd3020b00ff2c874b3970ed036bca8940245915dc0ed45`。该计算不使用旧场结算响应，诊断阶段未发送游戏请求、未重写原始匹配证据；不能据此宣称新场已获服务端接受。

原始客户端方法、枚举、状态摘要、计算与测试日志在 `local-validation/2026-11-16/webui-logic-replan/arena-state-gate/`；集成完成后主流程负责使用同场恢复与实际后查。

## 整合后真实同场恢复

完整回归 380 项通过后，主流程在保留原匹配与锁的前提下重启 8772，续战任务 `4e69f26bdee2400e` 成功。原场 seed3603 仅匹配一次；续战仅单次结算与退出，没有新匹配。六项后查全部通过：终局、空闲无队伍、券51→50、VP1632→1648、胜场2→3、负场0。

标准计算报告 SHA256 为 `6978021beb40a7bbaecd3020b00ff2c874b3970ed036bca8940245915dc0ed45`，与诊断阶段独立计算逐字节相同；另一 agent 的详细审计封装结构不同，但 trace/outcome 完全一致。16 项离线本场结算审计通过，包括提交结果、存活名单、服务器伤害统计与计算一致。当前 pending 已解除。

原场证据为 `local-validation/2026-11-16/webui/live/20261116-155856-327977-e9289e9dcdae8da7`，续战为 `local-validation/2026-11-16/webui/live/20261116-160834-846688-4e69f26bdee2400e`。随后对证据副本再做完成态恢复回放，识别为 `postcheck_only`，仅 3 次本地只读，4 项回放/6 项业务检查全部通过，未修改原始证据也未向服务器发请求：`webui-logic-replan/arena-recovery/seed3603-completed-replay/`。
