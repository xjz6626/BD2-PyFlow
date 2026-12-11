"""Authored exploration interactions, not target-value progress shortcuts.

The current TodayQuest scripts contain five condition families. Their local
events are resolved against the owning pack DB and installed scene objects.
Dialogue runs every authored line; collection/research clicks one actual object;
carry requires a class-1 object before its destination trigger; hunts are left
to the original-client field battle engine.
"""
from collections import deque
from copy import deepcopy
import math

from routine_design import PackDesign,SceneCatalog


class UnsupportedExploration(ValueError):
    pass


def quest_pack_id(quest,row,expected_pack=None):
    """Resolve type-2 ownership from its authored table without rewriting wire IO.

    QuestAccept/TodayQuestInfo may return id-only QuestDBInfo. An explicit
    different wire pack remains a conflict, never an omitted value.
    """
    if(quest is None or row is None or row.type!=2 or quest.id!=row.id or row.packId<=0
        or quest.pack_id not in(0,row.packId)or expected_pack is not None and expected_pack!=row.packId):
        raise UnsupportedExploration('探索任务编号或源配置卡带与服务器状态不一致。')
    return row.packId


def ready(quest,row):
    try:quest_pack_id(quest,row)
    except UnsupportedExploration:return False
    return (len(set(quest.object_id))>=row.conditionCount if row.conditionType in(2,9,18)
            else quest.value>=row.conditionCount)and row.conditionCount>0


def _range(row,quest_id):
    # FieldObjectBase 4838/4876 keeps positive IDs in a HashSet and uses
    # Contains. RangeType is the interaction-effect prefab (483C/48A9),
    # not an instruction to expand the first/last quest into an interval.
    values={value for value in row.questRange if value>0}
    return not values or quest_id in values


def point(value):
    if not isinstance(value,dict)or set(value)!={'x','y','z'}or any(type(v)not in(int,float)or not math.isfinite(v)for v in value.values()):
        raise UnsupportedExploration('地图对象没有有效的真实坐标。')
    return {k:float(value[k])for k in('x','y','z')}


