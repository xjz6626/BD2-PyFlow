# 最新交付：2026-11-16 业务流程重做

当前入口为 `http://127.0.0.1:8772`，默认启动器已改为8772；旧8771为旧后端。右上角显式登录、会话复用、直接执行及实际奖励弹窗、实时详细日志、每日清单、四副本标签、加成与属性石库存、装备分类与按服装入口均已落地。seed15531已真实结算，VP+16。241项Python、208项离线DOM及最终11页46查询通过；视觉验收仍未完成。完整证据、机制边界、日常实测与当前限制见 [本轮详细报告](webui-rework-2026-11-16.md)。

**下方保留较早阶段记录；其中8771、预览流程和“没有资源变更”等说明仅属于相应历史阶段。**

---

# 本地 WebUI、名称映射与现存抓包补齐

## 2026-11-16：游戏原图头像与物品图标

角色／服装、装备、材料与钱包已显示本机客户端原图。接入位置包括账号钱包、角色与库存、角色养成、装备工坊、材料选择、选中角色／服装／装备／抽卡券的预览、好感／约会卡片、配方费用、接口命名结果及名称字典。角色优先显示当前服装头像，持有服装的 `design_id` 优先于默认设计；库存索引不用于拼接图片路径。图片固定尺寸、延迟加载，找不到对应原图或加载失败时保留名称和占位。

图标来自已安装客户端 2.38.11 的 Addressables 本地缓存，未联网下载，也未操作游戏账号。`tools/extract_ui_icons.py` 解析当前资源 catalog 的 AssetBundleRequestOptions，以实际 `m_BundleName/m_Hash` 找缓存；用游戏文件头中确认的 Unity **2022.3.62f2** 读取资产。角色头像多数为 Texture2D，装备／资源多数为 Sprite + SpriteAtlas；使用 atlas 实际裁切／旋转和 alpha，不把整张图集当单个图标。

主要映射关系：`CharTable.defaultCostumeId → CostumeTable.connectedCostumeDesignId → CostumeDesignTable.faceIconName`；皮肤使用 `CostumeDesignTable.id`；装备／材料／料理等使用各自表的 `iconSpriteName`；货币使用 `CurrencyTable.iconSpriteNameLarge/Small`。货币按 type 而不是通用 item_id=0 选图，各命名空间独立。

本轮导出 **2,272 个图像资源、2,257 个不同文件、8,056 条配置 ID 映射**，提取失败 0。现有账号快照角色 **91/91**、服装 **185/185**、装备 **1,375/1,375** 有对应图像；普通道具 **500/907**。未覆盖的 407 条为内容票券 60、大厅装饰 101、称号 126、小屋家具 63、名片道具 57，使用明确占位，未猜测替图。金币、钻石、催化剂、竞技场券／奖章、狩猎饭及当前快照里的普通材料均有原图。咨询／约会次数等在当前 CurrencyTable 无对应图像的项目也使用占位。

图片和 manifest 在忽略目录 `backend/static/game-icons/`，仅本机使用，不纳入源码分发。现有 8771 服务已能提供这些静态文件；兼容缓存旧 HTML 的 Flask 进程，前端补载图标脚本与样式，**刷新页面即可生效，不需重启服务**。原竞技场待核对状态保持不变。

重建与复核：

```powershell
.venv\Scripts\python.exe -m pip install -r tools/requirements-icons.txt
.venv\Scripts\python.exe -X utf8 tools/extract_ui_icons.py
.venv\Scripts\python.exe -X utf8 tools/verify_ui_icons.py --url http://127.0.0.1:8771
node tools/test_webui_dom.cjs
```

本轮 **206 项 Python 测试、196 项离线 DOM 检查通过**；真实本地 HTTP 验证 **2,257 个不同图片文件均返回 200、正确 WebP MIME、内容哈希一致且可解码**，另验证脚本、CSS、manifest 与旧模板补载。图片联系表已人工检查方向、透明度和裁切。浏览器视觉验收未完成：Computer Use 因无法核实 Chrome 当前 URL 被工具停止，未通过其他驱动绕过。证据为 `local-validation/2026-11-16/ui-icons/`；DOM 报告仍由现有工具写在 `webui/delivery/dom-validation.private.json`。本轮游戏请求 0、资源变更 0，不把本地 HTTP 静态请求计作游戏联机验证。

## 2026-11-16：分功能助手新版（当前入口）

启动 `./start-webui.ps1`，或运行 `.venv\Scripts\python.exe -X utf8 backend/webui.py --port 8771`，打开 `http://127.0.0.1:8771`。本轮启动器 PID 9600，实际监听进程 PID 20108，服务只监听本机。以下 2026-11-15 的 8767 地址是历史交付入口，不是新版后端。

