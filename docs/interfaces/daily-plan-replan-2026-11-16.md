# 状态驱动日常计划与持久恢复（2026-11-16）

本批实现 `backend/assistant_daily.py`，由 `AssistantService.run_daily_plan(parameters, resume_from=None)` 调用。模块复用现有业务工作流，不构造游戏协议、不登录、不自动重试变更。新增验证均为模拟账本和 protobuf，游戏请求为 0。

## 执行计划

选择的邮件、派遣领取、餐厅、免费抽卡、家园查询、预算扫荡、竞技场、讨伐作为活动节点；每日、每周、活动及通行证领取节点显式依赖所选活动结束。使用稳定拓扑顺序，用户勾选顺序不影响依赖。条件不足的活动可以跳过，领奖节点随后重新查询实际达标状态，不把活动跳过视为所有任务都已完成。

每步执行前落盘 `running`、`ledger_start`、开始时间和尝试次数，执行后记录状态、原因、导出的真实结果、结果摘要、精确账本区间及摘要。状态包括 pending、running、completed、skipped、blocked、failed_no_mutation、uncertain。

- 已结束步骤恢复时不会再次调用。
- 已确认不可用或机制未支持且本步没有变更发送时，记录原因并跳过。
- 缺少必要数据记录 blocked，不当作零余额或条件不足。
- 执行函数返回后仍会核对本步每条变更的 returned、decoded、HTTP 200 与整数业务码 0；返回 `success=true` 不能掩盖未确认发送。
- 任何变更之后发生异常，保留之前完成的步骤与本步账本，停止后续操作。子工作流部分成功也不能整步重跑。
- 用户停止发生在步骤边界；已完成记录保留。最终清单查询失败时，所有已结束步骤仍保留，恢复仅补查。

## 米饭预算

日常扫荡只允许设计表确认的免费米饭类型 21。读取当前免费数量，计算 `min(100, floor(min(当前免费米饭, 剩余预算) / 单次费用))`。缺少 type 21 返回 blocked；确认数量为 0 或预算不足才跳过。火炬关卡不替换成米饭，堆叠资源和购买不参与。

发送前冻结 payment_plan：资源类型、预计数量、次数、关卡和组。完成后必须取得扫荡工作流的真实 `resource_changes`，且 type 21 的实际扣除与计划精确一致，才能计入 `free_rice_spent`；不能用预计费用冒充已发生消费。

竞技场作为单步调用既有 `arena(tickets=1)` 闭环，沿用统一资格、同场校验和单次结算保护。

## 持久记录与安全恢复

每个运行目录包含 `daily-checkpoint.private.json`，记录 schema、账号摘要、数据版本、规范化参数及参数 hash、依赖图 hash、预算账和每步结果。恢复必须校验：

1. 当前账号与原计划一致，且账号已确认。
2. 客户端/设计数据版本已确认并与原计划一致。
3. 参数、预算、步骤选择与依赖图未变化。
4. 所有 completed/skipped 步骤的结果 hash 与原始账本区间 hash 一致。
5. failed_no_mutation/blocked 步骤有零变更账本证据。
6. 不存在未经核对的 running/uncertain 步骤。
7. 已计预算与已完成步骤的真实消费合计一致且未超预算。

允许恢复的步骤仅为 pending、已证明零变更的 failed_no_mutation 或 blocked。通过排他创建 `daily-resume-claim.private.json` 将原检查点连接到新的证据目录；再次读取会跟随续跑链，不能重启原整套计划。若写入连接后新检查点尚未形成便中断，保持证据不足，不能自动从旧计划重复执行。

接口：

- `build_daily_plan(parameters, account=..., data_version=...)`：纯构建。
- `load_daily_checkpoint(source, follow=True)`：只读加载并跟随合法续跑链。
- `validate_daily_resume(checkpoint, parameters, account=..., data_version=...)`：只读验证身份、版本、参数和完成证据。
- `run_daily(service, parameters, resume_from=...)`：执行剩余计划。
- `DailyExecutionFailure`：携带 `step_results / summary / checkpoint_path / reconciliation_required`，供操作历史与页面显示。

WebUI 恢复入口应只接受已知历史 job_id，再由服务端解析证据目录；不得接受浏览器传入的任意路径。

## 专门恢复后衔接剩余日常

`resolve_daily_step(source, evidence=..., outcome=..., result=...)` 仅处理一个 running/uncertain 步骤。它自行读取原始请求/响应 protobuf 与恢复账本，不依赖传入的“成功”布尔值。原步骤账本不改写；旧状态、结果、hash 和 proof 保存在追加的 resolution 中。

|步骤|允许完成|允许跳过|
|---|---|---|
|竞技场|唯一已确认 End 与提交结果一致，免费券/VP/胜负/idle 全部严格后查|唯一匹配明确拒绝，当前空闲，免费券和账号与匹配前相同|
|预算扫荡|原请求与冻结 payment_plan 匹配、原变更明确成功、实际扣除正确，当前扫荡与库存已查|精确的 type 21 恢复时钟 -18 诊断、扫荡和库存未变、免费米饭已重新观察|
|任务/通行证|暂不提供通用“猜测已完成”恢复|仅最后变更明确拒绝、之前变更全部确认、拒绝前后及当前任务状态一致|

恢复 outcome=`skipped` 表示本轮不重试该步骤。恢复完成后 checkpoint 变为 paused，用户可继续原计划未完成部分。清全局锁应在此 helper 校验与写入成功之后；账号归属与当前版本由调用端先确认。

尚未实现其他子工作流（例如多个卡池中途部分成功）的专门恢复；这类情况继续保留不明步骤，不能为了继续日常而重跑已成功消费。

## 验证与交付边界

`test_daily_plan.py` 新增 26 项离线测试通过，覆盖依赖顺序、参数规范化、真实扣费预算、缺数据/零余额、跳过、部分成功、持久检查点、账号/版本/参数不匹配、结果及账本漂移、运行中禁止重发、暂停续跑、最终后查失败、专门竞技场/扫荡/任务恢复衔接，以及伪布尔成功不能覆盖原始扣费失败。

与 `test_webui_rework.py` 合计 53 项定向测试通过。整合另有 `test_daily_webui.py` 13 项控制器/Flask 测试，覆盖历史 job_id 入口、账号/版本、证据与账本约束、未知步骤锁及核对后继续；全项目 380 项通过。本版当前只读同步和 294 项 DOM（包含明确模拟的续跑状态）通过。未重跑已完成日常或领奖，完整日常真实消费与浏览器点击仍未验收；证据口径见最新整合报告。

私有测试日志：`local-validation/2026-11-16/webui-logic-replan/daily-plan/`。
