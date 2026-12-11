"""Client-derived displacement, spawn and death lifecycle for ordinary PvP.

The runtime owns damage/stat/child-effect dispatch.  These functions deliberately
take a battle object rather than importing runtime, so that death can be resolved
*before* runtime cleanup destroys a Revival effect.  No captured actions, Unity
state, or network requests enter this module.

Integration: call ``apply_special_effect`` immediately after constructing a live
EffectState (before the generic instant/registration branch), and
``execute_special_effect`` after the generic tick.  Call ``resolve_death`` before
cleaning a dead unit, and ``finish_deferred_deaths`` at hit-batch completion.
``tick_death_zones`` belongs at the client grid-counter turn boundary.

Evidence: Summon 13AE..B2; KnockBack 13C5..CE; Revival EC8/ECF/ED0 and 13BA;
InstantDeath 1413; SelfDestruction 140F; DeathZone 1440/11D3; BattleMath
106B/1081/1085/10A9..AB/1162/1164; Engine 1244/1254.
"""
from dataclasses import astuple, dataclass
from types import SimpleNamespace

from .actions import SkillState
from .combatant import Combatant
from .effects import EffectDefinition, EffectParameters
from .numeric import client_round, client_truncate
from .stats import base_stats
from .targeting import UnsupportedBattleMechanism, range_indices


SPECIAL_EFFECTS = frozenset({'KnockBack', 'Summon', 'Revival', 'InstantDeath',
                             'SelfDestruction', 'DeathZone'})


def _long(value):
    return int(client_truncate(value, 0))


def validate_special_effect(battle, row):
    """Validate the class-specific program; generic row checks stay in runtime."""
    kind = row.classType
    if kind not in SPECIAL_EFFECTS:
        return False
    if kind == 'KnockBack' and row.subType not in range(1, 9):
        raise UnsupportedBattleMechanism(f'KnockBack direction {row.subType}')
    if kind == 'Summon':
        if row.subType not in (0, 1) or row.ownerType not in (0, 1):
            raise UnsupportedBattleMechanism(f'Summon program {row.subType}/{row.ownerType}')
        try:
            char_id = int(row.buffValue)
            if char_id <= 0:
                raise ValueError('Nonpositive summon character')
            char = battle.tables.get('CharTable', char_id)
        except (KeyError, ValueError, OverflowError, TypeError) as error:
            raise UnsupportedBattleMechanism(f'Summon character {row.buffValue}') from error
        # Ordinary PvP has no monster deck damage/health scaling.  Refuse an
        # object/monster branch unless the caller supplies its real deck data.
        if char is None or getattr(char, 'type', None) not in (3, 4, 5):
            raise UnsupportedBattleMechanism(f'Summon character type {getattr(char, "type", None)}')
        if char.type in (3, 5) and getattr(battle, 'battle_deck', None) is None:
            raise UnsupportedBattleMechanism('Summon requires original monster/object BattleDeck scaling')
    if kind == 'InstantDeath' and row.subType not in (0, 1):
        raise UnsupportedBattleMechanism(f'InstantDeath subtype {row.subType}')
    if kind in ('Revival', 'SelfDestruction', 'DeathZone') and row.subType != 0:
        raise UnsupportedBattleMechanism(f'{kind} subtype {row.subType}')
    return True


def _definition(battle, buff_id):
    row = battle.tables.get('BuffTable', buff_id)
    return EffectDefinition(row, EffectParameters.from_table(row), -1)


def _apply_child(battle, actor, target, effect, *, standalone=False):
    buff_id = effect.row.AddBuffId
    if not buff_id:
        return
    # Summon and Revival explicitly make standalone table buffs. The active
    # machine collision path13CE never applies the display-only crash child.
    # 1390 captures the recipient's live range count during construction.
    definition = None if standalone else getattr(effect.definition, 'additional', None)
    battle.apply(actor, target, definition or _definition(battle, buff_id), None)


def _cancel_positive(battle, target):
    """1066: BCST_BUFF cancellation excludes infinite/passive effects."""
    callback = getattr(battle, 'special_cancel_buffs', None)
    if callback is not None:
        callback(target)
        return
    # 1066/137E: this is the same positive-buff selection as BCST_BUFF.
    for effect in list(target.effects):
        if (effect.row.buffType == 0 and effect.row.buffCountType not in (2, 3)
                and effect.row.buffMakerType != 5 and -1 not in effect.row.buffGroup):
            battle.remove(target, effect)


