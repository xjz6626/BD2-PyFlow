# 末日之书原客户端宿主

## 业务契约

2026-11-18 已按真实拒绝和同版本完整入口链纠正：末日之书**不发送 `BattleEnter`**。

`battle_engine.totalwar.runtime_input(tables,physical_pack3005_deck1,messages,totalwar_deck_info,totalwar_info=...,world_buff=None)` 仅接受当前原 protobuf。`messages` 精确包含 CharInfo / CostumeInfo / EquipInfo / CharAwakeInfo；TotalWarDeckInfo 是服务器保存配置，可能尚未包含新获得的服装，不能直接当作当前完整应援名单。TotalWarInfo 决定真实引擎版本。冻结输入仅供离线验证，不是运行时兜底。

`NativeTotalWarDriver(data,directory)`：

1. 业务层核对 PackInfo 中唯一非 retry 的 pack3005，按原 `192AA/192AC` 读取 PackInGameInfo(3005) 确立卡带入口并拒绝原活动战斗。随后读取当前 TotalWarInfo、独立战队、四类完整库存，以及当前时间与活动世界加成。末日之书 Info 没有赛季选择参数，不从黄金或其他玩法借用赛季。
2. 独立离线进程的 `plan_deck()` 原样执行 `TotalWarUI14425→1439D(sort=true)→1439E`。保留服务器所有原出战和应援，将当前持有、原配置未列入的每件服装补为应援；新角色的 contents 使用原 `143C5` 从当前普通装备与连接潜能生成，并排除已经占用的独立装备。仅在确有新增服装时，从原 `143C3` 网络边界截取真实 TotalWarDeckSaveRequest。完整 source input、saved、desired、request 分别保留，不将派生名单伪称服务器已保存状态。
3. `preflight()` 校验当前客户端和宿主审计链，使用一次性进程原初始化完整 desired 名单，再以新进程停在真实收藏刷新边界。预检返回 mode=18、pack_id=3005、battle_deck=1、active、cheer、cheer_bonus 与 `collection_buffs_deferred=True`，仅证明结构可初始化，不替代真实收藏加成。Start 还必须精确覆盖当前全部拥有服装，漏掉非出战服装会在任何收藏刷新前停止。
4. 若名单计划要求同步，业务层通过 ModeLedger 单发源构造的 `TotalWarDeckSave`，独立读取 TotalWarDeckInfo 并核对完整目标后，才进入下一步。`deck_info` 全部行顺序严格相等；服务器会按自身顺序返回 `contents_item_info` 角色行，该外层集合仅按唯一 `char_inven_index` 身份比较，拒绝重复、额外或缺失角色，每行装备顺序、连接潜能和未知字段仍完全相等，响应其他字段也保持 exact。原配置逐项不变；禁止用当前普通装备覆盖已有独立配装，禁止在后查失败时继续刷新或开始战斗。
5. 业务层通过 ModeLedger 持久单发 `AllCharRefresh`，再调用 `begin(real_collection_response)`。原 `6EF4/6F12` 的该接口只有序号请求、收藏 buff 响应。按项目现有分类记为真实 mutation，不伪装只读，也不依赖历史 BattleEnter 的缓存加成。宿主按实际收藏 buff、当前 TotalWarInfo.engine_type、当前卡带世界加成初始化，再由 `start_request()` 获取原 `143D4` 生成的 TotalWarBattleStartRequest；逐项核对角色、服装、play_type、独立装备及连接潜能。
6. 业务层持久化单发后，`accept_start(real_response)` 由原 `143F2` 读取真实 BattleRandomSeed，验证原 int32→int64→uint64 符号扩展。宿主本身不发送网络请求。
7. 业务层按原 skip 资格和原轮询规则取得本次完整 BattleVerifyState。`settlement(final)` 强制 state2/3、蓝方胜者和全部出战／Boss unique identity，才调用原 `143D6` 的 IsTotalWarBattleSkip 分支生成 End；无本地伤害分数。原函数随后复位 skip flag。
8. 业务层单发 End，再 Exit，并以 TotalWarInfo／真实 EndResponse 核对分数、排名百分比及档位。宿主没有网络发送和结算后查权限。

