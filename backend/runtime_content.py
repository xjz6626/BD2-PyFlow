"""A verified, versioned local content bundle, pinned for one process lifetime."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / 'local-validation/content-adapter'
POINTER = STORE / 'active.private.json'
BUNDLED_STORE = ROOT / 'data/content'
LEGACY = ROOT / 'local-validation/2026-11-15/all-interfaces'
IDENT = re.compile(r'[0-9a-f]{16}')


def digest(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            result.update(chunk)
    return result.hexdigest()


def read_pointer():
    # Local updates override the immutable release baseline. Never copy a
    # developer's pointer/history into a release or change a user's selection.
    path = POINTER if POINTER.is_file() else BUNDLED_STORE / 'active.json'
    return json.loads(path.read_text('utf-8')) if path.is_file() else None


def verify_bundle(ident, expected=None, *, store=None, bundled_store=None):
    if not isinstance(ident, str) or IDENT.fullmatch(ident) is None:
        raise ValueError('候选数据编号无效。')
    candidates = (Path(store) if store is not None else STORE) / 'candidates'
    if not (candidates / ident).exists():
        candidates = (Path(bundled_store) if bundled_store is not None else BUNDLED_STORE) / 'candidates'
    base = (candidates / ident).resolve()
    if base.parent != candidates.resolve():
        raise ValueError('候选数据目录无效。')
    path = base / 'bundle.json'
    if expected is not None and digest(path) != expected:
        raise ValueError('候选数据清单已变化，请重新扫描。')
    manifest = json.loads(path.read_text('utf-8'))
    if manifest.get('schema') != 1 or manifest.get('id') != ident or not manifest.get('files'):
        raise ValueError('候选数据清单不完整。')
    required = {'design-db/index.json', 'current-design-protocol.pb',
                'current-client-protocol.pb', 'client_data.json'}
    if not required <= manifest['files'].keys():
        raise ValueError('候选数据缺少必需文件。')
    for name, sha in manifest['files'].items():
        target = (base / name).resolve()
        if not target.is_relative_to(base) or not target.is_file() or digest(target) != sha:
            raise ValueError('候选数据文件缺失或已变化，请重新扫描。')
    return base, manifest


@lru_cache(maxsize=1)
def active_bundle():
    pointer = read_pointer()
    if pointer is None or pointer.get('candidate') is None:
        return None
    base, manifest = verify_bundle(pointer['candidate'], pointer.get('manifest_sha256'))
    return dict(base=base, manifest=manifest)


def data_root():
    active = active_bundle()
    return active['base'] if active else LEGACY


def client_data_path():
    active = active_bundle()
    return active['base'] / 'client_data.json' if active else ROOT / 'backend/client_data.json'


def field_scenes_path():
    active = active_bundle()
    if active and 'field_scenes.json' in active['manifest']['files']:
        return active['base'] / 'field_scenes.json'
    return ROOT / 'backend/field_scenes.json'


def versions(app, bundle):
    active = active_bundle()
    if active:
        return active['manifest']['app_version'], active['manifest']['bundle_version']
    return app, bundle


def restart_required():
    target = (read_pointer() or {}).get('candidate')
    running = (active_bundle() or {}).get('manifest', {}).get('id')
    return target != running
