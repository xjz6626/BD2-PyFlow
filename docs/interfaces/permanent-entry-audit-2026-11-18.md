# 三塔、傲慢与救赎的原客户端入场预审

本次核对安装客户端 `Assembly-CSharp.dll`，SHA-256：
`35d67a3f7c420d8975a49a84ab08b35ff055e91ccaec20c797d9e5eb7c4afe50`。
本任务没有发 HTTP／游戏请求；以下源码与离线初始化不等于实机通过。
不涉及已经另外审查的末日之书入场链。

## 确认的两项差异与修正

| 后台入口 | 原客户端对应路径 | 网络 Enter | 结论 |
| --- | --- | --- | --- |
| 三塔 16／19／20 | EvilCastleUI `0600EBAC → 06007220` | `StageMagicId=真实层ID`，Group／Monster 为 0，deck 为对应塔表的 BattleDeckId | 已修正旧的 MonsterId=层ID |
| 傲慢之塔 7 | `0600EBAC → 0600715E` 先进入楼层；怪物相遇 `06004C29 → 06004C2C → 0600721F` | 真实 RegenId／MonsterId／服务器当前 BattleDeck，mode7 | 当前流程已用该语义，没有确定的错字段 |
| 救赎 pending state3 | 大厅继续 `0601325B → 0601325C → 06007220` | mode21，Group／Monster／StageMagic 标识均 0，deck 为当前房间 | 保留 21 |
| 救赎 pending state9 | 大厅继续 `0601325B → 0601325C → 06007220` | **mode27**，房间来自 RLDefault 水晶 group／id | 已修正旧的“网络始终21” |

两个 BattleEnter 包装器虽然参数数量相近，语义不同：

- `0600721F` 的前两参写 `GroupId`／`MonsterId`，是怪物相遇链。
- `06007220` 的前两参写 `StageMagicGroupId`／`StageMagicId`；`GroupId` 固定为 0，
  该构建器完全不写 `MonsterId`。三塔调用 `(0, stageId, deck, mode, callback, false, 0)`。

三塔当前新增独立 `runtime.battle_enter_stage_id`，原生宿主调用未改写的
`BattlePlayManager.set_BattleEnterStageId`（`0600068B`），再由原 getter `0600068A` 回读。
该值没有替换 engine／网络的 `BattleIndex`：原生 Start 的索引继续是 **deck ID**。
`FieldPlan` 的 Castle／TodayQuest 分支仍使用真实 GroupId／MonsterId。

救赎后台是读取 Info 后继续已挂起房间，故采用大厅路径。不能用另一个入口覆盖此规则：
主地图新选房 `060132D4 → EvilCastleRogueLikeRoomEnter → 060132F3` 的原回调固定发送
mode21；这是原代码中的另一条入口，本次没有将其判为错误或改动。大厅 state9 分支显式
取 `RLDefaultTable.CrystalRoomGroupId/CrystalRoomId`，再把网络模式设为 27。

救赎的本地初始化仍按 `06013312/0601326E → 060132E0 → 06001C75 → 060053B2 → 0600071C`：
本地 21／27、初始化索引为真实楼层、房间难度与整轮难度保持原先已核实的参数顺序；
网络 Start 仍使用房间 deck。恢复与终局证明新增核对 saved before、native mode／floor／
本轮完整快照、原 Enter 模式和每个原 Start 的 deck。旧水晶网络21记录不能被悄悄改为27
或重发；不符合当前 pending 上下文的记录直接拒绝，保留旧证据。

## 从菜单到战斗的冷入口

`PackManager.StartPackInfo.06002033` 对 packType4 先调用
`PackPreviewInfo` 包装器 `0601929B`，随后 `060020AD → EvilCastleInfo → 060020B6 →
EvilCastleTowerInfo → 060020B7`。其中 Preview 包装器在客户端已有对应 pack 预览缓存时
直接回调，**不发请求**，所以不能推导出每场战斗前都必须重新 Preview。

真正切入 PackEvilCastle 的 `CommonPacket.EnterPack.060192AA` 分支中，源码排队顺序为：

1. `EvilCastleInfo`（`06007154`）。
2. `EvilCastleEnter(stage_index=0,is_retry=false)`（`0600715E`）。
3. `EvilCastleRewardInfo`（`06007157`）。
4. `EvilCastleTowerInfo`（`06007171`）。
5. `FieldObjectInfo(pack_id)`（`06007227`）。
6. `FieldTrapInfo(pack_id,0)`（`0600724B`）。
7. `EvilCastleRogueLikeInfo`（`06007E36`）。
8. `EvilCastleRogueLikeAllUserScoreInfo`（`06007E52`）。
9. `PackInGameInfo(pack_id)`（`060192AC`）。

