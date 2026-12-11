# 当前客户端接口覆盖与接手记录

**最新本地入口（2026-11-16）**：[分功能游戏助手 WebUI](webui.md)，端口 **8771**。12 个功能入口、SVG 图标、可保存的收菜配置、步骤反馈／停止、当前库存／材料选择及全部 162 条接口表单；204 项 Python 测试、184 项离线 DOM 检查、12 项当前状态 HTTP 联调成功。没有新增资源变更，浏览器视觉验收未完成。机器报告见 [assistant-progress.json](assistant-progress.json)。以下保留此前阶段记录，历史测试数和实现状态以各报告日期／范围为准。战斗完成情况见 [独立计算后的真实竞技场验证](battle-engine-live-validation.md)，关系模块见 [好感度与约会](relationships.md)。

新增实现工作：[Python战斗引擎进度](battle-engine.md)。已落地随机数、精确数值、基础属性、装备词条与输入重建等计算模块；完整竞技场自动战斗执行层仍未完成，不能与149条接口绑定混为一谈。

Fiddler 操作约定（用户已纠正）：`isNetworkCaptureEnabled=false` **不能单独作为未开启捕获的证据**。以实际会话列表、新增请求和请求/响应正文为准；不要仅凭该字段要求用户重新开启捕获。2026-11-15 的客户端补测已实际看到新战斗、竞技场和预设请求，即使此前状态字段为 false。

最新交付：[真实验证报告](authorized-live.md)、[接口调用入口](implemented.md)。本轮授权消费后，Python 真实发送221次请求，尝试135条路径，129条至少一次业务码0。用户客户端补测138个HTTP请求，展开211组业务请求/响应全部解密、解析成功且业务码0；两类验证分开记录。结合本轮两类验证143条取得业务码0，5项奖励当前被拒绝，邮件本轮为空但此前已真实领取9封。

新增 ActiveMap、DeckSave、FieldObjectReward、PackJamEvent、QuestClear、QuestUpdate，当前 **149条捕获业务路径全部接入20个模块**，另有BatchRequest。合并492组离线回放、12批次158子项全部通过；542个当前协议消息wire匹配、56项回归通过。角色成长、潜能、招募、分解等前后状态已核对。完整自动战斗计算引擎仍未实现；战斗结算证据来自用户本轮真实操作，不重放旧战果。

此前抓包核对记录保留在 [capture-review.md](capture-review.md)：192 个原始窗口会话对应 142 条路径；随后新增邮件领取会话扩大为 208 个快照会话、281 组、143 条业务路径。捕获成功、模拟 HTTP 通过和 Python 联机成功继续分开记录。

本轮在原工作树继续工作，未重置、重新克隆、提交或推送。原有未提交修复与本地忽略文件保留。检查了工作区及父目录、backend/tools/docs 中的 AGENTS.md，未发现适用文件。原始交接和上阶段三份验证报告已完整阅读。

## 客户端与清单范围

2026-11-15（北京时间）重新核对安装文件：`globalgamemanagers` 的字节偏移 1852 为 `2.38.11`；Assembly-CSharp.dll SHA-256 为 `35D67A3F7C420D8975A49A84AB08B35FF055E91CCAEC20C797D9E5EB7C4AFE50`，与交接一致。环境记录在本机 `local-validation/2026-11-15/client-audit/environment.json`。

[client-inventory.json](client-inventory.json) 包含全部 681 个 Proto.Net HTTP 请求候选，而非已复现接口数：

| 分类 | 数量 | 证据边界 |
| --- | ---: | --- |
| production-send | 641 | 非 PacketTest 方法同时构造该请求并调用 NetworkManager.Send；尚需逐条追参数流和 UI 可达条件 |
| production-construction-unconfirmed-send | 2 | 仅确认构造：EquipFromMakingToBreak / EquipFromMakingToUpgrade |
| test-only | 3 | CookingResearch / FieldObjectRespawn / ItemStorageUpdate 仅见 PacketTest 构造 |
| schema-only | 35 | 仅有请求协议，没有找到实际构造调用，不推定可用或废弃 |

逐条记录请求/响应候选、字段编号与类型、重复属性、模块、构造类型/方法/token、setter、上层调用点/token/IL 偏移、覆盖状态、历史验证与缺口。未审计接口的参数业务含义、前置状态和调用顺序明确为待审计，不根据名字尝试发包。响应名推导只是候选；首批七条已检查实际响应回调。原有 23 条路径的实现状态和历史验证保留，不冒充本轮重新验证。

