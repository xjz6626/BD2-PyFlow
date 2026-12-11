"""Export real character/costume card artwork from the installed local cache.

Uses design-table illustration references, never enlarged head icons or Spine
atlas sheets. Assets stay in the ignored game-icons folder; no game requests.
"""
import argparse
from collections import Counter
import hashlib
import io
import json
from pathlib import Path
import re
import warnings

from extract_ui_icons import ROOT, HEX32, bundle_options
from game_catalog import default_tables


ART_BUNDLES = {'common-illust_1_assets_all.bundle',
               'common-illustinventory_1_assets_all.bundle'}


def artwork_references(tables):
    """Resolve exact designs first; only the configured default is a fallback."""
    refs = {}
    for ident, row in tables.rows('CostumeDesignTable').items():
        names = [getattr(row, field, '') for field in ('illustName', 'inventoryIllustName')]
        names = list(dict.fromkeys(name for name in names if name))
        if names:
            refs[f'costume_design:{ident}'] = names
    for ident, row in tables.rows('CostumeTable').items():
        connected = list(row.connectedCostumeDesignId)
        names = refs.get(f'costume_design:{connected[0]}') if connected else None
        if names:
            refs[f'costume:{ident}'] = list(names)
    for ident, row in tables.rows('CharTable').items():
        names = refs.get(f'costume:{row.defaultCostumeId}')
        if names:
            refs[f'character:{ident}'] = list(names)
    return refs


def export_artwork(client_data, catalog_path, output, *, tables=None):
    import UnityPy
    from PIL import Image
    client_data, catalog_path, output = map(Path, (client_data, catalog_path, output))
    with (client_data / 'globalgamemanagers').open('rb') as stream:
        version = re.search(rb'20\d{2}\.\d+\.\d+[abfp]\d+', stream.read(256))
    if version is None:
        raise ValueError('Cannot read installed Unity version')
    UnityPy.config.FALLBACK_UNITY_VERSION = version[0].decode('ascii')
    warnings.filterwarnings('ignore', message='No valid Unity version found.*', module='UnityPy')
    catalog_bytes = catalog_path.read_bytes()
    catalog = json.loads(catalog_bytes.decode('utf-8-sig'))
    refs = artwork_references(tables if tables is not None else default_tables())
    wanted = {name for names in refs.values() for name in names}
    sprites, sources, failures = {}, [], []
    output.mkdir(parents=True, exist_ok=True)
    for internal, options in bundle_options(catalog):
        bundle = internal.replace('\\', '/').rsplit('/', 1)[-1]
        if not re.fullmatch(r'common-(?:illust|illustinventory)_\d+_assets_all\.bundle', bundle):
            continue
        if not all(HEX32.fullmatch(options.get(key, '')) for key in ('m_BundleName', 'm_Hash')):
            raise ValueError('Invalid artwork cache path in catalog')
        path = client_data / 'Addressable' / options['m_BundleName'] / options['m_Hash'] / '__data'
        if not path.is_file():
            failures.append(dict(bundle=bundle, error='Local bundle is missing'))
            continue
        env = UnityPy.load(str(path))
        sources.append(dict(bundle=bundle, sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        for obj in env.objects:
            if obj.type.name != 'Texture2D':
                continue
            texture = obj.read()
            name = texture.m_Name
            if name not in wanted:
                continue
            try:
                im = texture.image.convert('RGBA')
                bounds = im.getchannel('A').getbbox()
                if bounds is None:
                    raise ValueError('Empty illustration')
                im = im.crop(bounds)
                im.thumbnail((768, 1024), Image.Resampling.LANCZOS)
                stream = io.BytesIO()
                im.save(stream, 'WEBP', quality=92, method=4)
                data = stream.getvalue()
                filename = hashlib.sha256(data).hexdigest()[:24] + '.webp'
                temp = output / (filename + '.tmp')
                temp.write_bytes(data)
                temp.replace(output / filename)
                sprites[name] = dict(file=filename, width=im.width, height=im.height,
                                     variant='inventory' if name.startswith('illust_inven_') else 'full')
            except Exception as exc:
                failures.append(dict(sprite=name, error=type(exc).__name__, detail=str(exc)[:200]))
    entries = {key: next(name for name in names if name in sprites)
               for key, names in refs.items() if any(name in sprites for name in names)}
    if not entries:
        raise ValueError('No configured local illustrations found; existing manifest was preserved')
    manifest = dict(schema=1, entries=entries, sprites=sprites,
                    catalog_sha256=hashlib.sha256(catalog_bytes).hexdigest(),
                    coverage=dict(Counter(key.split(':')[0] for key in entries)))
    temp = output / 'artwork-manifest.tmp'
    temp.write_text(json.dumps(manifest, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    temp.replace(output / 'artwork-manifest.json')
    report = dict(sources=sources, extracted_sprites=len(sprites), published_entries=len(entries),
                  coverage=manifest['coverage'], failures=failures, game_requests=0)
    (output / 'artwork-extraction-report.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client-data', type=Path, default=Path(
        r'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data'))
    parser.add_argument('--catalog', type=Path, default=ROOT / 'local-validation/2026-11-15/all-interfaces/catalog-current.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'backend/static/game-icons')
    args = parser.parse_args()
    print(json.dumps(export_artwork(args.client_data, args.catalog, args.output), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
