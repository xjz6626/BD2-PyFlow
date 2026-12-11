# 原客户端战斗初始化契约与实测

适用原DLL SHA256：
`35d67a3f7c420d8975a49a84ab08b35ff055e91ccaec20c797d9e5eb7c4afe50`。

## 根因

原三塔进入链`EBDF→FieldEncountManager.1C74→GameFieldManager.5039→53B8.case3`在
`BMT_NORMAL`和`InitBattle`之前调用`060005E5(manager,true)`。救赎`53B2`、普通活动相同
入口，以及魔兽独立入口`534C/5352`也保持这个顺序。

旧三个PowerShell运行宿主均漏掉此调用。mode20原deck30039的`DeathTimeStartTurnPvE=11`，
原狂暴计算`06001256`在`IsBattlePlaying=false`时直接返回0；因此旧场继续到本机200回合监控
上限仍未计算终局。该200不是原游戏回合限制，也不能据此猜测败北或向服务器伪造End。

原getter`060005E4` IL为`027B0E0500042A`，setter`060005E5` IL为
`02037D0E0500042A`，都使用field`0400050E`。修复保留原狂暴公式和阈值，严格按原入口调用
setter，并通过原getter实际回读。

## 已落地约束

三个宿主`native_permanent_rounds.ps1`、`native_roguelike_rounds.ps1`、`native_pve_rounds.ps1`
在ready／round／terminal／change_team输出真实`source_initialization`：

```json
{
  "contract": "original_playing_005E5_before_BMT_NORMAL_v1",
  "is_battle_playing": true,
  "getter_il": "027B0E0500042A",
  "setter_il": "02037D0E0500042A"
}
```

`NativePveDriver._receive`拒绝缺少、错误、整数1或被更改的契约。新boundary保存实际回显；
`tools/native_battle_initialization.json`钉住原DLL、源顺序、IL及三个实际脚本SHA256。
共享host预检与救赎专用预检都先校验manifest；没有用户开关可以跳过。末日之书保留其独立接收协议，
其`validate_totalwar_host()`和native回归已在共享manifest变更后通过。

## 离线证据

- `envy-terminal-audit/replay-original-200/replay-result.private.json`：旧宿主对原场已发200次Start
  全字节重放相同，全部使用各自原服务器seed，未发第201次请求。
- `envy-terminal-audit/replay-source-flag-until-divergence/source-entry-audit.private.json`：修复后前11次
  原Start仍全字节相同，只复用各自原真实seed；第12次首次分叉，正对应第11回合后原狂暴生效。
  随即停止，未把旧第12次seed喂给新请求，更没有发送HTTP。
- `native-entry-preflight-c32d1d9b/summary.private.json`：实际启动独立PowerShell宿主对救赎21、
  救赎水晶27和普通活动17的既有合法输入执行`ValidateOnly`，三者均ready、initialized=true，
  原getter实际回读true。每例复制到独立审计目录，原输入哈希不变，0 HTTP。

上述路径均相对`local-validation/2026-11-18/`，不覆盖原实机目录。

## 旧场取消与新场验收

旧mode20 job`da70601d6a04f290`的200个Start均已收到真实回执；原服务器实际终局与旧宿主不一致，
不能沿旧结果End。root通过原`BattleResumePopupUI.8FB0→1912F(true)`显式取消，
成功job`629956ed2904f4df`只发一个`BattleExit(is_resume_cancel=true)`，之后真实empty idle、
物理pack无active battle、独立进度和配队库存均不变。

`accept-tower-audit.py::tower_watchdog_cleanup`当前已对真实记录只读识别成功，绑定原1038个源文件
SHA、原context／input／Enter／所有typed Start／seed／boundary以及单发取消claim和typed回执。
返回`cancelled=true,resolved=true,battle_completed=false,stage_completed=false,battle_result=null`。
`test_tower_watchdog_acceptance.py`覆盖这项区分以及8类篡改拒绝。