[protocol-types.json](protocol-types.json) 包含网络描述中的消息依赖、嵌套消息、字段及枚举。它是协议证据索引，不计实现覆盖率。

清单另列出 72 种具有客户端构造证据的 CS TCP/UDP 请求、静态 URL、设计表 CDN 两条路径和特殊 `/BatchRequest` 封装。TCP 的消息 ID、帧格式、会话和回连尚未逐条逆向，不能混作 HTTP 路径。静态 URL 区分公共设备配置、Loki 遥测、连通性检查、测试示例、外链和工具用途；配置返回的动态地址还需继续追踪。因此当前交付是完整候选清单及明确缺口，尚非全部客户端业务流程复现完成。

## 首批实际实现

[account_inventory_module.py](../../backend/account_inventory_module.py) 复用 APIClient，实现 ItemInfo、CharInfo、CostumeInfo、EquipInfo 的可调用查询和带失败中断的库存快照。`refresh()` 是独立顺序刷新；`refresh_client_subset()` 才复现 IntroUI 的库存子流程：

1. 有效 LoginUser 会话之后，在 BatchRequest 中按 ItemInfo → CostumeInfo → CharInfo 的相对顺序排队。客户端完整批次还穿插其他模块，本轮仅复现库存子集。
2. 批次各子项成功后，再请求 EquipInfo；对应客户端后续 IntroUI 回调。
3. 子项丢失或失败时不把部分结果当作完整快照，不继续装备阶段。

`api_client.py` 的批量响应类型由当前请求映射，支持新增库存查询，并继续按响应路径关联结果。服务端本次返回顺序与请求顺序不同，实际解析成功。普通和批量请求共用原有递增序号。批量包含状态变更请求时默认仅尝试一次，避免超时后自动重复操作。

另完成 EquipLock（明确 0/1 状态）、ItemLock（根据真实快照反转 keep_flag）、EquipBreak（校验所选库存，按客户端每批最多 100 件拆分）的构造。后续真实登录验证已为两个锁定接口补上可调用封装，均完成锁定、查询、恢复、再次查询。分解仍只做离线计划，没有联机执行方法，不推定奖励，也不自动修改本地库存。对已装备、锁定或保护物品的拒绝是 Python 的保守选择检查，尚不代表完整客户端 UI 可分解条件复现。EquipUpgrade 仅补入协议依赖，尚无业务封装，未计为实现。

逐条审计结果在 [reviewed-interfaces.json](reviewed-interfaces.json)，会合并到总清单。两个锁定接口已联机并恢复；分解未联机，无新的消费授权。

## 验证与资源边界

| 范围 | 本轮结果 |
| --- | --- |
| 原查询验证命令 `verify_interfaces.py --pack 3007` | 18 项报告检查通过；空邮箱/空野外对象不代表领取、交互或移动分支完成 |
| 四类库存单独查询 | 均业务码 0，成功解密并解析非空库存 |
| 库存批次 + 装备后续查询 | 三个子项和装备查询均业务码 0，解析成功 |
| 离线回归 | 55 项通过；另有 143 条路由/281 组抓包的模拟 HTTP 验证及 6 个批次验证 |
| 当前项目协议 | 530 个客户端消息（含依赖）线格式核对无差异；5 个历史声明明确排除 |
| MailOpen 真实附件 | 客户端 11027 领取 1 封，项目新会话使用原 claim_all_mail 实际领取余下 9 封，复查总数 0；新编排已用同一真实响应离线复核 |
| GachaBuy 免费成功分支 | 后续用户授权后，四个当前卡池各免费单抽一次均成功，奖励与免费计数 +1 均确认；券和钻石余额未减 |
| EquipLock / ItemLock | 新登录会话内均业务码 0，读回观察 0→1→0，恢复原值；物品数量未变 |
| EquipBreak | 仅离线验证，无联机成功声明 |

首次交付阶段未执行抽卡、扫荡、购买、强化、出售、删除、领奖或重新派遣；后续免费抽和领奖的授权与结果见下文。主动消费始终为券 0、体力 0、钻石 0。用户要求实际登录验证后，执行了装备锁定/恢复、物品锁定/恢复共四次无消耗变更，均读回确认恢复。没有声称后台自然恢复或游戏客户端并发操作下账号总余额完全不变。

