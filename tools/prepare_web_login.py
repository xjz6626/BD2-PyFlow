"""Maintainer-only: prepare allowlisted application protocol metadata.

Never copies personal authorization, cookies, device IDs, or source modules.
An end user of a prepared release does NOT need captures or a game install.
"""
import argparse
import ast
import csv
import json
from pathlib import Path
import sys
from urllib.parse import parse_qs

ROOT = Path(__file__).resolve().parents[1]


def prepare(root=ROOT):
    root = Path(root)
    source = ast.parse((root/'backend/login_module.py').read_text('utf-8-sig'))
    key = next(n.value.value for n in source.body if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == 'FIXED_KEY' for t in n.targets)
        and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str))
    with (root/'captures/sessions.csv').open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    for row in reversed(rows):
        if row['host'] != 'www.neonapi.com' or row['path_without_query'] != '/api/accounts/v3/weblogin/login/webtoken':
            continue
        raw_path = Path(row['request_file'])
        candidates = [raw_path] if raw_path.is_absolute() else [root/raw_path, root/'captures'/raw_path]
        path = next((p for p in candidates if p.is_file()), None)
        if path is None: continue
        body = path.read_bytes().split(b'\r\n\r\n', 1)[1].decode('utf-8')
        values = parse_qs(body, strict_parsing=True)
        manifest = dict(schema=1, app_id=values['app_id'][0], app_key=values['app_key'][0],
                        app_secret=values['app_secret'][0], game_fixed_key=key)
        sys.path.insert(0, str(root/'backend'))
        from neon_auth import load_protocol
        target = root/'backend/login_protocol.private.json'
        target.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        load_protocol(target)
        return target
    raise ValueError('No verified protocol source')


if __name__ == '__main__':
    argparse.ArgumentParser(description=__doc__).parse_args()
    try:
        prepare()
    except Exception:
        print('无法准备应用级协议参数。请检查维护者本机的已验证协议材料；未输出任何凭据。', file=sys.stderr)
        sys.exit(1)
    print('已准备应用级登录参数（仅固定应用参数，不含个人账号、设备标识或会话）。')