本轮参考 `moonheart/mementomori-helper` 的导航、首页资源卡、功能分组、任务配置和统一执行反馈。参考快照 commit 为 `e98fca5ad7fd678c2455b89f339628eae3289f15`，实际阅读了现代 `web/src` 的 MainLayout、Sidebar、DashboardPage、AutomationPage 等；根 LICENSE 是 LGPL 2.1。BD2 的 HTML、CSS、JavaScript、SVG 图标及适配器独立编写，没有复制其源码或美术资源。继续使用 Flask 与本机静态文件，运行不需要 Node 构建和外部 CDN。

| 功能入口 | 常用网页操作 | 明确边界 |
| --- | --- | --- |
| 自动收菜 | 勾选邮件、派遣、餐厅、每日每周、活动、通行证、签到、讨伐、基础免费单抽；保存选择；一次预览后按顺序执行；步骤进度与停止 | 手动启动的一次有界任务，不是后台定时调度；打开页面不执行，失败停止，不重试变更 |
| 抽卡 | 当前实际卡池名、兑换点、结束时间、免费资格；明确选券种后单抽／十连；基础免费单抽汇总 | 券不足不切换券种或钻石；活动额外免费次数尚未逆向，不计入“基础免费” |
| 角色养成 | 当前角色升级、明确选择库存材料及数量、选择所属服装与潜能节点、显示节点费用与前置条件 | 觉醒及服装突破只有进度查询，未添加变更接口；潜能不等于突破 |
| 装备工坊 | 命名库存筛选／分页／多选、锁定、强化、连续炼制、分解、升级后分解、五个位置穿戴；制作与炼金配方 | 分解重新检查装备中／锁定／保护；炼金制作按实际配方选未保护材料，遇未支持支付类型明确失败；预设等仍为接口表单 |
| 派遣 | 当前进度、到期领取、选择实际持有派遣天赋角色和设计表任务重新派遣 | 进行中／未领取任务不能重开；解锁与天赋资格仍由当前服务器校验 |
| 狩猎与副本 | 51 个当前设计表难度条目，分狩猎／金币／经验／属性石，选择次数、显示狩猎饭费用 | 使用 HuntDispatch 扫荡；设计表存在不表示账号已解锁，不买饭，不冒充普通战斗引擎 |
| 任务与奖励 | 每日每周进度与阶段奖励；当前通行证经验／领取；当前活动任务组领取；登录奖励 | 活动组合由当前 EventMissionInfo 取得，不按数字区间猜活动；其他交换和奖励在本模块接口表单 |
| 竞技场 | 当前战队／战绩／账号状态；使用现有 Python provider 执行一场，券倍率固定 1 | 仅已支持的普通竞技场机制；未知机制停止，保留待核对战斗；没有手填胜负／死亡列表入口 |
| 好感与约会 | 保留咨询、礼物、特殊剧情、约会消息与一章推进、购买次数、旧伙伴奖励 | 当前次数与资格驱动；不会自动买次数或替换礼物 |
| 公会与讨伐／生活与收藏／账号与系统 | 当前信息的结构化展示，公会／魔兽／恶魔城／钓鱼／小屋／图鉴／小游戏／公告等全部已有绑定的表单入口 | 这些分组不是每种玩法的完整自动化；需当前事件、战队或其他参数时明确填写 |

所有 **162 条**绑定在 12 个功能页的“全部已实现接口”及全局接口工具中均可找到，中文接口标题齐全。普通嵌套消息和列表使用结构化表单；ItemDBInfo 支付可从已查询库存选择；超出描述展开深度的复杂对象保留高级 JSON 输入。额外复用已有 DispatchReward、EquipLock、ItemLock，并为已有 EquipUpgrade 协议补入带当前库存和后查的网页工作流；不混入 162 条捕获／源码绑定的计数。

名称字典新增 **卡池组**与**通行证**，共 **34 个命名空间、38,353 行、30,097 行名称解析成功**。GachaGroupTable.gachaNameTextId → NameTextTable 显示实际卡池标题；GachaTable 仍独立表示“抽 1 次”等商品按钮，二者不混用。PassTable.passNameTextId → NameTextTable。新增 517 行均解析，历史未解析 8,256 行数量未变。

