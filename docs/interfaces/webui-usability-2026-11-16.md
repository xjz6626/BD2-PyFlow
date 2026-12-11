# WebUI 实际可用性修复与验收（2026-11-16）

> 本文保留 13:46 时点的历史验收和证据；当前服务、资格规则、派遣缺项及竞技场进展以 [最新状态驱动改造报告](webui-logic-replan-2026-11-16.md) 为准。新版为 8772/build `8fea4210fd47aefa`，已完成 seed3603 同场恢复；下文历史资源数与统计不能当作当前余额。

本报告取代 12:15 交付中的服务状态、pending 状态和验收计数。唯一新版地址为 **http://127.0.0.1:8772**；8771 已停止。当前监听 PID **34464**，启动冻结 build **ca7e0ba5741889e7**。交付检查确认 `source_changed=false`，app.js／assistant.js／game-icons.js 的 HTTP 内容与磁盘 SHA256 一致。当前复用用户 12:29:44 的显式登录；本轮没有 LoginUser 或 Attendance。

**结论范围：要求的最小扫荡和一场 Python 独立计算竞技场已通过真实 WebUI HTTP 入口完成变更与后查；不能据此声称所有玩法可用。** 162 个协议表单逐项列在 [覆盖矩阵](webui-coverage-2026-11-16.md)，机器证据索引为 [JSON](webui-coverage-2026-11-16.json)。本轮浏览器点击验收受工具限制，未通过，离线 DOM 不冒充浏览器。

## 1. 原 12:31 扫荡故障与安全恢复

原证据目录：`local-validation/2026-11-16/webui/live/20261116-123103-754793-635c233e94fb56b4`。

|步骤|真实结果|
|---|---|
|HuntDispatchInfo|HTTP200，业务0，seq1794803464|
|HuntDispatch|HTTP200，业务-18，seq1794803465；group2、id21、count1|

原始服务器诊断明确指向 **elementType32（免费火炬）的恢复时钟尚未重置**，并给出 lastChargeTime。原 protobuf、wire 请求／响应、ledger 和 exception 均保留。不能单凭 -18 与竞技场曾经相同就套用原因；本次是对这份原始诊断单独核实。

原工作流只有 HuntDispatchInfo→HuntDispatch，没有先运行客户端要求的 ChargeCostInfo 恢复时钟刷新，也没有完整库存、进度、资源资格前查。现改为：ChargeCostInfo→HuntDispatchInfo→PackInfo→SkyWayInfo→HuntingGroundInfoList→ItemInfo→ServerNowTime，检查设计表支付类型、免费余额及通关／剧情资格后，单次 HuntDispatch，再查 HuntDispatchInfo→ChargeCostInfo→ItemInfo。前查失败或免费不足均不发送变更。

**原失败已经完成核对并安全恢复**，不是仅修未来请求。恢复 job `55bee2e4eabcadeb` 只发 3 个只读请求：HuntDispatchInfo、ItemInfo、ChargeCostInfo[32]。当前扫荡状态与失败前状态逐字节相同；库存与用户同次登录后、失败前 12:30:38 的真实库存查询逐字节相同；原业务明确拒绝且支付类型与设计表一致；恢复时钟刷新后免费火炬为60。因此解除这一次锁，**HuntDispatch 重发0**。

恢复证据：`.../webui/live/20261116-125629-681104-55bee2e4eabcadeb/hunt-reconciliation.private.json`。当前 `local-validation/webui-pending.private.json` 为 null，是经证据核对和后续真实变更完成得出的当前状态，不是手动清文件。

## 2. 其他实际缺陷与实现

