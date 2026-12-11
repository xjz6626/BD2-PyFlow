"""Pure current-client checks for permanent battle content."""
import hashlib
import json
import protos_pb2 as pb

from game_workflows import WorkflowPrecondition


COLOSSEUM_FREE = 52
COLOSSEUM_PAID = 53
ROGUELIKE_FREE = 35
ROGUELIKE_PAID = 38


def totalwar_contents_equal(expected, observed):
    """Contents rows are keyed by character; their equipment order is exact.

    The server returns these character loadouts in its own order after Save.
    Only that outer order is immaterial: duplicate identities, missing/extra
    rows, equipment/connection changes and protobuf unknown fields still fail.
    """
    left = list(expected); right = list(observed)
    if len(left) != len(right):
        return False
    left_by_id = {row.char_inven_index: row for row in left}
    right_by_id = {row.char_inven_index: row for row in right}
    return (len(left_by_id) == len(left) and len(right_by_id) == len(right)
            and set(left_by_id) == set(right_by_id)
            and all(row == right_by_id[ident] for ident, row in left_by_id.items()))


def totalwar_deck_equal(expected, observed):
    """Preserve complete deck order and root fields, key only contents rows."""
    if type(expected) is not type(observed) or not totalwar_contents_equal(
            expected.contents_item_info, observed.contents_item_info):
        return False
    left = type(expected)(); left.CopyFrom(expected); left.ClearField('contents_item_info')
    right = type(observed)(); right.CopyFrom(observed); right.ClearField('contents_item_info')
    return left == right


def validate_active_sequences(active, label):
    """Original 09ECF/07E95 assign field units exactly 1..party count."""
    if sorted(row.sequence for row in active) != list(range(1, len(active) + 1)):
        raise WorkflowPrecondition(label + '出战角色的出手顺序必须从 1 开始连续排列，且不能重复。')


def validate_roguelike_deck(decks, characters):
    """Current-run party, original default 3x4 grid and one-based order."""
    active = [row for row in decks if row.position >= 0]
    owned = {row.inven_index for row in characters}
    if (not 1 <= len(active) <= 5 or
            any(row.char_inven_index not in owned for row in active) or
            len({row.char_inven_index for row in active}) != len(active)):
        raise WorkflowPrecondition('救赎之塔仅能使用本轮临时角色，最多五人。')
    positions = [row.position for row in active]
    if len(set(positions)) != len(positions) or any(value >= 12 for value in positions):
        raise WorkflowPrecondition('救赎之塔角色位置必须位于 3×4 阵型的 0–11 格内，且不能重复。')
    validate_active_sequences(active, '救赎之塔')
    return active


def roguelike_deck_equal(expected, observed):
    """Keep every real row exact while accepting canonical server empty slots.

    The server may pad the original four-character default save to five rows
    with CharInvenIndex=0, Position=-1, Sequence=5. These are empty slots, not
    additional temporary characters. No nonempty reserve row is discarded.
    """
    def content(rows):
        values=list(rows)
        # Original party constant 06001040 is five. The observed server
        # padding fills its fifth slot, rather than adding a sixth party row.
        if len(values)>5:return None
        occupied=[];slots=set()
        for row in values:
            if row.sequence>0:
                if row.sequence in slots:return None
                slots.add(row.sequence)
            if row.char_inven_index==0:
                if(not 1<=row.sequence<=5
                    or row!=pb.DeckDBInfo(position=-1,sequence=row.sequence)):return None
                continue
            occupied.append(row.SerializeToString(deterministic=True))
        return occupied
    left,right=content(expected),content(observed)
    return left is not None and right is not None and left==right


def _colosseum_rule_map(tables, season):
    """0600300A/B/C: resolve rules only through the current season group."""
    row = tables.rows('ColosseumSeasonTable').get(season)
    if row is None:
        raise WorkflowPrecondition('当前黄金竞技场赛季规则未载入，请更新设计数据后同步。')
    rules = {}
    for rule in tables.rows('ColosseumRuleGroupTable').values():
        if rule.groupId != row.ruleGroupId:
            continue
        if rule.ruleType in rules:
            raise WorkflowPrecondition('当前黄金竞技场赛季存在重复规则，请更新设计数据。')
        rules[rule.ruleType] = rule
    return rules