def _death(battle, target):
    """For direct HP writes, mirror hurt's death hook without fake damage."""
    settle = getattr(battle, 'settle_death', None)
    if settle is not None:
        settle(target)
        return
    if not target.is_dead():
        return
    char_id = target.char_id
    if resolve_death(battle, target):
        return
    battle.event('death', char=char_id, team=target.team)
    battle.cleanup(target)


def apply_special_effect(battle, target, effect):
    """Apply-time dispatch. Revival returns False for ordinary registration."""
    kind = effect.row.classType
    if kind == 'Summon':
        perform_summon(battle, effect)
        return True
    if kind == 'InstantDeath':
        if effect.row.subType == 1:
            _cancel_positive(battle, target)
        target.hp = 0
        battle.event('instant_death', actor=effect.creator.char_id,
                     char=target.char_id, team=target.team, buff=effect.row.id)
        # 1413 only changes HP; the surrounding hit processor resolves death.
        # Let runtime invoke resolve_death at its existing post-apply boundary.
        return True
    if kind == 'DeathZone':
        if not target.is_dead():
            _cancel_positive(battle, target)
            target.hp = 0
        zones = getattr(battle, 'death_zones', None)
        if zones is None:
            zones = battle.death_zones = {}
        zones.setdefault((target.team, target.position), []).append(
            DeathZoneState(effect.row.id, effect.row.buffCountType == 2,
                           effect.parameters.turns))
        battle.event('death_zone', team=target.team, position=target.position,
                     buff=effect.row.id, permanent=effect.row.buffCountType == 2,
                     remaining=effect.parameters.turns)
        return True
    return False


def execute_special_effect(battle, target, effect):
    """Execute after ``effect.tick()``; caller must not after_execute twice."""
    if effect.row.classType == 'KnockBack':
        perform_knockback(battle, target, effect)
    elif effect.row.classType == 'SelfDestruction':
        actor = effect.creator
        owner = actor if effect.row.ownerType == 0 else target
        raw = owner.get_stat(effect.row.statType) * effect.parameters.value
        amount, critical = battle.damage(actor, target, raw)
        if effect.row.AddBuffId:
            callback = getattr(battle, 'special_additional_damage', None)
            if callback is None:
                raise UnsupportedBattleMechanism('SelfDestruction additional damage dispatcher')
            amount += callback(target, effect, critical)
        battle.hurt(actor, target, _long(amount), effect.row.id, critical)
        # 140F sets this even if recipient damage killed/revived the creator.
        actor.self_destructing = True
        actor.hp = 0
        battle.event('self_destruct', char=actor.char_id, team=actor.team,
                     buff=effect.row.id)
        _death(battle, actor)
    else:
        return False
    effect.after_execute()
    return True


def knockback_index(start, direction, distance, *, width=3):
    """10A9: directions are grid-relative for BOTH teams, never mirrored."""
    delta = {1: 1, 2: -1, 3: -width, 4: width, 5: width - 1,
             6: width + 1, 7: -width - 1, 8: -width + 1}.get(direction, 0)
    return start + delta * distance


def knockback_valid(start, destination, direction, distance, *, width=3, size=12):
    """10AA: range check also rejects wrapping horizontal and diagonal rays."""
    if not 0 <= destination < size:
        return False
    column = start % width
    if direction in (1, 6, 8):
        return column + distance < width
    if direction in (2, 5, 7):
        return column - distance >= 0
    return direction in (3, 4)


def _swap(battle, unit, destination):
    grid = battle.grids[unit.team]
    origin = unit.position
    other = grid[destination]
    grid[origin], grid[destination] = other, unit
    unit.position = destination
    if other is not None:
        other.position = origin
    battle.event('knockback_move', char=unit.char_id, team=unit.team,
                 origin=origin, destination=destination)


def blocked_slot(battle, team, position):
    return bool(getattr(battle, 'death_zones', {}).get((team, position)))


def _knockback_damage(battle, target, effect):
    actor = effect.creator
    owner = actor if effect.row.ownerType == 0 else target
    # 13C8 clamps EVERY source stat, not only HP. It uses the nonstack getter.
    raw = min(battle.settings.HpMaxLimit, max(0.0, owner.get_stat(effect.row.statType)))
    amount, critical = battle.damage(actor, target, raw * effect.parameters.value)
    battle.hurt(actor, target, amount, effect.row.id, critical)
    # 13C8 calls E44 (guarded chain) before movement/collision. Wounded effects
    # E9A and hit counters E95 run at the surrounding target boundary115D.
    battle.special_knockback_chain(actor, target)
    return target.is_dead()