新唯一label`permanent-tower-20-source-playing-one`先要求原场完整取消证明，再要求新场实际
source_initialization、原生真终局、真实终局验证、typedEnd／Exit与独立进度。合法败北也算正确完成
一次战斗且不得重打；取消始终不算完成战斗。

root于2026-11-18完成新单场job`7f38467b4410b4f9`，证据目录
`local-validation/2026-11-18/webui/live/20261118-034236-066590-7f38467b4410b4f9`。
36个请求全部成功，19个业务变更严格为Enter＋16个Start＋End＋Exit；原native在turn17／result2
真实结束，实际getter=true。服务器结算为合法败北，独立塔进度未增加，最终empty idle、原操作无锁。
三塔验收gate整体通过，未重打旧16／19，也未把新20的败北写成通关。

## 装备归属索引修复（后续实机发现）

原 `060070C8(EquipDBInfo)` 首先排除 `UseChar <= 0`，再按真实穿戴角色更新索引；
`060070C9` 同样排除非正数归属，`060070D7` 从该索引查询角色装备。旧宿主将整个仓库
直接按 `UseChar` 分组，错误创建了 owner 0。傲慢之塔首领原局第 2／3 次 Start 中，
编号 0 的两只召唤物因此各携带 1050 件未穿戴装备。这是已确认的初始化错误。

五处宿主初始化现已统一调用未修改的原 `060070C8`，保留完整装备仓库并让原函数决定归属。
末日之书的独立 `ContentsItemInfo` 与原 `143B1/143B2` 配装入口继续保留。修正版与已发送的
污染请求不一致时，不得把旧种子配给新请求或改写旧记录；原局必须先按对应模式合法退出，
再以新标签作有限验收。单凭 HTTP 成功不能证明原数值正确。

独立原生核对 `equipment-owner-root-audit/pve-owner-map-final/owner-map-audit.private.json`
证明：1379 件仓库装备保留、329 件穿戴装备及 79 个真实角色归属不变、owner 0／负归属不存在、
原 upsert 替换不产生重复，`070C8/C9/D7` 含操作数的全部 IL 与原客户端一致；0 游戏请求。
另在独立目录重放竞技场冻结 seed3603，原 125C 与生产执行器 2430 项比较无差异，原输入哈希和
已有角色初始化均不变。这是离线回归，不代替修正版新战斗的实机验收。

## 统计回放补齐

原客户端先在 machine 模式计算回合，随后播放事件时由原 `06000EC1` 更新
`06001288/06001289` 统计。旧无界面宿主仅投影终态，遗漏了这一统计来源；
不能用终局 HP 差自行推算，也不能把零 `TotalDamage` 的样本视为正伤害验收。

三种回合宿主已接入共享 `native_source_statistics.cs/ps1`：仅观察真实已执行的
`125C` 链，在伤害接收前复制独立单位图，以未修改的原 `EC1` 收集统计，逐条与
原 `CB7` 事件匹配，再通过原 `1287` 导入，由原结算构造器输出。
每次隔离调用前后核对完整权威状态、注入的外部静态槽、Unity RNG 与回调状态。
统计桥接的运行、构建及投影三个辅助文件 SHA 同时写入宿主审计；任何辅助文件漂移，
三个 `validate_host` 入口均会在开战前拒绝运行。

对同样已修复装备归属、但关闭新统计桥接的基线，9 个模式样本共 49 回合全部保持
Start 全序、完整状态、累计随机抽样和死亡事件一致；250 个伤害接收与原事件逐条配对，
19,659 次深拷贝集合查找检查通过，仅原生统计字段改变。救赎 21/27 的原结算
`TotalDamage` 分别为 4278/25340；魔兽 `MonsterHuntHp` 保持原值。
三个宿主共 30 个关键原方法 IL 与原程序集逐条相同。末日之书已从最终 PvE 宿主重新构建，
四个引擎的本地预检均通过。