|故障|原因与修复|验证／边界|
|---|---|---|
|扫荡出现“核对竞技场”|前端将非任务 pending 默认落到竞技场。现按账本实际最后变更路径生成 recovery operation/action，日常组合内也按真实步骤分派|旧扫荡真实核对成功；DOM 验证扫荡不出现竞技场／续战按钮；错误诊断、timeout、缺前查、库存漂移均不解锁|
|零请求还显示建立连接|空请求日志无条件使用连接文案。现区分本地准备、零请求校验失败、已查询但未发变更、服务器拒绝、网络不明、后查失败、引擎未支持|真实 HTTP count0 返回400、network_requests_sent0；未解锁狩猎及派遣门禁均为零变更且无 pending|
|提交响应不明可再次点击|前端原先把所有提交异常解释为本地失败。现网络／JSON 响应不明时暂停再次提交，提供只读核对本地任务入口，不能自动重发|离线 DOM 模拟响应不明，连点仅1次提交；核对只读任务状态后再恢复交互|
|普通切页反复整页刷新、生成用户历史|原页面依赖用户 panel/status 操作。现使用账号／版本隔离持久缓存与 `/api/sync`，先展示缓存、后台按需同步；同页合并，相同查询按 protobuf 规范化键复用|真实 HTTP 两次同页请求合并，紧接命中缓存；用户历史 ID 集合不变；同步不弹奖励、不登录|
|后台与变更争抢 seq|后台同步与用户操作使用同一个单 worker；seq 在发送前分配并持久记录|真实请求账本保留精确序号；不靠并发查询抢时序|
|变更后仍可能展示前查余额|只在用户任务开头失效，前查又填回旧缓存。现每个成功变更边界再次精准失效，后查再填入|有针对性缓存回归与真实资源后查；缓存不作为支付前实时余额|
|派遣未核实费用|客户端 DispatchUI D216/D218 和 DispatchSelectUI D1DA/D1E3 证明按 TalentSkillTable.catalystValue 支付 type12 催化剂；原入口只查角色与状态|页面显示每次费用；现缺实时钱包及场景解锁的完整只读输入，开始派遣禁用。没有发送 TalentSkillUse；不能宣称派遣完整实现|
|餐厅无最短累计时间门禁|客户端 A281／BD67 与 CafeteriaDefaultTable.minRewardTime 以分钟计。现用服务器毫秒时钟检查超过最短10分钟；领取后还核对 receipt_time 推进|边界回归通过；本轮不重复以前已领取的餐厅收益|
|抽卡日程用电脑时钟|卡池与票过期检查改用当前 ServerNowTime；缓存跨日程开始／结束边界失效|当前4个开放卡池基础免费均用完，按钮禁用；本轮没有 GachaBuy|
|好感资格英文／旧堆叠余额|后端本地资格改为安全中文，旧登录42／72不参与支付授权；购买钱包不实时则禁用|真实好感／约会只读成功；没有借故重新登录或花 AP 验证|

所有底层变更表单现禁用，要求对应完整业务工作流；162 个表单存在不代表162个可随意发包的业务入口。已知结果不明的变更继续持久锁住；明确拒绝也需要相应前后状态与当前状态证据才能解除。日常前面已成功的奖励与步骤保留。

## 3. 免费与可堆叠资源

依据客户端2.38.11枚举 `0x0200046A`、HuntDispatchPopupUI `0x060106C0`、QuickBattleUI `0x06012A53`、HuntOrAirwayUI `0x0601072E`、InitializeChargeCostInfo `0x0601A87D` 和恢复日程 `0x0601AA28`，配合当前设计表：

|资源|免费／可恢复类型与字段|可堆叠类型与字段|本轮最后确认免费量|堆叠量来源|
|---|---|---|---:|---|
|竞技场券|15，pvp_ticket|24，pvp_ticket_stack|51|显式登录快照2277；非实时|
|米饭|21，free_hunting_ap|23，bonus_hunting_ap|90|显式登录快照18548；非实时|
|火炬|32，free_torch_light_ap|33，torch_light_ap|54|显式登录快照1627；非实时|

