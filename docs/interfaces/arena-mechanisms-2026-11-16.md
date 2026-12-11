# 普通竞技场机制实现与验证（2026-11-16）

本轮补齐当前安装客户端 2.38.11 的普通 PvP 可达效果与战斗阶段。实现只读取本场战前队伍、角色、服装、装备、觉醒及匹配消息，不以历史胜负、死亡名单或结算包作为计算输入。生产入口仍为 `PythonPvpResultProvider → PvpBattle`，原有单次匹配、同场恢复、单次结算和退出后查保护继续生效。

“当前设计可达机制已经接通”与“整个客户端任意对局逐事件一致”是两个结论。后者尚无完整证明；不能用静态扫描、合成对局或一次服务器接受代替。

## 本轮实现

| 部分 | 实际执行行为 |
| --- | --- |
| 技能配置与效果图 | 潜能、突破新增效果、原索引参数、共享 first-ID 参数；保留 AddBuff/条件替换的递归图，按所属效果分别触发，不统一无条件展开 |
| 目标与条件 | 0–36 范围形状及顺序、重复访问、固定目标、集中／嘲讽、隐身、下个行动者；完整 16 项 BuffCondition 条件 |
| SP 与冷却 | 只对行动方自动选技，已有预留不再次选技或推进队列；机器准备按红／蓝双方现有预留和当前费用收费，蓝方重新检查资格；剩余 SP 技能、眩晕／沉默取消预留和实时返还，冷却历史按原顺序记录 |
| 换装／变身 | 显式队列选择请求的突破等级；空队列回退保持突破 0，不自动启用拥有的最大等级；变身保留战斗服装 ID，触发自身附加效果 |
| 伤害与保护 | 普通／真实／纯粹伤害、伤害类型覆盖、护盾、物理／魔法免疫；反应伤害在一次护盾吸收前合并，按原顺序消耗随机数、累计受伤量 |
| 连锁 | 连锁增加、上限、加成、保留；每段攻击后的 ChainAddBuff，击退的即时连锁，以及同一次命中的防重复累计 |
| 增益与区域 | 持续回合变更、免疫组与净化、Pressure 属性重算、光环进入／离开／延迟移除、战场效果与死亡时间 |
| 击退 | 八方向边界、位移免疫、碰撞伤害、碰撞对象死亡效果；使用原技能重复次数判断延迟死亡处理 |
| 召唤 | 实际召唤属性、格位和行动序列，召唤者死亡清理；召唤物不单独维持队伍胜利资格 |
| 死亡 | 即死、自爆、复活、死亡区域、对象死亡技能；每次确认死亡立即按存活／尸体及原序号重排整队；重复结算尸体先清连锁，命中尾部再加链；回合开始只重置活体连锁；效果按动作／回合边界清理 |
| 重复／反击 | 复活打断后续重复；未复活的自爆施法者可完成客户端允许的重复；受伤附加效果及反伤不会递归触发另一轮反击 |
| 子效果上下文 | 新创建者重新读取自身潜能；Chain／组条件子效果读取当前服装上下文，Aura／Wounded 保留父效果上下文；效果按实际接收者保存的范围人数缩放 |

核心代码在 `backend/battle_engine/` 的 `runtime.py`、`combatant.py`、`effect_graph.py`、`advanced_effects.py`、`passive_effects.py`、`special_effects.py`、`targeting.py`、`conditions.py`、`skills.py` 和 `action_extras.py`。

## 覆盖范围与证据

以下均为本地验证，本轮没有新增游戏请求、匹配、结算或资源消费。原始客户端 DLL 未修改。

