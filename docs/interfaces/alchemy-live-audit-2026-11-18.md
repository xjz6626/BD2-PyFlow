# 炼金接口与自动补材料审计（2026-11-18）

## 结论与验证边界

普通炼金与自动补材料是客户端的两个不同入口。三次当前服务器拒绝已定位到同一个明确错误：`packetCode=0,errorType=10` 经客户端 `100000+packetCode*100+errorType` 映射到 IntroText100010，简中原文为“未找到当前进行中的游戏卡ID。”。原流程每次刷新钱包重新登录后，没有建立服务端当前卡带上下文；`last_play_pack_id` 本身只是登录提示，不能当作已经进入卡带。

现已在每个 Alchemy／AlchemyBatch atom 的最后一次真实钱包登录与资产读取之后、唯一变更请求之前增加 `PackInfo→PackInGameInfo(本次登录真实 last_play_pack_id)`。制作专项41项及属性精炼／主属性／经济／配装／制作／assistant共155项离线测试通过；部署后的普通101×1与Batch303×2已分别完成真实服务器成功验收，HTTP200／业务0，实际材料、催化剂、全部装备与角色及卡带后查均通过，没有遗留锁。没有接口 fallback 或重发三次历史拒绝请求。

代码审计与离线回归阶段没有发HTTP或消费；随后由主流程统一部署并使用两个全新单次标签进行了下文记载的有限实机验收。本次文档收尾仅读本地原始账本和验收报告，没有发HTTP、改变生产代码或修改原证据。历史锁均通过正式只读核对入口结束，没有直接删除锁。

## 原始响应

| 本地证据目录（均位于 `local-validation/2026-11-18/webui/live/`） | 原动作 | 原始响应摘要 |
|---|---|---|
| `20261118-002457-462665-fdfce7e99b55dacb` | `011-AlchemyBatch`（旧请求模型） | `errorType=10`、`packetCode=0`、`errorMessage=""`、`length=0`、`data=""` |
| `20261118-003620-853714-56c3ee554d0de3ad` | `011-Alchemy`（普通101×1） | `errorType=10`、`packetCode=0`、`errorMessage=""`、`length=0`、`data=""` |
| `20261118-010642-908752-65d5195943d5edd1` | `011-AlchemyBatch`（当前源一致303×2） | `errorType=10`、`packetCode=0`、`errorMessage=""`、`length=0`、`data=""` |

以上逐项读取了原 `*.wire-response.private.txt` JSON。三者均没有 `message` 字段；错误文本确为空，不是账本遗漏。HTTP200与业务拒绝不能记为成功。普通101请求仅选择301×5，催化剂2由服务端隐式支付。

三次历史失败保留在原目录，分别由以下 `crafting_plan_check` 成功核对为零影响。每次仅5个请求，其中1次为真实钱包LoginUser，**业务变更请求0**；完整原请求、材料／角色／装备基线及金币／催化剂一致后才解除对应锁，没有继续原计划。

| 原失败job | 成功只读核对job | 独立恢复证据目录（同日 `webui/live/` 下） |
|---|---|---|
| `fdfce7e99b55dacb` | `be5620e68ed7e6bd` | `20261118-003529-499222-be5620e68ed7e6bd` |
| `56c3ee554d0de3ad` | `9a95f37fcb4ad397` | `20261118-003707-743611-9a95f37fcb4ad397` |
| `65d5195943d5edd1` | `4f786fc4c0dff8a2` | `20261118-010723-737571-4f786fc4c0dff8a2` |

第一条失败曾先进行一次账号版本门禁检查 `1064af784d064773`，该检查请求0、未解锁；确认原账号版本后才由 `be5620e68ed7e6bd` 完成。未将门禁失败记作恢复成功。

### 确切错误文本与卡带链

`06018FCA` 将正业务码交给 `06018FBB OpenPacketErrorPopup`，后者计算 `100000+packetCode*100+errorType`。`0601900E→060037EB→06003855` 从当前 `DB_INTRO` 的 `IntroTextTable[_语言]` 查文本。当前游戏数据文件 `8ED5EF57D728FF5049FF5C80FE27F46AB3C16DE7` 的加密SHA256为 `acbb130081382725283fa5da13b4c303c252bb88a74c69c448b91bd094a403a3`；解密SQLite的SHA256为 `3050a7ca27c94132b4144fe2cabf7c2c04875522143e04f8dfcd9f3cdedefef5`。仅在内存解密查询，没有修改游戏文件，也未输出密钥。

| 语言 | ID100010原文 |
|---|---|
| CN | 未找到当前进行中的游戏卡ID。 |
| EN | Unable to find the ID of the current pack. |
| TW | 找不到正在進行的遊戲卡帶ID。 |
| JP | 現在プレイ中のパックのIDが見つかりません。 |
| KR | 현재 플레이중인 팩의 id를 찾을 수 없습니다. |

