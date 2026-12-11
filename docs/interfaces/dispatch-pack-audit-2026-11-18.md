# 派遣当前卡带、明确拒绝恢复与实机验收（2026-11-18）

## 完成结果

预算派遣 `dispatch_manage` 已修复“最后一次钱包登录后缺失服务端当前卡带上下文”的根因，并完成原失败只读恢复和新单次派遣实机验收。原失败记录保留，没有重发、改写原journal或直接删除锁。

| 阶段 | 标签／job | 实际结果 | 证据目录（`local-validation/2026-11-18/webui/live/` 下） |
|---|---|---|---|
| 历史派遣拒绝 | `life-dispatch-one-managed-source`／`52a687b7286c0ced` | 15请求、2次Login、唯一TalentSkillUse为HTTP200／packet0／业务10；暂停并保留锁 | `20261118-013300-079594-52a687b7286c0ced` |
| 原动作只读核对 | `life-dispatch-rejected-original-check`／`78786113978f4f13` | 3请求、1次Login、业务变更0；原派遣／完整角色／催化剂均零变化，正式入口解除对应锁 | `20261118-014225-395032-78786113978f4f13` |
| 修复后新单发 | `life-dispatch-pack-context-once`／`e5a5bef4fd11a68d` | 24请求、3次Login、业务变更仅1；所选1022启动，催化剂准确扣5，未选派遣不变；HTTP200／业务0，无锁 | `20261118-014254-849934-e5a5bef4fd11a68d` |

原核对于2026-11-18 01:42:32（UTC+08:00）完成，新派遣于01:43:09完成。汇总、提交、任务和原恢复绑定说明在 `local-validation/2026-11-17/todo-completion/authorized-real-acceptance/` 下，以以上标签命名。新派遣summary为 `state=succeeded,recovery=false,reconciliation_required=false,failed_requests=[]`；不是仅凭HTTP200宣称成功。

## 明确机制与根因

客户端 `06008022` 构造 `TalentSkillUseRequest(inven_index,object_id[],food_index)`，**没有pack_id字段**。发请求时客户端队列同时保存当前 `PackManager` 的playingPackID；`06008048` 按该原上下文应用结果。登录返回的last_play_pack_id只是提示，刷新钱包产生的LoginUser会使服务端隐式当前卡带状态失效；必须在最后登录后重新读取真实卡带上下文。

原失败15条账本中最后一段为 `LoginUser→CharInfo→DispatchInfo→ServerNowTime→TalentSkillUse`，没有PackInfo／PackInGameInfo；原响应严格为 `errorType=10,packetCode=0,length=0,data=""`。同一客户端错误映射 `100000+packetCode*100+errorType` 对应IntroText100010：“未找到当前进行中的游戏卡ID。”，五语言和数据哈希证明见 `alchemy-live-audit-2026-11-18.md`。此故障与炼金的根因一致，不是派遣对象或材料数量猜错。

作用面按源码而非泛化猜测确定：`06005E5E` class18分支按对象启动派遣；`06008044` 将返回的DispatchDBInfo加入当前列表和prefab集合；费用为当前TalentSkillTable.catalystValue乘目标数。角色可增加服务器返回的talent_exp，受真实天赋累计经验上限夹取。派遣开始的food_index为0，不支付或奖励ItemInfo；已完成派遣领取奖励另走独立DispatchReward。通用TalentSkillUse也服务吸收、盗窃等其他天赋，不能因此把其所有可选奖励字段当成派遣必有变化。

`06008048` 在errorType>0时直接退出，早于角色、服装、材料、装备、派遣和天赋结果的应用。当前修复后成功回执实际仅有talent_skill_info（仅group_id1815）、dispatch_info及is_success，符合以上派遣开始作用面。

## 最小修复与后查

生产变更限定 `backend/assistant_field_tasks.py`，专项fixture和反例在 `backend/tests/test_field_dispatch.py`。未改protobuf、field_talents或共享服务路由。

- 最后一次dispatch_start_precheck真实Login保留同一份UserDBInfo和登录ledger marker，严格核对owner；不会读完钱包又隐式登录一次。
- 刷新后重新冻结真实角色、派遣、服务器时间、完整材料库存，重新计算当前天赋候选、prefab占用、预算、保留量及冻结目标；不由登录扩大目标或预算。
- 严格顺序为 `最后LoginUser→CharInfo→DispatchInfo→ServerNowTime→ItemInfo→PackInfo→PackInGameInfo(真实last_play_pack_id)→唯一TalentSkillUse`。缺卡带、归属不唯一／未解锁／重试状态、无效位置或有未完成战斗时不发送；前置中再次登录会使marker失效并停止。
- 原子context保存完整PackDBInfo、PackInGameInfo、原ledger引用、完整CharInfo／ItemInfo和服务器时间；发送前先持久化原typed请求哈希及单发边界。
- 后查先真实Login，再读取DispatchInfo、CharInfo、ItemInfo，最后重新进入同一卡带。核对所选派遣准确返回且持续时间不超过真实设计最大值、未选派遣不变、选定角色经验按原回执变化、其他完整角色不变、全部材料不变、催化剂准确扣费且不侵占保留量。
- 新回执若携带非派遣开始作用面的材料／装备／角色奖励／服装数组会暂停保留锁，要求按新机制适配；不会忽略额外奖励后宣称完成。
- 卡带后查比较归属、位置及无active battle，保存完整前后快照；不把调查、声望等自然计时字段要求为静态相等。