| 验证 | 结果 | 能证明的范围 |
| --- | --- | --- |
| 全部后端回归 | 528 项通过，其中 223 项 `test_battle*.py`（是子集） | 业务保护、恢复、资源、UI 控制器和战斗回归 |
| 设计图静态闭包 | 203 套 type=0 设计，1,153 个技能等级程序，2,603 个效果 ID，292 条子边；零错误 | 可达配置能够完整解析；203 包含 13 套剧情 NPC／helper 设计，并非 203 套已发布可持有服装 |
| 全等级不同角色合成对局 | 2,306 / 2,306 正常终局，零异常 | 每个技能等级的基础／全潜能突破配置都在五个不同角色组成的合成队伍中执行；合成队伍显式设置突破队列，实际触发 2,353 个效果 ID、30 个可达效果类及 DeathTime |
| 召唤设计实际执行 | 29 条普通召唤设计、24 套不同召唤物技能通过 | 使用真实设计表、实际 PvpBattle 初始化和行动流程，不请求账号 |
| 配置原始 IL 差分 | 3,459 cases / 328,605 项比较，零差异 | 隔离原始客户端方法与明确注入的设计读取器；不是整场战斗差分 |
| 目标／条件原始 IL 差分 | 范围 5,328、条件 3,600、选择器 256、下个行动者 256；零差异 | 保留原始客户端对应方法；另有 5,328 个反编译源码几何向量，单独统计 |
| 击退几何原始 IL 差分 | 480 向量，零差异 | 位移索引及边界，不包含整段伤害和死亡链的原始 IL 等价证明 |
| 取消／冷却业务窗口原始 IL 差分 | 18 个取消、180 个冷却向量，零差异 | E68 保留 0000–004A、1450 保留 0000–0056；展示尾部剔除，费用／资源／固定回合边界明确注入，不宣称完整方法或 EC1 的 IL 等价 |
| 被动规则源码差分 | 11,200 cases / 12,688 项比较，零差异 | Pressure、免疫、回合变更、连锁和冷却的抽取 C# 源码；明确不冒充原始 IL |
| 高级效果源码差分 | 6,344 cases / 11,466 个事件比较，零差异 | Aura、Chain、组条件和反应伤害的抽取 C# 源码 |
| 四场冻结真实输入迁移核对 | seed 5521、15531、4372、3603 全部通过原生对照和迁移检查 | 两次独立重算确定，胜负／存活／结算请求保留；明确记录旧计算的回合与 seed5521 HP／伤害差异，不强制与旧缺陷相等 |
| 五场原始客户端连续机器流程 | 36 次行动、9 个回合边界、19,492 项状态比较，零差异 | 原始自动选技、初始化、机器控制器和完整行动；包含两场三行动回合；核对所观察的 HP、属性、效果、SP、顺序、终局与完整 PRNG 状态，非任意输入等价证明 |

冻结历史证据没有覆盖。此前 17:46 的字节／回合一致结论保留为历史观察，不再代表当前代码。新实现按原始 125E 补齐终局的效果清理、双方 SP 和回合推进，四份输入的机器终局回合由 3/1/3/1 改为 4/2/4/2。原生连续对照还暴露 seed5521 红方空队列被错误启用已拥有突破 3 的问题：修复后蓝方角色 384 最终 HP 从旧计算 1,608 改为 4,556，与原客户端机器输出一致；该场部分伤害也因此改变。四场胜负、存活者、PRNG 消耗次数和结算请求不变。旧 outcome／trace 严格相等仍明确报告为 false；迁移验收依据独立原生输出，不再让旧缺陷决定期望。证据在 `native-parity/frozen/machine-migration.private.json`，原始完成场证据仍保留。

## 原始客户端连续执行对齐

本次继续以安装 DLL 的原始 IL 为对照，修复实际反例，而非只增加静态覆盖率。隔离副本可注入设计表、战前 protobuf、展示和统计依赖；安装 DLL 不写入。每项证据都记录保留的方法和注入边界。

已修复：

- 真实伤害完全跳过 Vulnerable，但保留 EnhancedDamage；伤害类型覆盖为真实伤害时也适用。
- DotDamage 只有 subtype 40 使用剩余 SP 系数；41/42 使用普通系数和普通伤害。类型分派采用原始显式标签。
- 护盾耗尽时在伤害接收方法内部清理，后续回调不会再看到过期护盾；type 8/9 保护对象先累计受伤量，再跳过护盾和 HP 改写。
- 每个 owner 根效果后立即处理己方待移除光环子效果，再计算敌方伤害；分开重复段末、动作末和回合末的清理范围。
- 普通尸体在 EC4 边界清除效果，死亡光环的存活盟友子效果随原始队伍顺序移除；回合末死亡召唤物及时释放格位。
- 先重置双方暴击缓存，再执行红／蓝 DOT；死亡区域先计时，再执行 DeathTime；终局完成原始 125E 的清理、补 SP 和回合推进。
- 原始 1080 因反击死亡／复活中断重复时，跳过暴击重置、冷却记录和预留清除，但仍完成 1260 外层动作清理；最后一段结束才死亡的正常收尾单独处理。
- 原始 1046 已有技能预留时不重选；机器 11EB/12C7 对双方保留预留逐人收费，蓝／红资格重检不同，费用和非零突破分别钳制，最后双方空 flush 清除 last_burst。
- 每次普通死亡确认执行 FB1：存活者在前，尸体在后，整队重新编号；重复命中尸体时先重置其连锁。1317 不把尸体送入回合重置，所以尸体跨回合保留已有连锁。
- 无显式服装队列时，1118 保留突破 0；已拥有突破等级只限定显式队列选择上限。