def _colosseum_values(rules, kind, default, *, minimum=None, count=None):
    values = list(rules[kind].ruleValue) if kind in rules else list(default)
    if (count is not None and len(values) != count or
            minimum is not None and any(v < minimum for v in values)):
        raise WorkflowPrecondition('当前黄金竞技场赛季规则不完整或数值无效。')
    return values


def colosseum_bless_limits(tables, season):
    """06003013/14: absent side rule means zero usable blessing points."""
    rules = _colosseum_rule_map(tables, season)
    return {side: _colosseum_values(rules, kind, [0], minimum=0, count=1)[0]
            for side, kind in (('attack', 14), ('defense', 15))}


def colosseum_match_type(tables, season):
    """06003011: rule type 3; absent rule defaults to CM_DIRECT (0)."""
    value = _colosseum_values(_colosseum_rule_map(tables, season), 3, [0], count=1)[0]
    if value not in (0, 1):
        raise WorkflowPrecondition('当前黄金竞技场匹配类型尚未适配，请更新设计数据。')
    return value


def colosseum_season_rules(tables, season):
    """0600300E/0F/10 and 301D..3025; source defaults, never PvP constants."""
    rules = _colosseum_rule_map(tables, season)
    grid = _colosseum_values(rules, 1, [3, 4], minimum=1, count=2)
    maximum = _colosseum_values(rules, 2, [5], minimum=1, count=1)[0]
    blocked = _colosseum_values(rules, 29, [], minimum=0)
    if maximum > grid[0] * grid[1] or any(v >= grid[0] * grid[1] for v in blocked):
        raise WorkflowPrecondition('当前黄金竞技场人数或禁用位置超出赛季阵型。')
    limit = _colosseum_values(rules, 32, [], minimum=0)
    return dict(season=season, columns=grid[0], rows=grid[1], max_characters=maximum,
        blocked_positions=blocked,
        banned_costumes=_colosseum_values(rules, 30, [], minimum=1),
        banned_blessings=_colosseum_values(rules, 31, [], minimum=1),
        cost_limit=limit[0] if limit else None,
        bless_limits=colosseum_bless_limits(tables, season))


def colosseum_costs(tables, popularity):
    """06007B52/70/58: current server Cost map, exact CostDefault for misses."""
    import protos_pb2 as pb
    if not isinstance(popularity, pb.PopularCostumeInfoResponse):
        raise WorkflowPrecondition('当前黄金竞技场服装费用未完整返回，请同步后重试。')
    defaults = list(tables.rows('ColosseumDefaultTable').values())
    if len(defaults) != 1 or defaults[0].costDefault < 0:
        raise WorkflowPrecondition('黄金竞技场默认服装费用配置不完整。')
    costs = {}
    for row in popularity.info:
        if row.id <= 0 or row.cost < 0 or row.id in costs:
            raise WorkflowPrecondition('当前黄金竞技场服装费用标识重复或无效。')
        costs[row.id] = row.cost
    return dict(default=defaults[0].costDefault, by_costume_id=costs)