可重复离线脚本为 `local-validation/2026-11-18/alchemy-pack-error-audit.py`，报告为同日 `alchemy-boundary-audit/pack-error-report.private.json`。SQLite解密按当前客户端源码：SHA1大写ASCII password、PBKDF2-HMAC-SHA1迭代2010、32字节key、AES256-CBC，每4096字节页用 `SQLite format 3\0` 重置IV。实现未写出种子或密钥。

旧成功抓包在最后一次 LoginUser57727 后先 `PackPreviewInfo57787`，再由 Batch57790 发 `DeckInfo→SkyWayInfo→SkyWayScheduleInfo→FieldObjectInfo(3009)→FieldTrapInfo(3009)→PackInGameInfo(3009)`，然后三次 Batch炼金均成功；中间没有再次登录。当前三次失败均为 `LoginUser→资产读→LoginUser→资产读→Alchemy[Batch]`，缺少进入卡带请求。

当前实机 `20261118-011450-826715-1e32cfcd470ed989` 的 `LoginUser→CharInfo→PackInfo→PackInGameInfo→FieldObjectInfo→资产读→TalentSkillUse` 成功；其 TalentSkillUse 与 Alchemy 一样不带 pack_id，证明这条读链足以建立隐式卡带上下文，不需要额外猜测 SaveUserPosition／PackPreviewInfo。源码 `06002033→0601929B` 管预览，`060192AA CommonPacket::EnterPack→060192AC` 明确发 PackInGameInfo。

## 客户端来源

本地程序集为 `Assembly-CSharp.dll`，本轮使用的导出文件在 `local-validation/2026-11-17/shop-refine-routine/source/0x<TOKEN>.cs`。

| Token | 本轮核对事实 |
|---|---|
| `0600CD77` → `06006FE2`，`06007002/06006FF3` | 普通炼金保留选择的配方与数量，按配方材料选择库存并发送 `AlchemyRequest`。 |
| `06019387` | 被选库存材料新建 `ItemDBInfo`，仅设置库存索引、类型、ID、数量；不复制 `time_value`。 |
| `06006FE3` | 催化剂为独立费用；不追加为请求的 `ItemInfo`。 |
| `0600CED2` | 自动补材料递归计算缺口，已有中间材料保留用于本次支付。 |
| `0600CEEC` | 合并各层实际支付材料；催化剂按各层实际转换次数累计。 |
| `06006FEF` → `06006FF0` | 单次发送 `AlchemyBatchRequest`，最终产物入库；内部虚拟中间产物不进入真实库存。 |
| `06018FC9/06019059` | 网络路径由请求类型名生成，普通路径为 `/Alchemy`。 |

普通101当前可由炼金UI到达。逐字节审计确认旧成功请求在当前 build→send 全mock链仍与原 protobuf、加密body和成功响应相同，当前失败请求也与当前 descriptor 重编码相同；库存UID、角色、材料、类型、数量、保护和有效期均可核对。拒绝的确切错误指向卡带上下文，不能通过乱加材料、改加密或换接口重发解决。完整字节报告见 `local-validation/2026-11-18/alchemy-boundary-audit/boundary-report.private.json`。

历史成功抓包 `captures/saz/reward_ea48e797-7cfc-43a0-8e17-cb861235206a.saz` 含 Batch305×14、306×19、501×4，解码证据在 `local-validation/2026-11-15/webui/archive-capture/audit/`。这只证明旧版客户端的接口形态，不代表当前服务器成功。

## 当前实现

`backend/assistant_crafting_plan.py` 新增显式 `recipe_type=alchemy_batch`，仍沿用 `crafting_plan` 受管操作、串行变更锁、持久请求与回执、精确后查和只读恢复。

- 普通 `alchemy` 继续使用 `Alchemy`，每次一个配方动作。
- 显式 Batch 一次产生一个目标材料；装备缺料时也将该缺口编译为一个独立 Batch atom。
- 按当前库存保留已有中间材料，只展开缺口；提交混合层真实库存，累计递归催化剂，仅预期最终目标净增。
- 当前限定 category1、Resource8、单输入、单产出1的已核对模型。循环、重复生产配方、新模型、数量溢出及硬预算不足均在发送前拒绝。
- 保护和过期材料不使用；目录以服务器时间计算可用堆叠。
- Batch明确拒绝后，恢复需重建原完整基线、精确请求、数量、依赖链、材料和输出；只写独立恢复证据，不篡改原账本，也不重发。
- 每个炼金atom保留最后一次真实UserDBInfo，防止共享资源读取再次登录；严格顺序为 `LoginUser→ServerNowTime→ItemInfo→EquipInfo→CharInfo→PackInfo→PackInGameInfo→唯一Alchemy[Batch]`。缺失／未持有／重复／重试卡带、无效地图位置及未完成战斗均在发送前阻止。
- 原子context冻结完整PackDBInfo／PackInGameInfo和ledger前置引用；后查重新建立同一卡带，核对归属、稳定位置与无active battle，保留完整前后快照。调查／声望等自然计时字段不作静态相等断言。前置后再发生登录会立即失效，不能继续发炼金。
- 新记录恢复必须验证原最后LoginUser、其钱包和当前卡带、原PackInfo及PackInGameInfo typed请求/响应，证明进入发生在最后登录之后且发送之前。兼容旧无context的拒绝记录，不修改旧journal；新记录丢失context或前置链遭篡改会保留锁。

