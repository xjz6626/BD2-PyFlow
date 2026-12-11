# 常驻战斗：救赎初始化与黄金赛季规则核对

核对版本：本机安装客户端 `Assembly-CSharp.dll`，SHA-256：
`35d67a3f7c420d8975a49a84ab08b35ff055e91ccaec20c797d9e5eb7c4afe50`。

以下区分网络入场参数、本地初始化参数、原客户端构建的逐回合请求。
离线原 IL 终局只证明本地原始流程能够执行，不等于服务器实机通过。

## 救赎领域的三个参数修正

1. 入场必须按路径区分。主地图新选房 `060132D4 → EvilCastleRogueLikeRoomEnter`
   的回调 `060132F3 RogueLikeMainUI` 固定发送网络模式 21；这不代表所有水晶入口均为 21。
   后台 `run_roguelike_battle` 读取 Info 中已挂起的 state3／state9，实际对应大厅“继续本轮”
   `0601325B → 0601325C`：state3 取当前楼层房间、网络模式 21；state9 取
   `RLDefaultTable.CrystalRoomGroupId/CrystalRoomId`、网络模式 **27**。
   两者都调用 `06007220(0,0,room.BattleDeckId,mode,callback,false,0)`，所以 group／monster／
   stage magic 标识均为 0。当前 RoguePlan 按这条大厅 pending 路径保留 21／27，不能把新选房
   回调固定 21 的规则套到大厅水晶继续入口。两条入口的原 IL／反编译证据在
   `local-validation/2026-11-18/permanent-entry-preflight/0x0601325B.cs`、`0x0601325C.cs`、
   `0x060132D4.cs`、`0x060132F3.cs`。
2. 回调链 `06013312 → 060132E0 → 06001C75 → 060053B2` 读取本轮真实状态：
   `StateInfo.Floor`、`BattleLevel`、`Level`，并以 `StateInfo.State == 9` 判断水晶房间。
3. 原 `0600071C InitBattleRoguelike` 调用：
   `engine.06001246(isCrystal ? 27 : 21, floor, C32(BattleLevel, Level, relics, growth))`。
   因此，本地初始化第二参数是当前楼层，`C32` 前两参数依次是房间难度、整轮难度。
4. 原 `0600071C` 还调用 `060014D3 → 060011B7` 安装救赎专属动作 helper。
   当前金币、服装属性数量、遗物稀有度数量参与遗物动作；不能使用普通战斗 helper 代替。
5. 原网络 `BattleStartRequest` 构建器仍输出当前房间 **deck ID**。
   本地楼层索引修正不得顺带把网络 `battle_index` 改成楼层。

`battle_engine/roguelike.py` 只接受本轮 `EvilCastleRogueLikeInfoResponse` 的临时角色、
服装、战队、遗物、成长与金币，以及物理 pack3003 战斗表。普通永久角色库存不作后备。
preflight 会在发送 BattleEnter 前建立并丢弃一台原始机器；真正会话使用真实 Enter 回执。

宿主审计必须包含十个未修改的原始方法：
`06000C32`、`06001246`、`06001248`、`06000F9E`、`06000FC9`、
`06019305`、`060007AE`、`06007E93`、`060014CF`、`060014D3`。
安装客户端、动作宿主、救赎宿主、Unity RNG 的哈希链均在启动前检查。

### 离线执行证据

证据目录：
`local-validation/2026-11-17/todo-completion/authorized-real-acceptance/permanent-combat/`。

| 本地模式 | 楼层 | 整轮难度 | 房间难度 | 房间 deck | 原始 Start 索引 | 终局回合数 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 21 普通房间 | 7 | 3 | 2 | 9000001 | 9000001 | 1 |
| 27 水晶房间 | 30 | 10 | 1 | 9007600 | 9007600 | 9 |

两例均包含遗物、成长和临时队伍，`game_requests=0`、`server_verified=false`。
完整逐回合请求与原始结算、证据 SHA 均保存在私有 JSON 中。

## 黄金竞技场当前赛季规则

原 `0600300A/B/C` 的选择链为：
`ColosseumUserInfoResponse.season → ColosseumSeasonTable.ruleGroupId → ColosseumRuleGroupTable`。
不得从第一条赛季记录、普通竞技场阵型或祝福预算推断当前规则。