只有15／21／32传入 ChargeCostInfo；不能把24／23／33随意传入。副本支付按 HuntDispatchTable.typeGroupId/typeId 对应 SkyWayFieldTable.apType 确认：apType2 为火炬，其余已支持米饭分支，不凭页面名称猜测。客户端免费先于堆叠；当前支付保护只允许前查免费数量足够的操作，不用旧堆叠快照授权消费。

这三种免费资源在当前客户端恢复日程按**每日重置**刷新，页面显示恢复时刻和基础补充上限（券40、米饭90、火炬60）；奖励可让余额超过基础上限。不根据 chargeTimePerPvpTicket 字段名字擅自解释为每15分钟恢复。堆叠钱包字段没有附期限，只能显示“未附有效期，不能保证永久”，没有称作永久资源。

当前审核过的只读 HTTP 协议没有独立返回完整钱包余额的接口；ItemInfo不包含这些堆叠货币。因此后台可补查免费数量，堆叠数量诚实标记登录快照和时间，不能伪装实时。这也是派遣催化剂、约会购买等钱包支付仍受限的原因。

### 本轮已核实的真实变化

|操作|实际扣除／获得|核对|
|---|---|---|
|最小属性石扫荡 2:21×1|免费火炬60→54（-6）；暗圣石 type8/id115 +30|奖励回执和 ItemInfo 聚合差值一致；一发 HuntDispatch|
|竞技场 seed4372|免费券52→51（-1）；VP1616→1632（+16）；胜场1→2；负场0→0|一发 Matching、一发 End、一发 Exit；最终state3、无队伍|
|装备锁定与恢复|锁定一次、恢复原标记一次；无物品奖励／消费|恢复后整个 EquipInfo 与锁定前逐字节一致；ItemInfo 不变|
|本轮新增每日任务109|低级装备材料箱 type9/id504145 ×1|任务从未领→已领；后续 ItemInfo 实际 +1|

没有发送购买资源、钻石替代支付、GachaBuy、额外扫荡或额外匹配。堆叠数量没有独立当前余额后查，不能声称服务器实查其未变。资源审计保存在 `.../webui-usability/resource-accounting.private.json`。

## 4. 本场竞技场与机制边界

原匹配 `.../webui/live/20261116-125740-185394-a51dce7c40ba0c25`，只匹配一次。遇到 Dodge、WoundedAddBuff 未支持后保持同一场输入和服务器状态；补实现、离线计算后通过 `/api/run action=arena_resume` 继续同一场，没有更换对手、套旧结果或重匹配。

结算目录 `.../webui/live/20261116-130839-849733-21998ec21de5dc5f`。seed4372，蓝胜、5人存活、第3行动回合、119事件、8次PRNG抽取；SHA256 `bbae4ebc790e067cd6f8a7326233386dfef64a42f0ce680c9da049e387fdc433`。提交前 BattleVerifyState 与冻结状态逐字节一致；PvpBattleEnd seq1794805721、BattleExit seq1794805722 均HTTP200业务0；随后核对空闲、券、VP及胜负计数。

最终代码的16项离线审计通过，包括重算文件逐字节一致、提交／接受胜负、存活名单、双方伤害统计、VP及胜场变化。**计算只用本场战前己方数据与本场匹配响应；接受结果在计算后才读作审计。** 服务器接受结算及统计核对不等于逐事件客户端轨迹或最终HP逐项差分。

- Dodge：支持概率递减、成功次数子型、BuffParent禁止闪避、分段目标检查、零／必闪不耗PRNG；原始客户端隔离IL的5组45步骤概率／过期对照通过。本场没有实际施放闪避、没有dodge_roll，不能把本场当所有闪避分支实战验证。
- WoundedAddBuff：只支持 subtype0、magicValue0、无AddBuff、仅反击攻击者的属性反击；全部目标效果后、目标存活时触发，不递归反击。本场 trace 有3次counter。团队反击、其他反伤、子效果仍明确失败。
- DeathTime、击退、召唤／死亡触发、复杂AddBuff与其他条件／范围等通用缺口保留。未知机制停在同一场，不能删掉失败保护来凑成功。

