# 授权后的真实接口验证

用户已明确授权本轮所有资源消耗。每次变更单次提交；没有重放旧战果。

已实现 149 条业务路径；Python 真实发送 221 次请求，尝试 135 条路径，其中 129 条至少一次业务码 0。
业务码 0、合法空确认、业务效果已确认分别记录；客户端抓包成功不冒充 Python 独立执行成功。

结合本轮客户端真实操作，共 143 条路径取得业务码0；本轮未取得成功的路径：/CafeteriaRegularCostumeInteractionAllReward、/EvilCastleDailyReward、/MailOpen、/SquareReward、/StatueObjectReward、/TotalWarReward。
其中邮件本轮没有可领附件，但此前项目已实际领取9封并确认清空；其余5项奖励请求被服务器按当前条件拒绝。
离线回放 492 组通过，12 批次/158 子项通过；542个当前协议消息wire匹配，56项回归通过。

## 本轮资源与状态

券抽 1 次、轮盘 1 次、精炼 1 次、自动强化 1 件（3 次尝试，6→7级）、分解 1 件、扫荡 1 次、角色成长 1 次（1→8级）、潜能节点 1 个、酒馆招募 1 次。
已报告或表中确认的费用：精炼 80 金币及 30 个材料10；强化 87 金币；节点 30000 金币及 50 个材料115；扫荡表中费用6点体力。
券1000、招募契约1004、轮盘券2063、成长材料7各净减少1；材料115净减少50。净库存变化还包括奖励，详见 JSON。
未持久化本轮开始时钱包余额，因此不把请求费用合计当作金币/钻石/体力的前后净余额核对结果。

## 逐接口证据

