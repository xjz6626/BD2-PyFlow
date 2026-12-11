# 日周常缺项源码核对与实现边界

> 首轮阶段记录：文中“仅结算已达标探索”“未实现主属性切换”等描述属于当时实现边界；后续新增能力、当前入口与验证见 [TODO 后续完成记录](interfaces/todo-completion-2026-11-17.md)。

核对日期：2026-11-17。此文记录本轮已实现的后端机制、证据位置和仍需完成的事项，不把接口存在等同于玩法已经完整实现。

## 权威来源

- 已安装客户端版本：2.38.11。
- 程序集：`E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll`。
- 程序集 SHA-256：`35D67A3F7C420D8975A49A84AB08B35FF055E91CCAEC20C797D9E5EB7C4AFE50`。
- 导出的源码：`local-validation/2026-11-17/shop-refine-routine/source/`。
- 协议候选清单：`docs/interfaces/client-inventory.json`；实际注册路由由根任务统一管理。
- 当前设计表通过 `NameCatalog.tables` 读取；任务选择以本次服务器 `MissionInfo` 返回为准。

## 本轮后端

实现文件：`backend/assistant_routine_tasks.py`。

| 动作 | 实际行为 | 完成依据 |
| --- | --- | --- |
| `daily_arcade_menu` | 真正查询街机菜单，然后上报一次本地浏览动作 | 当前日周任务条件 37 的服务端绝对进度后查 |
| `daily_room_visit` | 从本次服务器推荐中排除自己，真正加载他人小屋，然后上报一次拜访 | 目标 owner 与小屋 ID 确认，当前日周任务条件 312 的服务端进度后查 |
| `daily_room_like` | 选择本月尚未点过的真实推荐小屋，按任务剩余次数逐个增加人气 | 原回执日期／累计人气与房间后查一致，条件 36 的服务端进度增加 |
| `daily_explore` | 只结算服务器已返回、已经达标的已接探索阶段；不接自己不能完成的新任务 | 普通 `QuestClear` 回执以及 `TodayQuestInfo` 清除记录或下一阶段 |

前三项能自动推进当前日周任务。第四项只实现真实已达标阶段的结算，尚未实现从接取到完成的完整每周探索流程。

模块返回 `incomplete` 表示仍有目标没有达标；这不等于用户停止。只有真实用户停止才返回 `partial: true`，避免一个暂不能完成的探索或没有新点赞目标的任务阻止日常末尾领奖。没有实际执行动作时返回 `skipped: true`。任务奖励仍交给日常末尾现有 `daily`／`weekly` 等流程领取；探索 `QuestClear` 本身可能同时发放阶段奖励，这是原协议的结算行为。

## 街机菜单浏览：条件 37

- `MiniGameHubUI.Init`：`0x060119FD`。
- 菜单初始化后明确调用 `MissionHelper.Update(McArcadeMenuVisit, 1, 0)`。
- 任务 helper：`0x06007A0A`、`0x06007A0B`。
- 网络 builder：`0x060079EF`。

`MissionUpdateInfo.value` 是“原服务端值 + 1”的绝对值，不是增量 1。实现只给当前服务器已返回、未领取、未达标、条件精确匹配的任务加一次；如果加载动作后服务器已经自然增加，避免再次上报。跨日／跨周重置则停止核对。没有开放任意任务 ID／任意目标值的通用上报入口。

源码 helper 会同时考虑普通与当前活动任务；本轮模块的本地上报范围明确限制为 `MissionInfo` 的日周任务（`group_type` 0、1）。`EventMissionInfo` 同条件活动／通行证任务仍需在接入有效日程、开放日、通行证阶段等 gate 后扩展，不能宣称已经一并闭环。

## 他人小屋：条件 312 和 36

### 拜访

`MyRoomUI` 他人小屋加载成功回调 `0x0601209A` 最后明确调用 `MissionHelper.Update(McMyRoomVisitAnotherUser, 1, 0)`。因此仅请求小屋资料并不等于可以假定服务端自动累计拜访。

实现使用 `MyRoomSearchRecommend(type=1/0)` 返回的当前推荐，不使用抓包固定玩家 ID；排除自己与重复目标，再用 `MyRoomUserInfo(target_owner_index, all=True)` 确认 owner 和有效小屋。只有实际加载成功才按上述客户端规则上报一次。

### 增加人气

- `MyRoomLike` builder：`0x06007AA7`；回调 `0x06007AA8`。
- 目标房间本地状态更新：`0x06007B2D`。
- UI 资格判断：`0x0601203F`。
- 月界比较：`0x0601877C`—`0x0601877F`。

同一个目标小屋是**每月**可以增加一次人气，不是每天一次。`my_room_like_date` 为当前玩家对该目标最近一次增加人气的时间；时间单位是 Unix 毫秒。源码月界表达式等价于当前 UTC 月初。

周任务需要增加 3 次人气时，选择本月尚未点过的不同推荐目标，最多执行当前任务所差次数，并设置独立的有界上限。`MyRoomLike` 自身由服务端计任务，不额外发送 `MissionUpdate(36)`，避免重复计数。`MyLikeInfo` 是资料名片点赞信息，不是小屋月度点赞 gate，未混用。

## 女神像：条件 344 的纠正

- `Field.SquareStatueObject.InteractionFieldObject`：`0x060187E5`。
- 其调用的正常请求 builder：`0x06007FEA` → `SquareReward`。
- 请求成功回调：`0x06007FEB`，设置奖励已不可领、广播刷新事件并播放奖励动画。
- 枚举真实名称为 `McSquareReward = 344`，不是另一个虚构的 `McSquareStatuePrayer`。

