"""Select only explicitly registered, rebuilt native-client source kits.

The registry is a code-reviewed local build manifest.  A new DLL hash alone
never selects a worker: every generated source, audit, artifact and offline
regression receipt is pinned before the new entry can be used.
"""
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / 'tools/native_client_builds.json'
LEGACY_SHA = '35d67a3f7c420d8975a49a84ab08b35ff055e91ccaec20c797d9e5eb7c4afe50'
REQUIRED = {
    'bootstrap-native.dll', 'source-index.private.json', 'pve-action-oracle.dll', 'source-index.json',
    'pve-rounds.dll', 'pve-rounds-host.json', 'permanent-rounds.dll', 'permanent-rounds-host.json',
    'roguelike-rounds.dll', 'roguelike-rounds-host.json', 'totalwar.dll', 'totalwar-host.json',
    'unity-guaranteed-rng/UnityEngine.CoreModule.dll', 'unity-field-rng/UnityEngine.CoreModule.dll',
}


def digest(path):
    with Path(path).open('rb') as stream:
        value = hashlib.file_digest(stream, 'sha256')
    return value.hexdigest()


def entries():
    if not REGISTRY.is_file():
        return {}
    value = json.loads(REGISTRY.read_text('utf-8'))
    if value.get('schema') != 1 or not isinstance(value.get('clients'), dict):
        raise ValueError('Native-client registry schema changed')
    return value['clients']


def local_path(value):
    path = (ROOT / value).resolve()
    if not path.is_relative_to(ROOT.resolve()):
        raise ValueError('Native-client registry path escapes the workspace')
    return path


def registered_entry(sha):
    return entries().get(str(sha).lower())


def current_host(default):
    from client_data import load_client_data
    sha = load_client_data().get('assembly_sha256', '').lower()
    entry = registered_entry(sha)
    return local_path(entry['base']) if entry is not None else Path(default)


def entry_for_host(base):
    base = Path(base).resolve()
    for sha, entry in entries().items():
        if local_path(entry['base']) == base:
            return sha, entry
    return LEGACY_SHA, None


def verify_registered_host(base):
    """Verify a complete generated kit without trusting its ready flag alone."""
    sha, entry = entry_for_host(base)
    if entry is None:
        return sha, ROOT
    base = Path(base).resolve()
    files = entry.get('files', {})
    if entry.get('ready') is not True or not REQUIRED <= files.keys():
        raise ValueError('Native-client build is not complete')
    for name, wanted in files.items():
        path = (base / name).resolve()
        if not path.is_relative_to(base) or digest(path) != wanted:
            raise ValueError('Native-client artifact or audit changed: ' + name)
    source_root = (base / entry['source_root']).resolve()
    if not source_root.is_relative_to(base):
        raise ValueError('Native source kit escapes its registered build')
    kit_name = (source_root / 'kit-manifest.json').relative_to(base).as_posix()
    regression_path = (base / entry['regression']).resolve()
    if not regression_path.is_relative_to(base):
        raise ValueError('Native regression proof escapes its registered build')
    regression_name = regression_path.relative_to(base).as_posix()
    if kit_name not in files or regression_name not in files:
        raise ValueError('Native source kit and regression proof must be hash-pinned')
    kit = json.loads((source_root / 'kit-manifest.json').read_text('utf-8'))
    if kit.get('assembly_sha256') != sha or kit.get('status') != 'rendered_unbuilt':
        raise ValueError('Native source kit belongs to another client')
    kit_files = kit.get('files', {})
    required_kit = {'aliases.json', 'token-map.json', 'tools/native_battle_initialization.json',
                    'tools/native_battle_bootstrap.ps1', 'tools/native_battle_actions.ps1',
                    'tools/native_pve_rounds.ps1', 'tools/native_permanent_rounds.ps1',
                    'tools/native_roguelike_rounds.ps1', 'tools/native_totalwar.ps1'}
    if not isinstance(kit_files, dict) or not required_kit <= kit_files.keys():
        raise ValueError('Native source kit is incomplete')
    for name, wanted in kit_files.items():
        path = (source_root / name).resolve()
        if not path.is_relative_to(source_root) or files.get(path.relative_to(base).as_posix()) != wanted:
            raise ValueError('Native source kit file is not hash-pinned: ' + name)
    regression = json.loads(regression_path.read_text('utf-8'))
    if (regression.get('assembly_sha256') != sha or regression.get('passed') is not True
            or regression.get('game_requests_sent') != 0
            or not {'event', 'monster_hunt', 'field', 'roguelike', 'totalwar'} <= set(regression.get('modes', []))):
        raise ValueError('Native-client offline regression proof is missing')
    return sha, source_root


def script_path(base, filename):
    _, entry = entry_for_host(base)
    return ((Path(base) / entry['source_root'] / 'tools' / filename).resolve()
            if entry is not None else ROOT / 'tools' / filename)


def translated_token(base, original):
    """Map source-audit keys only; gameplay is executed by the rebuilt DLL."""
    _, entry = entry_for_host(base)
    if entry is None:
        return original
    value = json.loads((Path(base) / entry['source_root'] / 'token-map.json').read_text('utf-8'))
    return value['tokens'][original]


def initialization_proof(base):
    _, root = verify_registered_host(base)
    return json.loads((root / 'tools/native_battle_initialization.json').read_text('utf-8'))['native_proof']


def registered_initialization_proofs():
    """Read small pinned contracts after preflight, without rehashing DLLs per turn."""
    result = []
    for sha, entry in entries().items():
        if entry.get('ready') is not True:
            continue
        name = entry['source_root'].rstrip('/') + '/tools/native_battle_initialization.json'
        base = local_path(entry['base'])
        path = (base / name).resolve()
        if not path.is_relative_to(base) or digest(path) != entry.get('files', {}).get(name):
            raise ValueError('Registered source initialization proof changed')
        value = json.loads(path.read_text('utf-8'))
        if value.get('source_client_sha256') != sha:
            raise ValueError('Registered source initialization belongs to another client')
        result.append(value['native_proof'])
    return result
