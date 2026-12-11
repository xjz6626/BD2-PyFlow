# 每周探索、真正玩街机与日周常恢复验收

日期：2026-11-17。此文只记录本轮新增模块的实际能力及离线验证边界。没有登录账号、执行真实探索、开战或消费游戏资源。

## 来源与执行文件

- 已安装客户端程序集 SHA-256：`35D67A3F7C420D8975A49A84AB08B35FF055E91CCAEC20C797D9E5EB7C4AFE50`。
- 反编译源码：`local-validation/2026-11-17/shop-refine-routine/source/`。
- 探索规则：`backend/exploration_rules.py`；执行：`backend/assistant_exploration.py`；独立原局恢复：`backend/exploration_battle_recovery.py`。
- 设计与场景：`backend/routine_design.py`、`backend/field_scenes.json`、`tools/export_field_scenes.py`。
- 街机：`backend/assistant_arcade.py`、`backend/native_arcade.py` 及对应原客户端 IL 宿主。
- 活动本地事件：`backend/routine_mission_events.py`；派遣：`backend/assistant_field_tasks.py`。

场景索引从本机客户端资源导出，包含 82 个卡带、538 张地图、18,716 个源对象；包含真实场景位置、对象类型、原始配置及资源摘要。`SceneCatalog` 先核对程序集版本和地图 scene path。卡带局部表使用其明确 PackId 和 MapTable 归属定位独立数据库，拒绝同 ID 的其他卡带定义；当前 21 个探索卡带均唯一定位。

## 每周探索实际执行

`daily_explore` 在当前完整设计目录下已接入完整执行器。只有本次服务器返回的、当前未达标的普通日／周探索任务会触发执行；任务及通行证奖励仍留在日常末尾领取。

源对象的 `QuestRange` 是明确列出的任务 ID 集合：`06004838` 把正数 ID 加入 HashSet，`06004876` 按精确 Contains 匹配。对 `FieldQuestObjectController`，空集合或仅0不能选出当前 `PlayQuestId`，`06004D0F` 会关闭物件，因此不能靠任务参数把未绑定物件当作目标。`RangeType` 则在 `0600483C/060048A9` 加载地面交互范围特效，不能用它把非连续任务 ID 展开成首尾区间；真实 pack3 对象 `10020104` 的 `[100201,100203]` 不包含 `100202`。

1. 读取真实 `MissionInfo`、`TodayQuestInfo`、`PackInfo`。只从本次公告板返回的任务中选择，先检查整条阶段链是否具有已适配的源事件，再接取普通 level0/opt0 任务。
2. 按源客户端初始化顺序读取卡带、对象、怪物、路径点和队伍状态。地图切换使用真实 `GateSpotData` 的 before/after 目标与落点，并核对解锁条件；不直接把人物跳到任意目标地图。
3. 对话逐句读取当前语言的完整 `NPCTalkTable` 文本；当前 271 个手动对话阶段均为连续对白，若新增选项、回跳或过场则显示未适配原因，不能当作已播放。
4. 采集／搬物按同图真实场景对象及其 `QuestRange` 精确绑定当前任务，发送实际 DTO.Id；`magicValue` 只保留为已绑定对象的优先顺序，不能代替绑定关系。任务调查 condition18 沿用其已核实的目标参数分支。每个对象独立触发，已在服务器 `object_id` 中的对象不重复触发。condition2/9/18 的达标依据是唯一真实对象数量，不能只看数值 `value`。
5. 搬物先选择当前地图合法 class1 搬运物，记录拾取位置、目标位置和移动，再触发任务，最后发送真实 `FieldObjectPositionUpdate` 放下物件并后查保存位置。它不是直接设置搬运数量。
6. 任务调查 condition18 使用源 `FieldResearchObjectController` 的任务事件分支；不会把普通调查天赋消耗当作任务完成，也不会额外发送 `TalentSkillUse`。
7. Hunt 从当前 `MonsterInfo` 中选择活跃、未过期、在本地图有真实场景对象的遭遇；组属于当前卡带、deck 属于该怪物定义、敌方角色命中当前探索目标才可开战。`life_end_time` 的负数哨兵不按过期处理。
8. 每场 Hunt 使用独立 `exploration-battle-0001` 等目录，调用原客户端普通战斗 mode4。其 Enter、逐回合 Start、服务器修正／种子、End 和 Exit 沿用普通战斗引擎；探索不生成期望胜负或复用抓包战果。
9. 战斗后先读取服务器任务，若实际击杀已自然计入则不再上报；否则根据原局已核验的目标死亡数计算绝对值 `原value + min(实际匹配死亡数, 剩余目标数)`。普通 `QuestClear` 只有真实达标才发送，始终 `is_quick_play=False`。