本组实际覆盖普通伤害 209 次、DOT 35 次、击退碰撞 6 次和魔兽三队切换；
独立探针另确认 9 次治疗没有重复执行。反伤、己方召唤归属、护盾及 F5A 附加伤害尚未被
这些样本触发，不能写成已经实测通过。汇总证据为
`local-validation/2026-11-18/native-positive-damage-source-audit/source-statistics-acceptance.private.json`。
这组均为零 HTTP 的来源和离线核对；新楼层实机结果另记，不修改原失败历史。

修正版傲慢新楼层 `75f7dfc42dad4fde` 随后真实五胜通过，133 条请求全部成功。
5 场共 29 个 Start 的 276 行无库存单位装备均为空；首领实际召唤 5003/5013
均不再携带未穿戴库存。独立副本对全部 5 场的 29 个 Start／5 个 End 逐字节重放一致，
5 个完整终局状态相同，724 份原文件 hash 不变。93 个伤害事件均与原事件配对，
统计总伤害 555441、治疗 77 次未重复执行。两种召唤实际造成 6 笔伤害共 10126，
由未修改的原 `EC1/1200` 写入施放者服装 3401 的统计行，而非召唤自身行。
这补齐了该真实场景的己方召唤归属证据，反伤／护盾／F5A 仍未触发。
独立来源证据：`local-validation/2026-11-18/castle-live-source-statistics-audit/`。

## 救赎之塔的账号与临时数据边界

新 run 第 009 步 `dd4187115c60f006` 暴露了独立的属性初始化错误：旧输入把普通
`CostumeInfo` 也替换成本轮 5 件临时服装，并清空普通 `CharAwakeInfo`。源
`F0A → EB8 → 6F1B/6CC9 → 147B/147D` 仍读取账号服装仓库的已解锁潜能和觉醒／印记，
这些读取没有 Rogue 临时缓存替身。临时角色、临时服装等级与遗物则继续通过
`19305/19306/19307` 和 RogueManager 自有缓存读取，两种数据不能互相覆盖。

角色 374 的连接服装 3701 提供 0.05 物防，印记第 3 槽 5 级另提供 0.026，原代码漏掉了
两者。真实两次攻击在 0 防时由原函数计算为 19＋20＝39；仅补服装为 18＋19＝37；
完整 0.076 防御经原 `108E/19C2E` 计算、逐次截断后为 17＋18＝35，生命应为
2035−35＝2000，与服务器精确相同。普通觉醒也解释了原本地最大生命 1890 与应有 2035 的差异。

隔离探针对原前两个 Start 逐字节匹配后才导入各自原回包／种子；完整修复后的第三个
Start 首次变为 HP2000，旧请求为 HP1996，因此在该边界停止，未给不同请求使用旧种子。
原 76 份文件哈希保持不变，不能把此离线探针写成旧场结算成功。原场未发送 End／Exit。
随后 `08117c7c9758657c` 已按源允许的单场取消流程执行唯一 `BattleExit(true)`，完整 run
前后逐字节相同、免费券 8→8、最终 idle；没有重开 run 或再次 RoomEnter，原场保留为取消。

同房新场 `e582d8d5500333dc` 使用本次真实请求与各自服务器回包，4 蓝／9 红的完整身份和
精确 HP 全部一致，角色 374 最终为 2000 HP；End 结果为胜利，总伤害 11617、承伤 35，
金币 31500→33260。End 的无到期元数据差异修复后，`258895f7bbf95d75` 仅补 Info／BVS
两条只读后查、未重打；`1588064e1312f0bd` 随后领取本场真实候选服装 3701。该证据覆盖
修正版当前房间及对应奖励，不代表完整 run 或水晶房已正向实机覆盖。

生产输入现分别保存完整账号四份库存消息和完整 `runtime.roguelike`，不把普通服装强化值
注入临时服装；原玩法 IL 与逐单位完整 HP 校验均保留。来源、零 HTTP 隔离探针及独立伤害核算：
`local-validation/2026-11-18/rogue009-native-independent-audit/`、
`local-validation/2026-11-18/rogue009-global-potential-source-audit/`、
`local-validation/2026-11-18/rogue009-damage-independent-audit/`。