这些是客户端首次切图／初始化的源码事实，不是整套链在每场前都必需的证明。
后续真实单次三塔 `cfcf85c42f02ca09` 则提供了确定的 **PackInGameInfo 缺项证据**：
Enter 业务0、typed deck10084/stage84/mode16正确，但首Start业务-9/packet14，原始错误为
`Not Found Table Id`，明确查 `BattleDeckTable3005` 的10084；原13条完整链没有任何
PackInfo／PackInGameInfo，服务器因此沿用了前一个末日之书物理pack3005。
这不是原生Start索引错误；不能把deck10084换成层号84。

`_field_pack_context` 现于新BattleEnter前核对空闲状态、PackInfo唯一持有且非retry，
再读取所选PackInGameInfo并要求无active。傲慢还在选择具体楼层的EvilCastleEnter之前执行；
救赎pending房间也先建立物理pack上下文。没有重放整条冷菜单链，尤其没有追加可能重置
阶段的stage0 EvilCastleEnter。恢复原场不调用新场入口。

傲慢楼层的确定链为 `EvilCastleUI.0600EBAC → EvilCastleEnter.0600715E`，
回调 `06007160` 安装真实 MonsterInfo／CharInfo／DeckInfo 后移动到设计楼层。
怪物 DTO 的 `060033B3` 明确映射 `FieldMonsterTable.RegenId`，相遇链 `06004C29` 读取当前
`MonsterDBInfo.BattleDeck`，packType4 时使用 mode7，最终调用 `0600721F`。
物理 pack3003 当前第一层的四个普通怪为 201／202／203／204、Boss 为210，
对应 deck101／102／103／104／105，RegenId 均0；这些是本次设计数据快照，不写成通用常量。

`EvilCastlePing` 原构建器 `0600716D/0600716F` 写当前楼层 StageIndex，回调更新 Point。
本次扫描没有找到这两个方法的直接 IL 调用点，因而不额外声称已证明“每场后 Ping”
是唯一原客户端时机；没有凭未完成的时序证据新增／删除请求。

## 离线验证与证据

证据根目录：`local-validation/2026-11-18/permanent-entry-preflight/`。

- `entry-il.private.json`：两个 Enter 包装器、三塔 UI、Rogue 主地图等原始 IL 与入边。
- `entry-chain-il.private.json`：PackEvilCastle 冷入口、FieldMonster 与回调原 IL。
- `tower-local-stage-il.private.json`：原 StageId setter/getter 与所有直接调用者。
- `roguelike-paths-il.private.json` 及 `0x0601325B.cs/0x0601325C.cs/0x060132F3.cs`：
  大厅 pending 与主地图新选房的不同模式证据。
- `run-original-tower-builder.ps1` 从原 `06007220` 的 `IL_00A7` 至 `IL_00DD` 提取请求构造
  胶囊，保留原 constructor／setter IL，只将 Seq getter 换成输入0；不执行 wrapper 后半段
  或任何发送方法。`original-tower-builder-results.private.json` 三个实际离线结果均为
  stage_magic_id23、monster_id0，deck 分别10001／20001／30001。
- 三个物理 pack3003 的原生 ValidateOnly 均成功：mode16/stage1/deck10001、
  mode19/stage1/deck20001、mode20/stage1/deck30001，分别确认 manager stage1 与 initialized=true。
- `test_tower_entry_contract`、`test_roguelike_runtime`、`test_roguelike_pending_recovery`、
  `test_permanent_recovery_workflows`、`test_roguelike_configuration`、`test_field_death_events`、
  `test_permanent_combat` 合计 **58** 项通过；相关四个 Python 模块编译通过。

测试中的输入／终局为明确的离线合成数据，未将其称为真实服务器结算。

## 原首Start拒绝的取消闭环（真实完成，挑战未完成）

原取消UI `BattleResumePopupUI.OnClickUI.06008FB0` 的取消按钮调用
`BattleExit.0601912F(true)`，仅构造Seq／IsResumeCancel；普通结算后的结果页退出为false。
两者源码已分别导出至本目录证据根的`0x06008FB0.cs/0x0601912F.cs`。