变更前检查、一次性预览、单线程串行、单次发送、原始证据及不确定结果锁定继续保留。新适配器写入独立工作流已后查回执；回执持久化失败保持 pending 并停止。任务停止只在步骤间生效，不能中途取消发出的结算。变更后功能快照标为旧数据，需刷新；预览、元信息和页面轮询不向游戏发包。完整钱包仍需显式刷新登录读取，当前状态查询不会把旧钱包标成实时。

### 本轮验证及修复

| 层次 | 2026-11-16 实际结果 |
| --- | --- |
| Python 单元／回归 | **204 项通过**，含新增 33 项适配器／HTTP 状态机检查；没有将旧战斗差分或旧消费计入 |
| 离线前端 DOM | **184 项通过**：12 功能页、162 接口表单及 10 项交互／无误发送检查；使用当前脱敏 HTTP 快照与 jsdom，无游戏发送；不是浏览器视觉验收 |
| 最终 WebUI → 真实服务器查询 | **12 项任务全成功**：当前账号 10 查询及 11 组功能查询，共 **41 个业务只读请求**。角色／服装／装备／卡池／派遣／狩猎／任务／竞技场／公会／生活／公告均有当前响应 |
| 本轮新增资源变更 | **0**；没有为 UI 验收执行抽卡、领奖、养成、制作、约会或战斗 |
| 浏览器视觉／点击验收 | **未完成**：浏览器 host 不可用；Computer Use 因无法核实 Chrome 当前 URL 停止，没有改用其他浏览器驱动绕过 |

联调发现并修复了两个真实问题：潜能 `conditionNodeId` 是 repeated，现以列表导出并校验所有前置节点；MyRoomUserInfo 不能以 target_owner_index=0 查询，现从当前登录会话读取自己的 owner index。两项均加入回归，最终养成及生活页均真实成功。另外离线 DOM 检查修复了未强化装备等级被显示为 undefined 的问题。

原始失败与修复后成功证据均在忽略目录 `local-validation/2026-11-16/webui/`。最终 HTTP／DOM 报告在 `delivery/`，Python 测试在当日 `unit-final.private.log`。测试用 jsdom 26.1.0 只安装于当日忽略目录，不是运行依赖。首次 8768、第二次 8770 是开发过程服务；停止并重启已核对空闲测试服务的命令被自动审批以 `blocked by policy` 拒绝，未重试终止，最终另启 **8771**。

可复核：

```powershell
.venv\Scripts\python.exe -X utf8 -m unittest discover -s backend/tests -v
node --check backend/static/app.js
node --check backend/static/assistant.js
node tools/test_webui_dom.cjs
.venv\Scripts\python.exe -X utf8 tools/verify_assistant.py --url http://127.0.0.1:8771
```

最后一条默认仅本地 HTTP 元信息和离线预览；加 `--live --reuse-session` 才查询当前游戏状态，不消费；不加 reuse 时会显式刷新登录一次。机器报告见 [assistant-progress.json](assistant-progress.json)。下文是此前 2026-11-15 的原始阶段记录，保留历史数值与边界。

---

2026-11-15，当前客户端 2.38.11。本页区分当前抓包、旧 SAZ 兼容验证、Python 联机查询与完整业务工作流，不用一个总接口数替代业务完成度。

## 使用

项目根目录运行：

```powershell
.venv\Scripts\python.exe -X utf8 backend/webui.py --port 8767
```

也可运行 `./start-webui.ps1`，默认同为 8767。打开 `http://127.0.0.1:8767`。已有本轮启动的服务时直接打开即可，不要重复启动同一端口。依赖 Flask 3.1.2、Werkzeug 3.1.3 已在当前虚拟环境安装，版本也已列在现有 requirements 中。

页面有账号概览、角色与库存、好感度与约会、接口工具、名称字典和操作记录。无需 Node 构建步骤。

- 打开页面、搜索名称、查看协议、预览请求均不向游戏发包。
- “查询当前状态”读取已有会话；缺失或过期时沿用现有登录刷新规则。“刷新登录与钱包”显式重新登录，可能使原游戏客户端会话失效。
- 好感度按名称选对象，可普通／快速咨询、从当前库存选礼物和数量、完成已解锁特殊剧情。约会从当前聊天／章节继续，默认至多新增一章，包含后置聊天与可领消息礼物。可选表中支付方式购买次数；今日额度为 0 时按钮禁用。旧伙伴仅显示当前符合条件的领取项。
- 底层接口工具有类型化字段、嵌套 JSON、来源说明及返回结果。`seq` 由共享传输层分配；64 位库存索引保留字符串，超过 JavaScript 安全整数范围的值也不转浮点数。
- 登录凭据不在网页输入或返回；原始登录和请求／响应仅保存到本机忽略目录。原始战斗结算及关系变更低层路由引导到已有状态机，网页不能手填战果。
- 每次执行使用一次性预览凭证；单工作线程串行处理。变更仅发送一次，业务状态机做后查。底层变更只声明“服务端业务成功”，不冒充完整业务验证；不确定结果会锁住本进程后续变更。
- 仅绑定回环地址，并检查 Host、Origin、跨站请求和 CSRF；不应作为公网服务部署。

