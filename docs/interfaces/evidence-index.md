# 逆向证据索引

原始材料根目录：`local-validation/2026-11-15/all-interfaces`。本轮根目录：`local-validation/2026-11-15/client-audit`，均为本机忽略文件，不提交账号响应、凭证或完整反编译源码。

| 证据文件（本轮根目录内） | 内容 |
| --- | --- |
| environment.json | 当前版本字节位置、主程序集哈希、Fiddler 连接状态、零新增消费额度 |
| il-index.json | 7,722 个候选方法的调用和字符串证据；包含生成类噪声，清单生成时排除 |
| caller-index.json | 1,462 个到请求构造方法的直接上层调用点，含 token 与 IL 偏移 |
| request-envelope.cs / network-manager.cs | 路由规则、发送、加密、批量和特殊路径 |
| intro-setdata.cs | IntroUI.SetData `0x0601082F` 初始化大批次；库存子集相对顺序 |
| intro-equip1.cs / intro-equip2.cs | `0x0601086E` / `0x06010871` 装备查询后续回调 |
| item-info.cs / item-info-response.cs | `0x06019332` / `0x06019333` 物品查询与 ItemInfoResponse |
| char-info.cs / char-info-response.cs | `0x060192C5` / `0x060192C6` 角色查询与 CharInfoResponse |
| costume-info.cs / costume-info-response.cs | `0x06006F25` / `0x06006F26` 时装查询与 CostumeInfoResponse |
| equipment-module.cs / equip-info.cs | 查询 `0x06007094/95`；锁定 `0x060070B7/B8`；分解分批 `0x060070B9/BA`；升级仅协议/静态观察 |
| item-module.cs / item-lock.cs | `0x060077E5` 构造；嵌套回调 `0x060077EE` 解析 ItemLockResponse 后更新 keep_flag |
| public-statecheck.cs | `0x060040DA` JSON POST 公共设备配置 |
| network-tcp-manager.cs | TCP 建连/失联恢复与订阅入口，后续继续追消息帧 |
| inventory-results.json / inventory-batch-results.json | 本轮单独查询与客户端库存子流程结果 |
| readonly-baseline.json | 旧查询与地图批次的本轮回归 |
| *.private.pb / *.private.json | 解密后的账号响应，仅本机保留 |
| generated/ | 扩充协议候选、编译后 descriptor、生成报告；本轮修改前 proto/pb2 副本在根目录 |
| schema-audit.json | 138 个当前客户端消息线格式对照，无差异；排除 5 个旧声明 |

可复用脚本：

1. `tools/audit_client_routes.ps1`：只读扫描主程序集，提取构造/发送/URL 证据。
2. `tools/audit_request_callers.ps1`：根据清单，补充正式方法和测试方法的直接上层调用点。
3. `tools/build_interface_inventory.py`：从独立客户端描述和 IL 证据生成总清单及类型索引；初次执行后可运行第 2 步再重新生成。
4. `tools/review_inventory_module.py`：保存本轮首批逐条审计事实，引用本机验证结果；再运行第 3 步合入覆盖状态。
5. `tools/generate_protocol_subset.py`：从现有项目协议根和显式新增类型构建独立依赖闭包，保留原有字段别名，编译候选。无网络调用，不自动安装生成物。
6. `tools/verify_protocol_schema.py`：独立客户端描述核对现用消息、嵌套字段与枚举，输出本机报告。

先检查输入哈希再复用脚本；未知参数不通过联机探测补齐。总清单里的待审计项是下一轮工作队列，不能据候选 response 名称或 schema 自动发送。

后续实际登录验证根目录：`local-validation/2026-11-15/fresh-login-validation`。

| 文件 | 内容 |
| --- | --- |
| summary.json / readonly-results.json | 强制新登录及登录后的查询验证，未输出会话凭证 |
| inventory-results.json / inventory-batch-results.json | 四类单独查询及库存批量子流程，包含实际请求序号 |
| before-sequence-fix-*.json | 修复前跨模块重新创建客户端后的失败记录 |
| lock-roundtrip.private.json | 两个锁定接口的具体目标、请求、业务码、查询确认和恢复账本 |
| item-lock-ui.cs / item-types.cs | InventoryBoxLoopScrollItem.OnReleaseUI `0x06010A8B` 的锁定调用点；RandomBox=9 的客户端枚举来源 `0x0200046A` |

序号分配实现：`backend/request_sequence.py`。持久化文件为本机忽略的 `local-validation/request-sequences.sqlite3`，只保存会话指纹与序号，不保存 Cookie 或动态密钥。完整账号响应仍仅本机保留。

后续全面验证根目录：`local-validation/2026-11-15/startup-validation`。

