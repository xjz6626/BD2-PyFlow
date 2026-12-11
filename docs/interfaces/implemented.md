# 抓包接口实现与调用入口

**当前捕获的 149 条业务路径均已接入可调用接口，另有 BatchRequest 特殊封装。** 分为 20 个模块，提供请求构造、类型/字段校验、实际 HTTP 发送、对应响应解析及 Notify 读取；不是仅生成协议类。

总候选清单仍有 681 条，捕获集合覆盖不是全部客户端功能覆盖。最新授权消费后的逐接口状态、实际消耗和客户端辅助验证见 [authorized-live.md](authorized-live.md)。

## 验证结果

- 149 个模块方法，492 组真实抓包用例：从客户端字段 JSON 构造请求、加密/明文封装、模拟 HTTP 发送、解密及返回类型选择全部通过。12 个 BatchRequest、158 个子项通过。离线回放没有向游戏重放消费请求。
- 此前阶段 55 条不同查询路径联机业务码 0，其中43条有数据、12条为空分支；授权消费后的更多验证单独列于 authorized-live.md。空分支不算完整业务效果。
- MailOpen：本人客户端会话 11027 领取 1 封成功；项目旧会话返回 -6 后未发送领取，使用本人登录捕获中的当前令牌重新登录成功，原 claim_all_mail 实际领取剩余 9 封，返回 7 条物品记录和 3 条展示记录，复查总数 0。没有券/钻石/体力消费。
- 旧领取函数随后接入分页/条件过滤/领取后复查。更新后的邮件流程已用刚才 9 封的实际响应再做离线发送/解析验证，结果一致；没有重复领取。
- 最新协议及回归数量见授权验证报告；5 个历史声明排除，wire 核对无差异。

## Python 用法

使用项目已有登录得到的会话，或使用 game_workflows.connect(access_token) 创建新的项目会话。connect 会真实登录，可能顶掉客户端会话；不要在只想离线构造时调用它。

```python
from captured_api import CapturedAPI
from api_client import APIClient
from game_workflows import MailFlow

api = CapturedAPI(APIClient(user_key, session_cookie, owner_index))
characters = api.characters.char_info()  # 真实查询
inbox = api.mail.mail_info(select_count=100)

prepared = api.build("MailInfo", select_count=100)  # 离线，不发包
payload = prepared.serialize()
response = api.execute(prepared)                  # 明确执行时才发包
```

每个实际方法名及字段可通过 interface_cli list / describe 查询。嵌套 ItemDBInfo 支持客户端的 inven_index/id/count，亦支持项目保留的 item_unique_id/item_id/item_count；始终按 field 1/2/4 编码。未知字段、错误消息类型及无效关键参数在发包前拒绝。seq 由原有持久化会话分配器维护，不能从抓包复制为新请求序号。

## 命令行

在项目根目录运行：

```powershell
& .\.venv\Scripts\python.exe -X utf8 backend\interface_cli.py list
& .\.venv\Scripts\python.exe -X utf8 backend\interface_cli.py describe MailOpen
& .\.venv\Scripts\python.exe -X utf8 backend\interface_cli.py prepare MailInfo
```

`prepare` 不发包。`call 路径名 --params-file 本机参数文件.json` 会真实发送，参数文件不含 seq；结果默认保存到忽略目录 local-validation，凭证字段不输出。`workflow mail/dispatch/cafeteria` 是明确执行相应流程，不应当作通用离线测试命令。没有“一键重放所有消费接口”的命令。

## 已接入的业务编排

| 类型 | 实现与边界 |
| --- | --- |
| 邮件 | MailFlow：按真实最大/末尾库存游标分页，区分空分页和 total_count，过滤已领/过期/无附件，分批领取后复查，保留老函数返回类型 |
| 普通战斗 | BattleFlow：Enter → SupporterInfo → Start → VerifyState → End；start_provider/result_provider 必须提供当前真实数据，检查结算一致性 |
| 竞技场 | PvpFlow：Matching → VerifyState → End → Exit，明确票倍率，不套普通 BattleStart 流程 |
| 装备 | EquipmentFlow：拥有/保护条件检查、每批最多 100 件分解与删除确认；精炼/自动升级后查询，保留实际 try_count、费用和 result_type；预设使用、批量穿脱后查询 |
| 角色/潜能 | GrowthFlow：从当前拥有库存选择准确数量的材料，拒绝不足、锁定、过期材料，角色成长/节点激活后重查 |
| 派遣/任务/通行证/食堂 | RewardFlow：读取当前条件与组 ID、领取一次、查询后状态；不从旧配置猜活动/通行证 ID |
| 约会 | DatingFlow：按调用方给出的当前消息顺序推进，异常立即读状态并停止，章节结算后复查 |
| 轮盘 | RouletteFlow：先核对当前活动日程，使用当前库存的显式材料/次数，提交后重读状态 |

