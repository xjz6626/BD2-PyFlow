# 探索猎场前置、有限推进与免费米饭

## 实际停止位置

原任务链为 `100041 → 100042 → 100043`，卡带 1。原接受动作和第一次续跑分别保留在
`e33fd15920035feb`、`2563d2bb70743367` 的证据目录中；第二个操作已经成功结清 100041，
服务器明确返回并保持已接 100042。停止不是 NextQuest 未推进，而是旧遭遇查询只读取普通
`MonsterInfo`，找不到猎场独立缓存中的怪物。

100042 的目标为角色 80060–80062，地图 13。源 `HuntingGroundTable` 难度 1 的普通怪为
201–205，首领为 206。只读实机 `HuntingGroundInfo(pack_id=1)` 在当时返回当前难度 1、
存活普通怪 204 和 205，没有返回 206。不能把不存在于当前服务器状态的首领拼出来。

## 客户端来源

源证据目录：`local-validation/2026-11-18/exploration-hunting-source-audit/`。

- `FieldObjectBase.06004838/06004876` 只把正 QuestRange 绑定为 PlayQuestId。
  206 的 QuestRange 为 `[0]`、RegenId 为 0，因此不是 mode 4 独立任务怪。
- `FieldMonsterController.06004C29` 使用实际 MonsterDBInfo 的 BattleDeck；
  `06007237` 根据当前 HuntingGroundTable 判定 mode 5。0 group 是该源怪的合法值。
- `0600722F/06007230` 把 HuntingGroundInfo 装入独立猎场缓存。
  `06007235` 在当前难度已有普通怪或首领状态时不会重新 Enter。
- `BattleManager.0601912A` 只用服务器返回的 MonsterInfo 刷新怪物，不在本地生成首领。
- `GameDefaultDTO` 的 useNormalHuntingAp/useBossHuntingAp 均为 1；`06007225`
  在入场前核对免费米饭。实现只请求 type 21，不调用堆叠米饭或猎场购买。
- `06000AB8/06007C64` 所需任务击杀仍来自真实终局确认的死亡角色，不能用开过战、
  客户端预测胜利或当前怪物消失替代目标死亡。

## 实现边界

`World.hunting_encounter` 只选当前服务器明确返回且存活、未过期、group/deck/场景均符合源定义
的同难度怪物。目标首领尚未出现时，可以依源规则打该难度实际剩余普通怪作为前置；每局后独立
重读 HuntingGroundInfo。只有服务器新返回首领才能打首领。不会造怪、重生、换难度或重复同一怪。

每个阶段首次前查冻结难度、初始存活怪加源首领的有限集合与最大场数；移动后再次确认同一怪物。
End/Exit 后独立读取 HuntingGroundInfo 与 ChargeCostInfo，绑定原始账本和实际免费米饭差额。
胜利要求源费用实扣一致；真实败北允许源规定的一次扣费或 0，结清后保留任务，不重打。

日常只接受带 `budget.exploration_rice_included=true` 的新冻结预算；探索和猎场共用同一个免费
米饭上限，每个已结清子战斗按证据目录幂等记账。旧无标识检查点不扩大授权。0 预算且未发生动作
时返回 skipped/incomplete，允许后续末尾领取继续；已有动作或扣费而未完成则 partial，保留恢复入口。

手动参数可另带严格的 `hunting_limit`，明确 `stage_id`、排序且不重复的 `allowed_monster_ids`、
`max_battles` 与 `free_rice_cap`。生产在移动前和开战前执行限制；resume 保留原参数，逐级绑定
前驱 journal/ledger 的 SHA256，去重累计所有已结清原局，不能通过恢复重置预算或更换授权。

## 原链单次验收

`accept-exploration-manual.py --continue-remaining` 使用新且单次的
`exploration-manual-hunt-source-once-remaining-hunting-source-once` 标签。它先以 0 HTTP 证明
原两操作的接受、100041 结清、当前 100042 和全部原文件 hash，再实时核对当前猎场与免费米饭。
实际请求携带难度 1、怪物 `[204,205,206]`、最多 3 局、最多 3 免费米饭的有限参数，防止预查
与生产首次读之间的状态变化扩大战斗次数。验收只接受上述集合的无重复递增子序列，最后一局为
真实返回的 206，链尾 100043 真实结清；不要求为了凑数打满 3 局。

离线测试覆盖完整 204→205→服务器首领、首领未出现即停、真实败北单次结清、错误卡带/难度/
group/deck/重复怪拒绝、日常共享预算、预查后新增怪物不得扩大授权，以及中断恢复保留有限场次。
离线通过不等于该新标签已经完成实机；必须由 root 串行部署并执行唯一原链操作后，以其原始回执
和后查单独更新实机结论。旧证据始终不覆写。
