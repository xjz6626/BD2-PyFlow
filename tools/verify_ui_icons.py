"""Verify local icon files, current UI snapshot coverage and static HTTP delivery.

This tool only reads the localhost web server and extracted local images. It
does not prepare/execute workflows, log in, or contact any game endpoint.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit

from PIL import Image
import requests

ROOT = Path(__file__).resolve().parents[1]


def candidates(record):
    label = record.get('_name', {})
    kind, ident = label.get('kind'), label.get('id')
    result = []
    if kind == 'character' and int(record.get('costume_id', 0)) > 0:
        result.append('costume:' + str(record['costume_id']))
    if kind == 'costume' and int(record.get('design_id', 0)) > 0:
        result.append('costume_design:' + str(record['design_id']))
    if kind == 'currency':
        ident = label.get('item_type')
    result.append(f'{kind}:{ident}')
    return result


def verify(base_url, output):
    url = urlsplit(base_url)
    if url.scheme != 'http' or url.hostname not in ('127.0.0.1', 'localhost') or url.path not in ('', '/'):
        raise ValueError('Only a loopback HTTP web server is allowed')
    base_url = base_url.rstrip('/')
    output.mkdir(parents=True, exist_ok=True)
    report = {'kind': 'local file + localhost HTTP verification; not browser visual QA',
              'game_requests': 0, 'resource_mutations': 0}
    response = requests.get(base_url + '/static/game-icons/manifest.json', timeout=20)
    response.raise_for_status()
    manifest = response.json()
    local = json.loads((ROOT / 'backend/static/game-icons/manifest.json').read_text(encoding='utf-8'))
    assert manifest == local, 'Live server is not serving the current icon manifest'
    assert manifest['schema'] == 1
    images = {}
    for sprite, info in manifest['sprites'].items():
        filename = info['file']
        data = (ROOT / 'backend/static/game-icons' / filename).read_bytes()
        assert filename == hashlib.sha256(data).hexdigest()[:24] + '.webp'
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            assert image.format == 'WEBP'
            assert image.size == (info['width'], info['height'])
            assert 0 < image.width <= 160 and 0 < image.height <= 160
            assert image.getbbox() is not None, 'Empty image: ' + sprite
        images[filename] = hashlib.sha256(data).hexdigest()
    for key, sprite in manifest['entries'].items():
        assert sprite in manifest['sprites'], 'Dangling entry: ' + key

    def check_image(item):
        filename, expected = item
        r = requests.get(base_url + '/static/game-icons/' + filename, timeout=20)
        assert r.status_code == 200, filename
        assert r.headers.get('Content-Type', '').split(';')[0] == 'image/webp', filename
        assert hashlib.sha256(r.content).hexdigest() == expected, filename
        return len(r.content)

    with ThreadPoolExecutor(max_workers=6) as pool:
        sizes = list(pool.map(check_image, images.items()))
    assert requests.get(base_url + '/static/game-icons/not-present.webp', timeout=20).status_code == 404
    response = requests.get(base_url + '/', timeout=20)
    response.raise_for_status()
    template_has_icons = '/static/game-icons.js' in response.text and '/static/game-icons.css' in response.text
    app_js = requests.get(base_url + '/static/app.js', timeout=20)
    app_js.raise_for_status()
    assert template_has_icons or ('ensureIconUI' in app_js.text and '/static/game-icons.js' in app_js.text)
    for name, mime in [('game-icons.js', 'javascript'), ('game-icons.css', 'css')]:
        r = requests.get(base_url + '/static/' + name, timeout=20)
        r.raise_for_status()
        assert mime in r.headers.get('Content-Type', '')
        assert r.content == (ROOT / 'backend/static' / name).read_bytes()
    state = requests.get(base_url + '/api/state', timeout=20)
    state.raise_for_status()
    state = state.json()
    (output / 'current-ui-state.private.json').write_text(json.dumps(state, ensure_ascii=False), encoding='utf-8')
    coverage = {}
    for feature in ('growth', 'equipment'):
        for kind, rows in state.get('panels', {}).get(feature, {}).get('inventory', {}).items():
            missing = [record for record in rows if not any(key in manifest['entries'] for key in candidates(record))]
            coverage[feature + '.' + kind] = {'total': len(rows), 'mapped': len(rows) - len(missing),
                'missing_by_namespace': dict(Counter(r.get('_name', {}).get('kind', 'unknown') for r in missing))}
            if kind in ('characters', 'costumes', 'equipment'):
                assert not missing, 'Owned character/costume/equipment icon missing: ' + feature + '.' + kind
    report.update(sprites=len(manifest['sprites']), entity_mappings=len(manifest['entries']),
                  verified_unique_image_files=len(images), static_http_image_successes=len(sizes),
                  image_bytes=sum(sizes), namespace_coverage=manifest['coverage'], account_snapshot_coverage=coverage,
                  template_has_icon_tags=template_has_icons, cached_template_bootstrap='ensureIconUI' in app_js.text,
                  active_game_job=state.get('active'), pending_reconciliation=state.get('reconciliation_required'))
    (output / 'http-image-validation.private.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8771')
    parser.add_argument('--output', type=Path, default=ROOT / 'local-validation/2026-11-16/ui-icons')
    args = parser.parse_args()
    print(json.dumps(verify(args.url, args.output), ensure_ascii=False, indent=2))