2026-11-15 10:03（北京时间）已强制真实 `/LoginUser` 登录，HTTP 200、业务码 0，取得动态会话后再验证上述功能。首次组合验证出现跨模块客户端重新创建后的请求失败：每个 APIClient 原先分别从时间初始化 seq，可能回退到同一会话已发送序号以下。已改为以会话指纹在本机 SQLite 原子分配序号，使普通、批量、不同客户端实例及不同进程共用高水位。修复后重新登录并完整重跑，所有上述查询均通过。首次失败报告保留，未改写为通过。

本次真实登录与锁定验证报告在 `local-validation/2026-11-15/fresh-login-validation`，入口为 `summary.json`；`before-sequence-fix-*.json` 保留失败记录，`lock-roundtrip.private.json` 记录具体选中库存、请求、业务结果及恢复状态。此目录的脚本包含真实状态变更验证，不应当作离线测试重复运行。

用户随后授权继续全面验证并明确允许免费抽。本轮追加完成 46 条初始化信息查询封装及调用时序，35 条取得非空业务数据，11 条只验证了空分支。代码为 `backend/startup_module.py` 与审计白名单 `backend/startup_routes.json`；调用 `query(name)` 可单独查询，`refresh()` 按 IntroUI 相对顺序查询子集，并在 AchievementInfo 前确认 EquipInfo 成功。没有执行客户端回调中的其他领取、购买或写入操作。

追加实测还包括四个卡池免费抽、6 项派遣领奖、食堂累计领奖、日常/周常任务领奖。免费抽请求固定 buy_type=0，查询客户端表及服务器计数确认资格，不自动转券抽或钻石购买；抽前后券、金币、免费/付费钻石余额差均为 0。后续领奖均有实际奖励数据，派遣条目已移除，食堂领取时间前移；在免费验证完成至领奖完成期间，观察到金币 +112,620、免费钻石 +25、付费钻石 0。本轮仍没有券、钻石、体力消费或资产删除；免费次数四次已使用。

追加报告在 `local-validation/2026-11-15/startup-validation`：`startup-results.json`（43 条初始化查询及装备依赖）、`startup-selected-results.json`（继续追完委托后的 3 条查询）、`free-gacha/summary.json`、`rewards/summary.json`。消费/领奖验证脚本有本机执行账本保护，不能当作普通回归脚本重复运行。待客户端操作的具体清单见 [capture-next.md](capture-next.md)。

查询响应、解析后的账号数据和本轮执行账本只保存在忽略目录 `local-validation/2026-11-15/client-audit`。新查询报告为 `inventory-results.json`、`inventory-batch-results.json`；旧路径本轮报告为 `readonly-baseline.json`。原账本不覆写、不重新使用旧额度。Fiddler get_status 实际连接成功、已登录，捕获未开启；本轮查询通过现有直连 APIClient。

## 重复验证与继续推进

在项目根目录执行（不会消费资源）：

```powershell
& .\.venv\Scripts\python.exe -X utf8 -m unittest discover -s backend\tests -v
& .\.venv\Scripts\python.exe -X utf8 backend\verify_interfaces.py --pack 3007
& .\.venv\Scripts\python.exe -X utf8 backend\verify_inventory.py
& .\.venv\Scripts\python.exe -X utf8 backend\verify_inventory.py --client-subset
& .\.venv\Scripts\python.exe -X utf8 backend\verify_startup.py
```

后两条要求现有会话可用，失败时不盲目重试变更操作。协议生成脚本只输出候选文件，不自动覆盖 backend；后续客户端更新时重新提取与核对，不能沿用本次兼容结论。

下一批优先跟进 IntroUI.SetData 的其余登录数据批次及账号状态维护，再补角色装备实际穿脱/材料选择、任务奖励条件、地图状态与战斗入场/结算。每条按总清单保留状态：发现 → 请求/响应与业务逆向 → 可调用实现 → 离线验证 → 联机成功或条件缺失。购买、升级、分解、抽卡、扫荡等移除资产的动作始终先离线，实际执行前申请具体额度。

证据及工具入口见 [evidence-index.md](evidence-index.md) 和 [transport.md](transport.md)。