| 规则类型 | 原方法 | 含义与原始缺省 |
| --- | --- | --- |
| 1 | `0600300E/0F` | 列数、行数；缺省为 3×4 |
| 2 | `06003010` | 最大出战人数；缺省为 5 |
| 14 / 15 | `06003013/14` | 进攻／防御祝福点数；缺省为 0 |
| 29 | `0600301D/1E` | 禁用位置，直接使用 `ruleValue` |
| 30 | `0600301F/20` | 禁用服装设计 ID |
| 31 | `06003021/22` | 禁用祝福 ID |
| 32 | `06003023/25` | 阵容服装费用上限；缺失或空列表表示无上限 |

当前实读赛季 50 对应规则组 26：5×5、最多 7 人，禁用位置 `[4,6,18,20]`，
服装费用上限 240，进攻祝福 6 点、防御祝福 8 点，当前没有禁用服装／祝福。
这些是该次快照的结果，不是写死到业务逻辑的常量。

### 动态服装费用

原 `06007B5E → 06007B51` 请求 `PopularCostumeInfo(content_type=6)`；
`06007B52/70` 直接把响应 `info[].id → info[].cost` 存入费用字典。
`06007B58/56` 对字典中不存在的服装使用 `ColosseumDefaultTable.costDefault`。
不能按排名重新估算费用，也不能把整个响应缺失视为所有服装都用默认费用。

`06006D50 → 0601932A/0601951F` 汇总所有非空服装行的费用，再与规则 32 比较。
移到负位置的已选备用服装仍会被原费用函数计入，不能借备用位置绕过费用限制。

后端在保存黄金独立战队和每次匹配前检查：当前赛季、人数、阵型范围、重复位置、
禁用位置、服装归属、禁用服装、动态费用、祝福两侧预算与禁用祝福。
末日之书仍检查独立装备／专武归属／连接潜能。黄金战队保存只使用其真实支持的队伍字段，
不再向该接口附加独立装备／连接目标；黄金战斗胜负仍使用该场服务器核验的真实阵容。

### 直接匹配与候选匹配

`06003011` 从当前赛季规则组的类型 **3（CRuleMatchType）** 读取第一个值；该规则缺失时
原客户端默认 `CmDirect=0`，另一个已知枚举为 `CmChoice=1`。当前实读赛季 50 的规则组 26
明确为 `[0]`，因此走直接匹配，不应要求 Matching 回执必须带候选。

- `06006D5E` 首次发送 `ColosseumBattleMatching`，不设置 reload。
- `06006D5F` 在直接匹配模式下，即使 `EnemyInfo` 为空，也回调成功；候选模式才要求至少一个候选。
- `PVPColosseumMatchingUI.0600BBA3` 的直接模式调用 `06006D61`，明确传入 `0L`，
  即 `ColosseumBattleStart(enemy_owner_index=0)`，由服务器确定该场真实对手。
- `06006D63` 的直接模式要求 **Start 回执** 必须有 `EnemyInfo`，再从该回执安装真实敌队、
  收藏加成及随机种子。候选模式则使用原选中对手；若 Start 带敌方数据，身份必须仍一致。

真实原作业 `63de6e0f32caf9d0` 的 Matching HTTP 200／业务码 0，typed 回执仅 7 字节，
内容为 `user_vp=1000, first_attack_team=2, match_reload_count=1`；并无被忽略的敌方引用。
此回执符合当前赛季的直接匹配机制。原错误是本地将候选模式的“必须有候选”要求套给所有赛季，
并非服务器要求重搜或本地应该补造 AI。

01:46:50 只读作业 `db812b7d8a076830` 的 UserInfo 与原匹配前逐字节相同；01:47:12
只读作业 `25fd4fdaaec41f51` 的 type 52 免费次数与原记录均为 100。这只能证明该原 Matching
没有造成 VP／胜负／免费券变化，不表示已经开战或完成一场。

后端按真实赛季区分两种模式，未知模式在 Matching 前拒绝。直接模式等待真实 Start 回执，
不从空候选猜测对手、不重载匹配；其后仍逐一核对服务器完整终局的己方与真实敌方身份，
再进行单次结束、退出和 VP／胜负／免费券后查。