`verified_terminal(start,state)` 为纯核对函数：允许同角色多服装，要求出战与红方所有非零 unique_index 完整覆盖；应援 unique_index=0 不冒充出战。真实持有单位出现未知身份或漏项均拒绝。

## 原始源码与 IO 边界

支持的安装客户端 SHA256：`35d67a3f7c420d8975a49a84ab08b35ff055e91ccaec20c797d9e5eb7c4afe50`。

- 真正物理卡带为 pack3005，表内唯一 deck1，怪物96000、服装960000。`2DF5(1,false)` 的缓存 key 不是换用 common deck1 的理由。
- `071B` 仍调用原 TotalWar mode18 初始化，`0717` 仅去掉 Unity 网格、相机和显示注册；保留其 engine／队列／状态初始化。`0737` 按 TotalWar 分派到原 `0FA8`，后者保留固定 Boss HP=1,000,000 与服装逐项创建，支持同角色不同服装。
- `143B1/B2/B3/BB/B6` 原样安装出战应援、ContentsCharItemInfo、装备索引和连接潜能。`0F09` 原样选择 EGT_TOTAL_WAR／EGT_NORMAL，未替换为普通五人队伍。
- `143D4` 在网络边界前截取原 Start，保留红蓝队、应援闭包 `143EF/F0/F1`、去重装备与觉醒、原 `1463/1464/1466` 应援计算。仅序号由真实传输层供应、末尾日志不运行。
- 真实入口为 `TotalWarUI.14425→(有新增时1439E→143C3 Save及真实回调)→14427→FieldEncountManager.1C76→GameFieldManager.50C5→BattlePlayManager.071B→0703→143D4`。完成必要的名单保存后直接发送 TotalWarBattleStart。完整扫描普通 BattleEnter 两个构建器 `721F/7220` 的调用者也没有这条路径。
- 新增的原 UI 排序路径保留 `1439D/1439E/143C5/407B/407C/2D6A/2D6C/2D6E` 计算 IL。`407F` 仅保留原两个计算字典的初始化，省略这条路径不使用的奖励／默认表 UI 定时缓存构造；AdventuregroupBuffTable 使用当前完整设计表填入原列表缓存，原 getter 和算法不改。没有修改应援、数值、角色归属或装备去重规则。
- 原 `143A1` 从 TotalWarInfo 设定 V1/V2。收藏 `6EE9→6EF4→6F12` 刷新真实 buff；原 `0755→6EE2→11D4` 将它安装到蓝方，并清空 TotalWar current attack unit。宿主从这两个准确来源取值，调用原11D4和C96后构建单位。原 `07223` 虽能设置普通入场 buff，但不能据此为末日之书增加不存在的 BattleEnter。Unity 管理的独立显示网格和空 play 容器使用原构造器补齐。
- BattlePowerTable 原 `2E3B` 忽略缓存 key，从 RawDataManager 取单例。因此原缓存 key0 对应真实 row100；仅导出缓存键为0，不修改表行 ID，不硬编码加成。
- `143F2` 接受回执原 IL 不变；其原 completeCallback 为 Unity 调度边界（此宿主使用空回调，服务器负责官方 skip 全战斗验证），`143D5` 近期战队本地存储不运行。此处不执行或伪装本地伤害引擎。
- `143D6` 保留原两个分支和 skip 标志复位，只在网络前截取 End。空 score 仅在已经拿到本次服务器完整终局、调用官方 skip 分支时成立。

原 skip 资格／轮询证据由 permanent-combat 适配器一并审计：HUD `9528` 的 TotalWar 按钮只受 `!IsBattleReadyState` 限制；`9526→7F7→TotalWarBattleEnd(true)→B25`，`AC4/AC6→B19` 轮询，`AC9` 拒绝 state0/4、state1 继续、state2/3 储存 winner／blue／red。业务层不能把存在空 score 分支等同于任意时刻直接提交空 End。

## 离线证据