| 路径 | Python真实尝试 | Python业务码0 | 本轮客户端抓包 | 返回业务码 |
| --- | --- | --- | --- | --- |
| /AchievementClear | 是 | 是 | 否 | {"0": 1} |
| /AchievementInfo | 是 | 是 | 是 | {"0": 3} |
| /ActiveMap | 否 | 否 | 是 | {} |
| /AllCharRefresh | 是 | 是 | 是 | {"0": 1} |
| /Attendance | 是 | 是 | 是 | {"0": 1} |
| /AttendanceInfo | 是 | 是 | 是 | {"0": 1} |
| /AvatarInfo | 是 | 是 | 是 | {"0": 1} |
| /AvatarShopWishListInfo | 是 | 是 | 是 | {"0": 1} |
| /BalanceVersionCheck | 是 | 是 | 是 | {"0": 1} |
| /BattleEnd | 否 | 否 | 是 | {} |
| /BattleEnter | 否 | 否 | 是 | {} |
| /BattleExit | 否 | 否 | 是 | {} |
| /BattleRecordInfo | 是 | 是 | 否 | {"0": 1} |
| /BattleStart | 否 | 否 | 是 | {} |
| /BattleVerifyState | 是 | 是 | 是 | {"0": 1} |
| /CafeteriaCumulativeReward | 是 | 是 | 否 | {"0": 1} |
| /CafeteriaInfo | 是 | 是 | 是 | {"0": 1} |
| /CafeteriaRegularCostumeInteractionAllReward | 是 | 否 | 否 | {"2": 1} |
| /CafeteriaRegularCostumeNoteInfo | 是 | 是 | 是 | {"0": 1} |
| /CashBonusInfo | 是 | 是 | 是 | {"0": 1} |
| /CashMailInfo | 是 | 是 | 是 | {"0": 1} |
| /CashShopInfo | 是 | 是 | 是 | {"0": 1} |
| /CharAwakeInfo | 是 | 是 | 是 | {"0": 1} |
| /CharGrowth | 是 | 是 | 否 | {"0": 1} |
| /CharInfo | 是 | 是 | 是 | {"0": 11} |
| /CharPartnerInfo | 是 | 是 | 是 | {"0": 1} |
| /CharScoutInfo | 是 | 是 | 是 | {"0": 3} |
| /CharSpecialScoutBuy | 是 | 是 | 否 | {"0": 1} |
| /ChargeCostInfo | 是 | 是 | 是 | {"0": 1} |
| /ColosseumUserInfo | 是 | 是 | 是 | {"0": 1} |
| /CommunityRewardInfo | 是 | 是 | 是 | {"0": 1} |
| /CostumeInfo | 是 | 是 | 是 | {"0": 7} |
| /CostumeNodeActivation | 是 | 是 | 否 | {"0": 1} |
| /DailyStoryInfo | 是 | 是 | 是 | {"0": 1} |
| /DatingEpisodeClear | 是 | 否 | 是 | {"4": 1} |
| /DatingInfo | 是 | 是 | 是 | {"0": 4} |
| /DatingMessageUpdate | 是 | 是 | 是 | {"0": 1} |
| /DeckCostumeSettingInfo | 是 | 是 | 是 | {"0": 1} |
| /DeckInfo | 是 | 是 | 是 | {"0": 3} |
| /DeckSave | 否 | 否 | 是 | {} |
| /DispatchInfo | 是 | 是 | 是 | {"0": 1} |
| /EquipBatchUse | 是 | 是 | 否 | {"0": 1} |
| /EquipBreak | 是 | 是 | 否 | {"0": 1} |
| /EquipInfo | 是 | 是 | 是 | {"0": 11} |
| /EquipPresetInfo | 是 | 是 | 是 | {"0": 1} |
| /EquipSequenceSmelting | 是 | 是 | 否 | {"0": 1} |
| /EquipUpgradeToBreakAuto | 是 | 是 | 否 | {"0": 1} |
| /EventExchangeInfo | 是 | 是 | 是 | {"0": 1} |
| /EventHubInfo | 是 | 是 | 是 | {"0": 1} |
| /EventMissionInfo | 是 | 是 | 是 | {"0": 1} |
| /EventRewardHistory | 是 | 是 | 是 | {"0": 1} |
| /EventScheduleInfo | 是 | 是 | 是 | {"0": 1} |
| /EvilCastleDailyReward | 是 | 否 | 否 | {"1": 1} |
| /EvilCastleDailyRewardState | 是 | 是 | 是 | {"0": 1} |
| /EvilCastleTowerInfo | 是 | 是 | 是 | {"0": 1} |
| /FieldDeckInfo | 是 | 是 | 是 | {"0": 1} |
| /FieldObjectInfo | 是 | 是 | 是 | {"0": 1} |
| /FieldObjectReward | 否 | 否 | 是 | {} |
| /FieldTrapInfo | 是 | 是 | 是 | {"0": 1} |
| /FireWorksInfo | 是 | 是 | 是 | {"0": 1} |
| /FishingCollectionInfo | 是 | 是 | 是 | {"0": 1} |
| /FishingInfo | 是 | 是 | 是 | {"0": 1} |
| /FishingItemInfo | 是 | 是 | 是 | {"0": 1} |
| /FishingTrapCumulativeReward | 是 | 是 | 否 | {"0": 1} |
| /FishingTrapInfo | 是 | 是 | 是 | {"0": 2} |
| /FriendInfoList | 是 | 是 | 是 | {"0": 1} |
| /FriendshipCounseling | 是 | 是 | 否 | {"0": 1} |
| /FriendshipInfo | 是 | 是 | 是 | {"0": 3} |
| /FriendshipSpecialEpisodeInfo | 是 | 是 | 是 | {"0": 1} |
| /GachaBuy | 是 | 是 | 否 | {"0": 1} |
| /GachaInfo | 是 | 是 | 是 | {"0": 3} |
| /GuildInfo | 是 | 是 | 否 | {"0": 1} |
| /GuildInitInfo | 是 | 是 | 是 | {"0": 1} |
| /GuildNoticeInfo | 是 | 是 | 否 | {"0": 1} |
| /GuildRaidSeasonReward | 是 | 是 | 是 | {"0": 1} |
| /HuntDispatch | 是 | 是 | 否 | {"0": 1} |
| /HuntDispatchInfo | 是 | 是 | 是 | {"0": 3} |
| /HuntingGroundInfo | 是 | 是 | 否 | {"0": 1} |
| /HuntingGroundInfoList | 是 | 是 | 是 | {"0": 1} |
| /IdCardPresetInfo | 是 | 是 | 是 | {"0": 1} |
| /ItemInfo | 是 | 是 | 是 | {"0": 16} |
| /LifeHelperRewardInfo | 是 | 是 | 否 | {"0": 1} |
| /LifeUserInfo | 是 | 是 | 是 | {"0": 1} |
| /LoginEvent | 是 | 是 | 是 | {"0": 1} |
| /LoginUser | 是 | 是 | 是 | {"0": 1} |
| /MailHistoryInfo | 是 | 是 | 否 | {"0": 1} |
| /MailInfo | 是 | 是 | 是 | {"0": 2} |
| /MailOpen | 否 | 否 | 否 | {} |
| /MasterTitleInfo | 是 | 是 | 是 | {"0": 1} |
| /MiniEventHubInfo | 是 | 是 | 是 | {"0": 1} |
| /MiniGameDefenseInfo | 是 | 是 | 是 | {"0": 1} |
| /MiniGameHubInfo | 是 | 是 | 是 | {"0": 1} |
| /MiniGameRouletteDraw | 是 | 是 | 否 | {"0": 1} |
| /MiniGameRouletteInfo | 是 | 是 | 是 | {"0": 3, "-3": 1} |
| /MissionClear | 是 | 是 | 否 | {"0": 2} |
| /MissionInfo | 是 | 是 | 是 | {"0": 2} |
| /MissionSectionReward | 是 | 是 | 否 | {"0": 2} |
| /MonsterHuntDeckInfo | 是 | 是 | 是 | {"0": 1} |
| /MonsterHuntPresetInfo | 是 | 是 | 否 | {"0": 1} |
| /MonsterHuntScheduleInfo | 是 | 是 | 是 | {"0": 1} |
| /MonsterHuntUserInfo | 是 | 是 | 是 | {"0": 1} |
| /MonsterInfo | 是 | 是 | 是 | {"-9": 1, "0": 1} |
| /MyLikeInfo | 是 | 是 | 是 | {"0": 1} |
| /MyRoomItemInfo | 是 | 是 | 是 | {"0": 1} |
| /MyRoomUserInfo | 是 | 是 | 否 | {"0": 1} |
| /NoticeInfo | 是 | 是 | 是 | {"0": 1} |
| /PackEventBattleInfo | 是 | 是 | 是 | {"0": 1} |
| /PackEventStoryInfo | 是 | 是 | 是 | {"0": 1} |
| /PackInGameInfo | 是 | 是 | 是 | {"0": 5} |
| /PackInfo | 是 | 是 | 是 | {"0": 1} |
| /PackJamEvent | 否 | 否 | 是 | {} |
| /PackPreviewInfo | 是 | 是 | 是 | {"0": 1} |
| /PassInfo | 是 | 是 | 是 | {"0": 2} |
| /PassReward | 是 | 是 | 否 | {"0": 8, "-8": 7} |
| /PersonalInfo | 是 | 是 | 是 | {"0": 1} |
| /PictorialBookInfo | 是 | 是 | 是 | {"0": 1} |
| /PresetInfo | 是 | 是 | 是 | {"0": 1} |
| /PresetUse | 是 | 是 | 是 | {"0": 1} |
| /PrestigeSkinInfo | 是 | 是 | 是 | {"0": 1} |
| /PvpBattleDeckInfo | 是 | 是 | 是 | {"0": 1} |
| /PvpBattleEnd | 否 | 否 | 是 | {} |
| /PvpBattleHistory | 是 | 是 | 是 | {"0": 1} |
| /PvpBattleMatching | 否 | 否 | 是 | {} |
| /PvpBattleOnceRewardInfo | 是 | 是 | 是 | {"0": 1} |
| /PvpBattleUserInfo | 是 | 是 | 是 | {"0": 1} |
| /QuestClear | 否 | 否 | 是 | {} |
| /QuestMaxClearInfo | 是 | 是 | 是 | {"0": 1} |
| /QuestUpdate | 否 | 否 | 是 | {} |
| /RecipeInfo | 是 | 是 | 是 | {"0": 1} |
| /RoomChatReportAndBlockInfo | 是 | 是 | 是 | {"0": 1} |
| /RootSortIdInfo | 是 | 是 | 是 | {"0": 1} |
| /SaveTotalBattlePower | 否 | 否 | 是 | {} |
| /SaveUserPosition | 是 | 是 | 是 | {"-3": 1, "0": 1} |
| /ScheduleInfo | 是 | 是 | 是 | {"0": 1} |
| /SeasonRewardInfo | 是 | 是 | 是 | {"0": 1} |
| /ServerNowTime | 是 | 是 | 否 | {"0": 1} |
| /SkyWayInfo | 是 | 是 | 是 | {"0": 1} |
| /SkyWayScheduleInfo | 是 | 是 | 是 | {"0": 1} |
| /SpineInteractionAchievementInfo | 是 | 是 | 是 | {"0": 1} |
| /SquareReward | 是 | 否 | 否 | {"1": 1} |
| /SquareRewardInfo | 是 | 是 | 是 | {"0": 1} |
| /StatueHitInfo | 是 | 是 | 是 | {"0": 2} |
| /StatueObjectReward | 是 | 否 | 否 | {"2": 1} |
| /SupporterBattleInfo | 是 | 是 | 是 | {"0": 1} |
| /TodayQuestInfo | 是 | 是 | 是 | {"0": 1} |
| /TotalWarReward | 是 | 否 | 否 | {"1": 1} |
| /TotalWarRewardState | 是 | 是 | 是 | {"0": 1} |
| /TutorialInfo | 是 | 是 | 是 | {"0": 1} |
| /WaypointInfo | 是 | 是 | 是 | {"0": 1} |

## 证据位置

本机私有账本：`local-validation/2026-11-15/authorized-live/ledger.private.json`，包含每次请求参数、响应和前后查询，响应二进制另存。
本轮客户端核对：同目录 `client-audit/capture-audit.json`；逐接口参数、元数据 token 和观测顺序见 `captured_routes.json` 与接口清单。
此前 MailOpen 已真实领取9封，本轮邮箱为空，未伪造附件 ID 重复领取。
Fiddler 的 `isNetworkCaptureEnabled=false` 不能单独作为未捕获的依据。