客户端来源：接取 `06007C72`—`06007C74`，完整对白回调 `0600215D`，对象交互 `06004D15/06004D16`，对象数量 `0600203D`，调查分支 `06004D3D/06004D40`，拾取／放下 `06004758/06004759/06007229`，gate `0600555A/06003883`，Hunt 计数 `06000AB8/06007C64`，主线通关判断 `06007C80`。

`TodayQuestInfo.today_end_time` 是**剩余秒数**，`06007C79` 使用 `TimeSpan.FromSeconds(...) + Now`。前后查询允许它递减；任务周期以服务器日／周 reset 以及当前阶段确定。它不是可做整值相等的时间戳。普通角色与怪物的负数 expiry 哨兵也不会当作已过期。

### pack1005 陈旧参数与真实交付对象

此前把 `1005021 → 1005022 → 1005023 → 1005024` 整链拒绝，是我们的解析错误。`TodayQuestTable[1005023].magicValue=[100502202]` 的引用确实陈旧，但源客户端不以它作为唯一允许触发的交付物件列表。

- 全量只读扫描 **88** 个设计 DB、**753,255** 行：`100502202` 只有上述任务参数一处引用，没有物件定义；`100502301` 则同时存在于真实 pack1005 `FieldQuestObjectTable` 与 `FieldObjectSceneData1005`。
- `FieldQuestObjectTable[100502301].questRange=[1005023]`；原 `Map1005_001` 场景的 `FieldQuestObjectController` 实例 path ID 为 **1655**，物件坐标 `(-12.752, 1.298, -4.495)`。直接扫描原 bundle **1,339** 个 MonoBehaviour 也只找到真实 `100502301`，没有漏导出的 `100502202`。
- `06004838/06004876` 通过物件的精确 `QuestRange` 选当前任务；`06004D15` 在搬着合法物件时调用交互，`06004D16 → 06007C5E → 06007C61` 发送当前任务 ID 和**本场景实际 DTO.Id**，这条调用链不按 `magicValue` 过滤物件。
- 解析器现据此处理所有 condition2/9 阶段，未硬编码 `100502202 → 100502301`。缺明确任务绑定、交互禁用、未支持的过场／简易对白、重复场景实例仍会拒绝。

审计工具 `tools/audit_exploration_object_reference.py` 完全离线；证据为 `local-validation/2026-11-17/shop-refine-routine/exploration-object-reference/audit.json`。原 bundle SHA-256 为 `7a4576d902091edd23fb22edaf1f5794685bd2e36a929d6a003ddb7f7c60816f`，当前资源目录摘要与源场景索引相同。可复现命令：

```powershell
.venv/Scripts/python.exe -X utf8 tools/audit_exploration_object_reference.py --client-data 'E:/Neowiz/Browndust2/Browndust2_10000001/BrownDust II_Data' --catalog 'local-validation/2026-11-15/all-interfaces/catalog-current.json' --output 'local-validation/2026-11-17/shop-refine-routine/exploration-object-reference/audit.json'
```

上述修复后的探索离线回归 **36** 项通过，包含该真实四阶段链、真实 5101 搬运物拾取／交付／放下、不同目录只读恢复、拒绝把回执中的实际物件伪造成陈旧编号，以及空／零／其他任务绑定、禁用交互、未知过场／对白和重复实例拒绝。游戏请求数仍为 **0**。

### pack1006 数据库交叉印证及全表覆盖