新成功24条ledger离线复查确实为上述唯一发送链；发送后的最后Login在原变更之后，随后完整派遣、角色、材料及PackInfo／PackInGameInfo后查全部成功。主流程脚本还独立断言所选1022 end_time晚于当前服务器时间，未选派遣id/end_time完全不变。

## 原明确拒绝的严格只读恢复

新增恢复路径只处理持久检查点中 `current.name=TalentSkillUse,status=sending` 且没有成功response的明确非零业务拒绝。

1. 先验证原账号／数据版本、原规范参数与case一致；全ledger中的业务变更链必须恰好对应已完成原子动作加当前唯一拒绝，单发位置必须等于原ledger_start。
2. 从原始文件核对HTTP200、非零业务码、原始wire外层相同packetCode／errorType且length0／data空，不存在成功response.pb；超时、HTTP错误、重复发送、额外业务写入、原wire与ledger不一致均不能当作明确拒绝。
3. 重建原完整TalentSkillUse typed请求，核序号、请求哈希、选定角色、冻结object_id及food_index0；读取原最后Login响应及原最后登录后的CharInfo／DispatchInfo／ServerNowTime，按当前同版本设计表重新计算候选、费用、时长、保留量和完整原派遣基线。
4. 新记录还必须把原完整CharInfo／ItemInfo及PackInfo／PackInGameInfo typed前置、来源顺序、归属／位置与原context绑定；前置后的再次登录或context篡改不能通过。
5. 仅发送新的真实钱包Login和必要只读查询，核全部派遣id/end_time、完整角色protobuf及催化剂与原动作前一致；新记录还核完整材料库存和同一卡带稳定状态。派遣的server_now_time是查询时钟，不能误当成派遣自身变更。
6. 独立写当前恢复目录 `field-action-recovery.private.json`，明确 `rejected_no_effect,mutation_requests_sent=0`，返回结果另明确 `remaining_not_resumed=true`；不改原journal、原请求、原回执或原ledger，不续跑、不重发。

原52a687…没有ItemInfo读取，LoginUser也不自带完整材料库存。其恢复没有用当前库存反推旧基线，而是按已确认class18派遣开始作用面准确核对全部派遣、完整角色及催化剂；独立证明明确记为 `item_inventory=not_a_dispatch_start_input_or_output_class18`，没有假称观察到不存在的原材料快照。原催化剂3239497，正式恢复后仍为3239497。新增记录冻结并额外比较材料库存，后续不会再缺这一观察。

部署前对原52a687…的63个文件进行了禁止HTTP的离线恢复回放，零影响证明通过且全部原文件SHA256不变；随后主流程通过正式field_check再次真实核对成功。两者是不同阶段，未把离线回放记为实机核对。

## 验收标签与边界审查

`accept-life.py` 保留旧失败label，只有找到同一原请求证据、账号版本绑定的成功field_check、业务变更0且独立恢复证明成立后，才承认旧失败已结束；随后使用全新 `life-dispatch-pack-context-once` 重新同步、选一个真实目标、核预算并单发。没有复用旧label或跳过原核对。

纯离线审查确认：

- 当前30条class18技能的催化剂成本均为5；旧dispatch_start的真实正费用分支会被后余额来源门禁明确阻止，没有绕过新卡带前置的真实可执行零费用技能。正常UI在manage_available时直接使用dispatchManagePanel→dispatch_manage。
- 现有地图天赋／调查组合的TalentSkillUse均在最后_wallet之后读取真实PackInfo→PackInGameInfo，后续库存snapshot复用同一次user，不另发Login；本轮未修改该模块。
- 当前预算制作仅装备制作、普通炼金、批量炼金。Cooking没有现有生产protobuf／注册路由／服务／UI入口，本轮不新增、不改proto、不盲试、不宣称烹饪验收。

## 离线验证

- 派遣专项19项通过（原14项加5项新测试方法），覆盖卡带顺序、缺卡／归属／战斗阻塞、后续登录失效、旧／新明确拒绝恢复、完整原证据不变、typed请求／原始拒绝／计划／卡带篡改、变化面或库存变化保锁；多个反例另在subTest中逐项执行。
- `test_field*.py` 共78项通过，旧派遣mock补真实owner和UserDBInfo，不降低生产账号校验。
- field_dispatch／field_talents／crafting／routine／assistant相邻171项通过；最终后查登录顺序调整后派遣19项再次通过。
- 两个生产／专项文件以及accept-life.py语法编译通过；验收脚本导入在禁止HTTP条件下通过。

以上修复已经部署并完成原check和新单发真实验收，生产冻结。没有为文档收尾重新发HTTP、再次派遣或重启服务。