离线用例还覆盖306×46混合层库存：511×390与501×350实际支付，递归104×70，催化剂416，只新增521×46；该大额用例仅在本地模拟，不作为真实账号验收参数。

## 有限验收与真实结果

辅助脚本：`local-validation/2026-11-17/todo-completion/accept-alchemy-batch.py`。导入不发请求；主流程仅在部署、恢复完成后选择一个单次标签执行。已在 `requests.sessions.Session.request` 强制抛错条件下导入并仅调用 `candidate()`，两个候选均通过；没有调用脚本main。

| 配方与次数 | 硬预算 | 唯一最终输出 | UI来源说明 |
|---|---|---|---|
| 303×2 | 411×20，催化剂12，金币0 | 421×2 | 装备配方202×69历史库存缺2；验收只补这2，不制作69件装备。 |
| 305×3 | 214×30，催化剂18，金币0 | 224×3 | 装备配方201×37历史库存缺3；验收只补这3，不制作37件装备。 |

脚本执行前重新同步与重编译，必须恰好一个Batch、依赖链/成本/输出均与固定候选一致，否则停止；没有自动切换候选。执行后核对完整材料净变化、所有装备与角色保持不变。单次标签已有提交记录即不得自动重发。

卡带修复后的主流程脚本为 `local-validation/2026-11-17/todo-completion/accept-alchemy-context.py`。导入和两个candidate先在禁止HTTP条件下通过，随后由主流程显式运行main：先普通101×1成功并完成完整后查，再执行Batch303×2，均只发送一次。未使用旧失败标签，没有fallback。

| 新单发标签 | 真实job／完成时间（UTC+08:00） | 实际预算与结果 | 本地实机证据目录（同日 `webui/live/` 下） |
|---|---|---|---|
| `alchemy-context-ordinary101-once-v1` | `796854a50ef0d586`；2026-11-18 01:32:00 | 301×5、催化剂2、金币0→311×1；成功 | `20261118-013145-730023-796854a50ef0d586` |
| `alchemy-context-batch303-twice-v1` | `b51ec80e2a2cae33`；2026-11-18 01:32:29 | 411×20、催化剂12、金币0→421×2；成功 | `20261118-013213-189365-b51ec80e2a2cae33` |

每项均20个请求，其中3次为受管钱包LoginUser，**仅1次业务变更**，所有HTTP200／业务0／已解码，`recovery=false`、`reconciliation_required=false`。两项原始ledger均再次离线核对到确切顺序 `最后LoginUser→ServerNowTime→ItemInfo→EquipInfo→CharInfo→PackInfo→PackInGameInfo→唯一Alchemy[Batch]`，进入卡带3009后至发送前没有再登录；后查登录后也重新进入同一卡带。独立 `*-postconditions.private.json` 均为verified，确认仅所选材料净变化、所有装备和角色保持不变、卡带前后核对通过；journal实际spent分别为 `{8:301:5,12:0:2}` 与 `{8:411:20,12:0:12}`。

验收汇总、提交、任务和独立postconditions均在 `local-validation/2026-11-17/todo-completion/authorized-real-acceptance/`，以以上两个新单发标签命名。305×3及306×46仍只有离线候选／模拟证据，未因303×2成功而宣称已逐配方实机验收。

当前预算制作范围明确为装备制作、普通炼金和批量炼金（`equipment/alchemy/alchemy_batch`）。Cooking目前没有生产protobuf／路由注册、AssistantService或制作UI可执行入口，本轮没有新增，也没有伪称完成烹饪验收。其余现有TalentSkillUse分支另按真实天赋作用面审计；不会通过虚构料理请求补齐验收。

## 本轮验证

- `backend/assistant_crafting_plan.py`、专项测试与验收脚本语法编译通过。
- 制作专项41项通过，含混合库存、递归预算、过期/保护堆叠、丢回执恢复、拒绝恢复及篡改反例，另覆盖逐atom重新进入卡带、登录失效、卡带／战斗阻塞、卡带位置变化保锁、原始typed前置链篡改和旧journal兼容。
- 属性精炼、主属性、经济分解、配装、制作和assistant共155项离线回归通过。
- 普通101×1与Batch303×2真实单发验收及完整后查均通过；本次文档收尾重读两份原ledger、journal、summary和独立postconditions，确认以上结果与登录顺序，没有发HTTP或再次消费。
- equipment panel新增一次必要只读 `ServerNowTime` 的fixture已补，并精确断言请求序列。未修改共享 `assistant_service.py` 或路由定义。
- 早期合并跑124项时曾碰到相邻growth任务的编辑窗口，该独立问题已由对应任务修复；本专项没有改其源码与测试。本文最终相邻155项回归已通过，全量项目回归由主流程统一报告。
