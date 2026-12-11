"""UI metadata derived from current protocol/design tables, without network IO."""
from datetime import datetime, timedelta, timezone
from equipment_rules import equipment_fingerprint, equipment_score, dismantle_reason
from assistant_resources import hunt_currency, hunt_eligibility, hunt_plan, resource_cards, PAIRS
from mission_rules import mission_index
from routine_guidance import mission_guidance, routine_audit


SLOTS = ('武器', '身体防具', '头部防具', '饰品', '手部防具')


def pass_details(pass_id, info, catalog, login_context=None):
    """7A09/7A57/7A04/79FB/79FC; server -8 requires the active newbie step."""
    row=catalog.tables.rows('PassTable').get(pass_id)
    records=[p for p in info.pass_info if p.id==pass_id]
    title=catalog.text('NameTextTable',row.passNameTextId)[0] if row else None
    result=dict(id=pass_id,name=title or f'通行证 #{pass_id}',exp=sum(p.exp for p in records),level=None,claimable=[],status='locked',reason='通行证不在当前服务器状态或设计表中')
    if row is None or not records:return result
    if row.newbiePassStep:
        step=(login_context or {}).get('newbie_pass_step')
        if type(step) is not int:
            result['reason']='缺少本次登录的新手通行证阶段，请显式登录后再操作'
            return result
        if row.newbiePassStep!=step:
            result['reason']=f'新手第 {row.newbiePassStep} 阶段；当前第 {step} 阶段'
            return result
    levels=sorted((r for r in catalog.tables.rows('PassLevelTable').values() if r.groupId==row.passLevelGroupId),key=lambda r:r.id)
    if not levels or [r.id for r in levels]!=list(range(1,len(levels)+1)):
        result['reason']='通行证等级配置缺失或不连续，不能推测领取资格'
        return result
    thresholds=[0]
    for r in levels:thresholds.append(thresholds[-1]+r.nextNeedExp)
    exp=sum(p.exp for p in records)
    level=1
    for i,threshold in enumerate(thresholds):
        if exp<threshold:level=i;break
        if exp==threshold:level=i+1;break
        if i==len(thresholds)-1:level=len(thresholds)-1;break
    claimed={p.id:p for p in info.pass_reward_info if p.pass_id==pass_id}
    for r in levels:
        if r.id>level:continue
        marker=claimed.get(r.id)
        if r.basicRewardCount>0 and (marker is None or not marker.basic):
            result['claimable'].append(dict(level=r.id,channel='basic'))
        if records[0].active_premium_1 and r.pass1RewardCount>0 and (marker is None or not marker.premium_1):
            result['claimable'].append(dict(level=r.id,channel='premium_1'))
    result.update(level=level,exp=exp,status='claimable' if result['claimable'] else 'claimed',
                  reason='' if result['claimable'] else '当前等级没有尚未领取的奖励')
    return result


def event_mission_gate(event_id, group_id, responses, catalog, login_context=None):
    """Client 711A/711B/7125: progress alone does not unlock a day tab."""
    row=catalog.tables.rows('EventMissionGroupTable').get(event_id)
    if row is None or group_id not in row.missionGroupId:
        return False,'活动任务组尚无完整配置'
    related=[r for r in catalog.tables.rows('PassTable').values() if r.expEventMissionGroupId==event_id and r.newbiePassStep]
    if related and not any(r.newbiePassStep==(login_context or {}).get('newbie_pass_step') for r in related):
        return False,'当前新手通行证阶段未开放此任务'
    schedules=responses.get('EventScheduleInfo')
    clock=responses.get('ServerNowTime')
    matches=[s for s in schedules.event_schedule_info if s.event_type in (4,5) and s.event_id==event_id] if schedules else []
    now=clock.server_time if clock is not None else None
    active=next((s for s in matches if now is not None and s.is_active and s.start_date<=now<s.end_date),None)
    if row.scheduleType and active is None:
        return False,'活动未开放或缺少当前有效日程'
    if row.eventMissionType==3:
        active=next((s for s in matches if s.event_type==4 and now is not None and s.is_active and s.start_date<=now<s.end_date),None)
        if active is None:
            return False,'需当前活动开放时间才能核验按日解锁'
        # Both timestamps use the same +9h conversion; TimeSpan.Days is
        # elapsed full 24h periods, not calendar dates or UTC midnight.
        day=(now-active.start_date)//86400000
        index=list(row.missionGroupId).index(group_id)
        if index>day:return False,f'第 {index+1} 天开放；当前第 {day+1} 天'
    return True,''


def equipment_details(equipment, catalog):
    row = catalog.tables.rows('EquipmentTable').get(equipment.base_info.id)
    if row is None:
        return dict(supported=False, reason='装备不在当前设计表')
    reason=dismantle_reason(equipment)
    return dict(supported=True, slot=row.slotType, slot_name=SLOTS[row.slotType],
                grade=row.grade, rarity={1:'N',2:'R',3:'SR',4:'UR'}.get(row.grade, str(row.grade)), monster_hunt=bool(row.isMonsterHunt),
                quality=row.qualityType, quality_name={0:'普通',1:'高级',2:'顶级',3:'传说'}.get(row.qualityType,'未知'),
                family=row.uniqueEquipId,
                stars=0 if row.privateUniqueCharId else row.qualityType, exclusive_star=bool(row.privateUniqueCharId), tier=row.expect,
                exclusive_character_id=row.privateUniqueCharId,
                exclusive_character=catalog.lookup('unique_character', row.privateUniqueCharId)['display_name'] if row.privateUniqueCharId else None,
                max_level=row.maxLevel, fingerprint=equipment_fingerprint(equipment),
                can_dismantle=not reason, dismantle_reason=reason, **equipment_score(equipment,row,catalog.tables))