## 信息来自哪里

账号持有数据由 `CharInfo`、`CostumeInfo`、`EquipInfo`、`ItemInfo` 返回；进度分别来自 `FriendshipInfo`、`DatingInfo`、`FriendshipSpecialEpisodeInfo`、`CharPartnerInfo`。`GachaInfo` 返回当前卡池，`PackInfo`／`PackPreviewInfo` 返回卡带进度／预览。完整钱包读取 `LoginUserResponse.user_info`，不凭空构造一个 `UserInfo` 接口。

这些响应的配置 ID 和库存索引本身不是本地化名称。`game_catalog.py` 将它们关联到当前客户端设计库及其真实 protobuf 描述：

| 实体 | 明确的来源关系 |
| --- | --- |
| 角色形态 | CharDBInfo.id → CharTable.charNameTextId → NameTextTable |
| 独立角色 | CharTable.uniqueCharId；与角色形态 ID 区分，进化行名称冲突时明确失败解析 |
| 服装 | CostumeDBInfo.id → CostumeTable.costumeNameTextId；useUniqueCharId 补角色名 |
| 装备 | EquipDBInfo.base_info.id → EquipmentTable.itemNameTextId |
| 道具 | ItemDBInfo.type + item_id → 对应资源／料理／收藏／任务／家具／称号等表，不全局猜测 id |
| 好感／约会 | FriendshipCostumeTable／DatingCostumeTable 显式关联服装；约会组不当作消息组 |
| 任务／成就／卡池／称号 | 对应字段 → **common** LocalTextTable；不合并各卡带的重号 LocalText |
| 约会章节 | (groupId,id) → DatingTextTable；组合键不丢 group |
| 炼金／制作配方 | AlchemyTable.resultItemType + resultItemId，或 EquipmentMakingTable.itemNameLocalTextId |

`MaintenanceInfo` 从 `mt.bd2.pmang.cloud` 获取当前版本／资源信息；已有 `get_catalog.py` 使用返回的资源版本下载 Addressables catalog。名称字典使用本机已解密的**当前设计表快照**，不把历史账号响应当作新账号状态。游戏升级后需要重新提取设计表与描述文件。

例如角色形态 ID **10** 为“拉德尔”，独立角色 ID **10** 为“席比雅”；服装／好感 ID **1002** 显示“席比雅 · 剑后”。type8/id7007 是“特调饮料”，不是库存索引 7007。每个字典结果保留源表、源字段、文本表、文本 ID、语言与是否解析成功。

32 个命名空间共 37,836 条 ID 记录，29,580 条有可解析名称。剩余 8,256 条均明确未解析：随机箱 8,015、票券 176、外观 54、小屋家具 2、大厅装饰 9。其中 8,248 条名称文本 ID 为 0；另 8 条大厅装饰引用了当前提取的名称表中缺失或为空的文本。不用资源路径或臆测名称补齐。计数按命名空间，**不是 29,580 个去重名字**。

真实账号中角色 **91/91**、服装 **185/185**、装备 **1,375/1,375** 名称均解析成功；道具 **842/907**。未解析的 65 条是 59 条内容票券和 6 条大厅装饰，保留 ID／类型提示。

## 现存抓包补齐

原 `captured_routes.json` 的 **149 条当前窗口路径保持原样**。本轮检查 `captures/sessions.csv` 和 4 份原 SAZ，发现另外 5 条业务路径，以及 2 条公共配置路径；单独放入 `archived_routes.json`，不伪装成当前 2.38.11 新抓包。

| 新增路径 | 当前源码构造 token | 验证及使用边界 |
| --- | --- | --- |
| AlchemyBatch | 06006FEF | 显式当前天赋角色、配方、数量、材料；旧抓包回放通过，未做新炼金消费 |
| EquipMaking | 0600704A | 显式当前角色、制作配方、数量、材料；旧抓包回放通过，未做新制作消费 |
| MiniGameBingoInfo | 0600793A | 必须给当前活动 schedule ID；旧回放通过，未以过期活动 ID 试探服务器 |
| TalentSkillUse | 06008022 | 当前角色库存索引，可选当前对象／料理；旧回放通过，未做新天赋消费 |
| TimePause | 06008076 | 仅支持已观察到的 action_type 0/1；旧回放通过，未改变当前游戏暂停状态 |
| MaintenanceInfo | 当前描述＋已有资源版本查询链 | 正确维护服、Base64、无账号 Cookie；**本轮联机业务 0** |
| ServerInfo | 当前描述＋旧请求／响应 | 正确维护服、Base64、无账号 Cookie；**本轮联机业务 0** |