原 `permanent_check` 对尚未发送 Start 的 Matching 仅读核对赛季、完整 UserInfo、免费券与
idle，返回未完成且允许继续；它不解除未完成战斗目标，也不发送 Start。`permanent_resume`
只补原来从未发送的 Start(owner 0)，不再 Matching。新 Start 的 claim/request/typed response
均持久写入**原 ModeLedger 目录**；即使 HTTP 恢复作业使用另一个目录、随后核算或后查失败，
下一次仍从该原已确认 Start 继续。已声明发送但缺少回执时保留锁，绝不再次 Start。

`test_colosseum_direct_matching.py` 10 项离线测试包含两种模式、缺失真实敌队、资格漂移、
只读检查、第一次 Start 后失败再第二次恢复、丢失 Start 回执，以及复制真实原 Matching 的
两次恢复回放。真实原文件摘要保持不变；回放中敌队／终局为明确合成输入，游戏 HTTP 为 0，
不将其称为实际服务器战斗完成。

### 同角色的不同服装是不同出战单位

原 `06000FA7` 按阵型格逐一构造黄金队伍，己方 `0600101B` 每次调用 `06000F0F` 时同时传入
`CharInvenIndex` 与 **该格的 CostumeInvenIndex**。`06000EBD` 以所选服装读取自身等级、
潜能与属性。同角色选择两件不同服装时，构造两名单位，不按角色库存合并。

真实 Start 作业 `5773bb313e8bc745` 的敌队有 7 条出战服装行、6 个角色库存；其中一个角色
以两件不同服装分别占用位置 5 和 3、顺序 3 和 5。后续只读作业 `7133a81c1e597849` 的
该场完整服务器终局同样有 7 个敌方单位，两个服装库存及服装 ID 均独立保留。

黄金身份校验使用四元组 **（角色库存，角色 ID，服装库存，服装 ID）**：己方来自原持有库存
与原战队，敌方来自原真实 Start 的战队与角色／服装目录。终局必须完整精确包含这些单位各一次，
不能丢掉同角色第二件服装，也不能用重复单位、其他服装或只相同角色 ID 的旧终局替代。
重复同一服装、重复位置、重复顺序、缺失原库存或错误服装归属仍拒绝。

黄金编辑器按服装库存 ID 新增／选择／编辑／移除，同角色的另一件服装不会被覆盖。
每件服装分别设置格子与连续出手顺序；原选择为候补的非空服装也计入赛季费用预算。
黄金仍走本玩法原服务端 verified skip，不复用普通 PvP 的单角色输入契约；普通竞技场的
单角色限制及 native 模型没有为此被放宽。

`test_colosseum_multicostume.py` 的 5 项专项包含己方保存资格、敌方多服装身份、重复／缺失
拒绝、终局完整身份，以及真实原 Start 与真实原场终局的只读核验；原文件 SHA 保持不变。
`tools/test_permanent_combat_dom.cjs` 共 35 项离线交互覆盖同角色两服装的新增、单独编辑、
移动、排序交换与删除，并回归末日之书、救赎之塔、费用及祝福规则。

### 黄金原场实际结算验收

2026-11-18 01:55:23 的 `permanent_resume` 作业 **ad0d71ecf6c2916a** 已完成原场，
原始证据目录为 `local-validation/2026-11-18/webui/live/20261118-015523-726465-ad0d71ecf6c2916a`。
共 7 个请求，HTTP 均为 200、业务码均为 0；仅两次业务变更：原场 `ColosseumBattleEnd` 与
`BattleExit`。该恢复没有重新发送 Matching 或 Start，最终原操作锁解除。

精确后查：VP **1000 → 1015**，胜场 **0 → 1**、败场仍 0，type 52 免费券 **100 → 99**，
最终 BattleVerifyState 为 idle。本次证明的是这一场原服务器战斗与其合法恢复成功。

`accept-permanent.py` 的 golden 阶段在任何同步、配队或新场提交之前先离线检查原单次标签。
对原失败 `permanent-golden-one`，只有原 Matching／Start／完整终局／结束／退出 typed 记录、
同一原始证据绑定的成功恢复作业、End／Exit 独立原始 transport 账本以及 VP／胜负／券／idle
后查全部一致，才另写 `permanent-golden-one-recovered-proof.private.json` 视原场完成。
原失败 summary 和原 submission 均保留，不通过再打一场把旧标签变成成功。
`test_golden_acceptance_recovery.py` 的 5 项离线测试覆盖正常识别、完成后零同步零提交、
错误原场／作业／传输／额外 Start 拒绝、typed VP 漂移及原 Start 回执缺失。

### 黄金战队接口与属性来源校正

