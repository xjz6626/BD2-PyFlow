"""Audit the original display terminal boundary independently of machine HP.

The native machine completes the entire round before the original display
process plays it.  Display AB0 may stop after the red phase, before blue's
end-of-turn effects.  Only a complete, isolated AB9 snapshot can represent
that earlier terminal boundary; individual server HP values are never imported.
"""
import hashlib

import protos_pb2 as pb


CONTRACT = 'original_11EF_red_complete_isolated_AB9_v1'
FILES = {
    'runtime_sha256': 'native_source_terminal.cs',
    'build_sha256': 'native_source_terminal.ps1',
    'projection_sha256': 'native_display_projection.cs',
}


def validate_source_terminal(root, audit):
    value = audit.get('source_terminal')
    required = dict(schema=1, contract=CONTRACT, observer='0x060011EF@0x0034',
                    source_check='0x06000AB9 unchanged', source_mode=17,
                    original_red_passes=['0x06001279', '0x0600127A'])
    if not isinstance(value, dict) or any(value.get(k) != v for k, v in required.items()):
        raise ValueError('Original source terminal observer is absent or changed')
    for field, name in FILES.items():
        wanted = value.get(field)
        if (not isinstance(wanted, str) or len(wanted) != 64
                or hashlib.sha256((root / 'tools' / name).read_bytes()).hexdigest() != wanted):
            raise ValueError('Original source terminal helper changed: ' + name)
    return value


def _units(snapshot, side):
    rows = snapshot['teams'][side]['units']
    if not isinstance(rows, list) or not rows:
        raise ValueError('Incomplete source terminal team')
    units = {}
    for row in rows:
        values = tuple(row[k] for k in ('unique_index', 'char', 'inventory', 'position', 'hp'))
        if any(type(v) is not int for v in values):
            raise ValueError('Invalid source terminal unit value')
        unique, char, inventory, position, hp = values
        if unique <= 0 or char <= 0 or inventory < 0 or hp < 0 or unique in units:
            raise ValueError('Invalid or duplicate source terminal unit')
        units[unique] = values
    return units


def valid_terminal_witness(value, snapshot, machine, *, mode):
    """Accept one whole source snapshot, never a mixture of both boundaries.

    This contract is deliberately scoped to event battles and a red-phase
    victory. Other modes and terminal paths keep the ordinary exact machine
    comparison until their original presentation paths are separately proven.
    """
    try:
        if (mode != pb.PACK_EVENT_BATTLE or not isinstance(value, dict)
                or value.get('schema') != 1 or value.get('contract') != CONTRACT
                or value.get('isolated_source_check') is not True
                or value.get('source_mode') != 17
                or value.get('observer') != '0x060011EF@0x0034'
                or value.get('source_check') != '0x06000AB9 unchanged'
                or value.get('authoritative_state_unchanged') is not True
                or value.get('external_state_unchanged') is not True
                or value.get('snapshot') != snapshot):
            return False
        turn, result = value['turn'], value['result']
        if (type(turn) is not int or turn < 1 or type(result) is not int or result != 1
                or snapshot['turn'] != turn or machine['turn'] != turn + 1
                or snapshot['result'] != result or machine['result'] != result):
            return False
        for side in ('blue', 'red'):
            source_units, machine_units = _units(snapshot, side), _units(machine, side)
            if source_units.keys() != machine_units.keys():
                return False
            if any(row[:4] != machine_units[key][:4] for key, row in source_units.items()):
                return False
            if side == 'red' and any(row[4] != 0 for row in source_units.values()):
                return False
            if side == 'blue' and not any(row[4] > 0 for row in source_units.values()):
                return False
        return True
    except (KeyError, TypeError, ValueError):
        return False


def valid_terminal_action(action, *, mode):
    if not isinstance(action, dict):
        return False
    witness = action.get('source_terminal')
    if witness is None:
        return 'machine_state' not in action
    return (action.get('kind') == 'terminal'
            and valid_terminal_witness(witness, action.get('state'), action.get('machine_state'), mode=mode))
