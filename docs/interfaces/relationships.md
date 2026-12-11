# 好感度与约会模块：实现和验证

2026-11-15，当前已安装客户端 2.38.11。本文记录本轮实际实现与账号验证，不将接口绑定数、单元测试或静态源码推导当成联机成功。

## 使用入口

主程序 `backend/main.py` 已增加 **12：好感度与约会**。也可在项目根目录运行命令行：

```powershell
.venv\Scripts\python.exe -X utf8 backend/relationship_cli.py status
.venv\Scripts\python.exe -X utf8 backend/relationship_cli.py counsel <好感服装ID>
.venv\Scripts\python.exe -X utf8 backend/relationship_cli.py counsel <好感服装ID> --quick
.venv\Scripts\python.exe -X utf8 backend/relationship_cli.py gift <好感服装ID> --item <当前库存索引>:<数量>
.venv\Scripts\python.exe -X utf8 backend/relationship_cli.py story <好感服装ID> <特殊剧情ID>
.venv\Scripts\python.exe -X utf8 backend/relationship_cli.py dating <约会组ID> --episodes 1
.venv\Scripts\python.exe -X utf8 backend/relationship_cli.py buy 1 --price-index 0
.venv\Scripts\python.exe -X utf8 backend/relationship_cli.py friendship-daily --max-counsel 3 --include-stories
.venv\Scripts\python.exe -X utf8 backend/relationship_cli.py partner
```

以上 `<...>` 是用户选择的当前状态 ID，不能直接照抄尖括号执行。先用 `status` 查看持有服装、礼物库存、可咨询/约会/特殊剧情与阻塞原因。好感服装 ID、服装库存索引、约会章节组、约会消息组是不同概念。

- 默认无子命令时等同 `status`，只读。
- `dating` 默认最多新增一章，会读完该章后置聊天；`--episodes 0` 仅处理当前已完成章节的聊天/礼物。支持 `--step` 单步和 `--max-steps` 看门狗。
- `--choice 0/1` 用于实际双选项。单句回复按客户端规则发送 `select_text_id=0`；两个答案均有效时发送所选文本 ID。
- `buy` 的价格选项来自当前 `DatingDefaultTable`：选项 0 每次 50 装饰币（44），选项 1 每次 100 免费钻石（3），每日最多购买 3 次。只使用显式选项，余额不足不改用其他币种，也不自动购买。
- `friendship-daily` 只选当前未到上限且当日可咨询的服装，不自动送礼或购买；特殊剧情领取需要显式 `--include-stories`。
- `partner --claim` 仅处理实际符合资格的旧伙伴奖励，默认只列可领取项。
- 咨询、约会与购买命令刷新登录，获得当前堆叠 AP；普通 `status` 可用 `--refresh-login status` 补全钱包。登录前缓存备份保存在本机忽略证据目录；主菜单刷新后会同步更新现有客户端对象。
- 所有变更只发一次，并查询后状态。不确定结果或核对失败会停止实例；应检查证据和当前状态后再决定后续操作。网络只读查询最多重试 3 次，业务拒绝不重试。聊天复用 TLS 连接，传输适配器重试为 0。
- `RelationshipService` 是完整业务入口；已有 `DatingFlow(api,tables=...,user=...).run(group_id)` 和 `step()` 也委托此状态机。原 `messages()` / `clear_episode()` 为兼容保留的显式低层调用。

## 已实现范围和逆向证据

客户端程序集 SHA-256：`35d67a3f7c420d8975a49a84ab08b35ff055e91ccaec20c797d9e5eb7c4afe50`。

忽略目录 `local-validation/2026-11-15/relationships/` 中保存原始 `.cs`、可读别名 `.readable.cs`、`aliases.json` 和 `source-index.json`。工具 `tools/export_relationship_sources.py` 可重新导出指定类型或方法；`tools/inspect_relationship_source.py` 按 token 打印方法。用户输入、请求和响应均保存在忽略目录，不写入本公开文档。

