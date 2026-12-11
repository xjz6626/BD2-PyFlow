"""Client-ordered effect programs with explicit, non-flattened child edges.

Evidence: BattleUnit EDE/F6A-F7E; BuffParent 1365/136E/138D/1392/1393;
Costume table 30E1/312F. Resolving an edge is not permission to execute it:
AddBuff is dispatched by the owning effect class, and ConditionAddBuff is a
replacement chosen by BattleMath 1076 (one condition check per application).
"""
from dataclasses import dataclass

from .effects import (EffectDefinition, EffectParameters, ZERO_PARAMETERS,
                      potential_parameters, burst_parameters)
from .targeting import UnsupportedBattleMechanism


@dataclass(frozen=True)
class EffectProgram:
    roots: tuple
    by_id: dict

    def walk(self):
        """Visit each ID once, preserving root/add/conditional discovery order."""
        seen = set()
        def visit(definition):
            if definition.row.id in seen:
                return
            seen.add(definition.row.id)
            yield definition
            for child in (definition.additional, definition.conditional):
                if child is not None:
                    yield from visit(child)
        for root in self.roots:
            yield from visit(root)


def modifier_records(tables, costume, *, active_node_ids, burst_level):
    """Return first-ID potential bases and breakthrough deltas (1365/136E).

    Only original roots and their immediate two child channels have modifier
    records. Deeper graph nodes use their table values unless their ID occurs
    in those records too. List.Find is by ID, without a channel discriminator.
    """
    skill = tables.get('SkillTable',
        (tables.get('CostumeTable', costume.id).skillGroupId, costume.level))
    nodes = [tables.get('CostumeNodeTable', (costume.id, n)) for n in active_node_ids]
    potential, breakthrough = {}, {}
    for index, buff_id in enumerate(skill.buffId):
        root = tables.get('BuffTable', buff_id)
        for key, channel in ((buff_id, ''), (root.AddBuffId, 'add'),
                             (root.conditionAddBuffId, 'condition')):
            if not key:
                continue
            row = root if key == buff_id else tables.get('BuffTable', key)
            # setdefault deliberately evaluates the field for every record;
            # invalid design arrays must not disappear behind duplicate IDs.
            potential.setdefault(key, potential_parameters(tables, row, index, nodes, child=channel))
            breakthrough.setdefault(key, burst_parameters(tables, costume, index, burst_level, child=channel))
    return potential, breakthrough


def unit_potential_records(tables, costumes):
    """Build F6A's ordered shared potential records across owned costumes.

    Pass costumes in the same order as the pre-match inventory. Breakthrough
    records remain per (costume ID, selected breakthrough level).
    """
    records = {}
    for costume in costumes:
        potential, _ = modifier_records(tables, costume,
            active_node_ids=costume.potential_id, burst_level=0)
        for key, value in potential.items():
            records.setdefault(key, value)
    return records


def inserted_burst_ids(tables, costume_id, burst_level):
    """30E1/312F/F6C..E: priority=1 first, all other priorities last."""
    forward, backward = [], []
    rows = tables.rows('CostumeBurstTable') if burst_level else {}
    for level in range(1, burst_level + 1):
        row = rows.get((costume_id, level))
        if row is None:
            continue
        ids = row.burstBuff
        text_ids = getattr(row, 'burstBuffTextId', ())
        priority = getattr(row, 'buffPriority', ())
        for index, key in enumerate(ids):
            if key <= 0 or not text_ids:
                continue
            if index >= len(text_ids):
                raise ValueError('Breakthrough inserted text array length mismatch')
            if text_ids[index] <= 0:
                continue
            if index >= len(priority):
                raise ValueError('Breakthrough inserted priority array length mismatch')
            (forward if priority[index] == 1 else backward).append(key)
    return tuple(forward), tuple(backward)


def resolve_effect_graph(tables, costume, *, active_node_ids, burst_level,
                         shared_potential=None):
    """Resolve all nested edges and original-index modifiers into one program.

    Optional shared_potential is unit_potential_records(...) for complete F6A
    inventory semantics. Standalone callers get the selected costume's records.
    Cycles are rejected with their exact path rather than silently truncated.
    """
    skill = tables.get('SkillTable',
        (tables.get('CostumeTable', costume.id).skillGroupId, costume.level))
    nodes = [tables.get('CostumeNodeTable', (costume.id, n)) for n in active_node_ids]
    potential, breakthrough = modifier_records(tables, costume,
        active_node_ids=active_node_ids, burst_level=burst_level)
    if shared_potential is not None:
        potential = shared_potential
    roots = list(skill.buffId)
    for node in nodes:
        if node.nodeType == 3:
            if not 0 <= node.addBuffOrder <= len(roots):
                raise ValueError('Potential buff insertion index is invalid')
            roots.insert(node.addBuffOrder, node.addBuffId)
    forward, backward = inserted_burst_ids(tables, costume.id, burst_level)
    root_ids = (*forward, *roots, *backward)
    originals = {}
    for index, key in enumerate(skill.buffId):
        originals.setdefault(key, index)
    definitions, by_id = _definitions(tables, root_ids, potential, breakthrough,
                                     originals, costume.id, burst_level)
    return EffectProgram(definitions, by_id)


def resolve_effect_definition(tables, buff_id, *, costume, burst_level,
                              shared_potential=None):
    """Construct a child using its actual new creator's modifier records.

    Native 1365/136E re-read the creator's first-ID potential records and the
    explicitly selected (costume, breakthrough) record on EVERY construction.
    141C creates owner -> owner using parent breakthrough with owner costume;
    145A uses owner costume and owner breakthrough. Neither can safely inherit
    an already-resolved definition from a different creator.
    """
    potential, breakthrough = modifier_records(tables, costume,
        active_node_ids=costume.potential_id, burst_level=burst_level)
    if shared_potential is not None:
        potential = shared_potential
    definitions, _ = _definitions(tables, (buff_id,), potential, breakthrough,
                                 {}, costume.id, burst_level)
    return definitions[0]


def _definitions(tables, root_ids, potential, breakthrough, originals,
                 costume_id, burst_level):
    by_id, visiting = {}, []
    def build(key):
        if key in visiting:
            raise UnsupportedBattleMechanism('Cyclic effect graph: ' + ' -> '.join(map(str, (*visiting, key))))
        if key in by_id:
            return by_id[key]
        visiting.append(key)
        row = tables.get('BuffTable', key)
        parameters = potential.get(key, EffectParameters.from_table(row)).plus(
            breakthrough.get(key, ZERO_PARAMETERS))
        additional = build(row.AddBuffId) if row.AddBuffId else None
        conditional = build(row.conditionAddBuffId) if row.conditionAddBuffId else None
        condition = tables.get('BuffConditionTable', row.buffConditionId) if conditional is not None else None
        result = EffectDefinition(row, parameters, originals.get(key, -1),
            conditional, condition, additional, costume_id, burst_level)
        by_id[key] = result
        visiting.pop()
        return result
    definitions = tuple(build(key) for key in root_ids)
    return definitions, by_id
