# 2026-11-16 新增真实完成对局

seed15531已成功结算退出，VP+16，累计两场联机完整完成。冻结计算及最终代码重算SHA256一致，16项离线审计通过。本次新增Transformation／BattleAreaBuff支持子集、主次目标条件及安全续战；新增机制尚未在此短局实际发动，不扩大实战验证范围。详见 [本轮报告](webui-rework-2026-11-16.md)。下方保留2026-11-15完整原始验证。

---

# 2026-11-15 纯 Python 普通竞技场实战验证

已独立计算并联网完成一场普通竞技场，非客户端UI代打。运行时仅用Python标准库、protobuf及本地设计表，未调用C#参考程序生成战果。原始IL参考程序只在离线差分时使用。

## 交付代码与调用

- `backend/battle_engine/runtime.py`：`PvpBattle(tables, PvpInput).run()`，终局前不返回胜负。
- `effects.py`、`combatant.py`、`conditions.py`：效果参数/计数、实时属性、条件替换。
- `provider.py`：`PythonPvpResultProvider`；冻结当前己方战前输入，接收当前匹配及状态，独立计算结算字段。
- `game_workflows.PvpFlow(api, tables=tables).run(1)`：检查当前没有活动对局且服务端为V2，采集当前输入，使用默认Python provider。仍兼容显式注入provider。
- `tools/pvp_live_session.py`：带私有账本的真实验证入口；默认只读。`--match`只新开一场并计算，`--settle-from`核验仍是原现场、重新独立计算、落盘后才结算一次。检测到已有end请求时拒绝自动重发。不要把文档中的已完成目录作为新的消费任务重跑。

## 机制、源码与输入验证

所有源码均为客户端2.38.11、原始DLL SHA256 `35D67A3F7C420D8975A49A84AB08B35FF055E91CCAEC20C797D9E5EB7C4AFE50`；原始文件、readable副本、aliases映射保存在忽略目录`local-validation/2026-11-15/battle-engine`。

|机制|客户端证据|输入及实际验证边界|
|---|---|---|
|完整回合、双方行动、终局|125C..1260、11F2|两个真实战前快照seed13631/5521；后者计算3个行动回合，完整联机成功|
|普通服装队列、SP、冷却|1046/1118、104F、EAB、11F4/F5|15配置探针、单元边界；新实战执行队列推进及对方回合。12C1排序仅适用SAT_PRIORITY_USE|
|空队列突破|ED6|无队列取拥有等级，有队列取min(选择,拥有)。历史15配置全部拥有突破0；新对方103拥有突破3，实际配置/执行|
|聚焦/嘲讽、最前/跳过、范围|1086、109D、10A1、10A4..A7|12格不压缩；720组范围源码差分；新实战使用聚焦。范围仅0..13及25|
|实时属性、暴击溢出|E50..E55|单元测试及完整样本伤害整数吻合；不是所有角色完整属性向量的独立IL对照|
|潜能Buff参数/插入|EDE、F76..F7A|六战前PB中的active potential_id；主/额外/条件三通道分开，原始索引先改再插入|
|突破Buff参数|30DF/312D、F7E..F80|valueType10..35，倒序等级累加，float提升double；整数通道逐项截断。新对方103突破3及单元浮点/通道验证；突破新增Buff程序仍拒绝|
|Buff叠层、refresh、计数、失效|134E、1377/78/7C/7D/7F、1384/85|648组原始IL操作序列，84240项严格相等；计数类型0..5，时长-1/0/1/4，叠层/上限/消耗组合；只注入数据库getter，不改这些运算IL|
|StatBuff|13BF..13C3|历史/新输入，实际施放；实时累计/删除。完整样本统计吻合，不是每种statType逐个IL验证|
|DotDamage|13D9|普通/TRUE/PURE、支持子类型的重复伤害；两场样本非零伤害统计全部吻合|
|BloodBlessing|13FA..13FC|先加属性，再按原表magic扣自身HP；新实战执行并用于后续伤害，单元下限|
|SkillPointBuff|13FE/13FF|使用未乘叠层的原参数，双侧SP各自clamp；真实样本施放、SP偷取单元验证|
|EnhancedDamage|1439、EA1、1094|条件使用目标attackType；部分子类型未移植即失败。新实战执行；未覆盖每个子类型|
|Heal|13A4|属性×倍率后暴击、最后截断；新实战实际执行。回复量未有客户端逐事件对照|
|Barrier|13B7、E97|按攻击类型乘(1-value)，不是HP盾池；单元TRUE绕过；当前两场未实际受到此Buff减伤，不能称完整客户端验证|
|BuffGroupCancel|140B|9000是排除组，非数量上限；永久/passive/maker5保留；单元驱散筛选。配置已验证，当前实战该技能持有者提前死亡|
|BuffParent|1376、1086|STUN/TAUNT/FOCUSING/SILENCE/EFFECT/TARGET_DODGE(目标隐匿)；新实战FOCUSING。真正概率Dodge类仍不支持|
|EnergyGuard|13F2/F3/F5/F7/F8、EDA|能量池按注册顺序吸收，耗尽移除，PURE/自身献血绕过；创建/吸收/绕过单元测试。当前对方持有者先死，未实际施放，不能称服务端全效果验证|
|Vulnerable|1415、E98、1094|匹配攻击类型/元素/组后，与EnhancedDamage相加进入category；新实战多段伤害统计吻合，单元类型筛选|
|条件替换|1076、BuffConditionTable42|目前支持chainMultiple/Less/More，按target.chain+1判断；替换原效果而非额外无条件叠加；阈值单元测试。对方306在此场施放前死亡|
|结算输出|7BCB/7C0C|蓝方存活且CharTable.Type=0的character.inven_index；原客户端请求和本次真实提交对应，非死亡名单|