def adventure_details(responses, catalog, context=None):
    tables=catalog.tables
    now=responses['ServerNowTime'].server_time
    reset=next(iter(tables.rows('GameDefaultTable').values())).dailyResetTime
    # TimerManager.UnixTimeStampToDateTime adds 9 hours (0x0601AAA4),
    # CurrentDayOfWeek subtracts DailyResetTime's hour (0x0601AA97/1AAB6).
    day_time=datetime.fromtimestamp(now/1000,timezone.utc)+timedelta(hours=9-int(reset.split(':')[0]))
    day=(day_time.weekday()+1)%7
    schedules={s.group_id:s for s in responses['SkyWayScheduleInfo'].schedule_info}
    hunts=[]
    for r in tables.rows('HuntDispatchTable').values():
        schedule=schedules.get(r.typeGroupId)
        rewards=[dict(type=t,id=i,_name=catalog.item(t,i)) for t,i in zip(r.visualItemType,r.visualItemId)]
        currency=hunt_currency(r,tables)
        unlocked,reason=hunt_eligibility(r,responses)
        plan=hunt_plan(r,responses,tables,context=context)
        hunts.append(dict(group_id=r.groupId,id=r.id,name=catalog.lookup('hunt',f'{r.groupId}:{r.id}')['display_name'],
            difficulty=r.difficulty,ap=r.apPerTime,type_group_id=r.typeGroupId,type_id=r.typeId,
            reward=rewards[0] if rewards else {},rewards=rewards,
            category='狩猎' if r.groupId==1 else '金币' if r.typeGroupId==1 else '经验' if r.typeGroupId==2 else '属性石',
            bonus_rate=schedule.bonus_rate if schedule and day in schedule.day else 0,
            cost_type=currency,cost_name=PAIRS[currency]['name'],unlocked=unlocked,disabled_reason=reason,eligibility=plan))
    items=responses['ItemInfo'].item_info
    stones=[]
    for t,i in sorted({(t,i) for r in tables.rows('HuntDispatchTable').values() if r.groupId==2 and r.typeGroupId>=3 for t,i in zip(r.visualItemType,r.visualItemId)}):
        stones.append(dict(type=t,id=i,_name=catalog.item(t,i),count=str(sum(x.item_count for x in items if x.type==t and x.item_id==i))))
    return dict(hunts=hunts,stones=stones,bonus_day=day_time.strftime('%Y-%m-%d'),server_time=str(now),
                bonus_source='SkyWayScheduleInfo + ServerNowTime；按客户端重置时钟计算')


# Only conditions that have a corresponding implemented server workflow are
# mapped. An unknown condition stays manual, rather than reporting completion.
CONDITION_ACTIONS={0:('login','右上角登录'),7:('daily_hunt','副本扫荡'),9:('free_all','基础免费单抽'),
                   30:('daily','领取每日任务'),31:('daily','领取每日任务'),33:('cafeteria','结算餐厅'),34:('home','前往自己的小屋')}


def checklist(responses,catalog,login_context=None):
    indexed=mission_index(catalog.tables)
    pass_groups={}
    current_passes=responses.get('PassInfo')
    if current_passes is not None:
        for p in current_passes.pass_info:
            r=catalog.tables.rows('PassTable').get(p.id)
            if r:
                title=catalog.text('NameTextTable',r.passNameTextId)[0] or f'通行证 {p.id}'
                pass_groups.setdefault(r.expEventMissionGroupId,[]).append(title)
    items=[]
    def append(m,event_id=None):
        gt=2 if event_id is not None else m.group_type
        r=indexed.get((gt,m.group_id,m.id))
        title=catalog.text('LocalTextTable',r.titleLocalTextId)[0] if r else None
        action=CONDITION_ACTIONS.get(r.conditionType) if r else None
        if action and r.conditionSubType and r.conditionType not in (30,31):action=None
        target=r.conditionValue if r else None
        unlocked,locked_reason=event_mission_gate(event_id,m.group_id,responses,catalog,login_context) if event_id is not None else (True,'')
        items.append(dict(id=m.id,group_id=m.group_id,group_type=gt,event_id=str(event_id) if event_id else None,
            category=('通行证 · '+'、'.join(pass_groups[event_id]) if event_id in pass_groups else '活动') if gt==2 else '每日' if gt==0 else '每周' if gt==1 else '其他',
            name=title or f'任务 {m.group_id}:{m.id}',value=m.value,target=target,
            remaining=max(0,target-m.value) if target is not None else None,
            status='claimed' if m.is_complete else 'locked' if not unlocked else 'claimable' if target is not None and m.value>=target else 'pending',
            action=action[0] if action else None,
            automation=locked_reason if not unlocked else action[1] if action else '需手动完成；尚未实现对应完整流程',
            condition_type=r.conditionType if r else None,condition_sub_type=r.conditionSubType if r else None,
            **mission_guidance(r)))
    for m in responses['MissionInfo'].mission_info:append(m)
    for m in responses['EventMissionInfo'].event_mission_info:append(m,m.event_id)
    limits=[]
    for c in responses.get('ChargeCostInfo',()).cost_time_info if 'ChargeCostInfo' in responses else ():
        i=c.cost_item_info
        limits.append(dict(type=i.type,count=str(i.item_count),_name=catalog.item(i.type,i.item_id)))
    return dict(items=items,limits=limits,audit=routine_audit(items,responses['MissionInfo'],catalog),passes=[pass_details(p.id,current_passes,catalog,login_context) for p in current_passes.pass_info] if current_passes else [],daily_reset=str(responses['MissionInfo'].daily_mission_reset_time),
                weekly_reset=str(responses['MissionInfo'].weekly_mission_reset_time))