当前同 SHA 客户端 `ColosseumData.06006D51` 只向 `ColosseumDeckSaveRequest` 写入
`Seq`、`DeckInfo`、`BattlePower`，没有写 `ContentsItemInfo`。`06006D4F` 读取保存后状态时
也只采纳 `DeckInfo`。消息 schema 中的旧字段存在，不能据此承诺服务器会应用该字段。

实际 2026-11-18 保存回执为 HTTP 200／业务码 0，后查 `DeckInfo` 完全一致，
但请求附加的装备均未应用、部分连接潜能由服务器按本玩法确定。
旧请求只能核实“队伍保存”这一原子完成；恢复返回 `resolved=true, partial=true`，
并明确列出 `goals_incomplete`，不会把未生效的装备／连接目标当作成功，也不重发保存。
新请求显式选择不支持的非空 `contents_item_info` 时，发送前直接说明不支持并停止。

实际属性来源的原始调用链为：
`06000FA7 → 0600101B → 06000F0F → 06000EBD → 06000CEC → 0600147A/147B`。
其中 `06000EBD` 读取当前已选服装，将连接潜能设计 ID 设置为该 `CostumeDBInfo.Id` 本身，
构造属性输入时装备列表传 `null`；`0600147B` 仅在装备列表非空且有元素时计算装备加成，
没有自动回退到全局穿戴的分支。因此黄金不使用库存装备，连接潜能随当前选中服装，
不是镜中之战独立配装的复制目标。

### 救赎之塔阵型尺寸

`BattlePlayManager.GetMaxBattleGridCount (0600061A) → 0600103D` 将列数与行数相乘。
`GetMaxBattleGridWidth (0600061B) → 0600103E` 除公会首领和黄金外缺省返回 3；
`GetMaxBattleGridHeight (0600061C) → 0600103F` 同样缺省返回 4。
救赎普通模式 21 与水晶模式 27 均走此缺省，所以可用位置为 **3 列 × 4 行，共 12 格**，
不是旧前端的 3×3。

### 救赎水晶预览与真正结算

同 SHA 原客户端的完整只读核证保存在
`local-validation/2026-11-18/roguelike-preview-audit/`。`06000B0D` 在战斗结束动画完成后
调用 `BattleProcessManager.06000AC1`；它首先检查 `IsRogueLikeCrystal (060006A3)`，
只有水晶模式 **27** 调用 `RogueLikeData.06007E74` 发送
`EvilCastleRogueLikeBattleEndPreview`，此分支不按胜负过滤。普通模式 **21** 不发送这个预览。
水晶大厅继续入口的原状态是 state9；普通当前房间是 state3，见前述 `0601325B/0601325C`。

`06007E74` 的预览请求使用本地原战斗结果和统计器 `06001282` 的 TotalDamage。
成功回调 `06007ECD` 将 RewardItemPreview／RogueLikeGoldPreview 写入展示列表，
通过 `06007E35` 暂存 CrystalDamage，然后调用 `OnBattleEndRequestComplete (06000700)`
展示结算。此处没有发送真正 BattleEnd，也没有实际领取这些预览物品。
该暂存分数的 getter `06007E19` 的直接调用者仅为结算和总分 UI。

普通胜利沿 `06000AC2 → 06000AC3 → 06000AC6/06000AC9` 做终局校验后发送 End；
普通失败先展示结果。`BattleResultUI.OnClickUI (06008EB3)` 对救赎失败退出或水晶退出，
调用 `SendBattleEndPacket (06000ACA) → 06019129` 才发送真正 BattleEnd。
因此水晶预览先于正式结算，而普通胜利的正式结算先于结算画面。

真正的 `06019129` 对模式 21／27 均从原战斗统计器 `06001282` 重新读取 TotalDamage，
并补齐本轮未出战临时角色的 CharInfo；它不读取预览返回的 CrystalDamage 或奖励列表。
当前 native worker 保留该原始请求构建器至 transport 前的逻辑，再截获 typed BattleEndRequest，
并非自行省略这些字段。当前后台没有发送水晶预览：已确认的是交互展示顺序的差异，
还没有“服务器要求先 Preview 才接受 End”的实机证据。本次只读核证没有修改生产发包、
没有发送游戏 HTTP，不把源码推断当成实际水晶结算成功。

### 黄金与救赎的出手顺序