对程序集所有 `ldc.i4 = 343/344` 的扫描，没有发现这些任务条件的客户端 `MissionHelper` 上报。结果保存在 `source/mission343-344-constant-callers.txt`；命中是其他 UI 本地化 ID 与生成的协议解析常量。

所以现有 `SquareReward` 是正常许愿交互的请求，不应继续把它说成“只领奖，与许愿无关”；也不应新造 `MissionUpdate(344)` 或反复请求来补满 3 次。成功后查询 `MissionInfo` 才能证明当前账号真实任务进度。跨日目标按真实日期累计。

## 每周探索：已证实的部分与待办

- 告示板：`QuestBoardUI`，类型 token `0x02002FC7`。
- 告示板条目：`QuestBoardLoopScrollItem`，类型 token `0x02002FBC`。
- 接取请求：`0x06007C72`—`0x06007C74`。
- 当前探索：`TodayQuestInfo`，`0x06007C77`—`0x06007C79`。
- 当前卡带已达标战斗任务结算：`0x06007C67`。
- 主线快速剧情：`QuicklyQuestUI` 与 `0x06007D10`。

`TodayQuestTable` 当前 397 行都是 `type=2`，具有真实阶段链。例子：

`100001` 手动对话 → `100002` 收集 2 个目标 → `100003` 收集 1 个目标 → `100004` 手动对话。

`QuestClear(is_quick_play=True)` 的已确认调用方是主线快速剧情；`QuicklyQuestUI` 明确选取 Main 类型的当前卡带任务，不能当成探索通用扫荡。`TodayQuestInfo.today_end_time` 源码用 `TimeSpan.FromSeconds` 转换，是剩余秒数，不是绝对毫秒时间戳。

本轮不发送虚构的 `QuestUpdate` 进度，也不先接取无法推进的新任务。只对本次服务端已接任务、设计表已知、真实 `value >= conditionCount`、卡带 ID 一致且未结算的阶段发送普通 `QuestClear`，并检查其真实回执及后续状态。未达标任务保留为待办，后续领奖继续。

完整自动探索仍需继续实现真实接取、对话链选择、当前卡带／地图切换、对象收集与相应战斗流程。这个待办不能用主线 quickplay 或直接设置目标值代替。

## 真正玩街机：条件 343 仍待实现

`McMiniGamePlay = 343` 与菜单浏览 37 是两个条件，活动转盘／拼图也不能替代。

`MiniGameHubUI.ClickPlayMiniGame`（`0x06011A08`）进入通用小游戏分发（`0x06001FF5`），根据 `PackEventMiniGameTable.eventClearType` 选择独立玩法。当前设计表具有 `minigameHubBanner` 的条目为 5／6／7／8／9／12／13，分别走 Survival、温泉连连看、Defense、Action、Rhythm、Hopscotch、MansionRunaway 等实现。

`MiniGameFieldStart`／`MiniGameFieldEnd(is_force_end)` 对应地图小游戏（1—4），不能因为有强退参数就视为当前街机任务的通用方案。真正街机各有独立的 Start／End，例如：

- Survival：`0x060196EA`／`0x060196EE`。结束参数包含实际生存时间、击杀、金币、经验与技能。
- 温泉连连看：`0x060196DA`／`0x060196DB`。结束参数包含游戏 ID、实际分数、回合与棋盘状态。
- Hopscotch：`0x060196AA`／`0x060196AB`。结束参数包含实际圈地面积与时间。

本轮没有伪造这些结果，也没有声称“开始后立即强退”一定计入 343。后续应从当前 hub 返回的真实日程确认玩法，完成对应合法开始／主动放弃或真实游玩流程，再通过 `MissionInfo` 验证计数与服务端结束状态。现阶段在待办中明确显示未自动完成。

## 中断恢复与离线验收

每次原子变更前保存 `routine-action.private.json`，包含账号／数据版本／owner、原请求摘要、当前前查以及 `action_start`／`ledger_start`。日常组合步骤同步更新其 `operation_start`。

`reconcile_routine(service, case)` 仅核对原单发的成功回执与当前状态；不会重发浏览上报、拜访、人气或探索结算。账号／版本缺失或不一致、原响应未知、当前周期改变、绝对进度不达标、原子边界漂移，均保留锁。纯查询未开始的步骤也先校验原账号和版本。

`resolve_routine_step(...)` 独立读取原 proof 和新恢复目录的 protobuf，重放只读核对，拒绝额外变更、错误后查参数、伪造完成状态和原账本 hash 变动。仍有任务未完成或尚未开始时保留可续跑的 `partial` 步骤；进度全部达标才标记步骤完成。已核对的动作按新服务器状态不会重复执行。

离线测试文件：`backend/tests/test_routine_tasks.py`。

```powershell
.venv/Scripts/python.exe -X utf8 -m unittest discover -s backend/tests -p test_routine_tasks.py -v
```

本轮该文件共 41 项测试通过，覆盖真实动作先于上报、绝对值 +1、防重复、月度人气限制、推荐目标、周期变化、真实探索阶段、单发恢复、身份／原子边界、独立 proof 验证，以及完成／未完成／未开始三类恢复结果通过 `validate_daily_resume`。测试全部使用离线假服务，不登录，不访问真实账号，不兑换、不洗词条、不消耗游戏资源。