完整战斗模拟/战果计算引擎尚未实现；接口编排通过不意味着能凭空自动完成战斗。费用/材料选取需要当前设计表或业务调用方提供，不能把抓包中的库存 ID、金币成本或战斗结果固定成默认值。

## 传输与失败行为

普通请求复用现有 AES/会话；LoginUser/JoinUser 使用固定客户端登录加密并更新会话；ServerNowTime/NoticeInfo 等白名单使用明文 Base64 protobuf；BatchRequest 是独立加密 JSON 数组。普通和批量返回的 Notify 均解析并保存在 client.last_notify / last_batch_notifications。

新接口绑定统一单次提交，变更结果不确定时业务流程先读取状态并抛出带 reconciliation_required 的异常，不自动再次消费。空响应仅表示空确认或空查询分支，不能伪造奖励或宣称资产已改变。

## 模块

| 模块 | 接口数 |
| --- | ---: |
| `account` | 17 |
| `battle` | 7 |
| `cafeteria` | 4 |
| `characters` | 13 |
| `collection` | 7 |
| `dating` | 6 |
| `dispatch` | 5 |
| `equipment` | 8 |
| `events` | 10 |
| `fishing` | 5 |
| `gacha` | 2 |
| `guild` | 4 |
| `housing` | 4 |
| `mail` | 4 |
| `map` | 20 |
| `minigames` | 4 |
| `missions` | 7 |
| `pvp` | 6 |
| `raids` | 9 |
| `session` | 7 |

## 逐接口调用与验证