进一步逐表检查发现，pack1006 的 `1006022/1006023/1006032/1006042/1006052` 五个阶段仍缺目标。对象实际均存在于正确数据库 `40EB458074B44ADE9A8133123B95E8CBB8E6E255.db`，`QuestRange` 和源场景一致；原因是 NPC 的明确 `packId=1006` 中混有一条 map3 历史引用。旧定位器要求所有 NPC 地图只能属于当前卡带，错误排除该库，再误选了 NPC 地图全属13007、仅 NPCTalk 的 PackId 为1006 的另一库。

明确 NPC PackId 现以“全部正 PackId 一致，且至少存在当前卡带真实地图”交叉印证，仍拒绝只有其他卡带地图的误标源。没有明确正 PackId 时的地图兜底继续要求所有非零地图严格唯一归属当前卡带，重复来源仍拒绝。没有按对象编号猜测或增加逐卡带硬编码。

新增四条完整离线执行链：`1006021`（4阶段，含搬运）、`1006031`（3阶段）、`1006041`（3阶段，含真实 gate 往返）、`1006051`（3阶段）。另对当前设计表全部 **372** 个非战斗阶段检查真实场景交互／对白解析，包含 **101** 个采集／搬运／调查阶段和 **271** 个完整对白阶段。这是设计／场景覆盖及合成服务器流程验证，未在真实账号接取任务。

## 原客户端死亡事件与本地自动技能随机数

Hunt 不再按终局 `hp<=0` 列表猜测击杀。原客户端 `06000ECB` 在自动复活提前返回之后进入真正死亡分支；宿主在该分支的原死亡确认调用后附加纯观察器。`06001260` 的完整角色动作及其后续效果划分事件批次，每个回合开始另分一批，覆盖回合开始效果的死亡。观察器只记录原事件，不改 HP、胜负、技能选择、分支和随机指令。

`06000AB5/06000AB8` 使用按 UniqueIndex 去重、上报后清空的字典。因此相同回合、相同动作批次内同单位重复事件只计一次；后续独立批次真正再次死亡仍可计数，终局复活或消失不会抹掉先前的真实死亡。每轮累计原事件绑定本轮 typed 请求／响应、精确服务器 HP 核对和前一轮摘要，落盘为 `permanent-deaths-turn-N.private.json`、`permanent-round-verified-turn-N.private.pb`。拒绝不一致重算时保留原有效 native boundary。

普通探索敌人确有 `SkillUseRate=0.5` 的技能。源 `06001045/06001046` 在构造 `BattleStart` 前通过本地 `UnityEngine.Random.Range(0,100)` 进行自动技能选择；这是写入请求的本地输入，与服务器返回 `BattleRandomSeed` 控制的实际战斗 RNG 分开。mode4 宿主使用真实均匀整数 IO，并保留原 `rate*100 >= draw` 比较；每轮请求发送前持久保存完整 draw 前缀、前一轮摘要与请求摘要到 `permanent-selection-turn-N.private.json`，恢复必须完整重放，不能重新抽取更有利结果。

该 IO 复制本地均匀整数分布及原概率比较，不声称复制未知 Unity 进程启动状态对应的同一串随机位。普通战斗和肉鸽的其他 mode 不切换到此新逻辑。缺原事件链、原本地选择链或原精确 HP 核对的旧 mode4 战斗记录不补造证据。

## 原子动作与原局恢复

非战斗每单发前先保存 `exploration-action.private.json`，记录身份、周期、参数、请求摘要、原账本索引、真实前查与源事件。收到回执后再保存 protobuf；后查达标才清除当前单发。空响应 protobuf 也是合法回执，不用真假值误判为未收到。

普通动作恢复独立读取原始请求／成功响应和新的只读后查，重新构造对白、场景对象、gate、拾取／放下事件。缺回执、参数漂移、伪对白、伪对象、错误单发边界及周期改变均不会解锁；不会再发一次 `QuestUpdate` 或 `QuestClear` 来试探结果。

战斗有独立恢复入口：

