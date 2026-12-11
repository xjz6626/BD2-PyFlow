# 钱包与派遣状态核实及实现（2026-11-16）

## 结论和范围

本次沿安装客户端 2.38.11 的实际方法、全量 protobuf 描述及既有只读证据继续追踪，纠正了一个旧结论：**派遣候选不缺另一个未知的“当前场景解锁接口”。** 候选可以由 `CharInfo`、`DispatchInfo` 和当前设计表准确重建。尚未解决的是催化剂当前余额与支付后余额的可信来源。不能以已有登录快照或客户端本地减法放开支付。

已增加 `backend/dispatch_rules.py`、`backend/assistant_wallet.py`，供页面和执行端共享候选、费用与资格。它们不创建客户端、不读取凭据、不发请求。正费用派遣即使获得可信前余额，在缺少后查来源时也继续返回明确的 `missing_state`，不会返回可发送请求。

这不是完整派遣执行验收。新代码本轮游戏请求为 0；现有成功/领取证据没有重放。

## 已核实的来源

|依据|实际含义|实现决策|
|---|---|---|
|`0x0600D1A2` 派遣候选函数|先纳入同天赋组所有等级 `valueList` 中已有的派遣，再加入当前等级 `valueList` 中未被占用 prefab 的目标，最后排序|按每个持有角色、当前天赋等级生成候选，不显示所有 `DispatchTable` 行|
|`0x06003FFB` 天赋组目标收集|汇总该组所有等级的 `valueList`，用于识别已有低等级派遣|升级天赋后仍保留旧派遣；不能把旧 ID 当当前新目标|
|`0x060193A5` `DispatchInfoResponse` 处理|清空并重新构建派遣列表及 `HashSet<string>` prefab 集合，集合来自响应中每个派遣 ID 对应的 `DispatchTable.prefabName`|排除集合来自当前派遣，不是未知场景解锁状态|
|`0x060193A8` 派遣领奖回执处理|从列表移除已领奖 ID，并移除该对象 prefab|已结束尚未领取仍占用对象；领奖并刷新后才能选择新等级|
|`0x06008044` 新派遣回执处理|把成功响应的派遣条目及 prefab 加入内存状态|后台应按实际响应/后查更新状态|
|`0x0600D216`、`0x0600D1E3`|催化剂 type 12；费用为所选角色当前 `TalentSkillTable.catalystValue × 目标数量`|显示总价及每目标费用；不把 `DispatchTable.dispatchLevel` 当角色天赋等级门槛|
|`0x06008022` 请求构造|`TalentSkillUseRequest(inven_index, object_id[], food_index=0)`；无钱包余额字段|仅构造已选真实角色和候选 ID，不能把费用或余额伪造进请求|
|`0x06008048` 响应处理与 `0x06005E5E`|接受派遣回执后执行本地技能结果；按天赋费用乘对象数扣减本地催化剂|这属于客户端状态投影，不是服务器返回了新催化剂余额|
|`0x0601937B` / `0x06019384`|读 `UserDBInfo.catalyst`；在内存中按类型扣减|本地减法不能在缺少完整连续观测时冒充实时余额|

原始反编译、IL 片段、安装程序集 SHA256 及类型/调用者索引在忽略目录 `local-validation/2026-11-16/webui-logic-replan/wallet-dispatch/`。未修改安装 DLL。

## 钱包协议追踪结果

扫描 `current-client-protocol.pb` 的完整消息定义得到：

- 完整 `UserDBInfo` 出现在 `LoginUserResponse`、`JoinUserResponse`、`PlatformLoginResponse`、`SelectPlatformOtherDataResponse` 和 `BattleGiveUpResponse`。这些不是可为刷新钱包而自动调用的独立只读接口。
- `DeckCharAutoReviveResponse` 另有 `catalyst` 字段，但恢复角色属于变更，不能为探余额发送。
- `PersonalInfoResponse` 只有 `personal_info`，不含 `UserDBInfo`。之前与邻近 `PlatformLoginResponse` 的搜索命中不能混淆。
- `Notify` 包含邮件、任务/成就更新和活动提示等 10 个字段，没有钱包字段。
- `TalentSkillUseResponse` 的 11 个字段没有催化剂余额、实际扣款或 `cost_item`。它确实包含派遣条目与天赋结果，但不能据其声称获得了服务器后余额。
- 客户端 `GameScheduleManager` 的初始恢复资源列表为 `15,21,30,32,35,41,55,71`，不含催化剂 12。不能因为底层通用 setter 支持 type 12 就臆造 `ChargeCostInfo([12])` 的有效性。
- 现有 `ItemInfo` 是库存来源；当前审核证据没有证明它可替代完整钱包。其他通用奖励/资源结构可能含增量，必须逐接口核定语义，不能普遍当绝对余额。