| 机制 | 客户端方法 token / 表 | 实现与验证 |
| --- | --- | --- |
| 普通咨询与快速咨询 | `0600742E/742F/7430/7451/7453/7456`；FriendshipDefault/CounselingSession | 普通优先未读会话；快速咨询需要至少 5 条已读，固定 SelectIndex=1；非快速咨询默认正确索引 0；按当前回复和后查历史核对。普通已联机成功，快速分支仅单元测试，账号资格不足。 |
| 每日限制与 AP | `0600744D/744E`、`0601AAA4/1AAB5`；GameDefault.dailyResetTime | 使用服务器毫秒时间；UTC+9 后减表中日重置时间再比较日期。免费 AP 先扣，后扣堆叠 AP。绝对满级普通咨询允许免费重看。 |
| 等级上限 | `06007440/7444/7445`、`060030C7`；CostumeNode | 持有服装/觉醒/全潜能对应 10/15/20 级。核对节点 ID 集合，未知或缺表直接失败。当前真实服装状态和测试均可解析。 |
| 送礼 | `06007431/7432`、`0600F862/F86A/F896/F85E`；FriendshipGift/Level | 当前库存、保护、过期、数量、偏好/通用礼物和等级上限检查；不选择到达上限后的多余礼物。通用 giftType=1 使用 favorExp=150。库存实际下降和经验后状态已联机核对。 |
| 特殊剧情 | `06007435/7436`、`0600F929/F931`；FriendshipSpecialEpisode | 检查服装、好感等级、已领取列表；使用原客户端跳过播放后的清理路径，不模拟动画。结算与持久化已联机成功。 |
| 约会状态推进 | `0600317A`、`06007058`、`0600CFB2/CFB7/CFF0`；DatingEpisode/Message | 前置聊天→章节结算→后置聊天→下一章，首次认识免费，普通/番外章节、终章、次数不足、新服装仅免费 AP 等规则。实际完成普通 1 章和番外 3 章。 |
| 消息/选项 | `06007054/7077`、`0600D033/D035/D018` | 请求 group_id 为消息组，不是人物约会组。任一答案 ID 为 0 时 SelectTextId=0；两个答案都有效时发送文本 ID。每条消息后查位置，双选项再核对 choice_info。真实表当前无双有效答案，双选项仅合成状态测试。 |
| 消息礼物 | `06007055/7079`、`0600CFB2/CFB8` | 已读且未领才领取；当前礼物阻塞继续聊天。按章节中前后消息组的顺序追踪资格，不依赖消息组 ID 的数值大小。实际领取 125/12 后查持久化成功。 |
| 购买约会 AP | `06007069`、`0600D044/D045/D048`；DatingDefault | 当前钱包、表价格、每日上限；支付 ItemDBInfo 与原构造一致。购买 3 次和后续全部消耗均经新登录钱包核对。 |
| 旧伙伴奖励 | `060192EC/192EE`、`06002FBB`、`0600B43E/B43F/B443/B436`、`06003570`；LikabilityPartner/SolidarityLevel/GameDefault | 主角色 ID/10 查表；阶段下一档；故事需伙伴 point 达 PartnerLikabilityMax=1000、未领、双方持有。客户端 UI 标为 Obsolete。代码与离线资格测试已接入，当前无伙伴数据/可领项，不能声称联机成功。 |

## 接口覆盖

当前客户端清单中，含旧伙伴在内共 13 条相关路由，已全部绑定与编排。原抓包路由保持 149 条；本轮新增的 6 条先作为 **源码逆向路由** 单独存于 `backend/relationship_routes.json`，不修改原抓包数量来虚增覆盖。合并可调用路由总数为 155。

| 接口 | 本轮真实结果 |
| --- | --- |
| FriendshipInfo / DatingInfo / FriendshipSpecialEpisodeInfo / CharPartnerInfo | 当前状态查询均业务 0；伙伴为空是账号状态。 |
| FriendshipCounseling | 业务 0，普通咨询 1 次，后查历史、等级/经验与 AP。 |
| FriendshipGift | 业务 0，送礼 1 份，后查库存和等级/经验。 |
| FriendshipSpecialEpisodeClear | 业务 0，1 条，后查已清列表。 |
| DatingMessageUpdate | 102 条成功且后查一致。初次有 1 条因单句错误传文本 ID 返回业务 5；已根据 D035 修复，未改变的进度由后查确认。另 1 条 TLS 失败，后查确认未前进，随后从当前状态恢复。 |
| DatingEpisodeClear | 4 次成功且持久化：9/2，以及 1/11、1/12、1/13。 |
| DatingMessageReward | 125/12 领取成功，后查 reward_info。 |
| DatingApBuy | 一次购买 3 次成功，支付 150 装饰币，后查购买次数及再次登录钱包。 |
| CharPartnerReward / CharPartnerStoryReward | 代码/协议/离线条件测试完成，缺账号资格，无真实发送。 |