| 路径 | Python 方法 | 抓包用例 | 本轮 Python 联机状态 |
| --- | --- | ---: | --- |
| `/AchievementClear` | `api.missions.achievement_clear` | 1 | business success, data returned |
| `/AchievementInfo` | `api.missions.achievement_info` | 2 | business success, data returned |
| `/ActiveMap` | `api.map.active_map` | 2 | not re-executed by Python; client capture and mocked HTTP verified |
| `/AllCharRefresh` | `api.characters.all_char_refresh` | 4 | business success, data returned |
| `/Attendance` | `api.account.attendance` | 2 | business success, data returned |
| `/AttendanceInfo` | `api.account.attendance_info` | 2 | business success, data returned |
| `/AvatarInfo` | `api.collection.avatar_info` | 2 | business success, data returned |
| `/AvatarShopWishListInfo` | `api.collection.avatar_shop_wish_list_info` | 2 | business accepted, empty branch |
| `/BalanceVersionCheck` | `api.session.balance_version_check` | 2 | business accepted, empty branch |
| `/BattleEnd` | `api.battle.battle_end` | 6 | not re-executed by Python; client capture and mocked HTTP verified |
| `/BattleEnter` | `api.battle.battle_enter` | 6 | not re-executed by Python; client capture and mocked HTTP verified |
| `/BattleExit` | `api.battle.battle_exit` | 4 | not re-executed by Python; client capture and mocked HTTP verified |
| `/BattleRecordInfo` | `api.battle.battle_record_info` | 1 | business success, data returned |
| `/BattleStart` | `api.battle.battle_start` | 10 | not re-executed by Python; client capture and mocked HTTP verified |
| `/BattleVerifyState` | `api.battle.battle_verify_state` | 8 | business success, data returned |
| `/CafeteriaCumulativeReward` | `api.cafeteria.cafeteria_cumulative_reward` | 1 | business success, data returned |
| `/CafeteriaInfo` | `api.cafeteria.cafeteria_info` | 5 | business success, data returned |
| `/CafeteriaRegularCostumeInteractionAllReward` | `api.cafeteria.cafeteria_regular_costume_interaction_all_reward` | 1 | not re-executed by Python; client capture and mocked HTTP verified |
| `/CafeteriaRegularCostumeNoteInfo` | `api.cafeteria.cafeteria_regular_costume_note_info` | 3 | business success, data returned |
| `/CashBonusInfo` | `api.account.cash_bonus_info` | 2 | business accepted, empty branch |
| `/CashMailInfo` | `api.mail.cash_mail_info` | 5 | business accepted, empty branch |
| `/CashShopInfo` | `api.account.cash_shop_info` | 2 | business success, data returned |
| `/CharAwakeInfo` | `api.characters.char_awake_info` | 2 | business success, data returned |
| `/CharGrowth` | `api.characters.char_growth` | 1 | business success, data returned |
| `/CharInfo` | `api.characters.char_info` | 2 | business success, data returned |
| `/CharPartnerInfo` | `api.characters.char_partner_info` | 2 | business accepted, empty branch |
| `/CharScoutInfo` | `api.characters.char_scout_info` | 2 | business success, data returned |
| `/CharSpecialScoutBuy` | `api.characters.char_special_scout_buy` | 1 | business success, data returned |
| `/ChargeCostInfo` | `api.characters.charge_cost_info` | 2 | business success, data returned |
| `/ColosseumUserInfo` | `api.account.colosseum_user_info` | 2 | business success, data returned |
| `/CommunityRewardInfo` | `api.events.community_reward_info` | 2 | business success, data returned |
| `/CostumeInfo` | `api.characters.costume_info` | 2 | business success, data returned |
| `/CostumeNodeActivation` | `api.characters.costume_node_activation` | 2 | business accepted, empty branch |
| `/DailyStoryInfo` | `api.account.daily_story_info` | 2 | business success, data returned |
| `/DatingEpisodeClear` | `api.dating.dating_episode_clear` | 2 | not re-executed by Python; client capture and mocked HTTP verified |
| `/DatingInfo` | `api.dating.dating_info` | 2 | business success, data returned |
| `/DatingMessageUpdate` | `api.dating.dating_message_update` | 55 | business success, data returned |
| `/DeckCostumeSettingInfo` | `api.characters.deck_costume_setting_info` | 2 | business accepted, empty branch |
| `/DeckInfo` | `api.characters.deck_info` | 10 | business success, data returned |
| `/DeckSave` | `api.characters.deck_save` | 4 | not re-executed by Python; client capture and mocked HTTP verified |
| `/DispatchInfo` | `api.dispatch.dispatch_info` | 2 | business accepted, empty branch |
| `/EquipBatchUse` | `api.equipment.equip_batch_use` | 1 | business success, data returned |
| `/EquipBreak` | `api.equipment.equip_break` | 1 | business success, data returned |
| `/EquipInfo` | `api.equipment.equip_info` | 2 | business success, data returned |
| `/EquipPresetInfo` | `api.equipment.equip_preset_info` | 2 | business success, data returned |
| `/EquipSequenceSmelting` | `api.equipment.equip_sequence_smelting` | 5 | business success, data returned |
| `/EquipUpgradeToBreakAuto` | `api.equipment.equip_upgrade_to_break_auto` | 1 | business success, data returned |
| `/EventExchangeInfo` | `api.events.event_exchange_info` | 2 | business accepted, empty branch |
| `/EventHubInfo` | `api.events.event_hub_info` | 2 | business success, data returned |
| `/EventMissionInfo` | `api.events.event_mission_info` | 2 | business success, data returned |
| `/EventRewardHistory` | `api.events.event_reward_history` | 2 | business success, data returned |
| `/EventScheduleInfo` | `api.events.event_schedule_info` | 2 | business success, data returned |
| `/EvilCastleDailyReward` | `api.raids.evil_castle_daily_reward` | 1 | not re-executed by Python; client capture and mocked HTTP verified |
| `/EvilCastleDailyRewardState` | `api.raids.evil_castle_daily_reward_state` | 2 | business accepted, empty branch |
| `/EvilCastleTowerInfo` | `api.raids.evil_castle_tower_info` | 2 | business success, data returned |
| `/FieldDeckInfo` | `api.map.field_deck_info` | 10 | business success, data returned |
| `/FieldObjectInfo` | `api.map.field_object_info` | 10 | business accepted, empty branch |
| `/FieldObjectReward` | `api.map.field_object_reward` | 3 | not re-executed by Python; client capture and mocked HTTP verified |
| `/FieldTrapInfo` | `api.map.field_trap_info` | 10 | business accepted, empty branch |
| `/FireWorksInfo` | `api.events.fire_works_info` | 2 | business accepted, empty branch |
| `/FishingCollectionInfo` | `api.fishing.fishing_collection_info` | 2 | business success, data returned |
| `/FishingInfo` | `api.fishing.fishing_info` | 2 | business success, data returned |
| `/FishingItemInfo` | `api.fishing.fishing_item_info` | 2 | business success, data returned |
| `/FishingTrapCumulativeReward` | `api.fishing.fishing_trap_cumulative_reward` | 1 | business success, data returned |
| `/FishingTrapInfo` | `api.fishing.fishing_trap_info` | 3 | business success, data returned |
| `/FriendInfoList` | `api.account.friend_info_list` | 2 | business success, data returned |
| `/FriendshipCounseling` | `api.dating.friendship_counseling` | 1 | business success, data returned |
| `/FriendshipInfo` | `api.dating.friendship_info` | 2 | business success, data returned |
| `/FriendshipSpecialEpisodeInfo` | `api.dating.friendship_special_episode_info` | 2 | business success, data returned |
| `/GachaBuy` | `api.gacha.gacha_buy` | 2 | business success, data returned |
| `/GachaInfo` | `api.gacha.gacha_info` | 2 | business success, data returned |
| `/GuildInfo` | `api.guild.guild_info` | 1 | business success, data returned |
| `/GuildInitInfo` | `api.guild.guild_init_info` | 2 | business success, data returned |
| `/GuildNoticeInfo` | `api.guild.guild_notice_info` | 1 | business accepted, empty branch |
| `/GuildRaidSeasonReward` | `api.guild.guild_raid_season_reward` | 2 | business success, data returned |
| `/HuntDispatch` | `api.dispatch.hunt_dispatch` | 3 | business success, data returned |
| `/HuntDispatchInfo` | `api.dispatch.hunt_dispatch_info` | 2 | business success, data returned |
| `/HuntingGroundInfo` | `api.dispatch.hunting_ground_info` | 1 | business success, data returned |
| `/HuntingGroundInfoList` | `api.dispatch.hunting_ground_info_list` | 2 | business success, data returned |
| `/IdCardPresetInfo` | `api.collection.id_card_preset_info` | 2 | business accepted, empty branch |
| `/ItemInfo` | `api.account.item_info` | 2 | business success, data returned |
| `/LifeHelperRewardInfo` | `api.housing.life_helper_reward_info` | 1 | business success, data returned |
| `/LifeUserInfo` | `api.housing.life_user_info` | 2 | business accepted, empty branch |
| `/LoginEvent` | `api.session.login_event` | 2 | business accepted, empty branch |
| `/LoginUser` | `api.session.login_user` | 2 | business success, data returned |
| `/MailHistoryInfo` | `api.mail.mail_history_info` | 3 | business success, data returned |
| `/MailInfo` | `api.mail.mail_info` | 6 | business accepted, empty branch |
| `/MailOpen` | `api.mail.mail_open` | 1 | legacy mail claim success; updated workflow checked offline against same actual responses |
| `/MasterTitleInfo` | `api.account.master_title_info` | 2 | business success, data returned |
| `/MiniEventHubInfo` | `api.events.mini_event_hub_info` | 14 | business accepted, empty branch |
| `/MiniGameDefenseInfo` | `api.minigames.mini_game_defense_info` | 2 | business success, data returned |
| `/MiniGameHubInfo` | `api.minigames.mini_game_hub_info` | 2 | business success, data returned |
| `/MiniGameRouletteDraw` | `api.minigames.mini_game_roulette_draw` | 2 | business success, data returned |
| `/MiniGameRouletteInfo` | `api.minigames.mini_game_roulette_info` | 4 | business success, data returned |
| `/MissionClear` | `api.missions.mission_clear` | 8 | business success, data returned |
| `/MissionInfo` | `api.missions.mission_info` | 2 | business success, data returned |
| `/MissionSectionReward` | `api.missions.mission_section_reward` | 2 | business accepted, empty branch |
| `/MonsterHuntDeckInfo` | `api.raids.monster_hunt_deck_info` | 3 | business success, data returned |
| `/MonsterHuntPresetInfo` | `api.raids.monster_hunt_preset_info` | 1 | business accepted, empty branch |
| `/MonsterHuntScheduleInfo` | `api.raids.monster_hunt_schedule_info` | 2 | business success, data returned |
| `/MonsterHuntUserInfo` | `api.raids.monster_hunt_user_info` | 2 | business success, data returned |
| `/MonsterInfo` | `api.map.monster_info` | 6 | business success, data returned |
| `/MyLikeInfo` | `api.collection.my_like_info` | 2 | business accepted, empty branch |
| `/MyRoomItemInfo` | `api.housing.my_room_item_info` | 2 | business success, data returned |
| `/MyRoomUserInfo` | `api.housing.my_room_user_info` | 1 | business success, data returned |
| `/NoticeInfo` | `api.session.notice_info` | 5 | business success, data returned |
| `/PackEventBattleInfo` | `api.map.pack_event_battle_info` | 2 | business success, data returned |
| `/PackEventStoryInfo` | `api.map.pack_event_story_info` | 2 | business accepted, empty branch |
| `/PackInGameInfo` | `api.map.pack_in_game_info` | 10 | business success, data returned |
| `/PackInfo` | `api.map.pack_info` | 2 | business success, data returned |
| `/PackJamEvent` | `api.map.pack_jam_event` | 1 | not re-executed by Python; client capture and mocked HTTP verified |
| `/PackPreviewInfo` | `api.map.pack_preview_info` | 8 | business success, data returned |
| `/PassInfo` | `api.missions.pass_info` | 2 | business success, data returned |
| `/PassReward` | `api.missions.pass_reward` | 4 | business success, data returned |
| `/PersonalInfo` | `api.account.personal_info` | 2 | business accepted, empty branch |
| `/PictorialBookInfo` | `api.collection.pictorial_book_info` | 2 | business success, data returned |
| `/PresetInfo` | `api.equipment.preset_info` | 2 | business success, data returned |
| `/PresetUse` | `api.equipment.preset_use` | 2 | business success, data returned |
| `/PrestigeSkinInfo` | `api.collection.prestige_skin_info` | 2 | business success, data returned |
| `/PvpBattleDeckInfo` | `api.pvp.pvp_battle_deck_info` | 2 | business success, data returned |
| `/PvpBattleEnd` | `api.pvp.pvp_battle_end` | 2 | not re-executed by Python; client capture and mocked HTTP verified |
| `/PvpBattleHistory` | `api.pvp.pvp_battle_history` | 4 | business success, data returned |
| `/PvpBattleMatching` | `api.pvp.pvp_battle_matching` | 2 | not re-executed by Python; client capture and mocked HTTP verified |
| `/PvpBattleOnceRewardInfo` | `api.pvp.pvp_battle_once_reward_info` | 2 | business success, data returned |
| `/PvpBattleUserInfo` | `api.pvp.pvp_battle_user_info` | 4 | business success, data returned |
| `/QuestClear` | `api.map.quest_clear` | 5 | not re-executed by Python; client capture and mocked HTTP verified |
| `/QuestMaxClearInfo` | `api.map.quest_max_clear_info` | 2 | business success, data returned |
| `/QuestUpdate` | `api.map.quest_update` | 5 | not re-executed by Python; client capture and mocked HTTP verified |
| `/RecipeInfo` | `api.account.recipe_info` | 2 | business success, data returned |
| `/RoomChatReportAndBlockInfo` | `api.account.room_chat_report_and_block_info` | 2 | business success, data returned |
| `/RootSortIdInfo` | `api.account.root_sort_id_info` | 2 | business success, data returned |
| `/SaveTotalBattlePower` | `api.session.save_total_battle_power` | 2 | not re-executed by Python; client capture and mocked HTTP verified |
| `/SaveUserPosition` | `api.map.save_user_position` | 11 | business accepted, empty branch |
| `/ScheduleInfo` | `api.session.schedule_info` | 2 | business success, data returned |
| `/SeasonRewardInfo` | `api.account.season_reward_info` | 2 | business success, data returned |
| `/ServerNowTime` | `api.session.server_now_time` | 13 | business success, data returned |
| `/SkyWayInfo` | `api.account.sky_way_info` | 2 | business success, data returned |
| `/SkyWayScheduleInfo` | `api.account.sky_way_schedule_info` | 2 | business success, data returned |
| `/SpineInteractionAchievementInfo` | `api.collection.spine_interaction_achievement_info` | 2 | business success, data returned |
| `/SquareReward` | `api.events.square_reward` | 1 | not re-executed by Python; client capture and mocked HTTP verified |
| `/SquareRewardInfo` | `api.events.square_reward_info` | 2 | business accepted, empty branch |
| `/StatueHitInfo` | `api.map.statue_hit_info` | 2 | business success, data returned |
| `/StatueObjectReward` | `api.map.statue_object_reward` | 1 | not re-executed by Python; client capture and mocked HTTP verified |
| `/SupporterBattleInfo` | `api.battle.supporter_battle_info` | 6 | business success, data returned |
| `/TodayQuestInfo` | `api.map.today_quest_info` | 6 | business success, data returned |
| `/TotalWarReward` | `api.raids.total_war_reward` | 1 | not re-executed by Python; client capture and mocked HTTP verified |
| `/TotalWarRewardState` | `api.raids.total_war_reward_state` | 2 | business accepted, empty branch |
| `/TutorialInfo` | `api.account.tutorial_info` | 2 | business success, data returned |
| `/WaypointInfo` | `api.map.waypoint_info` | 6 | business accepted, empty branch |