- `exploration_battle_case(case)` 将当前唯一的日常探索子局绑定到原始根目录；若根目录还有未核对的任务原子写，必须先核对该任务写，不能用战斗完成绕过它。
- `reconcile_exploration_battle(service, case)` 只读核对完整原回合、终局与当前 idle/任务状态；尚有未结束回合时不会把原局判成完成。
- `resume_exploration_battle(service, case)` 调用普通战斗的原局恢复：已发送阶段以原请求摘要与回执重算，只发送从未发送过的后续阶段。已发送但无回执时停止，不能重复进入、重发回合或重结算。
- `resolve_exploration_battle_step(...)` 在独立恢复目录中核对全部原／新增 typed 请求和回执、终局证明、当前状态及账本摘要。仍有任务时标为可续跑 `partial`，保留原子局指针；续跑先核对／补充原局实际击杀进度，再考虑下一场。

恢复文件继续写入原子局的 immutable phase claims/receipts，新的网络账本保存在新恢复目录。判定必须同时覆盖两个目录，不能只看新目录没有 Enter 就误以为没有开过战。原日常 proof、结果及恢复 proof 均保留。原局零个目标死亡属于已知战果：归档原局、保留未完成目标，不循环重开同局。

服务器保存位置可能进行小数归一化，执行器使用保存后返回的实际位置继续，源对象距离校验保留与原保存后查相同的 0.002 容差。

## 真正玩街机 condition343

浏览街机菜单 condition37 与玩街机 condition343 是不同任务。活动转盘／拼图也不替代 condition343。本轮为后者接入当前街机中心开放的**温泉连连看普通第一关**，并未宣称已经实现所有街机种类。

1. 通过 `MiniGameHubInfo` 与当前活动日程交叉确定实际 UID、开放区间与可玩状态。
2. 原 IL 宿主从当前设计表构造并随机化真实棋盘，执行合法配对、计分与真实经过时间。
3. 独立发送唯一一次 `MiniGameSichuanStart` 和唯一一次真实 `MiniGameSichuanEnd`；不发送伪分数、零分强退或 `MissionUpdate(343)`。
4. 后查同 UID、实际第一关 clear／挑战记录及服务器 condition343 自然增加。没有当前可用温泉连连看日程时返回具体原因，保留未完成；不会替换成其他街机的空壳 Start/End。

恢复必须同时绑定 Start/End 两次成功回执、原始棋盘、原 UI/日程前查、分数编码、真实回合与任务周期。只有 Start 或未知 End 回执不能重发或解锁。日常恢复会独立读取 raw protobuf，不接受前端直接提交“已完成”绕过实际游戏。

## 活动／通行证浏览与拜访本地事件

当前设计表共有三条活动 condition37/312 任务，所属任务组为 `109`、`2049`、`30016`；当前三条没有剧情或 subtype 门槛。执行器同时支持未来使用相同源事件、真实剧情门槛及当前任务日程的任务，不从历史设计表直接制造任务记录。

- 只处理本次 `EventMissionInfo` 返回、尚未达标的确切 `(event_id,group_id,id)`。condition37 真正读取 `MiniGameHubInfo`，condition312 真正读取当前推荐玩家的小屋；每次只增加一次绝对进度，服务器自然增加则不上报第二次。
- 实际发送源 `060079EF` 要求 EventMission（type4）**或** EventPass（type5）有当前有效日程。按日任务 `0600711A/06007125` 仍以 type4 的开始时间计算已过完整 24 小时数，不能用通行证日程替换每日开放起点。
- `usePass` 仅选择界面／日历／红点分类（`060032EE/06007A28/0601A8BD`），不是发送入口的持有或购买门槛；缺少 `PassInfo` 记录也不因此阻塞本次确切活动任务。新手通行证仍按当前阶段匹配。相同类型存在多个有效日程时不隐式取第一条。
- 剧情解锁与 `06007C7D/06007CFF` 一致：任一 unlock ID 为0即无剧情门槛；两者均非0时读取当前 `QuestMaxClearInfo` 并比较同 pack 的 `max_clear_id`，不把 `PackInfo.is_pack_complete` 替代细分剧情进度。任务替换窗口遵循 `06003A7C` 和客户端 +9 小时时钟。
- 新检查点还保存真实动作之前、之后的两个事件 scope；独立恢复必须从原始 raw protobuf 证明实际菜单／小屋加载位于这两次资格查询之间，并再次核验当前日程、开放天数、剧情资格及绝对目标值。它不会用历史加载证明当前活动已执行。