def validate_colosseum_deck(tables, decks, costumes, season, popularity=None):
    """Validate geometry/bans/budget before saving or matching a real team."""
    rules = colosseum_season_rules(tables, season)
    active = [row for row in decks if row.position >= 0]
    if not 1 <= len(active) <= rules['max_characters']:
        raise WorkflowPrecondition('黄金竞技场出战人数超出当前赛季上限。')
    positions = [row.position for row in active]
    if (len(set(positions)) != len(positions) or
            any(v >= rules['rows'] * rules['columns'] or v in rules['blocked_positions'] for v in positions)):
        raise WorkflowPrecondition('黄金竞技场存在重复、越界或本赛季禁用的位置。')
    validate_active_sequences(active, '黄金竞技场')
    outfits = {row.inven_index: row for row in costumes}
    ids = [];selected_costumes=set()
    for row in decks:
        if row.position < 0 and not row.costume_inven_index:
            continue
        outfit = outfits.get(row.costume_inven_index)
        if outfit is None or outfit.id <= 0:
            raise WorkflowPrecondition('黄金竞技场出战服装未持有或不存在。')
        if outfit.inven_index in selected_costumes:
            raise WorkflowPrecondition('黄金竞技场同一件服装不能重复选择；同角色的不同服装可以分别出战。')
        selected_costumes.add(outfit.inven_index)
        if outfit.id in rules['banned_costumes']:
            raise WorkflowPrecondition('黄金竞技场配置包含本赛季禁用服装。')
        # Original 0601932A/1951F counts every nonempty costume row,
        # including a selected reserve; moving it off-grid cannot evade cost.
        ids.append(outfit.id)
    total = None
    if rules['cost_limit'] is not None or popularity is not None:
        costs = colosseum_costs(tables, popularity)
        total = sum(costs['by_costume_id'].get(ident, costs['default']) for ident in ids)
        if rules['cost_limit'] is not None and total > rules['cost_limit']:
            raise WorkflowPrecondition('黄金竞技场服装总费用超出当前赛季上限。')
    return dict(rules=rules, total_cost=total, active_count=len(active))


def validate_colosseum_bless(tables, groups, season):
    limits = colosseum_bless_limits(tables, season)
    rules = _colosseum_rule_map(tables, season)
    banned = set(_colosseum_values(rules, 31, [], minimum=1))
    if set(groups) != {0, 1}:
        raise WorkflowPrecondition('黄金竞技场祝福需分别保存进攻与防御两组。')
    for group, side in ((0, 'attack'), (1, 'defense')):
        ids = groups[group]
        if len(set(ids)) != len(ids):
            raise WorkflowPrecondition('同一侧祝福不能重复。')
        if banned.intersection(ids):
            raise WorkflowPrecondition('黄金竞技场配置包含本赛季禁用祝福。')
        rows = [tables.rows('ColosseumBlessTable').get(ident) for ident in ids]
        if any(row is None or row.usePoint < 0 for row in rows):
            raise WorkflowPrecondition('黄金竞技场祝福配置不存在或点数无效。')
        if sum(row.usePoint for row in rows) > limits[side]:
            raise WorkflowPrecondition(('进攻' if group == 0 else '防御') + '祝福超出当前赛季点数上限。')
    return limits


def colosseum_bless_options(tables, catalog, season):
    banned = set(colosseum_season_rules(tables, season)['banned_blessings'])
    values = []
    for row in tables.rows('ColosseumBlessTable').values():
        relic = tables.get('RLRelicTable', row.relicId)
        values.append(dict(id=row.id,
            name=catalog.text('NameTextTable', relic.relicNameTextId)[0] or str(row.id),
            description=catalog.text('NameTextTable', relic.relicDescTextId)[0] or '',
            points=row.usePoint, icon=relic.relicIcon, banned=row.id in banned))
    return values


