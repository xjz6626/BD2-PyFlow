# 本轮 Fiddler 请求与响应核对

本报告只核对用户在客户端执行的操作；分析期间没有向游戏服务器重放请求，也没有重新登录或修改用户会话。

核对时间：2026-11-15T11:10:35.652631+08:00。192 条 HTTP 会话，6 个 BatchRequest 含 79 个子项，展开为 265 组业务请求/响应，覆盖 142 条业务路径；其中新增 160 条 HTTP 会话，展开 172 组、69 条路径。其余会话是同一次登录的初始化基线，不能全算新增。

所有捕获请求的客户端版本头为 2.38.11。265 组业务码均为 0，请求与响应全部解密解析，顶层和嵌套字段均未发现未知字段或 wire 类型冲突；265 个 Notify 也已解析。222 组响应有非默认数据，43 组为空/默认值或空确认。

响应外层 length 核对为解密后 protobuf 的 Base64 字符数，不能直接当 protobuf 字节数。已处理 MCP 资源内仍保留的 HTTP chunked 传输编码。

MCP 原先把 JSON data 脱敏为 !!!sanitized!!!；用户关闭 MCP 输出脱敏后已重新读取全部会话。脱敏版本与未脱敏版本分目录保留，原始文件均有 SHA-256 清单。解密后的 Token、Cookie、动态密钥不写入审计报告。

## 发现并修复

`/LoginUser` 的实际类型是 LoginUserResponse，而旧项目使用 PlatformLoginResponse。后者只能读取部分兼容字段，会静默丢失登录奖励及部分公会/显示设置。

客户端正式发送方法 0x06019279 的真实回调 0x0601927D 明确使用 LoginUserResponse.Parser。已修复本机 login_module.py、可提交的 login_module.example.py 及清单映射，新增当前响应与依赖协议。对 6211 的实际响应进行了离线 handler 验证，未发送新的登录请求。回归测试同时证明旧类型会漏字段，新类型完整解析。

## 已观察到的业务流程

- 普通战斗共 5 条完整链：BattleEnter → SupporterBattleInfo → BattleStart → BattleVerifyState → BattleEnd。模式值为 17，每条请求 seq 连续，结算请求和响应 battle_result 均为 1，每次 reward_bundle 含 2 项物品记录及 1 项展示记录；其他空奖励容器不算实际奖励。
- 竞技场：7391 PvpBattleMatching → 7424 BattleVerifyState → 7425 PvpBattleEnd → 7434 BattleExit。匹配请求 boost_pvp_ticket=5，结算结果一致，返回 change_vp=16 与物品奖励记录。本次链没有使用普通 BattleStart，不能强行统一两套流程。
- 7334 EquipBreak 选中 32 件装备，返回奖励；7343 EquipUpgradeToBreakAuto 的目标等级为 9，返回 try_count=564、upgrade_used_gold=252336、UPGRADE_STOP_TARGET_LEVEL 及奖励。
- 7475–7479 EquipSequenceSmelting 共 5 次，请求 smelting_count=1000，响应 try_count 均为 1000，并有 consume_item_info 和奖励数据。记录的是实际尝试次数，不能把 5 次请求写成只精炼了 5 次。
- 6861、6868 的 GachaBuy 是商品 40、buy_type=1，每次提交物品 1106 一张；这是用户在客户端进行的券抽，并非前一轮脚本执行的免费抽。不能把客户端消耗计入本轮分析脚本消费，也不能把它记作免费抽。
- 7292、7297、7299 HuntDispatch 的参数分别为 group/id/count：1/21/1、2/3/1、2/12/1，均有奖励响应。
- PresetUse、EquipBatchUse、CharGrowth、DatingEpisodeClear、各类任务/活动领奖均有成功业务响应；业务参数及原始返回字段按会话保留在私有分析文件中。空的 CostumeNodeActivation、SaveUserPosition、BattleExit 等响应仅证明服务端接受，完整状态效果仍需后续读回确认。