def perform_knockback(battle, target, effect):
    """13C5..CE: choose obstruction, damage, react, then move/crash."""
    if getattr(target, 'knockback_immune', False) or getattr(effect, 'movement_immune', False):
        _knockback_damage(battle, target, effect)
        return
    grid = battle.grids[target.team]
    start, direction = target.position, effect.row.subType
    distance = effect.parameters.turns
    # 13C5 deliberately reads the potential-modified turn channel, not the
    # generic duration property (which includes other turn-change effects).
    destination, collision = start, None
    for step in range(1, distance + 1):
        candidate = knockback_index(start, direction, step)
        if not knockback_valid(start, candidate, direction, step):
            break
        occupant = grid[candidate]
        # The client checks presence of a CharTable, not IsDead: dead ordinary
        # combatants obstruct knockback but receive no crash damage.
        if (occupant is not None and occupant.char_id != 0) or blocked_slot(battle, target.team, candidate):
            collision = occupant
            break
        destination = candidate
    # Zero/negative distance executes no iteration in 13C5, hence no damage.
    if distance <= 0:
        return
    if _knockback_damage(battle, target, effect):
        return
    if target.position != destination:
        _swap(battle, target, destination)
    if collision is not None:
        if not collision.is_dead():
            raw = min(battle.settings.HpMaxLimit, max(0.0, target.max_hp()))
            amount, critical = battle.damage(effect.creator, collision,
                                             raw * effect.parameters.magic)
            battle.hurt(effect.creator, collision, amount, effect.row.id, critical,
                        event_type='knockback_crash')
            battle.event('knockback_crash', actor=effect.creator.char_id,
                         target=collision.char_id, pushed=target.char_id,
                         team=target.team, buff=effect.row.id, damage=amount)
            # Active-machine13CE resolves the collision recipient's death here.
            # AddBuffId is only dispatched by display callbacks13D2/13D5.
            _death(battle, collision)


@dataclass
class DeathZoneState:
    buff_id: int
    permanent: bool
    remaining: int


def tick_death_zones(battle):
    """C68/C6E: decrement each transient record and remove at zero."""
    zones = getattr(battle, 'death_zones', {})
    for key, records in list(zones.items()):
        for record in records:
            if not record.permanent:
                record.remaining = max(0, record.remaining - 1)
        zones[key] = [r for r in records if r.permanent or r.remaining > 0]
        if not zones[key]:
            del zones[key]


def _summon_source(character, costume_id, level, identity, position, sequence):
    costume = SimpleNamespace(id=costume_id, level=0, inven_index=identity,
        potential_id=(), potential_lock_id=(), burst_level=0)
    return SimpleNamespace(character=SimpleNamespace(id=character.id, level=level,
        inven_index=identity), costume=costume, available_costumes=(costume,),
        equipment=(), connected_potential_costume=0,
        deck=SimpleNamespace(position=position, sequence=sequence, costume_seq=()))


def _action_units(battle, team):
    """PlayData FAB/FAC: objects and removed spawns are outside the action list."""
    return [u for u in battle.teams[team]
            if u.char_id != 0 and getattr(u, 'char_type', 0) != 3
            and not getattr(u, 'action_sequence_removed', False)]


def _renumber_actions(battle, team):
    """FB1/FC2: live units precede corpses; renumber the whole action list.

    Both corpses compare by their previous sequence only. Live ties use grid
    position. Each confirmed death calls this immediately, so delaying all
    reordering until action completion would produce different corpse IDs.
    """
    for sequence, unit in enumerate(sorted(_action_units(battle, team), key=lambda u:
            (u.is_dead(), u.sequence, u.position if not u.is_dead() else 0)), 1):
        unit.sequence = sequence


def renumber_actions(battle, team):
    """Ordinary machine ECB's confirmed-death action-list update."""
    _renumber_actions(battle, team)


def _clear_unit_effects(battle, unit):
    """EAD: released objects/spawns lose their effect and attribute state."""
    for effect in list(unit.effects):
        battle.remove(unit, effect)
    unit.additive.clear()
    unit.relative.clear()
    unit.hidden = False
    unit.attack_override = None


