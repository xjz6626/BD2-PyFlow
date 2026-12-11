# 手动探索的有限持久米饭授权

2026-11-18。本补充只适用于用户明确选择的 `exploration_quest` 手动固定链。默认日常、旧参数、旧检查点仍只允许已确认的免费米饭。文末记录已通过的真实三场与任务链终局，以及不发送 HTTP 的独立复核结果。

## 原客户端机制

- 入场门槛 `06007225` 调用 `06019373`，后者的原 IL 明确计算 `UserDBInfo.FreeHuntingAp + BonusHuntingAp`。
- 原钱包扣除 `06019384` 对米饭先扣 `FreeHuntingAp`，不足的部分再扣 `BonusHuntingAp`。因此持久米饭不需要转换成免费米饭。
- 原 `0600721F` 使用普通 `BattleEnterRequest`；该包和 `BattleStartRequest` 均没有选择免费或持久米饭的开关，不能新增协议标志。
- 源 IL 和程序集 SHA256 独立导出至 `local-validation/2026-11-18/exploration-stacked-rice-source/hunting-rice-source.private.json`。
- 已有 05:14:06 原钱包回执显示免费米饭 0、持久米饭 18,643；05:27:23 的 `4eaf9b0181bd6b20` 原免费查询仍为 0。这些历史库存仅作来源说明，真实支付每次重新读取完整钱包。

## 参数和预算

手动 `hunting_limit` 可显式增加 `stacked_rice_cap`，缺省为 0。旧字典不自动添加该键。非零授权与任何 `daily_checkpoint` 同时出现一律拒绝。

本次独立计划固定为难度 1、怪物 `[204,205,206]`、最多 3 场、`free_rice_cap=0`、`stacked_rice_cap=3`。只打服务器当前返回的 204、205，以及服务器随后真正返回的 206，不造怪、不换难度、不因前查变化增加怪物集合或场次。若出现免费米饭，仍遵守原免费优先规则；本次免费上限为 0，因此停止，不绕过免费饭去指定扣持久饭。

跨目录续跑严格绑定前驱 journal、ledger 的 SHA256 和原参数。已核实的原子战斗按 evidence 去重，免费和持久各自累计核对上限。`actual_free_rice` 只统计免费实耗；`actual_stacked_rice` 独立统计持久实耗，两者均包含同一原任务的已核实续跑历史。

## 前后查与恢复

每次钱包登录之前先取得原始 `BattleVerifyState` 的明确全局空闲回执；有其他原战斗时不刷新钱包。该空闲查询和随后的唯一 raw LoginUser 作为同一个钱包证明保存。

钱包刷新只发生在 Enter 前或 End／Exit 结清后。每次刷新后依次重建 `PackInfo → PackInGameInfo`，核实持有、目标卡带空闲和原位置；不会在战斗进行中插入钱包登录或卡带上下文查询。

支付以 33 项钱包货币的完整前后快照验证。原 End 的实际 `item_info` 与 `repaid_currency` 计入奖励，展示和原始列表不重复算奖励；免费优先拆账与其他所有钱包字段必须精确一致。消费后另查 HuntingGroundInfo 和免费恢复时钟，绑定 typed 回执、原 ledger 区间及 End 响应 SHA256。未知结果保留原局，只核对已发请求；中断恢复不重发原 Enter、Start、End 或 Exit，不重置预算。

## 首次真实验收记录（标签已使用）

以下是首次已经执行的历史命令，标签已使用，禁止重发：

```powershell
.\.venv\Scripts\python.exe -X utf8 local-validation/2026-11-17/todo-completion/accept-exploration-manual.py --continue-stacked
```

新标签为 `exploration-manual-hunt-source-once-remaining-stacked-rice-source-once`。它使用自己的两个 before 查询标签，不重用或覆盖此前免费路径的 before 记录。提交前独立验证原两个前驱：100041 已按原回执结清、100042 保持已接、没有重复接受或结算；然后重新读取当前猎场和免费余额。

该操作在首 Start 被服务器明确拒绝，之后通过独立取消和钱包核对证明未开始战斗、零米饭消耗；原件保留。完整恢复时钟修复后使用独立新标签，具体来源与恢复经过见 [猎场恢复时钟专项](exploration-charge-initialization-2026-11-18.md)。`--verify-existing` 仅离线读取原件。真实完成要求原三阶段链尾 100043 结清、真实 206 终局、最多三场、免费实耗 0、持久每场实耗 1 且累计不超过 3。

## 初始冻结时离线检查

完整探索测试命令 `python -X utf8 -m unittest discover -s backend/tests -p 'test_exploration*.py' -v` 已通过 108 项，耗时 70.798 秒，使用合成传输与禁网检查，未发送 HTTP。新持久米饭专项 15 项包含真实来源三怪预算、免费优先、跨目录总预算、累计实耗、原钱包证明篡改、其他货币变化、结算中断恢复，以及全局战斗未空闲时禁止钱包登录。

统一部署前冻结的 SHA256：

- `backend/assistant_exploration.py`：`5ad3e8b7dfbeac4c2290509ff9886adf6d0a74aacf9d75dd94a62ca9729bd367`
- `local-validation/2026-11-17/todo-completion/accept-exploration-manual.py`：`edb6797af7492db2600fdcda8a36dbcc043264e3ed00becaf7c2aa78fedf64af`

以上是初始冻结版本的离线记录；随后增加的恢复时钟和 Supporter 来源修复、更新的冻结哈希见恢复时钟专项。

## 最终真实验收与独立复核已通过

新标签首场 job `b6c987a048bc7fc3` 已完成怪物 204；其后查恢复只使用原 job，最终续跑 job 为 `2056ed6e10e2568c`，证据目录为 `local-validation/2026-11-18/webui/live/20261118-062006-607869-2056ed6e10e2568c`。两个标签及其唯一恢复标签均已使用，不可再次提交。

最终目录有 168 条原始请求，全部服务器成功。恢复先为原 204 补完整钱包后查，再只对 205、206 各发送一次 Enter、三个 Start、一次胜利 End 和一次 Exit；没有重发 204 的任何战斗阶段。三场 native 终局与原始服务器回执、实际地图来源、入场前完整恢复时钟及各自独立钱包均已精确绑定。

三场免费米饭前后均为 0；持久米饭按 `18,643 → 18,642 → 18,641 → 18,640` 变化，每场实际扣 1，累计实际扣 3。每场 33 项原始钱包字段均已核对，其他货币变化全部与该场原 End 的实际奖励吻合。前后场钱包也完全衔接，没有用缓存或预算推算替代扣账证明。

原任务链 `100041 → 100042 → 100043` 全部由服务器确认结清，最后任务板不再包含这三个已接阶段。100041 使用原已成功结算回执；本次恢复仅结算 100042 和 100043，未重复接受或结算前一阶段。最终 journal 为 `completed`，`current` 与 `battle` 均为空。

独立脚本 `local-validation/2026-11-18/exploration-stacked-rice-failure-audit/audit_final_chain.py` 已通过 23 项检查，并重放原完整链的 22 项验收检查；报告为同目录 `final-chain-audit.private.json`。独立复核全程 0 HTTP、0 native 重放；旧拒绝原件的 230 个文件和原胜利 204 的 275 个文件 SHA256 均与原快照一致，最终证据在复核前后也保持不变。
