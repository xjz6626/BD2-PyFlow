# 常驻普通战斗终局源码策略的后续适配

此文记录已经落地的普通战斗终局源码策略。模式4／7／16／19／20／21／27使用同一源码分类，
恢复回放、实际Enter世界增益与已确认死亡链已经集成并完成离线回归；新增实机验收由root串行执行。
原源码证据在
`local-validation/2026-11-18/roguelike-preview-audit/` 与 `tower-round-audit/`。

## 源码模式分类

| 模式 | 普通终局路径 | 服务器验证要求 | 业务收口 |
| --- | --- | --- | --- |
| 4 公告板真实遭遇战 | AC1→AC2；胜利AC3→AC6→AC9，败北直接ACA→19129 | 原Start回调19125→6F8只装seed／回执，没有逐回合BVS；有完整阵容继续精确验 | 原源场景遭遇、confirmedECB死亡链、单发QuestUpdate及独立TodayQuestInfo |
| 7 傲慢之塔 | 同普通AC2分支 | 同上 | typedEnd真实怪物与楼层计分回执，独立MonsterInfo／EvilCastleInfo，连续队伍HP |
| 21 救赎普通房间 | 胜利走AC2终局验证；败北AC1展示结果，退出走ACA→19129 | 普通败北没有源码必需的AC6；任何实际提供的服务器阵容仍严格验 | 本轮season／floor／room／state，临时角色与遗物，typedEnd回执与独立Info |
| 27 救赎水晶 | AC1先Preview；退出ACA→19129 | 不以不存在的逐回合BVS阵容为前提 | 原水晶房间与网络27绑定，实际得分回执与独立Info，不猜测伤害或胜负 |

AC9不会检查列表长度，但未知enum2没有合法语义。只对已证明模式接受空阵容Success3／team0；
明确state0／1／2／4不能作终局成功证明。实际提供任一侧阵容时沿原 `state_matches_snapshot`
要求两侧完整身份及HP精确一致，不添加单侧验证或模糊HP容差。早期InProgress1仅可继续只读轮询，
不能重发Start；明确Error4不能变成“无阵容所以成功”。

## 共享策略与恢复契约

保留三塔既有字符串 `tower_terminal_06000AC2_06000AC9`；4／7／21／27新增
`field_terminal_06000AC2_06000AC9`。只有模式被明确列入且实际native终局、原成功Enter／实际
world schedule／全部已发送Start回执和seed哈希一致，才能进入source终局分支。活动与魔兽不改。

Rogue专用宿主已像permanent宿主一样，在单位初始化之前安装实际Enter.event_schedule_info，
并在每个round／terminal回显entry_world_buff。Python的begin和边界严格核实际原Enter，
恢复继续保留原Enter而不另取当前活动信息。不得把StartResponse红方
基础HP强灌到本地以“修复”差异。

恢复全部使用独立当前native目录，原input／既有claims／seed／旧boundary不覆盖。恢复先逐字节
重算原全部已发阶段，再在首个未发阶段前核对：原真实pack唯一持有、非retry、has_active_battle=true，
同模式独立进度未变，且两次真实idle verifier；实际提供完整服务器阵容的历史恢复继续使用原精确
身份及HP核验。各模式的空阵容恢复进度比较分别为：

- 4：原TodayQuestInfo除倒计时today_end_time外完整一致，倒计时仍正且递减；原任务卡带／目标未变。
- 7：相同pack的EvilCastleInfo相同season、所选层与既有进度不变。
- 21／27：EvilCastleRogueLikeInfo的season／floor／room／pending state及临时整轮快照完整一致。
- 已有End成功回执的场次只重算并重放本地回执，不重新发End；保留其已经核验的终局证据。

source link继续绑定原context／native_input_sha256／plan／原成功Enter和新边界raw SHA。
普通直接场的原目录和新恢复目录必须为同根兄弟；探索／傲慢的原子战斗在父job内，恢复目录为父job
同根兄弟，必须按真实子目录类型验证，不能盲目放开任意路径。

## 公告板confirmedECB死亡链

公告板不能简单关闭BVS逐回合检查后沿用旧的“逐回合server-verified死亡”声明。新独立helper
`source_death_events(original_directory,boundary_directory,claims,boundary)`使用原真实claims与新
native审计目录，验证以下不可变链：

1. 原native-input与context／实际Enter／模式4／物理pack／真实怪物绑定。
2. 每个已发Start请求与真实typed response（含服务器seed）哈希；不制造或挑选seed。
3. 每个原本机selection draw的[0,100)范围、累积前缀、request哈希及前条hash；恢复必须重放原draw。
4. 原06000ECB确定死亡、06000AB8/AB5按batch去重的累积事件；不以最终HP替代死亡事件，复活后仍保留
   原已确认死亡，不把重复观察事件多算。
5. 每轮schema1 trace的phase／snapshot／selection／previous／request／response哈希与最终boundary一致。
   有实际完整BVS时仍全验；空阵容明确Success3只代表源码终局验证，不冒充逐回合HP证据。
6. 本地真实终局与原typedEnd胜负相同，typed普通Exit及最终idle。

边界额外标明 `death_verification_policy=source_confirmed_ecb_06000ECB_06000AB8`。
旧server-verified helper保持原严格语义，新helper不能被活动／其他模式复用绕过HP检查。
恢复mode4的selection读取原目录已有draw，新的selection／death trace写当前独立目录，并逐条核原已有
记录是否完全一致；任何差异都在网络新变更前拒绝。

死亡helper只返回真实事件证据，不宣称任务完成。已有explorer的 `_battle_binding` 保留原真实场景／
怪物／任务阶段前查，`_battle_expected` 依据目标magicValue与confirmedECB计算实际可上报增量，
`_report_battle` 保留QuestUpdate单发和独立TodayQuestInfo检查。不能仅凭End胜利给任务增加目标值。

## 已完成的离线与受控实机验收

`test_field_source_resume_guard.py`已覆盖4／7／21／27共25种恢复情形：原Enter／Start只在本机重放；
漂移请求、pack不active、retry卡带、任务目标／赛季／救赎房间变化、第二次verifier不稳定、任务倒计时
跨重置全部拒绝任何新变更；原有文件字节不变。每次成功恢复只发未发送的End与Exit。
世界增益回读、source link路径及原边界不可覆盖由source integration测试单独覆盖。
mode4的复活、同batch去重、跨batch第二次死亡、selection与seed／hash改动、缺typedEnd、
服务器HP不一致全部拒绝等用例已通过。游戏请求仍由root串行进行每种有限单次验收，合法败北不重打，
仅确认正确结算与独立进度；公告板以真实目标增量及任务链完成为额外收口。

2026-11-18只读识别已经确认：旧mode16原84层由同局恢复真实通关，旧mode19原41层合法败北并
完整退出，mode20旧200回合监控场已由唯一显式Exit(true)取消。后者不算通关、不算败北、不算完成
战斗。新mode20使用独立唯一label `permanent-tower-20-source-playing-one`，已在job
`7f38467b4410b4f9`完成16次真实Start后合法败北、End／Exit和独立进度不增，实际原生战斗状态
getter=true，最终idle无锁。取消证明没有被用来取代这个新场的终局、typedEnd和独立业务后查。

源初始化缺项、实际只读预检及manifest约束详见
`native-battle-initialization-2026-11-18.md`。旧16／19的历史证明没有新getter回显，按原历史契约保留，
不会把新元数据强加给历史证据，也不会为取得新格式而重打已结束场次。
