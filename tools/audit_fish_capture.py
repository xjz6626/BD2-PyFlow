"""Verify game requests and responses in fish.saz offline. Print aggregate results only."""
import argparse
from collections import Counter, defaultdict, deque
import gzip
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
from zipfile import ZipFile
from google.protobuf.message import DecodeError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

from capture_audit import decode_protobuf, dechunk, decrypt_plaintext, wire_issues
from captured_api import FISH_MANIFEST, ROUTES
from login_module import FIXED_KEY
import protos_pb2 as pb

PUBLIC = {'NoticeInfo', 'ServerNowTime', 'MaintenanceInfo', 'ServerInfo'}


def http(archive, ident, direction):
    name = f'raw/{ident}_{direction}.txt'
    headers, _, body = archive.read(name).partition(b'\r\n\r\n')
    body = dechunk(body)
    if body.startswith(b'\x1f\x8b'):
        body = gzip.decompress(body)
    return headers.split(b'\r\n', 1)[0].decode('ascii', 'replace').split(), body


def decode(name, direction, wire, key):
    route = ROUTES.get(name)
    if route is None:
        raise ValueError('route not registered')
    if isinstance(wire, str):
        wire = wire.encode('ascii')
    if not wire and direction == 'request':
        raise ValueError('missing request')
    payload = decode_protobuf(wire, key) if wire else b''
    cls = getattr(pb, route[direction])
    message = cls.FromString(payload)
    issues = wire_issues(payload, cls.DESCRIPTOR)
    if issues:
        raise ValueError(', '.join(sorted({f"{x['field']} ({x['issue']})" for x in issues})))
    return message


def audit(path):
    counts = Counter()
    errors = Counter()
    seen = set()
    key = None
    with ZipFile(path) as archive:
        ids = sorted(int(m[1]) for entry in archive.namelist()
                     if (m := re.fullmatch(r'raw/(\d+)_c.txt', entry)))
        for ident in ids:
            line, body = http(archive, ident, 'c')
            if len(line) < 3 or line[0] != 'PUT':
                continue
            url = urlsplit(line[1])
            if url.hostname != 'api.bd2.pmang.cloud':
                continue
            name = url.path.lstrip('/')
            seen.add((name, ident))
            counts['http'] += 1
            try:
                line, response = http(archive, ident, 's')
                if line[1] != '200':
                    raise ValueError('non-200 HTTP response')
                outer = json.loads(response)
                if name == 'BatchRequest':
                    counts['batches'] += 1
                    children = json.loads(decrypt_plaintext(body, key))
                    by_path = defaultdict(deque)
                    for child in outer:
                        by_path[child['path']].append(child['responseData'])
                    if Counter(c['path'] for c in children) != Counter(c['path'] for c in outer):
                        raise ValueError('batch paths differ')
                    pairs = [(x['path'].lstrip('/'), x['requestData'], by_path[x['path']].popleft())
                             for x in children]
                    counts['batch_children'] += len(pairs)
                else:
                    pairs = [(name, body, outer)]
                for route, request, reply in pairs:
                    try:
                        if reply['errorType'] != 0:
                            counts['game_rejections'] += 1
                        use_key = FIXED_KEY if route == 'LoginUser' else None if route in PUBLIC else key
                        decode(route, 'request', request, None if name == 'BatchRequest' else use_key)
                        counts['requests_decoded'] += 1
                        if reply['errorType'] != 0:
                            continue
                        parsed = decode(route, 'response', reply.get('data') or '', use_key)
                        counts['responses_decoded'] += 1
                        if route == 'LoginUser':
                            key = parsed.user_info.user_key
                    except (ValueError, DecodeError) as exc:
                        errors[f'{route}: {exc}'] += 1
            except (KeyError, ValueError, IndexError, TypeError) as exc:
                errors[f'{name}: {type(exc).__name__}'] += 1
    missing = sorted((r['name'], i) for r in FISH_MANIFEST['routes'] for i in r['session_ids']
                     if (r['name'], i) not in seen)
    return {**counts, 'direct_routes': len({name for name, _ in seen}),
            'new_routes': len(FISH_MANIFEST['routes']), 'missing_examples': missing, 'errors': dict(errors)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', nargs='?', type=Path, default=ROOT / 'captures' / 'fish.saz')
    result = audit(parser.parse_args().capture)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(bool(result['errors'] or result['missing_examples']))
