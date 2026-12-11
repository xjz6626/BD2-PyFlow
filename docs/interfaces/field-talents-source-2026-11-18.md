# 地图天赋：声望走时与调查短时侦测

依据当前客户端 `Assembly-CSharp.dll`，SHA256：
`35d67a3f7c420d8975a49a84ab08b35ff055e91ccaec20c797d9e5eb7c4afe50`。

## 声望是状态加已过秒数

`06008048` 应用 TalentSkillUse 回执时，调用 `060020F8`，按 group 覆盖回执所带声望行，
不是清空所有未返回的组。`060020F9` 以 `DownTime × 3600 − ElapsedSeconds` 设置声望倒计时。
因此同一声望状态的 elapsed_seconds 会自然增长，不能把整行序列化后的字节相等当作不变条件。

真实失败操作 `20261118-011450-826715-1e32cfcd470ed989` 的前后声望组与状态相同，
只有 elapsed_seconds 增加 4。修复将该计数器的增长限制在**同一份响应绑定的服务器时间区间**内，
仍要求组集合、state、所有未知 protobuf 字段完全一致。回退、超时跳增、无时间证据及其他漂移仍失败。

## 调查是本地短时侦测，不是可承诺持久回传的增益

原 `06008048 → TalentSkillManager.06005E5E → 06005E7F` 的 class 6 分支，将回执 EndTime
交给本地研究数据、HUD 倒计时及 `06005E83` 扫描协程。`FieldResearchObjectController.06004D45`
对特殊调查点检查本地 `IsTalentSkillReseaching(class6)`，不读取 PackInGameInfo 是否带同组天赋。

原 `0601947A` 的卡带查询回调清空并重建 TalentSkill 字典；这与研究管理器的本地临时状态不同。
实际组 614 等级 1 设计时长为 6 秒；原回执截止时间比原后查晚约 5.5 秒，但原后查已经不含 614。
因此不能把这次缺失解释为“到期”，也不能宣称“已通过独立后查观察到持续状态”。

处理规则：

- 仅对 class 6、此前无该组、回执只有 group_id/end_time（无计数、冷却或未知字段）的纯短时结果，
  允许后查不列出所选新组。其他天赋组仍完全相等，其他玩法不套用此例外。
- 结果区分成功原回执、精确催化剂／经验／库存核对，以及是否真的在卡带后查中观察到该组。
- 仅经过完整核对的原成功回执可建立当前进程中的短时 lease，绑定账号、数据版本、卡带、地图，
  最迟到原 EndTime。它不从任意旧日志或快照重建，也不把已到期回执恢复为有效增益。
- 特殊调查点交互在实际发送前再读取服务器时间，效果已结束则停止，绝不自动再次支付。

## 原操作恢复与验收

重启服务后使用已有 `field_talent_check` 核对入口，参数 `{}`，读取原单发请求及回执并核对当前状态，
不重新发 TalentSkillUse。恢复返回原 evidence、原 operation、resolved 与 mutation_requests_sent=0。

有限验收脚本保留原失败 summary；仅当同一 evidence 的 field_talent_check 明确成功、resolved、
无业务变更且所有请求 HTTP 200／业务码 0 时，另写恢复证明并视原步骤完成。
短时侦测在修复期间自然结束，也不会重新激活或重复消费；不以当下仍活跃作为成功条件。

## 固定特殊点的单次组合调查

独立动作 `field_research_talent` 复用生活页的真实场景候选，不接受任意坐标或推测的调查点。
参数包括明确选择的 `character`、`pack_id`、`map_id`、`object_id`、当前 `expected` 快照、
`catalyst_budget`，以及可选 `reserve_catalyst`（默认 0）。角色必须是调查天赋，点位必须是当前
地图尚未领取、非任务归属的真实 type 1 特殊调查点。客户端 UI 的预算默认为 0，用户显式填写
足额预算后才允许提交；原单独激活、普通调查和独立宝箱入口保留。

执行顺序：

1. 读取真实钱包、场景、角色与完整相关库存，核对所选角色、固定点位、快照和预算。
2. 需要移动时先单发 `SaveUserPosition` 并核对，再重新预读所有资格；这些慢步骤均在激活前。
3. 单发一次 `TalentSkillUse`，持久化原请求、请求摘要及明确 typed 回执。回执必须为相同调查组、
   成功且仅有已支持副作用的短时侦测结果，未知 protobuf 字段会停止流程。