class World:
    def __init__(self,tables,pack_id,*,scenes=None):
        self.tables=tables;self.pack_id=pack_id;self.design=PackDesign(tables,pack_id)
        self.scenes=scenes or SceneCatalog(tables)
        self.maps={i:r for i,r in tables.rows('MapTable').items()if r.packId==pack_id}

    def clear(self,quest_id,pack,info):
        if not quest_id or quest_id in info.clear_quest_ids:return True
        # IsClearQuest(06007C80) treats all main quests as clear after the
        # pack's ordinary story is complete and no retry is active.
        if pack.is_pack_complete and not pack.is_retry:
            main=self.tables.rows('QuestTable'+str(self.pack_id))
            if any(r.id==quest_id and r.type==0 for r in main.values()):return True
        return False

    def path(self,origin,target,pack,info):
        if origin not in self.maps or target not in self.maps:raise UnsupportedExploration('探索起点／终点不属于当前卡带。')
        queue=deque([(origin,[])]);seen={origin};gates=self.design.rows('FieldGateTable')
        while queue:
            current,path=queue.popleft()
            if current==target:return path
            for obj in self.scenes.objects(self.pack_id,current,'gate'):
                gate=gates.get(obj['id'])
                if gate is None or gate.type==1 or gate.enableCollectionId:continue
                if gate.showQuestId and not self.clear(gate.showQuestId,pack,info):continue
                after=bool(gate.positionQuestId and self.clear(gate.positionQuestId,pack,info))
                dest=gate.afterMapId if after else gate.beforeMapId
                data=obj['details'].get('_questAfterMapData'if after else'_questBeforeMapData',{})
                if dest not in self.maps or dest in seen or not data:continue
                warp=point(data.get('movePlayerPosition'))
                if not obj['authored_active']:continue
                step=dict(gate=gate.id,from_map=current,map_id=dest,entry=point(obj['position']),
                    position=warp,colleagues=[point(p)for p in data.get('moveColleaguePosition',[])])
                seen.add(dest);queue.append((dest,path+[step]))
        raise UnsupportedExploration('当前真实解锁状态没有已适配的地图通路；未直接跳到目标地图。')

    def _objects(self,row,kind):
        return {o['id']:o for o in self.scenes.objects(row.packId,row.mapId,kind)}

    def dialogue(self,row):
        if len(row.magicValue)!=2 or row.conditionCount!=1:raise UnsupportedExploration('当前探索对话参数不属于已核实的NPC／对白组。')
        npc_id,group=row.magicValue;obj=self.scenes.object(row.packId,row.mapId,'npc',npc_id)
        npc=self.design.rows('FieldNpcTable').get(npc_id)
        if npc is None or npc.mapId!=row.mapId or npc.packId!=row.packId:raise UnsupportedExploration('探索NPC与真实场景不一致。')
        rows=sorted((r for r in self.design.rows('NPCTalkTable').values()if r.groupId==group),key=lambda r:r.id)
        if not rows or [r.id for r in rows]!=list(range(1,len(rows)+1))or any(r.selectDialogId or r.returnId for r in rows):
            raise UnsupportedExploration('探索对白新增选择／回跳或缺行，需要更新对白执行器。')
        transcript=[]
        for r in rows:
            text=self.design.text('StoryTextTable',r.npcDialogStoryTextId)
            if not text:raise UnsupportedExploration('探索对白没有当前语言文本，未当作已播放。')
            transcript.append(dict(line=r.id,text_id=r.npcDialogStoryTextId,text=text,pack_id=r.packId))
        return dict(kind='dialogue',object=obj,dialogue_group=group,transcript=transcript,
                    quest_value=1,source_method='0600215D')

    def interactions(self,quest,row):
        if row.packId!=self.pack_id or row.type!=2 or row.conditionCount<=0:raise UnsupportedExploration('不是当前卡带的有效探索阶段。')
        quest_pack_id(quest,row,self.pack_id)
        if row.acceptCinemaName or row.completeCinemaName:raise UnsupportedExploration('探索阶段新增过场，尚未执行过场时不能上报完成。')
        if row.conditionType==19:return []if ready(quest,row)else[self.dialogue(row)]
        if row.conditionType==1:return [dict(kind='battle',targets=list(row.magicValue),source_method='TODAY_QUEST_4')]
        if row.conditionType not in(2,9,18):raise UnsupportedExploration('探索阶段包含未适配的新交互类型。')
        kind='research'if row.conditionType==18 else'quest';objects=self._objects(row,kind);commands=[]
        definitions=self.design.rows('FieldResearchObjectTable'if kind=='research'else'FieldQuestObjectTable')
        if kind=='quest':
            # 06004838/06004876 chooses PlayQuestId from the object's exact
            # positive QuestRange, not from the quest's MagicValue. Then
            # 06004D16 -> 06007C5E/06007C61 sends that scene DTO's actual Id.
            # E.g. current 1005023 has a stale MagicValue but its authored
            # destination is explicitly bound by QuestRange. Never infer an
            # object from a similar number or include unbound generic props.
            bound={ident for ident in objects if ident in definitions
                and row.id in {q for q in definitions[ident].questRange if q>0}}
            ordered=list(dict.fromkeys(ident for ident in row.magicValue if ident in bound))
            ordered.extend(sorted(bound-set(ordered)))
        else:ordered=list(row.magicValue)
        for ident in ordered:
            if ident in quest.object_id:continue
            obj=objects.get(ident);definition=definitions.get(ident)
            if obj is None or definition is None:continue
            if kind=='quest'and(not _range(definition,row.id)or definition.isDisableInteraction or definition.questTimeline or definition.questSimpleTalkGroupId):continue
            try:obj=self.scenes.object(row.packId,row.mapId,kind,ident)
            except ValueError as exc:raise UnsupportedExploration('探索场景对象不唯一，未选择任意一个实例。')from exc
            commands.append(dict(kind='carry'if row.conditionType==9 else'research'if row.conditionType==18 else'collection',
                object=deepcopy(obj),quest_value=ident,source_method='06004D15'if kind=='research'else'06004D16'))
        needed=max(0,row.conditionCount-len(set(quest.object_id)))
        if len(commands)<needed:raise UnsupportedExploration('当前探索阶段缺少足够的有效场景对象；未替换成目标数量。')
        return commands[:needed]

    def carry(self,map_id,pack,info,field_objects,used=()):
        records={r.id:r for r in field_objects.field_action_object_info}
        definitions=self.design.rows('FieldActionObjectTable');groups=self.design.rows('FieldActionObjectGroupTable')
        result=[]
        for obj in self.scenes.objects(self.pack_id,map_id,'action'):
            row=definitions.get(obj['id']);group=groups.get(row.fieldObjectGroupId)if row is not None else None
            if (row is None or group is None or group.type!=1 or row.id in used or row.mapId!=map_id
                or row.moveSpeed<=0):continue
            if row.questId:
                cleared=self.clear(row.questId,pack,info)
                if cleared and row.questEnableType not in(0,1)or not cleared and row.questEnableType not in(0,2):continue
            item=deepcopy(obj);saved=records.get(row.id)
            if saved is not None and saved.HasField('position')and saved.position.map_id:
                if saved.position.map_id!=map_id:continue
                item['position']=dict(x=saved.position.x,y=saved.position.y,z=saved.position.z)
            item.update(group_id=group.id,speed=row.moveSpeed);result.append(item)
        if not result:raise UnsupportedExploration('当前地图没有合法可拾取的搬运物，未直接触发交付。')
        return sorted(result,key=lambda o:o['id'])

    def encounter(self,row,monsters,now):
        decks=self.design.rows('BattleDeckTable');defs=self.design.rows('FieldMonsterTable')
        objects=self._objects(row,'monster');group_ids=set(self.tables.rows('PackTable')[row.packId].fieldMonsterGroupId)
        for record in monsters.monster_info:
            deck=decks.get(record.battle_deck);definition=defs.get(record.monster_id);obj=objects.get(record.monster_id)
            if (record.group_id not in group_ids or not record.active_flag or record.respawn_time>now
                or record.life_end_time>0 and record.life_end_time<=now or deck is None or definition is None or obj is None):continue
            if record.battle_deck not in definition.battleDeckId:continue
            # A source prefab id can occur more than once in a map. Never
            # silently use the last dictionary entry as its actual encounter.
            obj=self.scenes.object(row.packId,row.mapId,'monster',record.monster_id)
            if set(deck.charId).intersection(row.magicValue):
                return dict(pack_id=row.packId,battle_deck=record.battle_deck,group_id=record.group_id,monster_id=record.monster_id),deepcopy(obj)
        raise UnsupportedExploration('当前服务器和地图没有仍存活的目标怪物；未复用历史敌人或伪造战果。')

    def hunting_stages(self,row):
        """The source hunting map, not an inferred monster/group number.

        06004C29/06007237 select HuntingGround from the current authored
        HuntingGroundTable. Quest target icons alone do not make a monster a
        mode-4 quest object: 06004838/06004876 require a positive exact
        QuestRange binding for that different branch.
        """
        if row.packId!=self.pack_id or row.type!=2 or row.conditionType!=1:return {}
        return {r.id:r for r in self.design.rows('HuntingGroundTable').values()if r.mapId==row.mapId}

    def hunting_encounter(self,row,response,now,*,excluded=()):
        """Resolve a real current hunting record, including a boss prerequisite.

        06007230 installs HuntingGroundInfo's MonsterInfo, separately from
        ordinary MonsterInfo. 0601912A only installs server-returned monsters
        after End; it never creates a missing boss locally. Thus a prerequisite
        can only be an active normal monster of this same current difficulty,
        when its authored boss is the accepted quest's exact target.
        """
        stages=self.hunting_stages(row)
        if not response.HasField('hunting_ground_info'):
            raise UnsupportedExploration('当前猎场没有服务器状态，未猜测初始化或生成首领。')
        state=response.hunting_ground_info
        stage=stages.get(state.current_id if state.current_id>0 else 1)
        if state.pack_id!=self.pack_id or stage is None:
            raise UnsupportedExploration('当前猎场卡带、难度或任务地图与源配置不一致。')
        definitions=self.design.rows('FieldMonsterTable');decks=self.design.rows('BattleDeckTable')
        allowed=list(stage.monsterId)+([stage.bossId]if stage.bossId else[])
        if not allowed or len(set(allowed))!=len(allowed):
            raise UnsupportedExploration('当前猎场的源怪物列表缺失或重复。')
        records={r.monster_id:r for r in state.monster_info}
        if len(records)!=len(state.monster_info)or any(ident not in allowed for ident in records):
            raise UnsupportedExploration('服务器猎场怪物重复或不属于当前真实难度。')
        def source(ident):
            definition=definitions.get(ident)
            if definition is None or any(q>0 for q in definition.questRange):
                raise UnsupportedExploration('猎场怪物缺少普通遭遇源定义或具有独立任务绑定。')
            return definition
        def targets(ident):
            definition=source(ident)
            return any(deck is not None and set(deck.charId).intersection(row.magicValue)
                for deck in(decks.get(i)for i in definition.battleDeckId))
        boss_target=bool(stage.bossId and targets(stage.bossId))
        live=[]
        for ident in allowed:
            record=records.get(ident)
            if record is None or not record.active_flag or record.respawn_time>now or record.life_end_time>0 and record.life_end_time<=now:continue
            definition=source(ident);deck=decks.get(record.battle_deck)
            if(record.group_id!=definition.regenId or record.battle_deck not in definition.battleDeckId or deck is None):
                raise UnsupportedExploration('服务器猎场遭遇的刷新组或战斗配置与源怪物不一致。')
            obj=self.scenes.object(row.packId,row.mapId,'monster',ident)
            if not obj.get('authored_active'):
                raise UnsupportedExploration('当前猎场怪物不属于有效源场景。')
            match=bool(set(deck.charId).intersection(row.magicValue))
            if match or boss_target and ident in stage.monsterId:
                live.append((not match,ident,record,obj))
        if not live:
            raise UnsupportedExploration('当前猎场尚无存活的目标或其同难度前置怪物；未制造首领或切换难度。')
        _,ident,record,obj=sorted(live,key=lambda v:(v[0],allowed.index(v[1])))[0]
        if ident in excluded:
            raise UnsupportedExploration('原猎场遭遇已经执行，但服务器尚未推进；未重复挑战或重新刷新。')
        definition=source(ident)
        default=next(iter(self.tables.rows('GameDefaultTable').values()))
        cost=default.useBossHuntingAp if definition.type==1 else default.useNormalHuntingAp
        if type(cost)is not int or cost<=0:raise UnsupportedExploration('当前猎场缺少已核实的免费米饭费用。')
        return(dict(mode=5,pack_id=row.packId,battle_deck=record.battle_deck,group_id=record.group_id,monster_id=ident),
            deepcopy(obj),dict(stage_id=stage.id,boss_id=stage.bossId,prerequisite=not targets(ident),
                free_rice_cost=cost,source_method='06004C29/06007230/06007237/06003582/06003583'))