因此本次没有增加虚构钱包接口，也没有偷偷刷新登录。新钱包模块为登录响应的货币字段做白名单投影，输出永久带 `validity=snapshot` 的观察；不包含 `user_key`、Cookie、原始账号 ID。前余额门禁同时检查来源、账号、数据版本、服务器时效，`snapshot/projected` 状态永不授权支付。

## 状态和调用表

|阶段|输入 / 动作|判断或可证明的结果|
|---|---|---|
|页面补查|`CharInfo → DispatchInfo → ServerNowTime`（同账号调度）|拥有角色/天赋等级、已有派遣及当前时间；没有自动登录|
|候选生成|`CharTable → TalentTable → TalentSkillTable → DispatchTable`|当前角色可选目标、旧等级已派遣对象、同 prefab 占用|
|资格|当前派遣状态与服务器时间|进行中 / 已完成待领取 / 可选；缺响应不同于空列表|
|支付计划|`catalystValue × 选定数量`|所需 type 12 和明确总量；旧钱包不能授权|
|当前阻塞|`wallet.12.current_balance`、`wallet.12.post_balance_source`|没有可信当前余额/独立后查来源；未发送请求|
|未来可发送变更|`TalentSkillUse` 单发；参数见上|须先解决当前阻塞和实际后查，不能由页面传“余额有效”开关绕过|
|派遣后查|`DispatchInfo` 与 `CharInfo`|选定 ID 出现、结束时间有效、天赋变化；这些不能替代催化剂余额后查|
|结果不明|保留真实步骤及证据，先只读核对|不重新派遣、不自动购买催化剂、不凭本地减法解锁|

## 接入接口

```python
from assistant_wallet import login_wallet_snapshot
from dispatch_rules import dispatch_options, dispatch_plan

# 仅在实际显式登录成功后保存观察；旧缓存仍保持 snapshot。
wallet = login_wallet_snapshot(user, observed_at,
                               account=account_hash, data_version=data_version)

panel = dispatch_options(tables, chars, dispatches,
                         now=server_now_ms, wallet=wallet, context=state_context)
plan = dispatch_plan(tables, chars, dispatches, character_index, selected_ids,
                     now=server_now_ms, wallet=wallet, context=state_context)
```

`panel.characters` 包含 `index/id/level/catalyst_per_dispatch/options/eligibility`；每个 `option` 包含 `id/level/state/end_time/eligibility`。资格沿用 `assistant_state.decision`。`plan` 分开提供费用门禁 `payment_eligibility` 与完整流程门禁；**只有完整 `available=true` 才可能含 `request_parameters`**。当前表中的正费用派遣因后查源缺失不会可执行。测试中的零费用合成设计只验证通用逻辑，不表示当前真实游戏提供免费派遣。

前端应按当前所选角色显示其候选，再显示所选数量对应的总费用。不可沿用固定 `start_blocked` 文案，也不可让“缺钱包”覆盖真实的进行中、已完成待领取、无天赋等原因。执行前再次使用同一 `dispatch_plan`。

## 验证

- 18 项规则测试通过：缺字段不当余额 0、不同账号/版本、快照/过期/未来时间、来源不足、余额不足、费用聚合、按当前技能选候选、同 prefab 不同等级占用、已结束未领取、无天赋、设计缺失、重复 ID、后查来源缺失不能发送。
- 冻结只读证据离线回放：目录 `webui/live/20261116-133405-957450-87fe36f76f284836`，91 个历史持有角色中识别 2 个派遣角色，共 6 个候选，当时派遣列表为空。该文件夹没有 `ServerNowTime` 回执，因此没有用本机时间补造“当前可执行”。这是历史输入回放，不是新账户资格验证。
- 原始源码核实、合成规则测试、冻结回放分别成立；没有宣称原始客户端 IL 运行差分或新的真实派遣成功。

可复跑：

```powershell
.venv\Scripts\python.exe -X utf8 -m unittest discover -s backend/tests -p test_wallet_dispatch_rules.py -v
.venv\Scripts\python.exe -X utf8 tools/verify_wallet_dispatch.py local-validation/2026-11-16/webui/live/20261116-133405-957450-87fe36f76f284836
```

## 解除缺数据限制所需的最小证据

缺少的是同账号当前催化剂余额及变更后可核对的余额来源，不是场景解锁。已经核查完整消息定义、`Notify`、`PersonalInfo`、登录响应、恢复资源列表、钱包 getter/setter、派遣请求/回执和候选集合。

若继续从客户端补取证据，最小操作是：在已经登录的客户端打开派遣面板，只查看催化剂与候选，不点击派遣、购买或领奖。检查这个只读动作是否产生尚未审计的响应或同步更新。如果没有新请求，说明页面依赖已在内存中的钱包；单次截图或手填数字不足以建立自动支付闭环，需要进一步验证同账号、带来源/时间的只读客户端状态导出及持续更新覆盖。不能要求用户额外派遣、重新登录或消费来“证明余额”。

只有确认新来源能分别取得前后余额、与账号/版本绑定、正确处理并发漂移和不明结果后，才能解除对应限制并安排新的有界真实验收。
