# 猎场首回合恢复时钟拒绝与新入场初始化

2026-11-18。原单次操作 `6f78e9417596f8fa` 的第一场猎场入场成功，首个 `BattleStart` 被服务器明确拒绝。本文区分失败原局、修复后的新入场和后续实机验收。

## 原局确定事实

原根账本有 53 个请求，子战斗账本有 14 个请求。三个 `SaveUserPosition`、一个 `BattleEnter` 和一个 `BattleStart` 是全部业务发送；没有第二次 Start，没有 End 或 Exit，没有成功 Start 响应或随机种子。

服务器诊断原文为：

```text
User's charge cost time has not yet been reset. (elementType: 30, lastChargeTime: 2026-11-17 00:49:13)
```

两次持久米饭钱包刷新前均有明确的全局空闲查询；每次 Login 后也均已执行 `PackInfo → PackInGameInfo(pack_id=1)`。第二次刷新恢复的实际位置是地图 13、坐标 `(3.57, 0.100013, 2.03)`；field flow 又在入场前独立核实目标卡带。Enter 参数为 mode 5、deck 204、monster 204、group 0，服务端接受并返回 deck 204／engine V2。

因此这次失败不是缺少卡带恢复，也尚未进入可比较本地与服务器战斗计算的阶段。明确缺口是原脚本只刷新了两次 `ChargeCostInfo([21])`，从未执行客户端初始的完整资源恢复请求；服务端直接指出 30 的恢复时钟未重置。

原米饭授权保持 `free_rice_cap=0`、`stacked_rice_cap=3`、最多三场和固定怪物 204/205/206。原钱包前余额为免费 0、持久 18,643；该前余额不证明最终没有扣费。零影响必须由独立取消／当前钱包核对证明，不能凭失败码代替。

独立只读审计在 `local-validation/2026-11-18/exploration-stacked-rice-failure-audit/`，17 项原始证据检查通过，230 个原文件的 SHA256 均保持不变；该审计不发送 HTTP。

## 原客户端来源

原安装程序集 SHA256 为 `35d67a3f7c420d8975a49a84ab08b35ff055e91ccaec20c797d9e5eb7c4afe50`。新导出的 IL 在 `local-validation/2026-11-18/exploration-clock-rejection-audit/source/source-clock-proof.private.json`。

- `0601A913` 静态初始化恢复类型列表为 `15,21,30,32,35,41,55,71`。
- `0601A9D9` 的 ScheduleInitialize 使用这份完整列表构造请求。
- `0601A970` 的日重置路径也使用完整列表。
- `06019293` 为对应 `ChargeCostInfo` 请求构造器。
- `0601A87D` 是单类型的按需初始化，不能替代完整初始请求。
- `0601A96F → 0601A97A` 对实际返回项逐个注册；缺项和空集合可自然通过，额外类型保留，重复类型按最后一次更新处理。请求八种类型不代表响应必须有八行，不得为缺项补零。

## 修复后的新入场边界

共享 `battle_charge` helper 在新入场路径执行源列表初始化；旧局核对和恢复不插入该初始化，也不重发旧 Start。

猎场支付观察的顺序为：明确全局空闲、完整源列表恢复、当前原始钱包 Login、重建目标卡带、独立 `ChargeCostInfo([21])`。只有这些查询完成后才计算免费优先的拆账并检查原固定上限。若恢复后出现免费米饭，本次免费上限仍为 0，必须停止，不能将其绕成持久扣款，也不能增加授权。

field 新入场再次执行完整恢复请求，并与已冻结的实际返回类型、余额和时钟精确比较。任何变化都在原 Enter 前停止。新猎场源证明绑定钱包之前紧邻的那一份初始化原回执，子战斗上下文也保存初始化和预算基线；较早的相同回包不能替代当前回包。

选中的米饭支付仍必须有独立 21 查询和当前钱包依据。完整请求合法省略的其它类型不作为 0；未认识的回包类型不用于推导钱包余额。

## 验收边界

原 `--continue-stacked` 标签已经使用且失败，不能复用。必须先通过独立的原局取消和零影响审计，再使用新的唯一标签进行有限验收。取消只能结清已 Enter、首 Start 明确拒绝且没有种子的原局；不得将它记为胜利、关卡完成或米饭消费，也不自动继续原链。

新单次入口：

```powershell
.\.venv\Scripts\python.exe -X utf8 local-validation/2026-11-17/todo-completion/accept-exploration-manual.py --continue-charge-initialized
```

新标签为 `exploration-manual-hunt-source-once-remaining-charge-initialized-source-once`。前驱门槛固定绑定旧失败 job `6f78e9417596f8fa`，重放 `original_clock_rejection` 原件检查，再调用 `audit_clock_recovery` 核对单独的取消／零影响证据；所有原件哈希、无种子、未完成战斗或阶段、免费和持久米饭实际消耗均为 0 才允许提交。新动作开始前仍重新查询空闲状态、全源恢复列表、实际猎场和免费米饭；新标签已提交后不能重复提交。

