# 下一批客户端抓包操作

更新：已直接连接 Fiddler MCP，无需导出 SAZ。MailOpen 已补齐并由项目实际领取剩余 9 封；当前抓到的 143 条业务接口均已接入模块化调用层，见 [implemented.md](implemented.md)。当前未捕获的主要分支是独立预设保存及战斗重试/放弃/恢复；其余下表是此前安排，不能据它认定这些功能仍全部未捕获。

目前已完成 46 条新增初始化查询的逐条联机验证，其中 35 条有数据、11 条为空分支。四个当前卡池免费单抽、派遣/食堂/日常/周常领奖也已实测。不能把这批结果当成 681 个候选的全部流程通过。

Fiddler MCP 已连接，原始会话直接保存在本机忽略目录 `captures/current-2026-11-15/live-clicks-unmasked`。不要在聊天中粘贴 Token、Cookie 或动态密钥。MCP 的 `isNetworkCaptureEnabled` 单一字段不能用来断言系统代理 Live Traffic 已停止；应结合实际会话和系统代理状态核实。用户已关闭 MCP 输出脱敏，响应 data 可解密；代理和其他隐私设置未由代理修改。

建议按以下小批次抓取，每批说明操作时间、操作结果和是否消耗资源：

| 批次 | 在客户端实际操作 | 要补的证据 |
| --- | --- | --- |
| 1：完整启动 | 开始捕获后登录，等待进入主界面，再打开背包、角色、任务、抽卡页面 | LoginEvent、ScheduleInfo、ChargeCostInfo、BalanceVersionCheck、后续初始化批次及完整调用时序；本轮已验证查询只作为对照 |
| 2：装备与队伍 | 保存一套实际要使用的装备预设和队伍时装设置，然后读取；如会收费，先记下客户端提示的资源成本 | EquipPreset/DeckCostumeSetting 的写入与读回、有实际记录的成功分支；只读打开页面可能仍返回空集合 |
| 3：战斗 | 选择一场你愿意实际执行的战斗，从进入关卡前开始记录，正常打完结算；额外重试、退出、恢复分别单独录制 | BattleEnter/Start/End 及中间状态、战斗输入、校验和奖励；请记录是否消耗体力，不能用猜测战斗结果替代客户端数据 |
| 4：真实邮件 | 已完成，不必重复操作 | 客户端和 Python 领取都成功，当前已确认清空 |
| 5：活动 | 打开当前有内容的活动、兑换或小活动页面，记录活动 ID 和 UI 是否可参加；暂不为抓包而购买 | EventExchangeInfo、MiniEventHubInfo、FireWorksInfo 等数据分支及活动条件；当前为空不等于协议失败 |
| 6：其他空状态 | 若客户端已有角色伙伴、个人信息、点赞、头像愿望单、身份卡预设或生活内容，先正常进入对应功能，再刷新 | CharPartnerInfo、PersonalInfo、MyLikeInfo、AvatarShopWishListInfo、IdCardPresetInfo、LifeUserInfo 等非空分支；入口名以实际客户端为准 |

当前 11 条空分支：EventExchangeInfo、CharPartnerInfo、PersonalInfo、MyLikeInfo、DeckCostumeSettingInfo、IdCardPresetInfo、AvatarShopWishListInfo、MiniEventHubInfo、FireWorksInfo、CashBonusInfo、LifeUserInfo。CashBonusInfo 不需要为了制造数据而付费。

本日四个当前卡池的基础免费次数已由验证使用，各一次；不要为了补抓包改用抽卡券或钻石。若要录制免费抽客户端 UI 流程，等游戏下一次实际刷新免费次数后再录制。已保存的直连免费成功响应可先用于协议验证。

分解、出售、强化、付费购买、扫荡等操作，先保留客户端选中对象、材料明细和成本确认信息，再按你实际决定执行的操作提供抓包；当前尚未把这些未完成路径记为联机通过。原券抽和一次扫荡已有历史成功证据，本轮未重复消费。

TCP/UDP 的广场、聊天、联机玩法不能仅凭 Fiddler HTTP 会话认定覆盖。先提供它们的 HTTP 建连/房间配置和客户端日志；消息帧和 UDP 同步需要另行分析，SAZ 可能不包含其载荷。