token列省略共同前缀`0x0600`。未声称上述每项机制都有完整原客户端逐事件验证。

## 分层验证结果

1. 单元测试：112项（此前88项，本阶段新增24项），含provider默认集成、活动对局阻止覆盖、能量池/易伤/条件/突破/计数/HP等回归。
2. 原始IL差分：历史基础122007项；本次新增Buff计数84240项。新参考为`effect-oracle.dll`，由隔离数学副本派生，仅把BuffTable数据库getter替换为显式字段注入，计数/叠层/expiry IL保持原样，客户端安装DLL未改。
3. 反编译源码差分：原720组范围，不标成原始IL。15技能探针只验证配置和几何。
4. 完整离线战斗：seed13631，独立冻结后才读会话464结算；winner、蓝方存活集合、非零攻击与受伤统计一致。客户端结算没有回合/逐事件轨迹，不能额外证明53事件逐项一致。
5. 当前联机完整结算：seed5521，纯Python计算→真实end→真实exit→状态与VP/胜场核验全部成功。对局130事件、10次PRNG抽样、计算第3个行动回合终局；服务端未返回逐事件轨迹或最终HP，因此两者不标为客户端差分通过。

## 当前联机证据

目录：`local-validation/2026-11-15/battle-engine/live-pvp/20261115-145019/`。

- 当前会话先只读验证。旧会话业务-6后用已有缓存access token成功刷新登录，旧缓存备份保留，未要求用户重复授权。
- 只发一次`PvpBattleMatching(boost_pvp_ticket=1)`。遇未支持EnergyGuard保存错误，继续实现后复用同一场，未再匹配。
- 结算前再次`BattleVerifyState`，与该场匹配后状态字节完全相等。
- 独立计算文件`calculation.private.json` SHA256：`e47ce4878729a6dd6e47bd40c465cefd1e4e4759f2641841901da372404869d6`，在end调用前写入。
- 最终代码再仅用保存的战前输入离线重算，计算文件逐字节相同，SHA256不变；记录于`final-code-recomputation.private.json`，该复核没有发游戏请求。
- 账本序号011结算、012退出、013最终状态、014竞技场信息，均HTTP200/业务0。最终state3、双方战斗角色为空。
- VP 1696→1712（+16），win_count 6→7，蓝方5人存活。

|服装ID|Python攻击伤害|服务端攻击伤害|
|---|---:|---:|
|105|126241|126241|
|201|10861|10861|
|203|134800|134800|
|20601|5049|5049|
|61102|35579|35579|

对敌受伤统计：服装3801为9306，Python与服务端一致；自身献血394不混入对敌受伤。所有其他统计为零。完整核验`live-verification.private.json`的12项检查均真。服务器接受结果和统计一致也不等于全部可能对局均正确。

结算胜负枚举另以dnlib读取原始程序集常量核对：`BRT_BLUE_WIN=1`、`BRT_RED_WIN=2`，本机证据`battle-result-enum.json`。本次实际联机覆盖蓝胜路径，红胜路径尚未联机验证。

## 已知缺口与继续工作

`complete_pvp_resolver`仍为false，`one_match_python_online_complete`为true。尚不支持DeathTime（第11行动回合起）、击退、召唤/死亡触发、复杂额外Buff图、突破新增Buff程序、连锁阈值以外条件、部分效果/子类型、其他范围、非必定使用率的Unity随机流、非零元素闪避。遇到这些直接失败，绝不以watchdog轮数赋胜负。

后续应为未实际施放的EnergyGuard、驱散、条件替换、Barrier及长回合更多生命周期补独立执行层差分；本轮达成的一场完整联网目标不需要再次消费复测。未commit/push、未reset或重克隆，其他未提交修改和私有缓存保留。