- `local-validation/2026-11-17/permanent-combat/totalwar-native/preflight.private.json`：当前只读快照20出战、137应援，20出战实际属于15角色；原应援倍率8.3736（837.36%），Boss HP1,000,000。
- `.../session-41178f71/summary.json`：原真实阵容初始化、原负seed=-123回执、官方skip End分支与flag复位已离线运行。该记录使用构造的离线终局，`game_requests=0`，不是实际服务器战斗验收。
- `local-validation/2026-11-18/totalwar-entry-audit/native-direct-1aaf82d2/direct-start-audit.private.json`：使用原拒绝前的真实四类库存和独立战队，当前 TotalWarInfo 决定 V2；显式合成 health+123 收藏 buff 用于单独验证宿主边界。20 出战、137 应援，全部 20 出战 HP 增加。`game_requests=0`、`seeds_used=0`、`terminal_packets_read=0`，原 44 文件 SHA 不变；不把该预检称为真实战斗结算。
- `local-validation/2026-11-18/totalwar-entry-audit/full-source-7187e55a/audit.private.json`：使用真实拒绝前的当前快照，经原 UI 计划补齐 28 服装、9 名角色独立配置；完整 Start 为 185 服装、20 出战、165 应援，应援倍率由原 `143D4/1463` 算得 9.8301（983.01%）。实际旧收藏成功回执仅用于这次显式离线初始化，未跨作业用于真实战斗。`game_requests=0`、`seeds_used=0`、`terminal_packets_read=0`，原证据文件保持不变，`server_verified=False`。
- `test_totalwar*.py` 40 项、`test_permanent*.py` 37 项回归通过。覆盖条件 Save 的真实业务顺序及精确后查、服务器仅重排 contents 角色行、重复／缺失／额外行和未知字段变化拒绝、手动保存与只读核对、只有 Save 成功时恢复不重发 Save、Save／刷新均成功时两者都不重发、漏服装、换队、缺回执、错误引擎、替换收藏 buff 和计时越界拒绝。

## 原异常入场的保留与恢复

历史作业 `baa236e619ef5d17` 的唯一变更为 `BattleEnter(mode18,deck1)`，HTTP200、packet52/error3、空 data。原多语言错误选择公式 `100000 + packetCode*100 + errorType` 得到 IntroText105203；简中为“通过非正常路径进入了战斗。”这不是本地战斗伤害或阵容计算失败，而是给该玩法添加了原客户端没有的普通入场步骤。旧实现和旧文档将模式18初始化、收藏加成与普通 Enter 混同，现已纠正。

原 `permanent_check` 作业 `558daca6217be93d` 于 2026-11-18 02:10:38（UTC+08）成功，仅 7 次只读、0 次业务变更。专用恢复核对原完整 8 请求链、claim、seq、typed 参数和原始 52/3 空响应；当前完整角色、服装、装备、觉醒、独立战队、个人 score_info、engine_type 及空闲 verifier 均与原证据一致。只有会随其他玩家变化的 top_percent、top_ranker_score 被明确单列，校验合法性并原样保存，其他稳定字段仍 exact。

证明仅写入新核对目录的 `permanent-totalwar-entry-recovery.private.json`。不改原账本、不删除原失败、不重发 Enter、不自动开始一场新战斗。缺少回执、原请求或账号版本不符、个人稳定状态变化均不能解除锁。

后续独立标签 `permanent-totalwar-source-direct-one`（作业 `500abd279e72618d`）的真实链已经成功 AllCharRefresh，但 Start 返回 packet243/errorType-8：`Not match cheer char list length. (client = 137, server(not in attack list) = 165)`。当时拥有185件服装，出战20；服务器旧保存配置157条漏掉28件新服装，旧实现遗漏 `14425→1439E→143C3` 自动保存前置。此拒绝发生在开战前，不能称为整链零变更。

作业 `5d7bc50cbd645bb1` 于 2026-11-18 02:29:30（UTC+08）完成独立核对，9 次只读、0 次业务变更。新证明 `permanent-totalwar-start-rejection-recovery.private.json` 明确保存 `partial_completed_rejected`、收藏刷新成功、Start拒绝、未开战。原／后完整库存和战队一致；PackInGameInfo 只允许原声望秒数在绑定的服务器时钟区间内自然增长，组别、状态及其未知字段继续 exact。排名仅两个明确外部字段例外。派生 native 诊断不作为该证明依赖，网络 typed／wire、claim、账本、上下文和输入均受 SHA 绑定。核对不会刷新、重新开始或续跑旧链。