若新标签原局需要显式续跑，只能使用其独立 `--resume-charge-initialized` 入口并通过当前恢复资格；这不允许恢复或重发旧失败标签的首 Start。最终审计单独记录旧拒绝原局，只把新操作中有原成功回执的战斗计入三场与任务完成。

离线结果：完整探索回归 108 项通过，field mode 回归 5 项通过，源初始化和预算专项 10 项通过，日常活动回归 30 项通过。真实三场和 100043 链尾仍以新的服务器原始回执为准。

随后增加的紧邻初始化请求／响应篡改两项也已通过；包含空回包、Supporter 绑定的持久米饭专项现共 20 项通过。此前探索整套整合回归 130 项通过，新增“已完成首场后查失败再继续”的完整闭环另已通过。

## 新标签首场完成后的原件恢复

上述新标签已经提交为 job `b6c987a048bc7fc3`，不得再次执行 `--continue-charge-initialized`。服务器已确认怪物 204 胜利：3 个原 Start、一个胜利 End、一个 Exit 全部成功，Exit 后全局空闲。它随后停在本地结算核对：`SupporterBattleInfo` 未列入探索的子战斗只读集合，核对器将这条原成功查询误判为其它变更。

修复只将该已知路由加入 `BATTLE_READS`，并在 `_receipts` 里精确检查其请求等于原战斗模式的 `SupporterBattleInfoRequest`，成功响应必须与 `combat-observed-supporter.private.pb` 相同。未知请求字段、错误模式、不匹配响应和其它未支持路由仍拒绝。模拟完整战斗链也加入这条真实查询，避免只测四个业务回执而遗漏原来源读取。

`completed-first-audit.private.json` 已独立证明原 6 个业务阶段与终局、原来源和原全 8 初始化均合法，275 个原文件 SHA256 不变。该原件尚无钱包后查，因此此时只证明首场胜利，精确扣饭仍须原场恢复的当前钱包核对。

唯一后继入口为：

```powershell
.\.venv\Scripts\python.exe -X utf8 local-validation/2026-11-17/todo-completion/accept-exploration-manual.py --resume-charge-initialized
```

它固定绑定原 job `b6c987a048bc7fc3`，通过 `exploration_quest_resume(job_id=...)` 读取已保存的原场；不接受浏览器传入目录，不扫描“最新”任务，也不创建新预算。恢复先核对原 204 终局和真实钱包，再只允许原集合中剩余的 205／206；原 204 的消费计入相同三份累计上限。最终审计合并同一原场后补的结算证明，不能因旧状态缺少后查而漏计消费。

本次冻结 SHA256：`assistant_exploration.py` 为 `759aa4d59e9f10edff31ce05ed7259bb58677d881da4c75a5b2d2be8e3aba4eb`；`exploration_battle_recovery.py` 为 `04f90578e0a48ec4b231b8c31d6289423d25369fa8b16afc58f9103767caf921`。

## 最终原 job 恢复与三场真实验收已通过

唯一 `--resume-charge-initialized` 入口已执行成功，恢复 job 为 `2056ed6e10e2568c`，证据目录为 `local-validation/2026-11-18/webui/live/20261118-062006-607869-2056ed6e10e2568c`。上文的新入场标签及其原 job 恢复标签现在均已使用，不可再次提交。

恢复保留原 `b6c987a048bc7fc3` 的 journal 与 ledger 哈希、账号、数据版本、周期及原三场预算。原 204 已胜利的 Enter／Start／End／Exit 均未重发，只在新目录为该原场补钱包后查。随后只打服务器实际返回的 205、206，各为一次 Enter、三个 Start、一次胜利 End、一次 Exit。新根账本 168 条请求全部成功；三场原 native 终局、Supporter 读取、原来源和完整恢复时钟证明均通过。

独立原始钱包核对显示免费实耗为 0、持久实耗为 3；持久余额依次为 `18,643 → 18,642 → 18,641 → 18,640`。每场 33 项钱包字段、免费优先规则和原 End 实际奖励均精确一致，前后场完整钱包衔接。原 204 的消费计入相同累计三份上限，没有因为旧状态缺少 settlement 而漏算。

完整任务链 100041、100042、100043 的原始成功结算回执齐全；最终服务器任务板确认三阶段全部已清且不再处于已接列表。恢复只新增后两阶段结算，未重发前一阶段。最终 journal 为 `completed`，没有未结清的 `current` 或 `battle`。

独立复核脚本及报告位于 `local-validation/2026-11-18/exploration-stacked-rice-failure-audit/audit_final_chain.py` 与 `final-chain-audit.private.json`：23 项独立检查通过，完整链验收重放 22 项也全部通过；全程 0 HTTP、0 native 重放。原拒绝 job 的 230 个文件、原 204 job 的 275 个文件 SHA256 与各自原快照一致，最终目录在复核前后保持不变。此项现已由真实服务器回执和钱包证明闭环。