以上是本地动作的实际上报资格；不把实际发送入口的日程约束泛化为所有活动奖励或永久新手任务的显示／领取资格。

## 已知边界

- gate 的阻挡 type1 和需要未取得收藏的入口不强行通过。新增分支对白、过场、未知源交互或新版地图索引不自动当作兼容。
- 地图执行有源对象／真实 gate／服务器保存位置证据；没有宣称复现 Unity 渲染、人物走路动画或完整 NavMesh 寻路。
- 原死亡事件和本地选择链已接入 mode4；实际服务器仍需在用户主动执行时逐回合核对，离线 fixture 不等于账号服务端验收。
- 完整旧版本只读 adapter 没有 pack-local 源场景时，保留原“仅结算已达标阶段”兼容路径；实际项目的当前 `NameCatalog` 走完整探索执行器。
- 街机当前覆盖温泉连连看，不包含 Survival、Defense、Action、Rhythm、Hopscotch、MansionRunaway 的完整玩法。

## 离线验证

```powershell
.venv/Scripts/python.exe -X utf8 -m unittest discover -s backend/tests -p test_exploration*.py -q
.venv/Scripts/python.exe -X utf8 -m unittest discover -s backend/tests -p test_field_death_events.py -q
.venv/Scripts/python.exe -X utf8 -m unittest discover -s backend/tests -p test_routine*.py -q
.venv/Scripts/python.exe -X utf8 -m unittest discover -s backend/tests -p test_arcade_workflow.py -q
.venv/Scripts/python.exe -X utf8 -m unittest discover -s backend/tests -p test_field_dispatch.py -q
```

此前完整基线一轮：探索 **32** 项、原死亡事件／本地 draw 链 **9** 项、日周常／活动本地事件 **77** 项、街机 **14** 项、派遣 **14** 项通过，共 **146** 项。探索覆盖当前 21 卡带的唯一 DB、真实 gate／完整对白、多对象采集、搬物及真实 drop、任务调查、Hunt 接线、自然进度防重复、零目标死亡、未知已发送回执、伪怪物／伪计数拒绝、已结束未上报的续跑、独立目录补 End/Exit、坐标归一化和倒计时递减。新增多场 fixture 使用两种真实遭遇的独立子目录，验证第二场跨目录恢复先补原绝对进度、不开第一场旧局；跨日或公告板重新计时不重报旧击杀。

这些是离线假网络服务与真实设计表／源场景的执行和恢复测试；其中探索 battle integration mock 终局 worker 输出，以验证探索接线及不重复发送。原客户端 IL 宿主的 HP、RNG、逐回合重算及原战斗恢复由普通战斗模块的专门测试验证。没有用这些离线通过结果冒充真实账号的服务端成功验收。

另有独立、可重复的真实原 IL 宿主检查：

```powershell
.venv/Scripts/python.exe -X utf8 tools/validate_exploration_native.py --input local-validation/2026-11-17/shop-refine-routine/exploration-native/input.private.json --output local-validation/2026-11-17/shop-refine-routine/exploration-native/NEW-UNIQUE-DIRECTORY
```

本轮证据 `exploration-native/revalidated-native-20261117/summary.json`：pack1/deck206 原 IL 执行 **3** 回合，记录 **31** 个真实均匀本地 draw、**15** 条原死亡观察事件，按原批次规则得到 **6** 个红方死亡。新目录重新初始化后重放原 draw 及 typed responses，全部请求、事件链摘要和计算战果相同。该验证的 BattleStart 与 HP 观察明确是 **synthetic identity fixtures**，只证明原 IL 可执行和持久化可重放；游戏请求数 **0**，未冒充服务器的真实认可。