新的正向验收使用独立标签 `permanent-totalwar-source-roster-sync-one`；入口脚本必须同时严格绑定上述两次原失败和对应成功核对证明。新作业按当前 source plan 条件保存一次，独立后查，再进行其自身一次新收藏预检与 Start。`TotalWarDeckSave?→AllCharRefresh→TotalWarBattleStart→TotalWarBattleEnd→BattleExit` 各阶段持久单发；恢复只继续从未发送部分。只有 Save 成功时先独立核对当前完整状态再首次刷新；已刷新则复用原 typed 回执，不重刷。任何已发送步骤缺失成功回执都不能作为重发许可。

该标签作业 `b6545b96adb889b0` 的首次真实执行共有13请求，只有一次业务变更 `TotalWarDeckSave` 且明确成功；随后独立 TotalWarDeckInfo 的185条 deck 全序相同，87条 contents 仅角色行顺序与客户端输出不同。旧后查错误地把该集合当有序列表，已停止于收藏刷新／Start之前，未重复保存。隔离离线审计 `local-validation/2026-11-18/totalwar-entry-audit/save-contents-order-a30f7198/audit.private.json` 绑定完整源计划、原输入、typed/wire Save、原成功回执与所有证据文件 SHA，证明完整身份目标相同、仅外层 contents 顺序不同，且原证据字节保持不变。修复后的原链恢复允许先核对当前完整状态，再继续从未发送的 AllCharRefresh／Start；该离线证明本身为0 HTTP、0 mutation，不代表已经完成真实战斗。

## 同一原链真实完成

2026-11-18 02:48:39（UTC+08），恢复作业 `ae48d71c708547d3` **真实成功完成原 b654 同一场**。证据为 `local-validation/2026-11-18/webui/live/20261118-024812-924159-ae48d71c708547d3`。恢复共30请求，全部 HTTP200／业务0，只有首次 AllCharRefresh、首次 TotalWarBattleStart、TotalWarBattleEnd、BattleExit 共4次业务变更；没有重发已成功的 TotalWarDeckSave，没有发送 BattleEnter。原作业13请求加恢复30请求共同组成完整同场链，唯一 Save 仍属于原作业。

原完整名单为185服装、20出战、165应援；两次开始前核对均与源计划的独立装备、连接潜能、当前完整库存及世界加成匹配。服务器返回完整 state3／蓝方终局，结算前的两次终局完全相等，再执行原官方 skip End。真实 EndResponse 和独立 TotalWarInfo 后查给出本次／最高分均 **668,214,466**，排名百分比 **12.6%**；新纪录 score_info 逐行相等，最终 verifier 空闲，原操作锁正常解除。分数来自服务器结算，没有提交本地估算分数。

`accept-totalwar-audit.py` 仅离线识别这条原链的完成，不会因为原标签 summary 保留 failed 而另打一场。它重新核对源计划及输入指纹、5阶段单发 claim、43请求的完整 typed／seq／wire状态、两个完整 prestart、按服务器时钟约束的声望自然增长、全部终局身份、Start原生边界、End／Exit、分数／档位与idle，并写入 `authorized-real-acceptance/permanent-totalwar-source-roster-sync-one-recovered-proof.private.json`，包含原／恢复证据 SHA。禁用 socket 的10项验收通过，涵盖正常同场识别、主入口直接返回以及配装／终局／分数／idle／回执／序号错误和额外Save拒绝；识别过程0 HTTP，不修改原失败 summary 或游戏证据。

构建命令：`pwsh -NoProfile -NonInteractive -File tools/native_totalwar.ps1 -Build`。其上游为已审计 `pve-rounds.dll`，产物位于 `local-validation/2026-11-17/event-combat/native/totalwar.dll` 与 `totalwar-host.json`。上游宿主重建或安装客户端改变时必须重新审计构建，不会在运行真实战斗前动态修改程序集。