两种玩法的出战顺序均为 **1 至当前出战人数，连续且不重复**，不是位置的零起始索引。

- 黄金 `BattleUI_PVPColosseum.06009BCE` 在顺序拖拽结束后，通过 `06006D7B/06006DB7`
  将本队单位转换为保存的 `ColosseumDeckInfo`。共用拖排实现 `BattleUISequenceChange.06009ECF`
  的插入分支逐项赋 `Sequence = i + 1`；交换分支同样使用目标索引 `+1`。
- 救赎 `06007E8D` 自动布阵以位置 0、顺序 1 开始；`06007E95` 移除阵亡角色并按顺序排序后，
  逐项重新赋 `Sequence = j + 1`。原 `06007E93` 也使用 `i + 1`，没有将零顺序作为正常出战顺序。

后端保存两种战队前检查此连续范围；救赎开战输入也使用同一检查，且保存时即校验 0–11 格。
负位置的备用行不参与出战顺序检查，黄金备用服装仍按上文原费用规则计费。
不会自动更改用户请求或历史回执中的顺序；不合法时在发送保存／进入战斗前明确报错。

### 祝福文本

映射为 `ColosseumBlessTable.relicId → RLRelicTable`，名称和说明分别通过
`relicNameTextId`、`relicDescTextId` 读取 **NameTextTable**。
此前误读 LocalTextTable，导致编号和空说明；现在返回真实名称、说明及赛季禁用标记。

## 有限实机验收入口

`local-validation/2026-11-17/todo-completion/accept-permanent.py` 复用现有 C/A 验收工具。
导入和 `--describe` 不发 HTTP。实际执行只由 root 在统一部署后串行触发。

可分别选择 `--stage totalwar|golden|tower|castle|roguelike`：

- 末日之书：当前独立队伍一场。
- 黄金：同步当前角色、服装、赛季与费用，保存原配置，验证并保存合法队伍／祝福，再打一张免费券；这里的队伍不包含独立装备，属性来源遵循上文原客户端规则。
- 三塔：每个模式仅选择服务器记录可解锁的第一座新楼层，不猜测已通关层是否可重打。
- 傲慢之塔：一整个可挑战楼层，包含设计表普通遭遇和最终首领，不把单只怪物当整层完成。
- 救赎：仅从当前状态和真实候选中选择，使用本轮临时战队；完成至少一次实际房间战斗及其明确奖励后停止，默认最多 25 个动作。

每次提交先保存单次标签、参数与状态；响应丢失时不重新发送。救赎进度保存待完成意图，
重启验收脚本只核对原提交是否成功。没有明确候选、没有免费次数或遇到新状态时停止并保留证据。

傲慢与救赎的完成状态另外由纯离线
`accept-castle-roguelike-audit.py` 从原始 typed 请求／回执、claim、原始 transport 账本与
独立后查重新计算，不信任旧 progress 布尔或仅作业的 succeeded。原 failed 标签只接受
`original_evidence` 精确绑定该原场的成功 permanent_resume，保留原 submission／summary，
另写 `*-completed-proof.private.json`；不会重新发送旧标签或另打一场替代原失败。

傲慢整层必须包含 `EvilCastleTable.monsterId` 的全部普通遭遇和最终 bossId，逐场核对原
pack／楼层／group／monster／deck 与完整胜利终局；最后还要求 stage_cleared=true、
Boss 正分回执、同 pack／赛季独立楼层后查以及退出 idle。结算失败但作业结束不算整层完成。
救赎要求相邻动作的完整 before／after 状态指纹连续，实际房间胜利后只接该场原候选的
奖励选择；必须有实际新增角色／服装／遗物或正金币／黑曜石回执，状态变化或空 typed
message 不算领奖。有限步数用尽时明确 incomplete；最后一个允许动作正好完成则直接成功，
不再同步或多发下一步。目前此有限验收以普通房间胜利为目标，不能把水晶伤害结算的失败结果
直接套用为普通房间成功。专项离线测试覆盖完整楼层、缺首领、失败原场恢复、错误传输、
连续奖励、旧完成标记、动作上限与最后一步完成；实机通过仍需单独记录真实证据。

专项测试包括黄金赛季规则 13 项、黄金配置回执 6 项、救赎输入与模式隔离 9 项、
救赎保存边界 6 项，既有永久战斗 8 项、恢复流程 9 项均通过。
实机结果应另行记录，不能以此离线结果代替。