旧版样本来自 2.5.8、2.12.46、2.12.49；7 条路由请求和响应均能与当前独立描述匹配。23 组模拟 HTTP 通过，其中 4 组是供解密上下文使用的已有 LoginUser，**新增路径实际是 19 组样本，不是 23 条新接口**。

原有 149 + 旧归档新增 7 = **156 条具有捕获证据的绑定**；再加此前 6 条单独源码逆向关系路由，总共 **162 条、21 个模块**。BatchRequest 是独立封装。它们不是客户端 681 个 HTTP 候选的全量业务复现，也不代表每条接口都已完成当前账号联机验证或高级自动化。

全量旧归档 API／维护服共 181 个 HTTP 请求，展开批次为 400 对业务消息、99 条路径，未再发现未绑定路径。397 对与当前线格式匹配；3 条旧签到响应包含当前已移除字段，保留为历史兼容差异，不算当前协议验证通过。PC 身份提供商、聊天、Loki 和 CDN 请求不混入这些游戏业务路径计数。

## 实际验证

| 层次 | 本轮结果 |
| --- | --- |
| 单元／回归 | 171 项通过；包括 14 项 WebUI／名称检查、8 项归档接口检查和原有 149 项 |
| 当前捕获模拟 HTTP | 149 条路径、492 组全部通过，12 个批次共 158 子项通过，实际游戏发送 0 |
| 旧新增捕获模拟 HTTP | 23 组通过、缺失 0、实际游戏发送 0；按上述样本口径区分新增路径与登录 |
| 当前独立描述对照 | 563 个当前消息线格式一致；5 个历史声明显式排除，23 个枚举保留 |
| WebUI HTTP 集成联调 | 通过 /api/prepare → /api/execute → /api/state 实际登录／查询，状态任务和四条信息接口均成功；不是仅用 mock |
| 本轮资源变更操作 | 0；未调用赠送、购买、领奖、制作、炼金、抽卡、天赋消费或战斗结算 |
| 浏览器视觉验收 | **未完成**。Computer Use 无法可靠识别 Chrome 当前网址而停止；未绕过该限制。HTML、静态资源、JS 语法、本地 HTTP 流程与真实后端均已检查，但不声称已点完浏览器页面 |

联调发现：`ServerNowTime` 的请求是 Base64，但仍需要当前账号 Cookie。曾因把“非 AES”误当成“无需 Cookie”返回业务 -6；失败证据保留，已修正为仅 MaintenanceInfo／ServerInfo 不带账号 Cookie。修复后重新查询 10 项当前状态成功，最终 WebUI HTTP 全链也成功，相关回归测试已加入。

可复核命令：

```powershell
.venv\Scripts\python.exe -X utf8 -m unittest discover -s backend/tests -v
.venv\Scripts\python.exe -X utf8 tools/verify_protocol_schema.py
.venv\Scripts\python.exe -X utf8 tools/verify_captured_bindings.py --source captures/current-2026-11-15/authorized-combined --output local-validation/2026-11-15/webui/recheck-current
.venv\Scripts\python.exe -X utf8 tools/extend_archived_captures.py
.venv\Scripts\python.exe -X utf8 tools/verify_captured_bindings.py --source local-validation/2026-11-15/webui/archive-capture --required-set archived --output local-validation/2026-11-15/webui/recheck-archive
.venv\Scripts\python.exe -X utf8 tools/verify_webui.py
```

最后一条默认离线，只生成名称／覆盖报告。加 `--live --url http://127.0.0.1:8767` 会真实刷新登录、查询账号和四条信息接口，可能使游戏客户端下线，但不执行消费。不要为了证明本页功能重放前一轮已完成的约会或竞技场。

机器摘要见 `webui-progress.json`。私有原始证据保存在 `local-validation/2026-11-15/webui/`，包括归档转换 SHA-256、独立解析、模拟 HTTP、失败请求、修复后查询、最终 WebUI 任务和协议更新前备份。工作树、原 SAZ、登录缓存和其他忽略文件均保留，无 reset、重新克隆、提交或推送。
