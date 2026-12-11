# 2026-11-16 最新增量

新增变身／场地StatBuff／次目标条件的支持子集及持久续战。本轮seed15531已由Python独立计算并真实结算退出，VP1600→1616，攻击／受伤统计一致；最终代码重算与冻结文件逐字节相同，16项离线审计通过。本轮完整联机1场，累计两场；通用解析器仍为支持子集。本轮无新增原始IL差分，241项单元回归通过。逐机制证据和限制见 [2026-11-16报告](webui-rework-2026-11-16.md)。以下为历史基础说明。

---

# Python 战斗计算引擎进度

最新源码核对：[竞技场自动执行路径](pvp-autoplay-source.md)。普通竞技场不需要玩家逐回合决策，且V2有先计算整回合、再播放动作的入口。后续移植应限定这条自动计算路径，移除镜头/动画/UI操作前置。

**已由纯 Python 独立计算并联网完成一场普通竞技场。** 2026-11-15 当前匹配 seed=5521：计算蓝胜、己方5人存活；`PvpBattleEnd`、`BattleExit`及后续状态查询均业务成功，VP 1696→1712、胜场6→7。提交前冻结的五项非零攻击统计及一项受伤统计，与服务端返回整数完全一致。此结论不代表已支持全部可能的竞技场技能。

## 已落地代码

| 模块 | 当前功能 | 验证边界 |
| --- | --- | --- |
| `backend/battle_engine/random.py` | 客户端16个64位状态的随机数、int32/int64范围、状态保存与恢复 | 60组、30720次结果与原始客户端IL完全一致 |
| `backend/battle_engine/numeric.py` | 单精度相关转换、System.Decimal(double)转换、十进制截断、Math.Round规则 | 7077个原始IL数值用例一致 |
| `backend/battle_engine/tables.py` | 从实际SQLite主键及客户端protobuf描述读取设计表；明确拒绝含糊的跨章节表选择 | 已用于真实客户端数据计算 |
| `backend/battle_engine/stats.py` | 等级基础属性；组合装备、图鉴、潜能、觉醒贡献 | 6834组基础属性、61506项结果与原始IL一致；组合属性尚未完成整体差分验证 |
| `backend/battle_engine/modifiers.py` | 主词条/专属词条成长与精炼、副词条固定值、元素适用性、潜能连接与锁定、觉醒 | 22704组装备词条等级/精炼用例与保留原始运算IL的离线参考一致；其他贡献已有代码与单元验证 |
| `backend/battle_engine/inputs.py` | 从匹配与当前库存构建双方输入，核对角色/服装/装备引用；使用竞技场装备覆盖 | 历史seed13631与当前seed5521；计算器仅接收战前数据 |
| `backend/battle_engine/damage.py` | 暴击抽样与缓存、普通伤害分阶段计算及截断顺序 | 单元测试；两场完整样本的结果/伤害统计对照通过，非逐事件对照 |
| `backend/battle_engine/runtime.py` | 双方回合、服装队列、SP/冷却、聚焦/嘲讽/范围、效果、HP/死亡及胜负 | 两个独立战前输入跑至终局；其中一场完成真实联网结算 |
| `backend/battle_engine/effects.py`、`combatant.py`、`conditions.py` | 实时属性和溢出暴击、潜能/突破参数、叠层/失效、条件替换 | 648组计数序列、84240项原始IL差分一致；条件替换目前支持连锁阈值子集 |
| `backend/battle_engine/provider.py` | 纯Python计算并生成结算参数，返回蓝方存活库存索引 | 已被真实联机脚本调用；`PvpFlow(api,tables=...).run(1)`可自动安装该provider |

现有项目与新增回归合计 **112项通过**。差分验证逐项严格相等，没有以浮点误差容差掩盖分支偏差。历史122007项基础差分与新增84240项计数差分分别统计，均不等于完整执行层逐事件验证。

随机数特别保留 `ldc.i4; conv.u8` 的零扩展掩码，以及范围函数中的 `conv.r4`。数值截断保留客户端的Decimal转换及返回double的行为；单纯调用Python `round()`或格式化15位小数不能复现。

## 原始客户端参考程序