`assistant_field_rejection.tower_start_rejection` 仅接受旧13条完整链、原Enter成功typed、
首Start无成功typed且明确-9/packet14/另一物理pack查表失败的原始wire；核对序号、请求
指纹、原生输入库存及原层进度，共绑定34个源文件。普通超时、其他错误码、冲突成功回执
和后续已发回合均不能借此重发或结清。

根流程真实只读核对 `de570c1bb824f57e` 确认错pack3005 active=true、目标3003=false、
verifier真实idle，锁继续保留。随后唯一取消 `18dc8a4200c25bd7` 完成25条成功请求，
只有一条业务变更BattleExit(true)，后查两pack均无active、verifier idle、库存／配队／
三塔层进度与原快照一致，原锁解除。结果为 **cancelled_not_started、stage_completed=false**，
不能认作贪欲之塔84层通关。原证据未修改；取消claim／request／response写原场旁的独立
`tower-start-cancel-<绑定hash>`目录，丢失响应后也只后查，不重发Exit。

验收脚本新增`accept-tower-audit.py`：旧失败label只有在完整typed取消／只读清理证明通过后
才能转入新的有限单次label `permanent-tower-<mode>-pack-context-one`。
新label必须具备原终局证明、真实胜利、所选楼层独立后查、Enter前正确物理pack与最终idle；
单纯Web任务成功或旧场取消均不算通关。取消恢复和验收gate新增13项离线测试。

## 正确物理卡带原场的终局校验与世界增益修复

正确pack3003场 `1099ef0fcd40709e` 的46条原请求全部业务0，原Enter与首Start均有成功typed回执；
首Start的服务器seed为16016。失败发生在后台额外要求逐回合完整HP验证的阶段：30条BVS均为
明确Success=3、两队空阵容，并没有某个服务器HP与本地计算不一致的证据。

源码 `BattleProcessManager.BattleResult.06000AC2 → 06000AC3 → 06000AC6 → 06000AC9`
是实际本地终局之后的验证链，普通首轮Start回调 `06019125 → 060006F8` 不包含BVS逐回合检查。
AC9记录返回的TeamType／两队列表然后发送End，不要求列表非空。协议枚举 `02004676` 明确定义
0=None、1=InProgress、3=Success、4=Error，未定义2，因此本次三塔空阵容只接受明确Success=3，
不把AC9比较指令顺带放过未知2解释成有效协议值。已有完整服务器阵容仍须逐单位身份及HP完全一致。

另外，原Enter回调 `06007223 → 060195FA` 安装EventScheduleInfo，`060080B3` 按当前pack读取
世界增益。该场实际返回601号 `EVENT_WORLD_BUFF`，event_id6／event_sub_id3003；当前设计表
WorldBuffTable6为ALL_ELEMENT_DAMAGE 50%。旧headless宿主忽略Enter schedule，现已在单位初始化
之前安装原实际schedule，并在每个边界回读绑定。普通首轮Start按 `060006F8` 只修正blue；没有
把StartResponse中的red基础HP强行覆盖本地塔怪缩放后的HP。

三塔16／19／20现只对实际native终局使用上述source策略。空阵容不是通关证明：同时要求原Enter／
world schedule／全部已发Start和服务器seed绑定、本地真实终局、typed End胜负一致、typed普通Exit、
最终idle及独立楼层进度后查。合法败北可结清原场，但stage_completed=false，独立层进度必须不变；
胜利必须证明选中层新增，不能仅凭Web任务succeeded认定。

恢复不改原input／既有claim／原seed／旧未确认native-boundary。当前代码必须逐字节重算全部原已发
阶段，且在只发送未发送阶段之前核对正确pack仍持有原active battle、原塔进度未变及两次真实idle
verifier。新恢复终局写独立兄弟目录，原场只新增带原上下文／输入hash／新边界raw SHA的不可变link；
离线 `field_terminal_proof` 和验收gate均理解该link并拒绝被改边界。

当前代码隔离重放证据：`tower-round-audit/replay-source-policy-current/replay-result.private.json`。
结果为原首Start全部字节一致、原seed16016、实际world buff已导入、下一边界turn2、全部原场文件hash
未变。该重放只是原首轮离线回放，不是新增服务器战斗或真实通关证明。
验收脚本现严格识别原失败label的同场成功permanent_resume；核原场与恢复两份原始typed ledger的
变更多重集等于原场全部单发claims，任何重复Enter／Start、其他原场或缺失独立进度都拒绝，不能为
补验收另开mode16或把真实败北当引擎故障重打。
