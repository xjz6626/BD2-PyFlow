"""Versioned guide references and honest automation coverage, without IO."""
from mission_rules import mission_sections

GUIDE_SOURCES = [
    dict(title='游戏每日必做内容', url='https://www.gamekee.com/zsca2/643341.html', updated='2026-04-20'),
    dict(title='常驻资源、活动资源获取攻略', url='https://www.gamekee.com/zsca2/691473.html', updated='2026-06-01'),
    dict(title='装备指南 基础篇', url='https://www.gamekee.com/zsca2/613945.html', updated='2026-10-29'),
    dict(title='装备指南 进阶篇', url='https://www.gamekee.com/zsca2/634481.html', updated='2026-10-29'),
]
TERMS = [
    ('竞技场', '镜中之战', '保留竞技场俗称；黄金竞技场是另一玩法。'),
    ('火炬', '火把', '免费与累积资源分别预算。'),
    ('属性石', '火／水／风／光／暗圣石', '按当前库存最少的属性补充；界面保留属性石俗称帮助识别。'),
    ('傲慢塔', '傲慢之塔', '每日奖励与塔内挑战分开。'),
    ('讨伐日常奖励', '末日之书每日奖励', 'TotalWar 不属于公会讨伐；领奖不等于完成战斗。'),
    ('品质精炼／炼制', '强化级别精炼', '调整强化分数，不会把普通装备变成传说装备。'),
    ('词条洗练', '属性精炼', '与强化级别精炼分开；支持锁定、候选选择、目标组合与次数和材料预算。'),
    ('SSR装备', 'UR装备', '装备稀有度为 N／R／SR／UR。'),
    ('神像许愿', '女神像许愿', '客户端女神像交互使用 SquareReward；按每日资格执行，不重复许愿。'),
]

# Match protocol conditions exactly, never infer an executable action from text.
# support, feature, suggested daily steps, explanation
CONDITIONS = {
    (0, 0): ('partial', 'system', [], '登录按服务器逐日累计；一键日常不会重复登录补足天数。'),
    (7, 0): ('automatic', 'adventure', ['daily_hunt'], '副本扫荡可推进；按当前解锁、免费米饭及所选目标执行。'),
    (9, 0): ('automatic', 'gacha', ['free_all'], '仅使用当前基础免费单抽；免费次数已用完则保留未完成进度。'),
    (11, 21): ('automatic', 'routine', ['daily_hunt'], '按免费米饭设置执行；不足目标时不购买补足。'),
    (11, 32): ('automatic', 'routine', ['daily_torch'], '按免费火把设置执行；默认补库存最少的属性石。'),
    (30, 0): ('automatic', 'rewards', ['daily'], '领取达标每日任务后重新检查联动任务与阶段奖励。'),
    (31, 1): ('automatic', 'rewards', ['daily', 'weekly'], '先领取每日任务，再按服务器周累计进度领取。'),
    (33, 0): ('automatic', 'routine', ['cafeteria'], '结算格鲁菲餐厅营业额；次数不足仍需等候营业累计。'),
    (34, 0): ('automatic', 'life', ['home'], '进入自己的小屋；不等同于拜访或给他人增加人气。'),
    (6, 9): ('targeted', 'equipment', [], '在装备工坊选择配方与数量后制作；不自动选材料消费。'),
    (14, 0): ('targeted', 'equipment', [], '选择装备与材料后强化；不会为了周任务随机强化。'),
    (2, 0): ('partial', 'activities', [], '需要实际战斗消灭敌人；扫荡与跳过是否计数以服务器为准。'),
    (10, 0): ('partial', 'activities', [], '需要符合任务条件的游戏卡战斗（排除狩猎场）；按服务器进度判断。'),
    (280, 0): ('targeted', 'permanent', [], '在常驻周期挑战使用独立出战／应援配置挑战末日之书；每日领奖与实际战斗分别核对。'),
    (344, 0): ('automatic', 'routine', ['statue'], '女神像交互与 SquareReward 是同一客户端流程；按当天资格许愿，周次数按服务器累计。'),
    (343, 0): ('automatic', 'routine', ['daily_arcade'], '按当前开放的温泉连连看街机真实开始、原客户端游玩至通关并结束，后查任务；活动转盘／拼图不替代。'),
    (37, 0): ('automatic', 'routine', ['daily_arcade_menu'], '读取街机菜单后按客户端规则上报浏览事件并核对任务；不等于玩一局街机。'),
    (312, 0): ('automatic', 'routine', ['daily_room_visit'], '从当前服务器推荐中选择他人小屋，成功加载后上报拜访事件并核对任务。'),
    (36, 0): ('targeted', 'routine', ['daily_room_like'], '需显式勾选增加人气；选择本月尚未点赞的服务器推荐目标，逐次后查。'),
    (341, 0): ('manual', 'life', [], '当前提供钓鱼查询；完整自动钓鱼未接入。'),
    (1, 0): ('automatic', 'routine', ['daily_explore'], '按当前公告板接取并推进地图、对白、采集、搬物、调查和真实战斗；源对象缺失时不接取，并说明原因。'),
    (3, 0): ('targeted', 'life', [], '在生活与收藏选择当前地图真实奖励对象，按催化剂预算使用吸收天赋；任务是否增长以后查为准。'),
    (5, 0): ('manual', 'adventure', [], '在游戏内猎捕闪耀葛洛堤。'),
}

