# 第 6 场竞技场引擎差异修复（2026-11-17）

## 结论

第 6 场错误来自本地引擎漏执行开战前的先制技能，不是已证实的服务器版本差异。已经修复 `PvpBattle` 的实际计算入口，并且只用冻结战前输入完成验收：

- 同批 40 场的胜负全部一致，双方共 400 个角色最终 HP 全部一致。
- 第 6 场与补全入口后的原客户端 IL 执行比较：18 次行动、6 次回合边界、12,190 项状态比较，0 差异。
- 原客户端对比覆盖 2,282 个保留原 IL 的方法，包括本次补入的先制收集、控制器和闭包。
- 新增 17 项先制技能测试，后端完整回归 813 项通过。
- 本轮没有发起游戏请求、匹配、结算或消费。原始 PB、旧账本和旧拒绝回执保持不变。

这些结论覆盖本批冻结输入；第 6 场已有的异常败场扣票、扣 VP 不会因离线修复被撤销。

2026-11-17 14:45（+08:00）交付复核：已通过项目脚本重启 8772 服务，PID 16456，build `3a0f4650caa7538a`，`source_changed=false`。`active`、`background_active`、`recovery`、`daily_recovery` 均为空，`reconciliation_required=false`、`arena_pending=false`。重启后只调用本地只读状态接口，没有重新登录、发起战斗或续跑日常。

## 为什么第 6 场错了

战前 `PvpBattleUserDeckInfo.priority_skill` 为红方角色 6714 显式启用了服装 67102 的先制技能，强化 0、突破 0。普通服装队列与先制配置是两个独立输入。

旧 `PvpBattle.run()` 直接进入普通回合，完全没有读取该先制配置。角色本该在开战前获得的嘲讽与能量护盾没有生成，SP 与冷却历史也没有记录。

第一轮的直接差异：我方角色 24 对红方 6714 造成的计算伤害均为 25,434。旧引擎直接扣掉全部 HP，将其从 18,596 判为 0；修复后护盾吸收 18,596，实际扣血 6,838，剩余 HP 11,758。嘲讽使后续普攻继续打向该角色，改变了其他敌人的受击与后续回合。

修复后的独立结果是红方胜利，终局全局回合计数为 7，BattleRandom 消耗 28 次；这不是播放动画耗时。

| 红方角色 ID | 本地最终 HP | 原场服务器最终 HP |
| --- | ---: | ---: |
| 6104 | 6721 | 6721 |
| 6784 | 9280 | 9280 |
| 6774 | 13386 | 13386 |
| 6134 | 4208 | 4208 |
| 6714 | 0 | 0 |

蓝方五名角色均为 0。没有用服务器终局、历史战报或存活名单给本地引擎提供计算输入。

## 实际修复

`backend/battle_engine/inputs.py` 独立解析已启用的先制技能，校验库存引用、角色归属、重复项及技能类型；突破只取显式选择并以拥有等级为上限。普通技能只有在配置的突破将其转换为先制时才允许作为先制输入。未启用的库存服装不会自动施放。

`backend/battle_engine/runtime.py` 在普通技能预留前执行一次先制阶段：蓝方先、红方后，队内按行动顺序；同角色先处理当前服装，再按强化降序与服装 ID 升序。执行资格、效果根、实时 SP 费用和冷却历史沿用客户端规则；不推进普通服装队列，不记作普通行动，不额外触发命中、连锁或回合结束。先制服装即使不在普通队列中，其潜能与后续子效果也会使用对应的库存服装。

赛前静态检查同时检查配置的先制技能。缺失引用或不支持效果会明确报错，不会悄悄跳过后仍返回一个完整结果。

主要源码入口：`BattlePlayManager` 703、881、8F2/8F3；先制控制器 A59、A68、A6B；`BattleEngine` 1167、11EA、12C1；冷却记录 EAB。`SAT_PRIORITY_USE=0` 与普通技能 `SAT_NORMAL=1` 已区分。

## 为什么之前“源码零差异”没有发现

旧工具与 Python 恰好漏掉了相同的开场入口，因此旧 7,082 项比较只能说明两个不完整入口的普通行动相同，不能说明实际客户端完整战斗相同。旧证据保留，但原先据此推断“本地与原客户端一致、可能是远端不同”的结论已撤回。

对比工具现在补上：

1. 用原 881 从双方原始 deck PB 收集先制配置；
2. 用原 A59/A68/A6B 执行显示侧先制 SP 预留和冷却登记；
3. 用原 1167/12C1 执行计算侧先制效果与费用；
4. 每次原 125C 返回后调用原 1258(true)，恢复实际 `BattlePlayManager.ProcessBattleStart` 的预留模式；旧工具缺这一行时，后续显示侧自动选择会读错 SP 来源；
5. 扩展原 IL 未修改校验范围，显式覆盖先制入口及其闭包。

新的原 IL oracle 在新的证据目录重建，没有覆盖旧 oracle、旧 PB 或旧结算证据。显示层仍使用现有的独立托管图投影；没有声称复现 Unity 镜头、动画或完整 UI 事件播放。对比的胜负、角色状态、SP、效果、目标、随机数状态来自原业务 IL。

## 服务器已经返回终局，为什么保留本地引擎

**普通竞技场自动消耗门票不必依赖本地战斗引擎。** 本项目实际请求与源码确认：匹配后、结算前可取得本场终局验证状态，官方有验证后跳过的结算路径。此前把独立引擎当作该自动化的必要前提，是设计判断错误。

当前生产自动清票继续使用本场官方验证跳过流程；修复后的独立引擎保留用于离线重放、战斗解释、阵容或配置比较及计算诊断。不会将服务器终局塞入独立引擎冒充它自己算出的结果，也不把服务器结算成功当作独立计算已修好的证明。其他战斗玩法是否需要逐回合计算，按各自协议判断，不能直接套用普通竞技场跳过流程。

## 可复验命令与证据

```powershell
.venv\Scripts\python.exe -X utf8 -m unittest discover -s backend\tests -q
.venv\Scripts\python.exe -X utf8 tools\verify_arena_priority_frozen.py --output local-validation/2026-11-17/arena-engine-match6/recheck.private.json
.venv\Scripts\python.exe -X utf8 tools\verify_native_battle_turn.py --base local-validation/2026-11-17/arena-engine-match6/native/action --input local-validation/2026-11-17/arena-engine-match6/native/bootstrap/input.private.json
```

`verify_arena_priority_frozen.py` 只把六个战前 protobuf 传给 `PvpInput/PvpBattle`，在 `run()` 返回之后才读取服务器终局 oracle；不构建 API 客户端，不读取旧计算结果或 End 请求来决定新结果。

本机私有证据位于 `local-validation/2026-11-17/arena-engine-match6/`：

- `original-local-server-matrix.private.json`：修复前 40 场，13 场胜负不同、21 场最终 HP 不同；
- `fixed-production-matrix.private.json`：正式代码修复后 40/40 场、400/400 HP 对齐，含原始输入 SHA-256；
- `match6-fixed-trace.private.json`：第 6 场开场轨迹及终局；
- `native/action/turn-parity.private.json`：新入口 12,190 项比较、0 差异；
- `native/action/source-index.json`：2,282 项原业务 IL 未修改校验；
- `priority-controller.readable.cs`、`priority-entry-il.private.json`：先制入口源码与 IL 追踪；
- `service-before.private.json`、`delivery-check.private.json`：重启前与交付状态。

私有证据含账号战前数据，不应整包公开。