## 5. 缓存与后台同步

|数据类别|持久内容与时效|失效与安全规则|
|---|---|---|
|固定数据|已提取设计库、名称、图标映射；APP/BUNDLE版本＋DB大小mtime＋protobuf schema hash为数据版本|版本变化隔离；不每次切页下载整套设计数据|
|较稳定账号数据|CharInfo、CostumeInfo、EquipInfo、解锁进度等，默认900秒|账号hash＋数据版本隔离文件；显式登录与相关变更失效；界面先展示已有数据|
|动态数据|默认20秒；ItemInfo20秒、ChargeCostInfo15秒、ServerNowTime5秒|执行变更直接走实时前查，不使用PanelAPI缓存授权；变更边界精准失效，后查再写缓存|
|会变化日程|GachaInfo、EventScheduleInfo、PassInfo、SkyWayScheduleInfo等60秒|服务器时钟偏移校正；跨start/end边界提前失效，不能永久缓存|

后台同步与用户操作共用单worker；规范化protobuf查询键合并数字／int64字符串与省略默认值。后台无用户操作历史、无奖励弹窗、无自动登录；私有账本照常记录真实请求，功能页有后台同步调试记录。同步失败显示失败与旧快照，影响当前操作时禁用；不会把缓存标成实时。

真实 HTTP 合并证据 `.../webui-usability/cache-http-proof.private.json`：相同system同步第二次返回deduplicated，完成后立即再请求返回cached；用户历史ID集合完全相同。真实跨页观察到gacha 0新请求／2命中、growth 0／4、dispatch 0／2等。一次 ServerNowTime 发生SSL传输失败，已如实记录；确认只是只读失败后，后续只读同步成功，未触发登录或变更重发。

## 6. 分层验收与交付范围

|层级|结果|不能推导的结论|
|---|---|---|
|Python|271项通过；含恢复证据边界、资源、缓存、后台单worker、派遣阻断、餐厅时间、服务器日程、战斗与续战|不代表网页按钮都可用|
|离线DOM|272项、12页面、162表单、0JS错误；使用本轮HTTP快照，全部操作为mock|不是浏览器点击或视觉验收，不消耗真实资源|
|真实监听WebUI HTTP|39个证据目录，188行账本；180次只读成功、1次只读SSL失败；35条只读路径成功；7次变更发送均业务0，涉及6条经后查变更路径|成功路径数不等于所有表单或所有玩法覆盖|
|真实完整战斗|本轮1场，原匹配与同场resume；一次结算退出；券／VP／胜负／idle后查，16项最终代码离线审计通过|通用PvP机制未完成；未证明所有客户端事件差分|
|浏览器|未完成。CUA浏览器host不可用，Chrome窗口URL核实失败后工具停止本轮使用|没有换浏览器驱动或底层输入绕过限制；HTTP与DOM不冒充浏览器|

真实变更发送为 HuntDispatch1、PvpBattleMatching1、PvpBattleEnd1、BattleExit1、EquipLock2（锁定及恢复）、MissionClear1；没有重放之前的邮件、餐厅、四次免费抽或其他已领奖内容。12:31原拒绝不算本轮新发送；当前pending=null、无进行中对局。

剩余边界详见覆盖矩阵：派遣开始缺钱包／场景输入；养成与装备其他消费未在本轮验证；好感／约会只读成功但本轮未花AP；活动／通行证当前无达标未领奖，不能盲发；其他接口只有表单或局部流程。不能声称“接口都实现了所以网页都能用”。

新交接：`local-validation/2026-11-16/webui-usability/NEXT-HANDOFF.md`。全部原始请求protobuf、wire请求／响应、异常和账本仍在忽略目录。未reset、重克隆、提交或推送；未创建子代理；已有未提交、未跟踪和忽略文件及登录缓存均保留。
