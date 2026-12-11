"""Decode only BD2 protocol sessions in a SAZ, offline, into private evidence.

Never replays requests. Original headers and bodies stay under local-validation.
Uses the current client descriptor and the captured login context in memory.
"""
import argparse
import base64
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from audit_fiddler_capture import Audit
from capture_audit import load_pool


def http_message(raw):
    head, _, body = raw.partition(b'\r\n\r\n')
    lines = head.decode('latin1').split('\r\n')
    headers = {}
    for line in lines[1:]:
        key, sep, value = line.partition(':')
        if sep:
            key = key.lower()
            headers[key] = headers.get(key, '') + (';' if key in headers else '') + value.strip()
    return lines[0], headers, body


def convert(source, output):
    output = output.resolve()
    if not output.is_relative_to((ROOT / 'local-validation').resolve()):
        raise ValueError('Raw capture evidence must stay under local-validation')
    output.mkdir(parents=True, exist_ok=True)
    pool = load_pool(ROOT / 'local-validation/2026-11-15/all-interfaces/current-client-protocol.pb')
    sessions = []
    with ZipFile(source) as archive:
        for name in archive.namelist():
            if not name.endswith('_c.txt'):
                continue
            first, headers, body = http_message(archive.read(name))
            method, url, *_ = first.split(' ')
            path = urlsplit(url).path
            route = path.lstrip('/')
            try:
                pool.FindMessageTypeByName('proto.net.' + route + 'Request')
            except KeyError:
                if route != 'BatchRequest':
                    continue
            response_name = name.replace('_c.txt', '_s.txt')
            if response_name not in archive.namelist():
                continue
            status, response_headers, response_body = http_message(archive.read(response_name))
            ident = int(name.rsplit('/', 1)[-1].split('_')[0])
            target = output / (str(ident) + '.private.json')
            meta = dict(requestHeaders=headers, responseHeaders=response_headers)
            resources = [dict(type='resource', resource=dict(uri='capture:/' + direction + '-body',
                         blob=base64.b64encode(value).decode('ascii')))
                         for direction, value in [('request', body), ('response', response_body)]]
            target.write_text(json.dumps(dict(result=dict(structuredContent=meta, content=resources))), encoding='utf-8')
            sessions.append(dict(id=ident, path=path, method=method, http_status=int(status.split(' ')[1]),
                                 started_at=None, new_after_baseline=True, file=str(target.relative_to(ROOT))))
    sessions.sort(key=lambda row: row['id'])
    (output / 'manifest.json').write_text(json.dumps(dict(sessions=sessions), indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    convert(args.source, args.output / 'raw')
    Audit(args.output / 'raw', args.output / 'decoded').run()
