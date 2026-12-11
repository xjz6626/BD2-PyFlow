# 探索任务回包省略卡带字段的修复

原实机job`e33fd15920035feb`在接受探索根任务100041后停止。15个请求全部成功，其中唯一变更为
`QuestAccept(quest_id=100041,pack_id=1)`；接受回执与独立`TodayQuestInfo`均只返回
`QuestDBInfo{id=100041}`，没有填充`pack_id`，因此protobuf默认值为0。

旧逻辑直接要求回包`quest.pack_id==1`，在`Exploration board quest accepted`后查失败。任务实际上已经
接受，不得重新发送QuestAccept，也不能仅凭业务码成功就解锁并宣称整链完成。

## 原客户端来源

只读反编译证据在`local-validation/2026-11-18/todayquest-pack-source-audit/`：

- `06007C75`：QuestAccept回调以`recv.QuestInfo.Id`取任务DTO；type2时比较DTO的PackId与当前卡带，
  随后保存原QuestInfo，不读取回包QuestInfo.PackId来判断归属。
- `06007C79`：TodayQuestInfo回调同样由每个QuestInfo.Id取DTO的PackId。
- `06003D4B→06003D4D`先查卡带专属任务缓存，未命中后`06003D50`按ID查全局Today任务缓存。
- `06003D9A`读取`DB_COMMON/TodayQuestTable/id`，`06003D45`把设计行PackId装入任务DTO。

## 修复范围与拒绝条件

`exploration_rules.quest_pack_id(quest,row,expected_pack)`集中解析type2任务归属：任务ID必须精确对应
现有TodayQuestTable行，行类型必须为2、PackId必须为正；wire PackId只允许0或该行精确PackId，
调用方提供的当前卡带也必须精确相同。未知ID、错误类型、错卡带和重复目标行不会成为有效任务。

该helper用于任务选项、接受后查、真实对象更新、普通结算、ready、源场景交互、战斗绑定、死亡进度
上报及普通／战斗恢复。发出的QuestUpdate／QuestClear始终带真实设计行卡带，原wire protobuf、
原journal和原fingerprint保持不变，不在读取过程中补写pack_id。

## 验证与原链恢复

`test_exploration_wire_pack.py`覆盖省略字段的完整非战斗链、包含一次真实源遭遇的整链、接受回执已保存
后的只读核对及不重Accept续跑，以及错误wire／table／重复／未知ID拒绝。完整探索回归与现有源场景
证明共同校验，任务更新仍需真实对白、对象或已确认死亡证据。

`local-validation/2026-11-18/exploration-id-only-accept-audit-b9bbf585/proof.private.json`使用e33原typed
回执和原捕获后查做纯离线核对：原接受动作可证明，固定链仍剩3阶段，新增HTTP与变更均为0，
原目录全部文件SHA256未改变。这是捕获态离线重放，不冒充新的实时服务器后查。

root部署后使用唯一尚未使用的`exploration-manual-hunt-source-once-original-resume-once`，先重新只读
核对真实当前状态及原回执，再沿固定100041→100042→100043链续跑；不重新接受任务，不切换到其他根链，
整链是否完成以真实QuestClear、独立TodayQuestInfo及源遭遇证据闭环为准。
