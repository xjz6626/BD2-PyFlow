# 2026-11-16 最新进度

本轮seed15531已纯Python真实结算，VP+16；累计两场联机。变身、StatBuff场地、次目标条件及持久续战支持子集已新增；241项回归通过，无新增原始IL差分。范围与限制以 [本轮报告](webui-rework-2026-11-16.md) 及battle-engine-progress.json为准。以下是历史阶段记录。

---

# 2026-11-15 执行层实际推进

## 最新状态：已完成一场纯 Python 联网竞技场

以下原88项阶段记录已是历史。当前已新增`runtime.py/effects.py/combatant.py/conditions.py/provider.py`，独立计算真实seed13631并与旧客户端结算比较；再以当前seed5521完成真实匹配、计算、结算、退出与后状态核验。最新逐机制源码、输入、测试、联机伤害统计和限制，见[完整实战验证记录](battle-engine-live-validation.md)。当前112项单元测试；新增84240项计数原始IL差分；完整离线样本1场；当前完整联机1场。

关键纠错：12C1仅为SAT_PRIORITY_USE；普通SAT_NORMAL走1046/1118的单队列位置。空服装队列按ED6取拥有突破，新对方103实际拥有突破3。E46写闪避字典，不重置连锁；双方回合开始的D65才重置连锁。新provider的end_inven_index为己方存活库存索引。

## 历史记录（新增18项、合计88项时）

本次未完成一场竞技场，未发游戏请求、未读取结算包、未消耗资源。程序集 SHA256 再次核对为 `35D67A3F7C420D8975A49A84AB08B35FF055E91CCAEC20C797D9E5EB7C4AFE50`。所有原工作树修改、忽略数据与登录缓存保留，无提交或推送。

## 实现与证据

|机制|实际代码|客户端证据|验证|
|---|---|---|---|
|按提供队列选择未行动、存活、无行动阻断角色|`targeting.next_actor`|BattleMath `0x0600108B`；标记行动时间留给 `0x06001260` 的目标准备之后|单元测试覆盖死亡、阻断、已行动、序列及计数|
|死亡谓词|`ActionUnit.is_dead`|BattleUnit `0x06000EB0`：空角色必死；自身或链接保护可使零HP仍存活|单元测试；保护状态本身仍需真实Buff执行器维护|
|最前与跳过目标|`targeting.main_target`|`0x060010A4/A5/A6/A7`：当前列、右再左；全部列无非隐身角色才允许隐身；跳过仅一人仍选该人|单元测试；输入为保留空格的12格数组|
|范围形状0..13及25、红队水平镜像|`targeting.range_indices`|`0x0600109D`、`0x060010A1`；保留访问顺序和死格；十字形count=0仍执行一次|720组反编译源码差分，零失败；不属于原始IL差分|
|优先型技能候选排序（非普通技能路径）|`actions.ordered_skills`|`0x060012C1`，比较器 `0x060012C3/12A0/12A1`：当前优先、等级降序、ID升序|单元测试；普通SAT_NORMAL不调用此排序|
|技能状态/SP/冷却可用性|`actions.skill_ready`|`0x0600104F/4E/45`、`0x06000E69/E7D`|边界及特殊技能单元测试；特殊技能集合由后续效果执行器产生|
|SP预留与扣除|`actions.TeamSP`|`0x060011F4/F5`、`0x06001255`|独立clamp、扣除、清空预留单元测试；上限必须显式传入|
|冷却历史|`actions.record_skill_use`|`0x06000EAB`：保存当前全局回合减突破冷却减量；可被一次性状态或Buff消费跳过|单元测试；不使用自行递减计时器|
|潜能SP、冷却、范围；突破SP、范围、重复数|`skills.resolve_skill`|`0x06003EF2/F3/F5`、`0x06003F09`及闭包 `0x06003F2C/2E/3D`；`0x060030D5/D7`|单元测试、15个真实战前配置探针；Buff修改仍未解析执行|

`skill-tables.cs/.readable.cs` 与 `costume-tables.cs/.readable.cs` 新导出于本机忽略证据目录，原始token保留。`aliases.json`已用原工具重建。

技能SP检查与实际扣除不能简单合并：检查时基础SP先减潜能并截零，再加突破SP；实际费用在加突破SP后减潜能并截零。单元测试覆盖潜能减量使二者不同的情况。

技能使用概率调用 `UnityEngine.Random.Range(0,100)`，不是 BattleRandom。未提供独立Unity随机流且概率不能保证成功时明确失败。提供流时保留 `rate*100 >= roll` 的包含边界比较。

真实战前探针使用种子13631的六个 `.input.private.pb`，竞技场装备覆盖继续由 `PvpInput` 校验。动态SP与冷却修正显式设零，**仅用于无Buff配置探针**；没有假称执行了赛前Buff。没有使用期望胜负或死亡名单。此前以D79推断空队列突破零的说法已证伪并修正工具：ED6在空队列使用库存突破，有队列取min；旧15配置库存突破均零，因此旧样本数值未受影响。

## 验证分层与复核

- 单元测试：88项通过（其中本次新增18项）。
- 本次原始客户端IL差分：没有新增；历史基础差分保持原边界。
- 本次反编译源码差分：720组范围输入，访问序列严格一致。
- 真实战前配置探针：15项技能配置，双方行动顺序、最前及跳过几何展开通过。
- 完整离线战斗：0场；联机完整结算：0场。

```powershell
& tools/export_battle_targeting_oracle.ps1
& .venv/Scripts/python.exe -X utf8 tools/verify_battle_targeting.py
& .venv/Scripts/python.exe -X utf8 tools/verify_pvp_action_inputs.py
& .venv/Scripts/python.exe -X utf8 -m unittest discover -s backend/tests -q
& .venv/Scripts/python.exe -X utf8 tools/analyze_pvp_engine_requirements.py
```

本机证据：`targeting-source-oracle.cs`、`targeting-source-vectors.json`、`targeting-source-parity.json`、`action-input-validation.private.json`。

## 仍需实现

尚未集成完整回合。9类主效果及嵌套BuffParent、潜能和突破对Buff图的修改、属性实时上限及互动、聚焦/嘲讽优先目标、击退、Buff生命周期、召唤、死亡触发、结束判定与结算输出仍需继续。范围只实现0..13和25，其他形状明确抛异常。`PvpFlow.run`仍未安装完整provider，不能据配置探针提交战果。当前阻碍是执行层实现，尚未证明缺少必须由用户操作客户端生成的输入。