| 原始 IL 对照 | 当前结果 | 范围 |
| --- | --- | --- |
| 完整伤害算术 108E/108F/1090/1093/1094 | 4,096 组因子 × 3 类伤害＝12,288 次执行，49,152 项比较，零差异 | 显式输入已解析因子，强制暴击参数走原始分支；不代替属性／效果解析和 PRNG 验证 |
| 完整伤害接收 EC1 | 1,296 个用例，零差异 | 真实 HP、免疫、护盾、累计受伤量与特殊对象保护；此矩阵的反应伤害载荷显式输入 |
| 原始反应伤害构造到接收链 | 72 个用例，零差异 | 原始 C52/C4A/C4B/1091/108D/108E/EC1，实际数学与当前设计默认行；中立元素、暴击率 0 |
| 完整原始普攻 107B | 36 个用例，零差异 | 物／魔、免疫、护盾和重复目标访问；显式目标，未配置反击／连锁子效果 |
| 原始普攻接真实反击 | 144 个用例，零差异 | 原始 107B→E9A→1403/1404→EC1，反击 subtype 0/10/11/12，物／魔、免疫、护盾和重复访问 |
| 完整 DotDamage 13D9 | 272 个用例、28 种受支持 subtype，零差异 | 40/41/42 各 24 例；实际原始数学和伤害接收，SP 费用是显式标量边界，无 AddBuff 子效果、暴击、元素或死亡分支 |
| 真实双队原始初始化 F0C→EBB→CEC | 10 个角色、90 项属性，零差异 | 一份冻结战前输入，使用原始装备／潜能／觉醒／图鉴公式；排除静态构造器的 1,060 个相关方法原 IL 核对一致 |
| 原始初始化接原始普攻 | 10 个单位前后 380 个字段、完整 16 字 PRNG 和索引，零差异 | 同一份真实输入，实际消耗一次暴击随机数；显式指定接收者并强制普攻，范围独立于完整机器矩阵 |
| 生命周期反例 | 8 个实际 runtime 反例全部修复通过；12 项 IL 顺序检查、55 个原始方法索引通过 | 区分机器和展示路径；不是把顺序审计当作整个原始回合已经执行 |
| 双方保留预留／剩余 SP／非零突破 | 88 个原生向量、925 项比较，零差异；23 个关键方法原 IL 一致 | 显式预留状态输入；包括 eligibility、实际收费与动态费用不同的边界，不冒充完整选技 |
| 1046 已有预留与空队列 | 两组各 20 个原生向量，78／110 项比较，零差异 | 独立 manager／display，机器状态前后指纹相同；seed5521 空队列持有突破 3 仍实际使用突破 0、费用 1 |
| 五场连续 1046→125C 机器流程 | seed 13631／5521／15531／4372／3603；19,492 项比较，零差异 | 36 次行动、9 个回合边界；分别 2,430／5,886／2,430／6,316／2,430 项比较；2,230 个战斗业务方法原 IL 保留 |

新增工具和证据目录：`tools/native_battle_damage.ps1`、`tools/native_battle_actions.ps1`、`tools/native_battle_bootstrap.ps1`、`tools/native_battle_frozen_actions.ps1`、`tools/verify_arena_native_matrix.py` 及 `arena-complete/native-parity/`。五场主证据在 `native-parity/cases/matrix-parity.private.json`。

离线宿主明确保留边界：原始 DLL 只读；设计／缓存 IO 由战前 protobuf 提供；展示、统计、日志依赖独立处理。跨回合将原生机器状态复制到独立原生 display，保留 display 独有的服装队列游标，再调用原 1046。每次投影与选技都守卫权威机器全字段图不变，不注入 Python 决策，也不冒充原 Unity UI 事件回放。原 Unity 整数随机依赖只在隔离副本中为已经逐行验证 `rate=1` 的技能分支提供范围内值；种子 BattleRandom 原方法及调用保留。五场 phase 比较没有观察所有内部字段或每个命中内事件，不能推导任意输入 100% 一致。

## 对长期不结束的处理

另有 406 个“五个同角色复制”的人工镜像压力案例：381 个终局，25 个达到计算看门狗。其中 20 个来自剧情 NPC／helper；剩余 5 个为 206 强化版、61902 两配置、66802 两配置，均另跑 400 行动回合诊断。它们分别形成持续闪避、持续辅助治疗、持续辅助护盾循环。保留所有失败及诊断，没有删除用例来制造通过率。

这些复制队伍不等同于正常账号阵容。不同角色的 2,306 个全等级案例全部终局，但也不能据此保证所有装备、阵容、站位和随机种子组合均已验证。

`PvpDefaultTable.battleEndTurn=50` 在已检查源码中触发的是展示跳过，并使用已验证的胜方；它没有给出可据以伪造平局、血量判定或强制胜方的普通 PvP 规则。计算看门狗仍报未得出终局，保留同一场，不自动重配、不猜结算。

