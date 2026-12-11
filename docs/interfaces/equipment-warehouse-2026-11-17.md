# 装备仓库与一键处理（2026-11-17）

已实现并部署到本地 8772 服务，build `2286f511af77100b`，PID 10036。

## 仓库界面

- 装备改为卡片，保留全部、武器、身体防具、头部防具、饰品、手部防具、专武七个分类。
- 左上角显示 N／R／SR／UR，右上角显示游戏品级评分，下面显示普通装备星级（无星及 1–3 星）；专武用金色框及所属角色文字区分，普通框为灰紫色。
- 设计表与游戏当前最高装备稀有度标记为 **UR**，没有把 UR 改成 SSR。专武沿用游戏的专武星标，不伪造普通品质星级。
- 筛选支持稀有度、星级、普通／专武、闲置可分解／穿戴／锁定／保护、强化等级范围、评分范围，以及名称／专武角色／配置及库存索引搜索。
- 排序支持获得顺序双向、评分双向、稀有度双向、星级双向、强化等级双向、部位、名称。获得顺序使用完整 int64／BigInt，不通过 Number 比较库存索引。未完整评分装备在评分排序中始终排后，评分范围筛选不包含未评分装备。
- 每页 48 张卡，全选筛选结果跨页生效。切换分类及分页保留选择，可清空；刷新后不再持有或失去处理资格的选择会移除。
- 点击卡片仍可锁定／解锁、品质炼制、手动强化。原按服装配置五槽装备、制作与炼金功能保留。

## 一键操作

1. **R 级一键分解**：扫描全仓库的 R 装备，不受当前分页／搜索／分类影响。
2. **SR及以上：强化满级并分解**：按当前分类、筛选、搜索结果选择 SR／UR 装备。先预览固定名单，再使用原客户端对应的 `/EquipUpgradeToBreakAuto`。满级来自每件 `EquipmentTable.maxLevel`（当前 +9），不允许提交低于满级的隐藏默认值。
3. **手动选择**：支持所选直接分解、所选 SR／UR 强化满级后分解。

共同规则：

- 穿戴、锁定、保护装备排除，专武默认保留；必须显式勾选允许批量处理专武后才可选择。
- 弹窗显示全部目标名称、类型、星级、当前等级、目标等级及评分，明确强化消耗金币／材料，分解不可撤回。打开预览不发业务请求，确认才发送固定 ID 和库存指纹。
- 服务端校验请求结构、稀有度模式、专武权限、持有及保护状态；指纹包含装备基础信息、品级／词条、穿戴、锁定、保护及标记。打开预览后的新掉落不加入名单，状态变化时不处理。
- 本地请求支持最多 10000 件固定目标；业务接口按客户端每批最多 100 件发送。每批后查询 EquipInfo，确认目标移除，检测未选择装备异常消失；再处理下一批。用户停止在批次间生效。
- 强化资源不足／尝试次数等明确停止结果，显示已分解、剩余、强化尝试、金币消耗并停止。不会把 HTTP 200 当成全部已分解。
- 回执／后查未知时保存未核对批次，保留既有变更锁、不自动重发；此前已核对结果保存在 `equipment-batch.private.json`，失败提示显示此前确认处理数量。
- 操作结果摘要在弹窗、历史和 API compact result 中保留，库存及任务查询缓存失效。

## 源码依据

原安装 `Assembly-CSharp.dll`，本轮只导出并阅读装备相关方法。私有导出：`local-validation/2026-11-17/equipment/source/`。

- `0x06003203`、`0x06003236`：按装备 rankGroupId 构建各强化段的 EquipmentRankTable.rankValue。
- `0x06003205`、`0x06003238`：第 i 个 rank 用 `(i+1, rankIndex-1)` 取对应段分数并相加，**不是 rank 编号相加**。
- `GradeScoreIcon.Set` `0x0600C310`、回调 `0x0600C31B`：完整品级才显示评分。未解锁三段时 UI 显示未评分，非法配置不推测分数。
- `EquipmentBatchProcessUI` `0x06010974`、`0x06010975`：强化分解请求分批最多 100 件。
- `0x0601C503`：客户端分解资格检查穿戴与锁定，本项目额外尊重既有 keep 保护。
- `0x0601C504`：强化上限来自设计表 maxLevel。

## 验证与部署

- 后端完整回归 **858 项通过**，其中新增装备仓库 19 项。
- 装备专项离线 DOM **41 项通过**；全站 DOM **398 项通过**（13 页、175 接口、0 错误）；日常设置 DOM **29 项通过**。
- 协议校验 593 当前消息，0 wire mismatch；未修改业务协议。
- 已用保存的 HTTP 库存记录离线重算 1377 件装备评分／指纹，并跑全站交互。
- 部署后只读同步 `/EquipInfo`、`/CharInfo`、`/CostumeInfo`、`/ItemInfo` 成功：当前 1379 件装备，1379 件元数据完整，272 件完整品级评分。**本轮真实游戏查询 4 次，强化、分解、消费、领奖均为 0**，没有用真实装备做破坏性验收。
- 最新只读核对 active／background_active／recovery／daily_recovery 为 null，reconciliation_required=false、arena_pending=false、source_changed=false。
- 浏览器视觉检查尝试被 Computer Use 工具中止：无法可靠核实当前浏览器 URL。未绕过限制，**不宣称浏览器视觉验收或真实分解验收**。

证据：`local-validation/2026-11-17/equipment/delivery-check.private.json`、`live-readonly-check.private.json`、`fixtures/dom-validation.private.json`。

可重跑的离线验证：

```powershell
.venv\Scripts\python.exe -X utf8 -m unittest discover -s backend/tests -q
node tools/test_equipment_warehouse_dom.cjs
node tools/test_daily_settings_dom.cjs
node tools/test_webui_dom.cjs local-validation/2026-11-17/equipment/fixtures
.venv\Scripts\python.exe -X utf8 tools/verify_protocol_schema.py
```