def signature(value):
    if hasattr(value, 'SerializeToString'):
        value = value.SerializeToString(deterministic=True)
    elif not isinstance(value, bytes):
        def convert(v):
            if hasattr(v,'SerializeToString'): return v.SerializeToString(deterministic=True).hex()
            if isinstance(v,dict): return {str(k):convert(w)for k,w in v.items()}
            if not isinstance(v,(str,int,float,bool,type(None))): return [convert(w)for w in v]
            return v
        value = json.dumps(convert(value), sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(value).hexdigest()


def paid_balance(costs, kind):
    rows = [r.cost_item_info.item_count for r in costs.cost_time_info if r.cost_item_info.type == kind]
    if len(rows) != 1 or rows[0] < 0:
        raise WorkflowPrecondition('当前免费次数未完整返回，请同步后重试。')
    return rows[0]


def verified_colosseum(state, expected_blue, expected_red):
    """The official 7F9/88B skip path consumes this match's verified teams.

    Summons may be present. Each real field unit is a character plus its
    selected costume; one character may field several distinct costumes.
    """
    if state.state != 3 or state.team_type not in (1, 2):
        return False
    for name, expected in (('blue', expected_blue), ('red', expected_red)):
        rows = [r for r in getattr(state, name+'_char_info') if r.inven_index > 0]
        actual = {(r.inven_index,r.id,r.costume_inven_index,r.costume_id) for r in rows}
        if not expected or actual != set(expected) or len(actual) != len(rows) or any(r.hp < 0 for r in rows):
            return False
    return True


def colosseum_postcheck(before, after, result, free_before, free_after, floor):
    b, a = before.base_info, after.base_info
    # The game uses a magnitude and clamps defeat VP at VP_Min.
    delta = result.change_vp if result.battle_result == 1 else -result.change_vp
    expected = max(floor, b.vp+delta)+result.continue_win_vp
    checks = dict(season=before.season == after.season,
        terminal=result.battle_result in (1, 2), vp=a.vp == expected,
        wins=a.win_count == b.win_count+(result.battle_result == 1),
        losses=a.lose_count == b.lose_count+(result.battle_result == 2),
        free_ticket=free_after == free_before-1)
    return dict(verified=all(checks.values()), checks=checks)


def totalwar_roster_counts(deck, costumes):
    """Display saved configuration separately from current owned runtime set."""
    saved = {r.inven_index for r in deck.deck_info}
    owned = {r.inven_index for r in costumes.costume_info}
    active = {r.inven_index for r in deck.deck_info if r.play_type == 0}
    return dict(saved_costumes=len(saved), owned_costumes=len(owned), active_costumes=len(active),
        saved_cheer_costumes=sum(r.play_type == 1 for r in deck.deck_info),
        effective_cheer_costumes=len(owned-active), missing_costumes=len(owned-saved),
        requires_sync=bool(owned-saved))


def validate_totalwar_deck(tables, rows, characters, costumes):
    chars = {c.inven_index:c for c in characters.char_info}
    outfits = {c.inven_index:c for c in costumes.costume_info}
    if not rows:
        raise WorkflowPrecondition('末日之书需要有效的出战与应援配置。')
    active, used_costumes, per_role = [], set(), {0:set(), 1:set()}
    for r in rows:
        char, outfit = chars.get(r.char_inven_index), outfits.get(r.inven_index)
        if r.play_type not in (0, 1) or char is None or outfit is None or r.inven_index in used_costumes:
            raise WorkflowPrecondition('末日之书配置包含无效类型、重复服装或未持有角色。')
        unique = tables.get('CharTable', char.id).uniqueCharId
        if tables.get('CostumeTable', outfit.id).useUniqueCharId != unique:
            raise WorkflowPrecondition('末日之书的服装与角色归属不一致。')
        # A costume can only be selected once.  Multiple costumes of the same
        # character are legal in TotalWar; never apply the five-person rule.
        used_costumes.add(r.inven_index)
        per_role[r.play_type].add(r.inven_index)
        if r.play_type == 0: active.append(r)
    if not 1 <= len(active) <= 20:
        raise WorkflowPrecondition('末日之书出战服装必须为 1–20 个。')
    return tuple(rows)


def validate_contents(tables, rows, characters, equipment):
    chars = {c.inven_index:c for c in characters.char_info}
    owned = {e.inven_index:e for e in equipment.equip_info}
    seen_chars, used = set(), set()
    for r in rows:
        if r.char_inven_index not in chars or r.char_inven_index in seen_chars:
            raise WorkflowPrecondition('独立配装包含未持有或重复的角色。')
        seen_chars.add(r.char_inven_index)
        slots = set()
        for entry in r.equip_info:
            if entry.equip_type not in range(5) or entry.equip_type in slots:
                raise WorkflowPrecondition('独立配装的装备栏位重复或无效。')
            slots.add(entry.equip_type)
            if not entry.equip_inven_index: continue
            item = owned.get(entry.equip_inven_index)
            if item is None:
                raise WorkflowPrecondition(f'角色库存索引 {r.char_inven_index} 的独立配装栏位 {entry.equip_type} 引用装备 {entry.equip_inven_index} 已不在当前库存；请仅修复该槽位后重试。')
            if item.inven_index in used:
                raise WorkflowPrecondition(f'独立配装重复分配装备 {entry.equip_inven_index}，请核对角色库存索引 {r.char_inven_index} 的栏位 {entry.equip_type}。')
            design = tables.get('EquipmentTable', item.base_info.id)
            if design.slotType != entry.equip_type:
                raise WorkflowPrecondition('装备类型与独立配装的栏位不一致。')
            unique = tables.get('CharTable',chars[r.char_inven_index].id).uniqueCharId
            if design.privateUniqueCharId and design.privateUniqueCharId!=unique:
                raise WorkflowPrecondition('专属装备不属于所选角色。')
            used.add(item.inven_index)
    return tuple(rows)


def permanent_character(row,character):
    """The client uses negative expiry sentinels for permanent inventory."""
    return bool(row is not None and not row.type and not row.usePackTemporary and character.expiry_time<=0)


def validate_connections(tables,rows,characters,costumes):
    owned={r.id for r in costumes.costume_info}
    chars={r.inven_index:r for r in characters.char_info}
    for row in rows:
        ident=row.connect_potential_costume
        if not ident:continue
        costume=tables.rows('CostumeTable').get(ident)
        char=chars.get(row.char_inven_index)
        if char is None or ident not in owned or costume is None:
            raise WorkflowPrecondition('连接潜能服装未持有或不存在。')
        if costume.useUniqueCharId!=tables.get('CharTable',char.id).uniqueCharId or not costume.connectedCostumeDesignId:
            raise WorkflowPrecondition('连接潜能服装不属于所选角色或不可连接。')


def normalize_permanent(name, params, integer):
    if not isinstance(params, dict): raise ValueError('参数必须为对象。')
    value = dict(params)
    schemas = {
        'colosseum_battle': {'count':(1,100)},
        'castle_battle': {'pack_id':(1,100000), 'stage_index':(1,10000)},
        'tower_battle': {'mode':(16,20), 'stage_index':(1,10000)},
        'roguelike_enter': {'level':(1,10000)},
        'roguelike_room': {'room_number':(1,10000)},
        'roguelike_select': {'type':(0,3), 'id':(0,2**31-1)},
        'roguelike_event': {'choice_id':(0,2**31-1)},
        'roguelike_choice': {'type':(0,100), 'id':(0,2**31-1)},
        'roguelike_shop': {'type':(0,100), 'id':(0,2**31-1)},
        'roguelike_quick': {'level':(1,10000), 'clear_count':(1,100)},
        'castle_reward': {'pack_id':(1,100000), 'stage_index':(1,10000)},
    }
    if name in schemas:
        expected = schemas[name]
        if name == 'colosseum_battle': value.setdefault('count',1)
        if set(value) != set(expected): raise ValueError('操作参数不完整或包含未知字段。')
        return {key:integer(value[key],*bounds) for key,bounds in expected.items()}
    if name in ('totalwar_team','totalwar_equipment','colosseum_team','colosseum_bless','roguelike_team'):
        if set(value) != {'configuration','expected'} or not isinstance(value['configuration'],dict) or not isinstance(value['expected'],str):
            raise ValueError('配队需提供当前配置指纹与结构化新配置。')
        return value
    if name in ('roguelike_exit_shop','roguelike_reroll','roguelike_reward','colosseum_reward','roguelike_battle','totalwar_battle'):
        if value: raise ValueError('此操作不接受额外参数。')
        return {}
    raise ValueError('未注册的常驻战斗操作。')