随机数直接通过反射执行安装目录原始程序集的方法。其他数值参考在忽略目录创建独立程序集副本：只移除无关Unity路径初始化和未使用的静态数据库访问器，原始十进制数组初始化保留。

装备参考克隆原始方法，把唯一的表查询替换为显式传入相同表protobuf，保留原始算术、精炼选择和截断IL。安装目录程序集未修改。这个参考仅用于离线校验，不是Python运行时调用游戏进程的替代方案。

证据包括客户端版本2.38.11、程序集SHA-256 `35D67A3F7C420D8975A49A84AB08B35FF055E91CCAEC20C797D9E5EB7C4AFE50`、元数据token、原始C#和便于阅读的本地别名副本，均保存在 `local-validation/2026-11-15/battle-engine`。

## 完整对局验证及剩余边界

详细机制证据与分层验证见 [执行层推进记录](battle-engine-runtime-progress.md)。720组范围是**反编译源码差分**；15个技能配置探针仅验证配置，不作为完整战斗验证。

重建的真实对局涉及15个服装技能配置，至少9类主效果：StatBuff、DotDamage、BloodBlessing、SkillPointBuff、EnhancedDamage、Heal、Barrier、BuffGroupCancel、BuffParent。

完整离线历史样本seed13631：先独立冻结计算（SHA256 `1fb260cdf3d869de62db7bf9ddc84746d4455645358217afeeee596df23e6c7d`），才读客户端会话464结算；胜负、己方存活集合、全部非零攻击/受伤统计一致。该样本第一行动回合结束，不能证明多回合机制。

联机样本seed5521：匹配一次（`boost_pvp_ticket=1`），遇EnergyGuard后明确失败并继续实现，保留原匹配；未重新匹配。最终计算3个全局行动回合、130事件、10次战斗随机抽样，蓝方5人存活。提交前计算SHA256 `e47ce4878729a6dd6e47bd40c465cefd1e4e4759f2641841901da372404869d6`。服务端非零攻击统计105=126241、201=10861、203=134800、20601=5049、61102=35579；受伤3801=9306；全部相等。3回合和最终HP仍只是Python轨迹，响应不提供对应客户端逐事件/最终HP证据。

本机私有证据：`local-validation/2026-11-15/battle-engine/full-battle-parity.private.json`及`live-pvp/20261115-145019/{ledger,calculation,completion,live-verification}.private.json`。联机最终状态state=3、双方战斗角色均为空；结算/退出无重放。

仍明确失败的机制包括：DeathTime（普通竞技场第11回合起）、召唤/死亡触发、击退、额外AddBuff图、突破新增Buff程序、连锁阈值以外的条件替换、未移植效果/子类型、范围0..13与25以外的形状、非必定技能使用率缺Unity随机流、非零元素闪避率。不能据两场样本宣称通用引擎全部完成。

## 复核命令

在项目根目录使用 `.venv\Scripts\python.exe -X utf8` 运行：

```powershell
& .\.venv\Scripts\python.exe -X utf8 tools\verify_battle_random.py
& .\.venv\Scripts\python.exe -X utf8 tools\verify_battle_math.py
& .\.venv\Scripts\python.exe -X utf8 tools\verify_battle_base_stats.py
& .\.venv\Scripts\python.exe -X utf8 tools\verify_battle_equipment.py
& .\.venv\Scripts\python.exe -X utf8 tools\analyze_pvp_engine_requirements.py
& .\.venv\Scripts\python.exe -X utf8 tools\run_pvp_offline.py
& .\.venv\Scripts\python.exe -X utf8 tools\verify_pvp_offline.py
& .\.venv\Scripts\python.exe -X utf8 tools\verify_battle_effects.py
& .\.venv\Scripts\python.exe -X utf8 tools\verify_pvp_live.py local-validation/2026-11-15/battle-engine/live-pvp/20261115-145019
& .\.venv\Scripts\python.exe -X utf8 -m unittest discover -s backend\tests -q
```

这些命令不发游戏请求。参考数据生成器、最小回归向量及按模块的验证报告已保留；完整进度见 [battle-engine-progress.json](battle-engine-progress.json)。