def make_summon(battle, actor, effect, position):
    """13AF/E5C: creator base snapshot or the summon's own naked base stats."""
    character = battle.tables.get('CharTable', int(effect.parameters.value))
    level = actor.source.character.level
    if effect.row.ownerType == 0:
        attributes = tuple(actor.base)
    else:
        values = astuple(base_stats(battle.tables, character.id, level))
        attributes = tuple(v if i < 3 else client_round(v * 0.009999999776482582, 4)
                           for i, v in enumerate(values))
    # Monster/object summons require their original deck scaling; never infer
    # neutral rates from an absent deck. Ordinary type4 does not use this path.
    if character.type in (2, 3, 5, 6, 8, 9):
        deck = getattr(battle, 'battle_deck', None)
        if deck is None:
            raise UnsupportedBattleMechanism('Summon requires original monster/object BattleDeck scaling')
        values = list(attributes)
        for i in (1, 2):
            if deck.damageRate != 1:
                values[i] = client_truncate(values[i] * deck.damageRate, 2)
        if deck.healthRate != 1:
            values[0] = client_truncate(values[0] * deck.healthRate, 2)
        attributes = tuple(values)
    identity = max((u.identity for units in battle.teams.values() for u in units), default=0) + 1
    sequence = len(_action_units(battle, actor.team)) + 1
    source = _summon_source(character, character.defaultCostumeId, level, identity,
                            position, sequence)
    costume = battle.tables.get('CostumeTable', character.defaultCostumeId)
    unit = Combatant(identity=identity, char_id=character.id, hp=attributes[0],
        source=source, team=actor.team, position=position, base=attributes,
        settings=battle.settings, attack_type=costume.attackType,
        element=character.element, skill_state=SkillState(character.defaultCostumeId),
        last_action_turn=battle.turn,
        innate_immunity=getattr(costume, 'buffImmuneGroupID', 0),
        attack_move_type=getattr(costume, 'attackMoveType', 0))
    unit.char_type = character.type
    unit.is_summon = character.type in (4, 5)
    unit.summon_creator = actor
    unit.sequence = sequence
    return unit


def _summon_slots(battle, actor, effect):
    if effect.row.subType == 0:
        return range(len(battle.grids[actor.team]))
    callback = getattr(battle, 'special_summon_slots', None)
    if callback is not None:
        return sorted(callback(actor, effect))
    if actor.selected_skill is None:
        raise UnsupportedBattleMechanism('Summon attack-range slots require active skill')
    config = actor.selected_skill[1]
    return sorted(range_indices(actor.position, config.attack_range,
                                config.attack_range_count, red=actor.team == 'red'))


def perform_summon(battle, effect):
    """13AE: ascending empty CharId==0 slots; never overwrite a dead fighter."""
    actor, remaining = effect.creator, int(effect.parameters.magic)
    created = []
    for position in _summon_slots(battle, actor, effect):
        if remaining <= 0:
            break
        existing = battle.grids[actor.team][position]
        if existing is not None and existing.char_id != 0:
            continue
        if blocked_slot(battle, actor.team, position):
            if effect.row.subType == 1:
                remaining -= 1
            continue
        remaining -= 1
        unit = make_summon(battle, actor, effect, position)
        # Validate its entire skill before adding it to the live grid.
        battle.program(unit, unit.source.costume, 0)
        battle.grids[actor.team][position] = unit
        battle.teams[actor.team].append(unit)
        created.append(unit)
        battle.event('summon', actor=actor.char_id, char=unit.char_id,
                     identity=unit.identity, team=unit.team, position=position,
                     sequence=unit.sequence, remaining=remaining, buff=effect.row.id)
        initialize = getattr(battle, 'special_initialize_unit', None)
        if initialize is not None:
            initialize(unit)
        elif getattr(battle, 'death_time_level', lambda: 0)() > 0:
            battle.apply(unit, unit, _definition(battle, battle.settings.deathTimeBuffId), None)
    _apply_child(battle, actor, actor, effect, standalone=True)
    return created


def _caster_summon_ids(battle, actor):
    result = set()
    for costume in actor.source.available_costumes:
        row = battle.tables.get('CostumeTable', costume.id)
        skill = battle.tables.get('SkillTable', (row.skillGroupId, costume.level))
        for buff_id in skill.buffId:
            buff = battle.tables.get('BuffTable', buff_id)
            if buff.classType == 'Summon':
                result.add(int(buff.buffValue))
    return result


