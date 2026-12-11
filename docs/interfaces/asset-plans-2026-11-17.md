# 资产养成、配装与制作计划集成

新增模块不覆盖旧的满级分解和品质精炼，普通按钮按固定参数直接执行，全部变更由现有 WebUI 的串行变更锁承载；经济分解仍确认具体名单。

| 操作名 | 模块与运行入口 | 规范化 | 只读恢复 | 页面数据 |
|---|---|---|---|---|
| `equip_main_option` | `assistant_main_option.run_main_option` | `normalize_main_option(value,integer)` | `reconcile_main_option(service,case)` | 每件装备 `_main_option=main_option_choices(equipment,catalog)` |
| `equipment_economy` | `assistant_economy.run_economy` | `normalize_economy(value,integer)` | `reconcile_economy(service,case)` | `plan_economy(equip_info,tables,params)` |
| `growth_plan` | `assistant_growth_plan.run_growth` | `normalize_growth(value,integer)` | `reconcile_growth(service,case)` | `growth_options(service,state=None)`；state 为 CharInfo/CostumeInfo/CharAwakeInfo 映射 |
| `inventory_loadout` | `assistant_loadouts.run_loadout` | `normalize_loadout(value,integer)` | `reconcile_loadout(service,case)` | `loadout_options(service,equipment=None,characters=None)` |
| `crafting_plan` | `assistant_crafting_plan.run_crafting` | `normalize_crafting(value,integer)` | `reconcile_crafting(service,case)` | `crafting_options(service,equipment=None,characters=None,items=None)` |

所有运行入口接收 `(service,params)`。三方恢复身份要求原账本、pending case、当前 context 的非空 account/data_version 完全一致。各动作先将 sending 记录 flush/fsync/原子替换，再单次发送、持久回执、准确后查。合法空回执以存在 `response` 字段识别。恢复仅核对原动作，不重发、不自动继续剩余消费。

## 当前表与源码事实

- 首主属性切换：0600ABD7/070C0/07109。仅专武且同组有至少两个选项；全组选项含随机权重0。`EquipMainOptChange` 免费直接切换，不是随机精炼候选。2026-11-18 补核 060031C9/AB6C/AB33：同样要求当前强化等级达到 `EquipmentTable.maxLevel`；页面与直接执行均拦截未满级装备。
- 经济分解：按 EquipmentGrowthTable 当前等级升级费用与成功率规划期望目标，执行逐次 EquipUpgrade，并按实际硬预算、总尝试次数限制，再 EquipBreak。实际库存耗尽同样按当前等级分解。既有满级分解原入口保留。
- 完整养成：角色升级自动衔接 CharClassUp，史莱姆使用 ResourceTable.type=1 的真实经验。天赋升级要求累计 TalentGrowthTable.needExp；刻印三槽0-based，觉醒先要求三槽满级，且仅支付 CharAwakeTable.growthId 第一行费用（0600B50C）。服装强化、升华、潜能按当前行费用与拓扑前置，conditionGrade 对角色 growthgrade；nodeType1/2 不支持技能锁。
- 五槽配装：EquipmentTable.slotType=0..4，专武 privateUniqueCharId 对角色 uniqueCharId。默认禁止转移他人穿戴；显式允许时同一个 EquipBatchUse 同时包含来源角色的剩余五槽状态。后查所有旧装备指纹，仅允许计划内归属变化。
- 制作：0600CEBF/CD73 按**配方所需天赋阶级**取 CatalystValue，不按工人当前最高阶级；Catalyst 是钱包枚举12，对应 UserDBInfo.catalyst。0600CD69 对 alchemyCategory=2 额外乘 resultItemCount。催化剂为隐式服务端扣费，不混进请求 ItemInfo。
- 制作产出：装备结果由服务器随机，从 RandomBoxTable→RewardGroupTable 正权重装备池验证新增数量、ID、完整回执和全库存；炼金验证真实输出增量、材料和钱包净变动。天赋经验按06004013/014累计 needExp 上限夹取。恢复无回执时仍核对精确支付、产出、旧装备和角色状态，并限制可出现的天赋经验区间。

## 制作本地规划

