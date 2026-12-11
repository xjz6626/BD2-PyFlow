"""Pinned source entry order and native read-back, independent of user input."""
import hashlib
import json

INITIALIZATION_PROOF=dict(contract='original_playing_005E5_before_BMT_NORMAL_v1',is_battle_playing=True,
    getter_il='027B0E0500042A',setter_il='02037D0E0500042A')

def valid_initialization(value):
    if not isinstance(value,dict) or value.get('is_battle_playing')is not True:
        return False
    if value==INITIALIZATION_PROOF:
        return True
    try:
        from .native_registry import registered_initialization_proofs
        return value in registered_initialization_proofs()
    except (OSError, ValueError, KeyError, TypeError):
        return False

def validate_initialization_scripts(root,client_sha):
    value=json.loads((root/'tools/native_battle_initialization.json').read_text('utf8'))
    if(value.get('schema')!=1 or value.get('source_client_sha256')!=client_sha
        or not valid_initialization(value.get('native_proof'))
        or value.get('source_order')!=['005E5(true)','BMT_NORMAL','InitBattle']):
        raise ValueError('Original native entry initialization contract changed')
    expected={'native_pve_rounds.ps1','native_permanent_rounds.ps1','native_roguelike_rounds.ps1'}
    if set(value.get('scripts',{}))!=expected:raise ValueError('Original native entry wrapper inventory changed')
    for name,wanted in value['scripts'].items():
        if hashlib.sha256((root/'tools'/name).read_bytes()).hexdigest()!=wanted:
            raise ValueError('Original native entry wrapper changed: '+name)
    return value