def _death_triggers(battle, target):
    char_type = getattr(target, 'char_type', 0)
    if char_type == 3:
        # 1081/1162: object death skills use own-team range, with buff index as
        # the outer loop. No hit/chain increment is performed by 1164.
        costume = target.source.costume
        config, definitions = battle.program(target, costume, 0)
        indices = range_indices(target.position, config.attack_range,
                                config.attack_range_count, red=target.team == 'red')
        recipients = [battle.grids[target.team][i] for i in indices]
        for definition in definitions:
            for recipient in recipients:
                if recipient is not None and not recipient.is_dead():
                    battle.apply(target, recipient, definition, None)
                    _death(battle, recipient)
        return
    if char_type in (4, 5) or getattr(target, 'is_summon', False):
        return
    if not any(getattr(u, 'is_summon', False) for u in battle.teams[target.team]):
        return
    ids = _caster_summon_ids(battle, target)
    for unit in list(battle.grids[target.team]):
        if unit is not None and not unit.is_dead() and getattr(unit, 'is_summon', False) and unit.char_id in ids:
            # 106B removes from the acting sequence before the HP write.
            unit.selected_skill = None
            unit.action_sequence_removed = True
            unit.hp = 0
            battle.event('summon_caster_dead', char=unit.char_id, caster=target.char_id,
                         team=unit.team)
            _death(battle, unit)


def resolve_death(battle, target):
    """Resolve first revival, else object/caster death; true means revived.

    BuffParent 7/8 do not change IsDead (EB0) or ordinary PvP death resolution.
    Death protection in E55/116B belongs to guild-raid red-side HP only.
    """
    if not target.is_dead() or target.char_id == 0:
        return False
    revival = next((e for e in target.effects if e.row.classType == 'Revival'), None)
    if revival is not None:
        row = revival.row
        # EC8 saves the original table row, clears ALL effects, THEN reads HP.
        for effect in list(target.effects):
            battle.remove(target, effect)
        target.hp = min(target.max_hp(), max(0, _long(target.max_hp() * row.buffValue)))
        target.revival_interrupted = True
        target.death_processed = False
        battle.event('revival', char=target.char_id, team=target.team, buff=row.id,
                     hp=target.get_stat(2))
        _apply_child(battle, target, target, revival, standalone=True)
        initialize = getattr(battle, 'special_initialize_unit', None)
        if initialize is not None:
            initialize(target)
        elif getattr(battle, 'death_time_level', lambda: 0)() > 0:
            battle.apply(target, target, _definition(battle, battle.settings.deathTimeBuffId), None)
        return True
    #ECB clears chain on EVERY confirmed corpse visit, before its one-shot
    #special death-program guard; a later repeat's hit tail adds from zero.
    target.chain = 0
    if getattr(target, 'death_processed', False):
        return False
    if getattr(battle, 'defer_special_deaths', False):
        deferred = getattr(battle, 'deferred_special_deaths', None)
        if deferred is None:
            deferred = battle.deferred_special_deaths = []
        if not any(u is target for u in deferred):
            deferred.append(target)
        return False
    target.death_processed = True
    _death_triggers(battle, target)
    if getattr(target, 'char_type', 0) == 3:
        # ECB/1315: an object releases its cell immediately after its death
        # program; deferred object callbacks preserve the cell until this pass.
        battle.event('object_end', char=target.char_id, team=target.team,
                     position=target.position)
        _clear_unit_effects(battle, target)
        target.original_char_id = target.char_id
        target.char_id = 0
        target.selected_skill = None
        battle.grids[target.team][target.position] = None
    return False


def clear_dead_summons(battle):
    """Engine1244/UnitEAE: release spawn slots after actions and turn effects."""
    for team, grid in battle.grids.items():
        removed = False
        for position, unit in enumerate(grid):
            if unit is not None and getattr(unit, 'is_summon', False) and unit.is_dead():
                battle.event('summon_end', char=unit.char_id, team=team, position=position)
                _clear_unit_effects(battle, unit)
                # Keep identity/history in teams for traces but release the
                # grid slot, which the original represents by an empty unit.
                unit.original_char_id = unit.char_id
                unit.char_id = 0
                unit.selected_skill = None
                unit.action_sequence_removed = True
                unit.sequence = 0
                unit.source.deck.sequence = 0
                grid[position] = None
                removed = True
        if removed:
            _renumber_actions(battle, team)


def finish_deferred_deaths(battle, *, clear_summons=True):
    """1254 callbacks, optionally followed by the caller's1243 slot cleanup."""
    battle.defer_special_deaths = False
    deferred = getattr(battle, 'deferred_special_deaths', [])
    battle.deferred_special_deaths = []
    for unit in deferred:
        resolve_death(battle, unit)
    if clear_summons:
        clear_dead_summons(battle)


def counts_for_victory(unit):
    """1085: objects and summons never keep their side in the battle."""
    return getattr(unit, 'char_type', 0) not in (3, 4, 5) and not getattr(unit, 'is_summon', False)