4. 随即只读一次 `ServerNowTime`；不得早于原激活 envelope 时间，且必须仍在**该原回执** EndTime 内，才单发固定 `FieldObjectResearch`。
   两个变更之间不插入钱包刷新、库存后查或地图同步，也不自动激活第二次。
5. 最后统一核对一次催化剂支付、一次天赋经验、固定调查点已领取、准确奖励、所有相关库存、
   无关角色装备、地图对象、怪物、其他天赋组与声望走时。

最终校验及恢复还会将目标交互前的时间重新绑定到原账本中的唯一一条 `ServerNowTime` typed
回执，并与原激活 envelope 时间、原 EndTime 核对，不能靠修改本地上下文伪造有效期。

已确认到期但尚未发送目标时，可精确核对原激活成本后返回 `resolved=true, partial=true,
incomplete=true`，明确缺少 `selected_research`；这不表示特殊点完成。已发送但响应不明、
未知回包或任何最终核对不符时保留锁。`field_talent_check` 仅核对原记录，不补发激活或调查；
原来只有激活的 partial 恢复后仍为 partial。

生活页展示每个角色的当前设计侦测秒数；回执有效期只标记“同步时剩余”或“已到期”，不把旧快照
呈现为实时有效状态。后端始终在实际发送前重新按服务器时间核对。

## 组合调查的有限实机验收入口

脚本位于 `local-validation/2026-11-17/todo-completion/accept-field-research-combo.py`。
导入、默认执行和 `--describe` 均仅输出离线说明，不导入 live helper、不发 HTTP；只有显式
`--run` 才会连接已有 WebUI 会话。实机执行由主流程串行负责，且必须先恢复原操作并确认无锁、
无并行任务；脚本不自动登录、不重启服务。

`--run` 先检查本地固定标签 `life-research-combo-current-map-once`，再强制刷新生活页。
只从 fresh 当前地图候选中选择一个 `type=1 && combo_available=true` 的真实特殊调查点，
并选择可用调查角色中费用最低者（同费用按角色库存索引排序，完整保留 64 位索引字符串）。
催化剂预算精确等于该角色单次费用，上限 15，预留 0；不换地图、不猜点位、不调用旧单独激活
验收。无合法点位、角色、钱包刷新入口或完整快照时明确保存 `skipped`，不会为凑验收额外支付。

单次标签提交后绝不重发：旧成功仅离线核对原 summary、submission 与 job；失败、缺终态、
只有 selection 或 partial 均停止并要求核对原证据。旧 skip 直接复用，不再次同步或改选。
完整成功必须同时具备原激活与固定点交互各一次、正确目标／角色／精确费用、完整目标清单、
四项业务后置核对及全部 HTTP 200／业务码 0 的已解码回执。激活后到期的 partial 不算组合
完成，也不会通过第二次激活补足。

离线查看说明：

```powershell
.venv\Scripts\python.exe -X utf8 local-validation/2026-11-17/todo-completion/accept-field-research-combo.py --describe
```

本轮仅完成脚本与离线验证，未执行 `--run`，不将其记为组合调查实机已验收。

## 组合调查的离线验证范围

`backend/tests/test_field_research_combo.py` 使用当前设计表与真实场景定义选择特殊调查点，
通过离线 transport 验证 11 类情况：注册与恢复接线、先定位后立即组合、过期明确 partial、
未知激活回包、非法角色／点位／预算／快照、只读恢复、丢失回包、不可信时间上下文、精确支付
及库存对象校验、partial 恢复不补发，以及服务器时钟倒退在发送目标前停止。所有样本均无游戏 HTTP。

`node tools/test_field_research_combo_dom.cjs` 的 20 项离线 DOM 检查覆盖显式点位与角色、
64 位库存索引、预算默认 0、费用／预留校验、原入口保留、忙碌／旧快照／钱包不可用拦截、
以及同步剩余和过期文案。该检查不是浏览器视觉验收，也不冒充真实账号组合调查成功。

`backend/tests/test_field_combo_acceptance.py` 的 6 项离线检查覆盖默认零 HTTP、当前地图单点与
最低费用角色／精确预算、缺少资格时不猜测、partial／重复激活／错目标／异常回执／错费用
不算完成、旧单次标签不重发，以及旧 skip 不再同步。测试使用隔离临时目录与模拟请求，
不读取账号状态、不消费游戏资源。