时间字段沿用服务器原值。原客户端 `060192CC` / `060192D7` / `0600BD97` 仅以 `ExpiryTime > 0` 识别临时角色；当前真实常驻角色和永久材料含 `-32400000` 哨兵。资产模块只拦截正值临时角色，材料 `expiry_time <= 0` 均作永久，仅正值临期堆叠优先支付；不会归零或改写原 protobuf。

`compile_crafting(equipment,characters,items,tables,params,now,wallet=None)` 是纯本地规划函数，返回 available、steps、cost、shortages、budget_shortages。执行额外要求实时 gold/catalyst/equip_slot；本地预算计算可省略钱包，由执行前查确认，普通 UI 不额外发请求进行预览。

自动补材料仅沿当前 category1 装备材料配方链；不擅自用另一种原材料做 category2 转换。普通炼金（`recipe_type=alchemy`）使用 `Alchemy`；显式补材料（`recipe_type=alchemy_batch`）及装备制作缺料时使用 `AlchemyBatch`。二者是独立模式，普通炼金被拒绝后不会自动改发 Batch。

Batch 按客户端 `0600CED2/0600CEEC/06006FEF/06006FF0` 保留已有中间材料，只递归展开不足部分；请求中合并各层实际库存材料，催化剂累计每层实际制作次数乘该配方天赋阶级费用，一次只返回最终目标。Batch 内部虚拟中间产物不计入真实库存支出；后续独立装备制作消耗该最终材料时，仍计入该步预算。材料目录用一次只读 `ServerNowTime` 过滤过期堆叠。

用户仍可显式选择 category2 普通转换配方。自动补材料当前限定 category1、Resource 材料、单输入且单产出模型；循环依赖、多种中间配方、未知新解锁条件、数量溢出、单次补材料超过100目标或完整计划超过1000原子动作会在变更前拒绝。前端为每种实际支付材料提供独立硬预算输入。

## 前端

`static/asset-plans.js` 在 assistant.js 后加载，沿用原有 `flow()` 直接执行机制：

- `mainOptionDialog(e)`，首主属性切换。
- `economySalvageDialog(rows,includeExclusive=false)`，固定名单预算分解。
- `growthPlanPanel(d)`，完整养成目标队列，支持100项，预算默认0。
- `loadoutPlanPanel(d)`，多角色五槽队列，支持20角色；切换转移授权会清空旧队列。
- `craftingPlanPanel(d)`，固定配方、执行角色、辅助炼金角色、材料／催化剂预算。

`d` 包含对应的 `growth_options/loadout_options/crafting_options` 和 `inventory.items`。所有 int64 库存索引以字符串传递。

## 离线验证与边界

主属性8项、经济10项、养成14项、配装11项、制作17项，共60项专项测试；原随机精炼31项另行验证。`tools/test_asset_plans_dom.cjs` 13项交互回归检查实际按钮、参数队列、零预算、材料／催化剂输入、五槽转移授权与64位索引，无真实网络调用。

以上是当前源码、设计表、协议和离线模拟验证。没有在用户账号执行真实强化、分解、精炼、配装、养成或制作；不能将离线通过写成真实账号消费验收。

2026-11-18 补充回归：属性精炼 41 项、主属性 10 项、其余资产 56 项，共 107 项通过。真实明确拒绝后的只读核对由主执行流程完成，见属性精炼审计补充记录；该记录不代表新的随机精炼消费已验收。

2026-11-18 自动补材料与卡带上下文补充：制作专项41项通过；属性精炼、主属性、经济分解、配装、制作及 assistant 共155项离线回归通过。三次HTTP200／packet0／error10拒绝已通过客户端错误映射与当前Intro数据确认为“未找到当前进行中的游戏卡ID。”。每个炼金atom现于最后钱包登录后读取真实PackInfo→PackInGameInfo，冻结原typed前置和来源，后查同一卡带稳定状态；不将登录last_play_pack_id单独当已进入。新有限验收脚本将普通101×1和Batch303×2分两个单发标签顺序执行，任何失败即停；仅导入及candidate在禁止HTTP下通过，尚待主流程部署后的实机验收。详见 `alchemy-live-audit-2026-11-18.md`。