COVERAGE = [
    dict(name='免费单抽、免费米饭／火把、镜中之战', support='automatic', feature='routine', detail='已有日常自动流程；米饭目标与倍率可设置，执行前按服务器资格核对。'),
    dict(name='活动普通／困难、扫荡、任务奖励、转盘／拼图／宾果', support='automatic', feature='activities', detail='按当前活动日程、共享免费次数和扫荡资格执行；不购买次数。'),
    dict(name='餐厅营业额与熟客、邮件、登录奖励、任务、通行证', support='automatic', feature='routine', detail='消耗步骤结束后统一领取；约会阻塞礼物例外。'),
    dict(name='女神像许愿、傲慢之塔、末日之书', support='partial', feature='routine', detail='女神像按实际交互资格许愿；塔与末日之书已有每日奖励，爬塔与末日战斗独立处理。'),
    dict(name='派遣', support='targeted', feature='dispatch', detail='按催化剂预算与保留量处理所选对象，可领取完成奖励后重新派遣；进行中的对象不重发。'),
    dict(name='每周探索告示板', support='automatic', feature='routine', detail='完整推进实际接取、卡带地图切换、对白、采集、搬物、调查和原客户端战斗；未知源数据保留具体原因。'),
    dict(name='拜访／增加小屋人气、浏览街机', support='automatic', feature='routine', detail='按当前未达标任务执行；增加人气需勾选，不默认互动，同一目标每月一次。'),
    dict(name='温泉连连看街机', support='automatic', feature='routine', detail='当前开放玩法按原客户端逻辑真正开始、游玩和结束；浏览街机菜单是另一项任务。'),
    dict(name='钓鱼', support='manual', feature='life', detail='当前提供钓鱼查询，自动钓鱼尚未接入。'),
    dict(name='常驻商店兑换', support='targeted', feature='shops', detail='按当前在售商品、限购和重置周期管理；支持心愿单、货币预留及固定清单兑换，不自动消费。'),
    dict(name='黄金竞技场、末日之书、恶魔城与救赎之塔', support='targeted', feature='permanent', detail='独立配置、免费次数、原客户端战斗与原操作恢复；在常驻周期挑战选择执行，不自动开启额外挑战。'),
    dict(name='公会玩法', support='manual', feature='guild', detail='当前提供公会状态查询；公会战斗仍需在游戏内完成。'),
]


def mission_guidance(row):
    key = (row.conditionType, row.conditionSubType) if row else None
    if row and row.groupType not in (0,1) and key in ((37,0),(312,0)):
        return dict(support='automatic',feature='routine',suggested_steps=['daily_arcade_menu' if key==(37,0) else 'daily_room_visit'],
                    guidance='按当前活动／通行证日程、开放天数、持有状态和剧情最高完成进度核对；成功加载菜单或小屋后上报并独立后查。')
    support, feature, steps, hint = CONDITIONS.get(key, ('unknown', None, [], '当前任务条件尚未适配，请在游戏内确认并完成。'))
    return dict(support=support, feature=feature, suggested_steps=list(steps), guidance=hint)


def routine_audit(items, info, catalog):
    periods=[]
    for group_type, key, label in ((0, 'daily', '每日'), (1, 'weekly', '每周')):
        rows=[r for r in items if r['group_type']==group_type and r['event_id'] is None]
        counts={s:sum(r['status']==s for r in rows) for s in ('claimed','claimable','pending','locked')}
        periods.append(dict(id=key, name=label, total=len(rows), **counts,
            remaining=len(rows)-counts['claimed'],
            needs_manual=sum(r['status']=='pending' and r['support'] not in ('automatic',) for r in rows),
            reset=str(getattr(info, key+'_mission_reset_time')),
            sections=mission_sections(info, catalog.tables, group_type, catalog)))
    return dict(periods=periods, coverage=COVERAGE,
                terms=[dict(spoken=a, official=b, note=c) for a,b,c in TERMS], sources=GUIDE_SOURCES,
                note='任务清单只统计本次服务器返回项目；周常跨日累计不能一次补完。玩法覆盖提示不是账号完成状态。')