## 实际验证分层

1. **单元与回归**：149 项通过，机器记录见 `relationships-progress.json`；覆盖原有模块和新状态机、协议构造、失败不重试、钱包、额度、礼物、断点、选项与伙伴资格。这些使用合成输入，不能代替服务端成功。
2. **协议差分**：与当前客户端完整 descriptor 对照 13 路由及传递依赖，46 消息、179 字段编号/类型/重复性一致。
3. **当前表与源码规则探针**：184 章节、5,292 消息、352 消息组，11,288 个状态/配置探针通过。包含每条前置聊天末尾 meeting 事件与全部当前消息类型检查。它们不是调用原客户端 IL 的差分。本轮新增原始 IL 差分计数为 0。
4. **真实完整流程**：咨询、礼物、特殊剧情、普通约会一章、连续三章番外、购买与消息礼物均实际联机完成；14 项独立离线账本核验通过，包括重新计算经验、礼物库存、章节推进/聊天读完和新登录钱包变化。

只读核验工具（不联网、不重放消费）：

```powershell
.venv\Scripts\python.exe -X utf8 -m unittest discover -s backend/tests -v
.venv\Scripts\python.exe -X utf8 tools/verify_relationships.py
```

## 本轮账号变化与证据

- 好感服装 1002：2 级 30 经验 → 咨询后 4 级 10 经验 → 送礼后 6 级 20 经验；咨询获得 100，礼物获得 150。独立按 FriendshipLevelTable 逐级计算一致。
- 免费咨询 AP 1→0；7007 礼物数量 20→19；7008 保持 1。
- 501/1 特殊剧情领取，获得 80 免费钻石。
- 约会 9 组：第 1 章→第 2 章，最终消息 903/10；1 组：第 10 章→第 13 章，最终消息 125/17；均后置聊天读完。
- 免费约会 AP 1→0；购买的堆叠 AP 0→3→0；当日购买计数 0→3。当前当天已无法再买次数，普通自动约会会明确停止。
- 装饰币 8,560→8,610：购买扣 150，消息礼物加 200，净 +50。免费钻石 170,752→171,032，净 +280；没有钻石消费。消息礼物另得 1000012×1，终章另得 type25/id124×1。
- 成功变更共 111 次（含 102 条消息）；没有自动重发失败的变更。该记录不是后续消费授权模板，不要重新执行本轮参数当作“再次验证”。

私有原始证据根目录：`local-validation/2026-11-15/relationships/live/`。

| 目录 | 用途 |
| --- | --- |
| `20261115-153759-577041` | 初始完整状态 |
| `20261115-153858-517177` | 咨询成功 |
| `20261115-154049-769576` | 送礼成功 |
| `20261115-154211-826659` | 特殊剧情成功 |
| `20261115-154316-989928` | 业务 5 拒绝及后状态，保留失败证据 |
| `20261115-154436-939639` | 修正后成功一条、下一条 TLS 失败及后查 |
| `20261115-154813-677678` | 断点恢复，普通约会完整一章成功 |
| `20261115-155006-915727` | 一次购买 3 次成功 |
| `20261115-155132-939109` | 三章番外及消息礼物成功 |
| `20261115-155506-430374` | 最终完整状态与新登录钱包 |

每个目录有发前 ledger、请求 protobuf、响应 protobuf 与结果摘要。后续代码增加每项已核对变更的独立持久化收据；本轮既有成功结果还可从逐次查询与最终 result 复核。登录原始响应和缓存备份只留在忽略目录，不输出或提交凭据。

## 验证边界

两个模块的当前业务入口已可用，不能写成“所有账号条件和所有分支均联机验证”。尚无真实资格验证的分支为：快速咨询、绝对满级免费重看、首次认识、新服装仅免费次数、真实双选项、钻石支付、旧伙伴两项奖励。相应规则已编码并有离线测试，未满足资格时不会伪造成功或试探性消费。未模拟动画播放、UI 排版和回看，它们不影响本次纯 Python 结算路径。