## 明确保留的边界

- 当前普通可达图没有未接入效果类；表中 39 个 classType 都有分派路径。工厂的 ElementBuff、ChangeChar 在当前 BuffTable 各零行，全 DLL 构造引用仅见工厂，无额外自动创建入口证据。
- 非保证的 Unity 技能使用随机流、非零元素闪避仍拒绝执行；当前普通设计样本未要求这两个分支。
- 需要其他模式 BattleDeck 缩放的对象／怪物召唤不套用普通召唤默认值。
- 五份真实战前输入的完整机器流程与最终 HP 已核对；其他队伍、装备、站位、种子和所有内部事件尚未穷举，也没有为本轮重新消耗竞技场券或启动另一场长战斗。
- 原有浏览器点击／视觉验收不足仍独立保留；本轮战斗引擎测试不替代浏览器验收。

## 复现

Python 使用 `.venv\Scripts\python.exe -X utf8`。所有下列工具均不创建游戏 API 客户端：

```powershell
.venv\Scripts\python.exe -X utf8 -m unittest discover -s backend/tests -q
.venv\Scripts\python.exe -X utf8 tools/audit_arena_mechanisms.py
.venv\Scripts\python.exe -X utf8 tools/verify_battle_effect_graph.py --runtime
.venv\Scripts\python.exe -X utf8 tools/exercise_arena_distinct.py --all-levels
.venv\Scripts\python.exe -X utf8 tools/verify_arena_special_designs.py
.venv\Scripts\python.exe -X utf8 tools/verify_arena_native_frozen.py
.venv\Scripts\python.exe -X utf8 tools/verify_arena_native_matrix.py --run-native
.venv\Scripts\python.exe -X utf8 tools/verify_native_arena_retained_reservations.py
.venv\Scripts\python.exe -X utf8 tools/verify_native_battle_damage.py
.venv\Scripts\python.exe -X utf8 tools/verify_native_battle_actions.py --phase receiver
.venv\Scripts\python.exe -X utf8 tools/verify_native_battle_actions.py --phase reactive
.venv\Scripts\python.exe -X utf8 tools/verify_native_battle_actions.py --phase normal
.venv\Scripts\python.exe -X utf8 tools/verify_native_battle_actions.py --phase counter
.venv\Scripts\python.exe -X utf8 tools/verify_native_battle_frozen_actions.py
.venv\Scripts\python.exe -X utf8 tools/verify_native_battle_dot.py
.venv\Scripts\python.exe -X utf8 tools/verify_battle_configuration.py
.venv\Scripts\python.exe -X utf8 tools/verify_complete_battle_targeting.py
.venv\Scripts\python.exe -X utf8 tools/verify_runtime_order_il_oracle.py
.venv\Scripts\python.exe -X utf8 tools/verify_battle_passive_effects.py
.venv\Scripts\python.exe -X utf8 tools/verify_battle_advanced_effects.py
```

IL／源码 oracle 输出依赖本机忽略目录内的明确客户端证据；缺少这些输入时不能把差分记为通过。普通回归、合成执行、静态闭包和客户端差分分别记录，不合并成一个“完整验证”标签。

## 本地加载状态

2026-11-16 20:19:29 +08:00 最新核对：端口空闲后已按用户要求启动服务；页面 HTTP 200，实际 build 与磁盘均为 `6173d4f2a8515f10`，`source_changed=false`，本轮竞技场修复已加载。监听 PID 10760、启动器 PID 852，认证保留，active／background 为空，arena_pending／reconciliation_required 均为 false。证据：`native-parity/service-start-verified.private.json`。下文 19:26 的拦截结果保留为历史记录。

2026-11-16 19:26:27 +08:00 核对：`http://127.0.0.1:8772` 运行 build 仍是 `8fdd100a645a4dbb`，磁盘代码指纹为 `6173d4f2a8515f10`，`source_changed=true`，本轮修复尚未加载。重启旧服务的操作被自动审批以 `blocked by policy` 拦截，没有执行；没有改用另一条终止进程路径。本地 active／background 均为空、arena_pending／reconciliation_required 均为 false，认证仍有效，会话缓存哈希未变。证据为 `native-parity/service-final.private.json`；没有重新向游戏服务器查询战斗状态。

此前 build 的真实 HTTP 页面数据曾通过 294 项离线 DOM 检查，零 JS 错误、零资源变更；这是历史 UI 证据，不是本轮新 build 的浏览器点击／视觉验收。原证据 `arena-complete/delivery-before.private.json`、`delivery-after.private.json` 及 `dom-fixtures/dom-validation.private.json` 保留。