## 邮件与未捕获分支

7494 MailInfo 返回 10 封未打开的带附件邮件，随后 7498 是空分页但 total_count=10；不能把这个分页响应写成邮箱为空。7496 MailHistoryInfo 返回 20 条历史，7500 是其空分页。

当前快照没有 MailOpen、EquipPresetSave、DeckCostumeSettingSave、BattleRetry、BattleGiveUp、BattleResume。只说明未观察到这些路径，不能据此断定客户端一定有对应按钮或某次点击必然发送该路径；后续应继续按客户端调用点核实。

## 覆盖边界

客户端抓包成功、协议解密解析成功、Python 离线构造成功、Python 联机业务成功是不同维度。下表仅是客户端抓包的已观察证据，未实现的 Python 接口不会因抓到数据自动标为完成。142 条路径中，74 对请求/响应已有项目内协议声明，68 对使用独立的客户端全量描述动态解析；协议声明也不等于可调用业务封装。完整战斗计算、付费/材料选择、异常恢复和 TCP/UDP 协议仍需要继续实现与验证。

## 逐接口索引

| 路径 | 请求 / 响应 | 组数 | 响应有数据 / 空默认 | Session（批次使用父 Session） |
| --- | --- | ---: | --- | --- |
| `/AchievementClear` | AchievementClearRequest / AchievementClearResponse | 1 | 1 / 0 | 7314 |
| `/AchievementInfo` | AchievementInfoRequest / AchievementInfoResponse | 1 | 1 / 0 | 6228 |
| `/AllCharRefresh` | AllCharRefreshRequest / AllCharRefreshResponse | 3 | 3 / 0 | 6253, 6872, 7288 |
| `/Attendance` | AttendanceRequest / AttendanceResponse | 1 | 1 / 0 | 6252 |
| `/AttendanceInfo` | AttendanceInfoRequest / AttendanceInfoResponse | 1 | 1 / 0 | 6255 |
| `/AvatarInfo` | AvatarInfoRequest / AvatarInfoResponse | 1 | 1 / 0 | 6229 |
| `/AvatarShopWishListInfo` | AvatarShopWishListInfoRequest / AvatarShopWishListInfoResponse | 1 | 0 / 1 | 6229 |
| `/BalanceVersionCheck` | BalanceVersionCheckRequest / BalanceVersionCheckResponse | 1 | 0 / 1 | 6219 |
| `/BattleEnd` | BattleEndRequest / BattleEndResponse | 5 | 5 / 0 | 6907, 6959, 6989, 7008, 7041 |
| `/BattleEnter` | BattleEnterRequest / BattleEnterResponse | 5 | 5 / 0 | 6881, 6925, 6967, 6994, 7012 |
| `/BattleExit` | BattleExitRequest / BattleExitResponse | 2 | 0 / 2 | 7219, 7434 |
| `/BattleRecordInfo` | BattleRecordInfoRequest / BattleRecordInfoResponse | 1 | 1 / 0 | 7225 |
| `/BattleStart` | BattleStartRequest / BattleStartResponse | 5 | 5 / 0 | 6888, 6942, 6978, 6998, 7032 |
| `/BattleVerifyState` | BattleVerifyStateRequest / BattleVerifyStateResponse | 6 | 6 / 0 | 6906, 6958, 6988, 7007, 7040, 7424 |
| `/CafeteriaCumulativeReward` | CafeteriaCumulativeRewardRequest / CafeteriaCumulativeRewardResponse | 1 | 1 / 0 | 6750 |
| `/CafeteriaInfo` | CafeteriaInfoRequest / CafeteriaInfoResponse | 3 | 3 / 0 | 6229, 6273, 7237 |
| `/CafeteriaRegularCostumeInteractionAllReward` | CafeteriaRegularCostumeInteractionAllRewardRequest / CafeteriaRegularCostumeInteractionAllRewardResponse | 1 | 1 / 0 | 6748 |
| `/CafeteriaRegularCostumeNoteInfo` | CafeteriaRegularCostumeNoteInfoRequest / CafeteriaRegularCostumeNoteInfoResponse | 2 | 2 / 0 | 6274, 7238 |
| `/CashBonusInfo` | CashBonusInfoRequest / CashBonusInfoResponse | 1 | 0 / 1 | 6229 |
| `/CashMailInfo` | CashMailInfoRequest / CashMailInfoResponse | 3 | 0 / 3 | 6229, 7495, 7499 |
| `/CashShopInfo` | CashShopInfoRequest / CashShopInfoResponse | 1 | 1 / 0 | 6229 |
| `/CharAwakeInfo` | CharAwakeInfoRequest / CharAwakeInfoResponse | 1 | 1 / 0 | 6229 |
| `/CharGrowth` | CharGrowthRequest / CharGrowthResponse | 1 | 1 / 0 | 7456 |
| `/CharInfo` | CharInfoRequest / CharInfoResponse | 1 | 1 / 0 | 6229 |
| `/CharPartnerInfo` | CharPartnerInfoRequest / CharPartnerInfoResponse | 1 | 0 / 1 | 6229 |
| `/CharScoutInfo` | CharScoutInfoRequest / CharScoutInfoResponse | 1 | 1 / 0 | 6229 |
| `/CharSpecialScoutBuy` | CharSpecialScoutBuyRequest / CharSpecialScoutBuyResponse | 1 | 1 / 0 | 7287 |
| `/ChargeCostInfo` | ChargeCostInfoRequest / ChargeCostInfoResponse | 1 | 1 / 0 | 6222 |
| `/ColosseumUserInfo` | ColosseumUserInfoRequest / ColosseumUserInfoResponse | 1 | 1 / 0 | 6229 |
| `/CommunityRewardInfo` | CommunityRewardInfoRequest / CommunityRewardInfoResponse | 1 | 1 / 0 | 6229 |
| `/CostumeInfo` | CostumeInfoRequest / CostumeInfoResponse | 1 | 1 / 0 | 6229 |
| `/CostumeNodeActivation` | CostumeNodeActivationRequest / CostumeNodeActivationResponse | 2 | 0 / 2 | 7461, 7462 |
| `/DailyStoryInfo` | DailyStoryInfoRequest / DailyStoryInfoResponse | 1 | 1 / 0 | 6229 |
| `/DatingEpisodeClear` | DatingEpisodeClearRequest / DatingEpisodeClearResponse | 1 | 1 / 0 | 6807 |
| `/DatingInfo` | DatingInfoRequest / DatingInfoResponse | 1 | 1 / 0 | 6229 |
| `/DatingMessageUpdate` | DatingMessageUpdateRequest / DatingMessageUpdateResponse | 31 | 31 / 0 | 6760, 6761, 6763, 6764, 6765, 6766, 6768, 6769, 6770, 6771, 6780, 6785, 6787, 6788, 6791, 6792, 6793, 6796, 6800, 6801, 6802, 6803, 6805, 6806, 6811, 6815, 6816, 6818, 6819, 6820, 6821 |
| `/DeckCostumeSettingInfo` | DeckCostumeSettingInfoRequest / DeckCostumeSettingInfoResponse | 1 | 0 / 1 | 6229 |
| `/DeckInfo` | DeckInfoRequest / DeckInfoResponse | 5 | 5 / 0 | 6267, 6877, 7234, 7253, 7373 |
| `/DispatchInfo` | DispatchInfoRequest / DispatchInfoResponse | 1 | 0 / 1 | 6229 |
| `/EquipBatchUse` | EquipBatchUseRequest / EquipBatchUseResponse | 1 | 1 / 0 | 7465 |
| `/EquipBreak` | EquipBreakRequest / EquipBreakResponse | 1 | 1 / 0 | 7334 |
| `/EquipInfo` | EquipInfoRequest / EquipInfoResponse | 1 | 1 / 0 | 6224 |
| `/EquipPresetInfo` | EquipPresetInfoRequest / EquipPresetInfoResponse | 1 | 1 / 0 | 6229 |
| `/EquipSequenceSmelting` | EquipSequenceSmeltingRequest / EquipSequenceSmeltingResponse | 5 | 5 / 0 | 7475, 7476, 7477, 7478, 7479 |
| `/EquipUpgradeToBreakAuto` | EquipUpgradeToBreakAutoRequest / EquipUpgradeToBreakAutoResponse | 1 | 1 / 0 | 7343 |
| `/EventExchangeInfo` | EventExchangeInfoRequest / EventExchangeInfoResponse | 1 | 0 / 1 | 6229 |
| `/EventHubInfo` | EventHubInfoRequest / EventHubInfoResponse | 1 | 1 / 0 | 6229 |
| `/EventMissionInfo` | EventMissionInfoRequest / EventMissionInfoResponse | 1 | 1 / 0 | 6234 |
| `/EventRewardHistory` | EventRewardHistoryRequest / EventRewardHistoryResponse | 1 | 1 / 0 | 6240 |
| `/EventScheduleInfo` | EventScheduleInfoRequest / EventScheduleInfoResponse | 1 | 1 / 0 | 6212 |
| `/EvilCastleDailyReward` | EvilCastleDailyRewardRequest / EvilCastleDailyRewardResponse | 1 | 1 / 0 | 7272 |
| `/EvilCastleDailyRewardState` | EvilCastleDailyRewardStateRequest / EvilCastleDailyRewardStateResponse | 1 | 1 / 0 | 6229 |
| `/EvilCastleTowerInfo` | EvilCastleTowerInfoRequest / EvilCastleTowerInfoResponse | 1 | 1 / 0 | 6229 |
| `/FieldDeckInfo` | FieldDeckInfoRequest / FieldDeckInfoResponse | 5 | 5 / 0 | 6278, 6879, 7239, 7259, 7381 |
| `/FieldObjectInfo` | FieldObjectInfoRequest / FieldObjectInfoResponse | 5 | 1 / 4 | 6267, 6877, 7234, 7253, 7373 |
| `/FieldTrapInfo` | FieldTrapInfoRequest / FieldTrapInfoResponse | 5 | 0 / 5 | 6267, 6877, 7234, 7253, 7373 |
| `/FireWorksInfo` | FireWorksInfoRequest / FireWorksInfoResponse | 1 | 0 / 1 | 6229 |
| `/FishingCollectionInfo` | FishingCollectionInfoRequest / FishingCollectionInfoResponse | 1 | 1 / 0 | 6229 |
| `/FishingInfo` | FishingInfoRequest / FishingInfoResponse | 1 | 1 / 0 | 6229 |
| `/FishingItemInfo` | FishingItemInfoRequest / FishingItemInfoResponse | 1 | 1 / 0 | 6245 |
| `/FishingTrapCumulativeReward` | FishingTrapCumulativeRewardRequest / FishingTrapCumulativeRewardResponse | 1 | 1 / 0 | 6839 |
| `/FishingTrapInfo` | FishingTrapInfoRequest / FishingTrapInfoResponse | 2 | 2 / 0 | 6229, 6836 |
| `/FriendInfoList` | FriendInfoListRequest / FriendInfoListResponse | 1 | 1 / 0 | 6229 |
| `/FriendshipCounseling` | FriendshipCounselingRequest / FriendshipCounselingResponse | 1 | 1 / 0 | 7487 |
| `/FriendshipInfo` | FriendshipInfoRequest / FriendshipInfoResponse | 1 | 1 / 0 | 6229 |
| `/FriendshipSpecialEpisodeInfo` | FriendshipSpecialEpisodeInfoRequest / FriendshipSpecialEpisodeInfoResponse | 1 | 1 / 0 | 6229 |
| `/GachaBuy` | GachaBuyRequest / GachaBuyResponse | 2 | 2 / 0 | 6861, 6868 |
| `/GachaInfo` | GachaInfoRequest / GachaInfoResponse | 1 | 1 / 0 | 6239 |
| `/GuildInfo` | GuildInfoRequest / GuildInfoResponse | 1 | 1 / 0 | 7491 |
| `/GuildInitInfo` | GuildInitInfoRequest / GuildInitInfoResponse | 1 | 1 / 0 | 6229 |
| `/GuildNoticeInfo` | GuildNoticeInfoRequest / GuildNoticeInfoResponse | 1 | 0 / 1 | 7492 |
| `/GuildRaidSeasonReward` | GuildRaidSeasonRewardRequest / GuildRaidSeasonRewardResponse | 1 | 1 / 0 | 6229 |
| `/HuntDispatch` | HuntDispatchRequest / HuntDispatchResponse | 3 | 3 / 0 | 7292, 7297, 7299 |
| `/HuntDispatchInfo` | HuntDispatchInfoRequest / HuntDispatchInfoResponse | 1 | 1 / 0 | 6231 |
| `/HuntingGroundInfo` | HuntingGroundInfoRequest / HuntingGroundInfoResponse | 1 | 1 / 0 | 7290 |
| `/HuntingGroundInfoList` | HuntingGroundInfoListRequest / HuntingGroundInfoListResponse | 1 | 1 / 0 | 6830 |
| `/IdCardPresetInfo` | IdCardPresetInfoRequest / IdCardPresetInfoResponse | 1 | 0 / 1 | 6229 |
| `/ItemInfo` | ItemInfoRequest / ItemInfoResponse | 1 | 1 / 0 | 6229 |
| `/LifeHelperRewardInfo` | LifeHelperRewardInfoRequest / LifeHelperRewardInfoResponse | 1 | 1 / 0 | 6837 |
| `/LifeUserInfo` | LifeUserInfoRequest / LifeUserInfoResponse | 1 | 0 / 1 | 6229 |
| `/LoginEvent` | LoginEventRequest / LoginEventResponse | 1 | 0 / 1 | 6218 |
| `/LoginUser` | LoginUserRequest / LoginUserResponse | 1 | 1 / 0 | 6211 |
| `/MailHistoryInfo` | MailHistoryInfoRequest / MailHistoryInfoResponse | 2 | 2 / 0 | 7496, 7500 |
| `/MailInfo` | MailInfoRequest / MailInfoResponse | 3 | 2 / 1 | 6229, 7494, 7498 |
| `/MasterTitleInfo` | MasterTitleInfoRequest / MasterTitleInfoResponse | 1 | 1 / 0 | 6229 |
| `/MiniEventHubInfo` | MiniEventHubInfoRequest / MiniEventHubInfoResponse | 6 | 0 / 6 | 6229, 6832, 6859, 7242, 7303, 7442 |
| `/MiniGameDefenseInfo` | MiniGameDefenseInfoRequest / MiniGameDefenseInfoResponse | 1 | 1 / 0 | 6229 |
| `/MiniGameHubInfo` | MiniGameHubInfoRequest / MiniGameHubInfoResponse | 1 | 1 / 0 | 6229 |
| `/MiniGameRouletteDraw` | MiniGameRouletteDrawRequest / MiniGameRouletteDrawResponse | 2 | 2 / 0 | 7507, 7513 |
| `/MiniGameRouletteInfo` | MiniGameRouletteInfoRequest / MiniGameRouletteInfoResponse | 2 | 2 / 0 | 6244, 7506 |
| `/MissionClear` | MissionClearRequest / MissionClearResponse | 8 | 8 / 0 | 7244, 7304, 7311, 7353, 7356, 7361, 7448, 7505 |
| `/MissionInfo` | MissionInfoRequest / MissionInfoResponse | 1 | 1 / 0 | 6238 |
| `/MissionSectionReward` | MissionSectionRewardRequest / MissionSectionRewardResponse | 2 | 2 / 0 | 7306, 7449 |
| `/MonsterHuntDeckInfo` | MonsterHuntDeckInfoRequest / MonsterHuntDeckInfoResponse | 2 | 2 / 0 | 6247, 7224 |
| `/MonsterHuntPresetInfo` | MonsterHuntPresetInfoRequest / MonsterHuntPresetInfoResponse | 1 | 0 / 1 | 7223 |
| `/MonsterHuntScheduleInfo` | MonsterHuntScheduleInfoRequest / MonsterHuntScheduleInfoResponse | 1 | 1 / 0 | 6229 |
| `/MonsterHuntUserInfo` | MonsterHuntUserInfoRequest / MonsterHuntUserInfoResponse | 1 | 1 / 0 | 6229 |
| `/MonsterInfo` | MonsterInfoRequest / MonsterInfoResponse | 3 | 3 / 0 | 6272, 7235, 7255 |
| `/MyLikeInfo` | MyLikeInfoRequest / MyLikeInfoResponse | 1 | 0 / 1 | 6229 |
| `/MyRoomItemInfo` | MyRoomItemInfoRequest / MyRoomItemInfoResponse | 1 | 1 / 0 | 6229 |
| `/MyRoomUserInfo` | MyRoomUserInfoRequest / MyRoomUserInfoResponse | 1 | 1 / 0 | 7307 |
| `/NoticeInfo` | NoticeInfoRequest / NoticeInfoResponse | 3 | 3 / 0 | 6214, 6217, 6835 |
| `/PackEventBattleInfo` | PackEventBattleInfoRequest / PackEventBattleInfoResponse | 1 | 1 / 0 | 6243 |
| `/PackEventStoryInfo` | PackEventStoryInfoRequest / PackEventStoryInfoResponse | 1 | 0 / 1 | 6241 |
| `/PackInGameInfo` | PackInGameInfoRequest / PackInGameInfoResponse | 5 | 5 / 0 | 6267, 6877, 7234, 7253, 7373 |
| `/PackInfo` | PackInfoRequest / PackInfoResponse | 1 | 1 / 0 | 6229 |
| `/PackPreviewInfo` | PackPreviewInfoRequest / PackPreviewInfoResponse | 3 | 3 / 0 | 6265, 7250, 7369 |
| `/PassInfo` | PassInfoRequest / PassInfoResponse | 1 | 1 / 0 | 6229 |
| `/PassReward` | PassRewardRequest / PassRewardResponse | 4 | 4 / 0 | 7245, 7354, 7358, 7362 |
| `/PersonalInfo` | PersonalInfoRequest / PersonalInfoResponse | 1 | 0 / 1 | 6229 |
| `/PictorialBookInfo` | PictorialBookInfoRequest / PictorialBookInfoResponse | 1 | 1 / 0 | 6249 |
| `/PresetInfo` | PresetInfoRequest / PresetInfoResponse | 1 | 1 / 0 | 6229 |
| `/PresetUse` | PresetUseRequest / PresetUseResponse | 1 | 1 / 0 | 7439 |
| `/PrestigeSkinInfo` | PrestigeSkinInfoRequest / PrestigeSkinInfoResponse | 1 | 1 / 0 | 6229 |
| `/PvpBattleDeckInfo` | PvpBattleDeckInfoRequest / PvpBattleDeckInfoResponse | 1 | 1 / 0 | 7378 |
| `/PvpBattleEnd` | PvpBattleEndRequest / PvpBattleEndResponse | 1 | 1 / 0 | 7425 |
| `/PvpBattleHistory` | PvpBattleHistoryRequest / PvpBattleHistoryResponse | 2 | 2 / 0 | 7370, 7437 |
| `/PvpBattleMatching` | PvpBattleMatchingRequest / PvpBattleMatchingResponse | 1 | 1 / 0 | 7391 |
| `/PvpBattleOnceRewardInfo` | PvpBattleOnceRewardInfoRequest / PvpBattleOnceRewardInfoResponse | 1 | 1 / 0 | 7380 |
| `/PvpBattleUserInfo` | PvpBattleUserInfoRequest / PvpBattleUserInfoResponse | 2 | 2 / 0 | 6229, 7435 |
| `/QuestMaxClearInfo` | QuestMaxClearInfoRequest / QuestMaxClearInfoResponse | 1 | 1 / 0 | 6229 |
| `/RecipeInfo` | RecipeInfoRequest / RecipeInfoResponse | 1 | 1 / 0 | 6229 |
| `/RoomChatReportAndBlockInfo` | RoomChatReportAndBlockInfoRequest / RoomChatReportAndBlockInfoResponse | 1 | 1 / 0 | 6229 |
| `/RootSortIdInfo` | RootSortIdInfoRequest / RootSortIdInfoResponse | 1 | 1 / 0 | 6229 |
| `/SaveTotalBattlePower` | SaveTotalBattlePowerRequest / SaveTotalBattlePowerResponse | 1 | 1 / 0 | 6276 |
| `/SaveUserPosition` | SaveUserPositionRequest / SaveUserPositionResponse | 2 | 0 / 2 | 7302, 7372 |
| `/ScheduleInfo` | ScheduleInfoRequest / ScheduleInfoResponse | 1 | 1 / 0 | 6221 |
| `/SeasonRewardInfo` | SeasonRewardInfoRequest / SeasonRewardInfoResponse | 1 | 1 / 0 | 6229 |
| `/ServerNowTime` | ServerNowTimeRequest / ServerNowTimeResponse | 3 | 3 / 0 | 6596, 7284, 7331 |
| `/SkyWayInfo` | SkyWayInfoRequest / SkyWayInfoResponse | 1 | 1 / 0 | 6267 |
| `/SkyWayScheduleInfo` | SkyWayScheduleInfoRequest / SkyWayScheduleInfoResponse | 1 | 1 / 0 | 6267 |
| `/SpineInteractionAchievementInfo` | SpineInteractionAchievementInfoRequest / SpineInteractionAchievementInfoResponse | 1 | 1 / 0 | 6229 |
| `/SquareReward` | SquareRewardRequest / SquareRewardResponse | 1 | 1 / 0 | 7265 |
| `/SquareRewardInfo` | SquareRewardInfoRequest / SquareRewardInfoResponse | 1 | 1 / 0 | 7261 |
| `/StatueHitInfo` | StatueHitInfoRequest / StatueHitInfoResponse | 1 | 1 / 0 | 7262 |
| `/StatueObjectReward` | StatueObjectRewardRequest / StatueObjectRewardResponse | 1 | 1 / 0 | 7388 |
| `/SupporterBattleInfo` | SupporterBattleInfoRequest / SupporterBattleInfoResponse | 5 | 5 / 0 | 6882, 6927, 6969, 6995, 7013 |
| `/TodayQuestInfo` | TodayQuestInfoRequest / TodayQuestInfoResponse | 2 | 2 / 0 | 7256, 7376 |
| `/TotalWarReward` | TotalWarRewardRequest / TotalWarRewardResponse | 1 | 1 / 0 | 7269 |
| `/TotalWarRewardState` | TotalWarRewardStateRequest / TotalWarRewardStateResponse | 1 | 1 / 0 | 6229 |
| `/TutorialInfo` | TutorialInfoRequest / TutorialInfoResponse | 1 | 1 / 0 | 6229 |
| `/WaypointInfo` | WaypointInfoRequest / WaypointInfoResponse | 2 | 0 / 2 | 7258, 7382 |