| 文件 | 内容 |
| --- | --- |
| callback-index.json / next-callback-index.json / delegated-callbacks.json | 请求发送方法的真实 Ldftn 回调及继续委托的解析目标，未用相邻 token 猜测响应 |
| *-builder.cs / *-0x*.cs | 46 个初始化查询的正式构造和响应解析证据；逐条 token 合入 backend/startup_routes.json |
| startup-results.json / startup-selected-results.json | 所有 46 条查询的请求序号、业务码、解析字段、数据/空分支分类，另含 EquipInfo 依赖 |
| gacha-manager.cs | 免费资格 `0x060074E5`、OneFreePickCount、FreeCountDay、GbFree 的客户端逻辑 |
| free-gacha/summary.json / action-ledger.private.json | 四个卡池免费成功、奖励及计数确认、券/钱包前后核账；不重复执行 |
| rewards/summary.json / action-ledger.private.json | 派遣、食堂、日常/周常实际领奖与后状态；不重复执行 |
| rewards/wallet-reconciliation.private.json | 免费验证完成到领奖完成期间的观察余额差 |
| generated-final/ | 扩展协议及编译报告；289 个当前消息线格式审计无差异 |

`tools/review_startup_module.py`、`tools/review_live_actions.py` 生成新的模块审核记录，再由 `build_interface_inventory.py` 合入总清单。旧 Fiddler 会话的路径、档案和 session 编号也已从本机 captures/sessions.csv 关联到对应接口，HTTP 历史记录不自动认定为业务成功。

最新 Fiddler 核对：

| 文件/目录 | 内容 |
| --- | --- |
| captures/current-2026-11-15/live-clicks/ | MCP 脱敏输出的原始快照，192 个会话；保留以解释为何当时不能解密 |
| captures/current-2026-11-15/live-clicks-unmasked/ | 用户关闭 MCP 输出脱敏后重读的全部原始会话、请求和响应资源，附 SHA-256 manifest |
| local-validation/2026-11-15/capture-audit/capture-audit.json | 192 会话、6 批次/79 子项、265 组请求响应、142 路径逐项核对 |
| 同目录 *.decoded.private.json | 解密结果，Token/动态密钥等字段已在派生文件中屏蔽；账号业务数据只留本机 |
| 同目录 workflow-audit.json | 5 场普通战斗、1 场竞技场、装备/抽卡/扫荡等请求参数及响应语义核对 |
| 同目录 login-handler-validation.json | 用实际 6211 响应离线验证修正后的登录处理函数，未发出新的游戏请求 |
| local-validation/2026-11-15/live-mcp/client-login-real-callback.cs | 正式回调 0x0601927D 使用 LoginUserResponse.Parser 的直接证据 |
| docs/interfaces/capture-reviewed.json | 142 路径抓包证据索引，合入总清单的独立 capture 维度，不覆盖 Python 实现状态 |

处理代码：`backend/capture_audit.py` 负责 chunked/gzip、独立协议池和递归 wire 核对；`tools/audit_fiddler_capture.py` 负责会话密钥关联、普通/批量请求解密与审计；`tools/summarize_capture_workflows.py`、`tools/review_capture_evidence.py` 生成流程核对和人工可读报告。

本轮全部捕获接口实现：

| 文件/目录 | 内容 |
| --- | --- |
| backend/captured_routes.json / captured_api.py | 143 条真实路径的 20 模块调用绑定、字段归一化、校验、发送、返回类型解析 |
| backend/game_workflows.py | 邮件、普通战斗/PvP、装备、成长/潜能、约会、轮盘、任务/派遣/食堂等状态流程；战斗结果由当前计算提供方输入 |
| backend/interface_cli.py | 离线 list/describe/prepare；明确执行 call/workflow，默认结果保存在本机忽略目录 |
| captures/current-2026-11-15/implementation-mail/manifest.json | 208 个会话的组合快照，补入 11027 MailOpen 及其前后列表 |
| local-validation/2026-11-15/implementation/ | capture-audit/ 下保存 281 组、143 路径核对结果及脱敏的解密派生文件 |
| 同目录 binding-replay/results.json | 所有 143 个方法实际走请求构造/模拟 HTTP/响应解析，281 组与 6 个批次通过，没有向游戏重放 |
| 同目录 mail-live/summary.json | 旧项目会话返回 -6，未发送领取；保留失败记录 |
| 同目录 mail-live-captured-token/summary.json | 从本人登录捕获恢复当前令牌后重新登录，原领取函数实际领取 9 封，奖励非空，后查总数 0 |
| 同目录 new-mail-workflow-replay.json | 更新后的邮件编排对同一 9 封的真实响应做离线复核，结果一致 |
| 同目录 new-bindings-live-readonly.json / new-bindings-live-inventory.json | 55 条新调用层查询路径联机业务码 0、解析成功 |
| docs/interfaces/implemented-routes.json | 请求/响应封装、离线、Python 联机与客户端捕获分维度覆盖索引 |

`tools/build_captured_routes.py` 生成无账号参数默认值的接口契约，`tools/verify_captured_bindings.py` 做真实抓包模拟 HTTP 验证，`tools/review_implemented_routes.py` 更新可调用入口和覆盖报告。不会将批量观察顺序误写为必须逐条串行执行的全部业务依赖。
