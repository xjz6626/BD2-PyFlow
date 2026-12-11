"""Export real game icons from the installed client's Addressables cache.

Entirely offline: no account, login, game request, CDN download or game-file write.
Run from the repository root with the optional tools/requirements-icons.txt deps.
Generated art and its manifest remain in the ignored local static cache.
"""
import argparse
import base64
from collections import Counter
import hashlib
import io
import json
from pathlib import Path
import re
import struct
import sys
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from game_catalog import default_tables

FAMILIES = ('charicon', 'costumeicon', 'equipmenticon', 'resourceicon',
            'currencyicon', 'foodicon', 'collectionicon', 'useitemicon', 'questitemicon')
ATLAS_NAMES = {'currencyicon': 'currencygui'}
ICON_TABLES = {
    'equipment': 'EquipmentTable', 'resource': 'ResourceTable', 'food': 'FoodTable',
    'collection': 'CollectionTable', 'use_item': 'UseItemTable', 'ticket': 'ContentTicketTable',
    'box': 'RandomBoxTable', 'quest_item': 'QuestItemTable',
}
HEX32 = re.compile(r'^[0-9a-f]{32}$')


def bundle_options(catalog):
    """Read Unity ContentCatalogData entries and their typed JSON extra data.

    Entry records contain seven little-endian int32s; the first/second/fifth
    are internal-ID index, provider index and extra-data offset respectively.
    Type 7 encodes assembly/type names and a byte-counted UTF-16 JSON value.
    The two cache directory names come from BundleName/Hash, not guessed MD5s.
    """
    entries = base64.b64decode(catalog['m_EntryDataString'], validate=True)
    extra = base64.b64decode(catalog['m_ExtraDataString'], validate=True)
    count, = struct.unpack_from('<i', entries)
    if count < 0 or len(entries) != 4 + count * 28:
        raise ValueError('Unsupported Addressables entry layout')
    for offset in range(4, len(entries), 28):
        internal, provider, _, _, data_offset, _, _ = struct.unpack_from('<7i', entries, offset)
        if catalog['m_ProviderIds'][provider] != 'UnityEngine.ResourceManagement.ResourceProviders.AssetBundleProvider':
            continue
        name = catalog['m_InternalIds'][internal]
        if data_offset < 0 or extra[data_offset] != 7:
            raise ValueError('Unsupported AssetBundleRequestOptions encoding')
        pos = data_offset + 1
        pos += 1 + extra[pos]  # assembly name (ASCII)
        pos += 1 + extra[pos]  # class name (ASCII)
        length, = struct.unpack_from('<i', extra, pos)
        pos += 4
        if length < 0 or pos + length > len(extra):
            raise ValueError('Invalid AssetBundleRequestOptions length')
        options = json.loads(extra[pos:pos + length].decode('utf-16-le'))
        yield name, options


def icon_references(tables):
    """Resolve configuration namespaces through actual design-table fields."""
    refs = {}
    for kind, table in ICON_TABLES.items():
        for ident, row in tables.rows(table).items():
            sprite = row.iconSpriteName
            if sprite:
                refs[f'{kind}:{ident}'] = sprite
    designs = tables.rows('CostumeDesignTable')
    for ident, row in designs.items():
        if row.faceIconName:
            refs[f'costume_design:{ident}'] = row.faceIconName
        if row.iconSpriteName:
            refs[f'costume_card:{ident}'] = row.iconSpriteName
    for ident, row in tables.rows('CostumeTable').items():
        # The first connected design is the default. A held costume's explicit
        # design_id takes precedence in the browser, including skin variants.
        connected = list(row.connectedCostumeDesignId)
        design = designs.get(connected[0]) if connected else None
        if design is not None and design.faceIconName:
            refs[f'costume:{ident}'] = design.faceIconName
    unique = {}
    for ident, row in tables.rows('CharTable').items():
        sprite = refs.get(f'costume:{row.defaultCostumeId}')
        if sprite:
            refs[f'character:{ident}'] = sprite
            unique.setdefault(row.uniqueCharId, set()).add(sprite)
    for ident, sprites in unique.items():
        if len(sprites) == 1:
            refs[f'unique_character:{ident}'] = next(iter(sprites))
    for kind, table, field in (('friendship', 'FriendshipCostumeTable', 'id'),
                                ('dating', 'DatingCostumeTable', 'episodeGroupId')):
        for row in tables.rows(table).values():
            sprite = refs.get(f'costume:{row.costumeId}')
            if sprite:
                refs[f'{kind}:{getattr(row, field)}'] = sprite
    for ident, row in tables.rows('CurrencyTable').items():
        sprite = row.iconSpriteNameLarge or row.iconSpriteNameSmall
        if sprite:
            refs[f'currency:{ident}'] = sprite
    return refs


def export_icons(client_data, catalog_path, output, *, tables=None, client_version=None):
    import UnityPy
    from PIL import Image
    client_data, catalog_path, output = map(Path, (client_data, catalog_path, output))
    # Cache bundles mask their version as 0.0.0. Read the actual player version
    # from the installed serialized file; do not silently guess a Unity layout.
    with (client_data / 'globalgamemanagers').open('rb') as stream:
        header = stream.read(256)
    version = re.search(rb'20\d{2}\.\d+\.\d+[abfp]\d+', header)
    if version is None:
        raise ValueError('Cannot read installed Unity version')
    UnityPy.config.FALLBACK_UNITY_VERSION = version[0].decode('ascii')
    warnings.filterwarnings('ignore', message='No valid Unity version found.*', module='UnityPy')
    catalog_bytes = catalog_path.read_bytes()
    catalog = json.loads(catalog_bytes.decode('utf-8-sig'))
    env = UnityPy.Environment()
    sources, missing_bundles = [], []
    found = set()
    for internal, options in bundle_options(catalog):
        normalized = internal.replace('\\', '/').lower()
        family = next((f for f in FAMILIES if normalized.endswith('/common-' + f + '_1_assets_all.bundle')
                       or normalized.endswith('/' + ATLAS_NAMES.get(f, f) + '.spriteatlasv2.bundle')), None)
        if family is None:
            continue
        if not all(HEX32.fullmatch(options.get(k, '')) for k in ('m_BundleName', 'm_Hash')):
            raise ValueError('Invalid icon cache path in catalog')
        path = client_data / 'Addressable' / options['m_BundleName'] / options['m_Hash'] / '__data'
        if not path.is_file():
            missing_bundles.append(dict(family=family, bundle=normalized.rsplit('/', 1)[-1]))
            continue
        data = path.read_bytes()
        env.load_file(data, name=options['m_BundleName'] + '.bundle')
        found.add(family)
        sources.append(dict(family=family, bundle=internal.split('}')[-1].lstrip('\\/'),
                            cache_hash=options['m_Hash'], bytes=len(data),
                            sha256=hashlib.sha256(data).hexdigest()))
    if not set(('charicon', 'equipmenticon', 'resourceicon', 'currencyicon')) <= found:
        raise ValueError('Required local icon bundles are missing; inspect the client cache')
    output.mkdir(parents=True, exist_ok=True)
    refs = icon_references(tables if tables is not None else default_tables())
    wanted = set(refs.values())
    sprites, failures = {}, []
    for obj in sorted(env.objects, key=lambda obj: obj.type.name != 'Sprite'):
        if obj.type.name not in ('Sprite', 'Texture2D'):
            continue
        sprite = obj.read()
        name = sprite.m_Name
        # Most character faces are Texture2D assets, not Sprite objects. Other
        # icon families use packed sprites; ignore unnamed atlas-sheet textures.
        if name not in wanted or (obj.type.name == 'Texture2D' and name in sprites):
            continue
        try:
            im = sprite.image.convert('RGBA')  # atlas crop, rotation and alpha
            if not im.width or not im.height or im.getbbox() is None:
                raise ValueError('Empty sprite')
            im.thumbnail((160, 160), Image.Resampling.LANCZOS)
            stream = io.BytesIO()
            im.save(stream, 'WEBP', lossless=True, method=4)
            data = stream.getvalue()
            filename = hashlib.sha256(data).hexdigest()[:24] + '.webp'
            if name in sprites and sprites[name]['file'] != filename:
                raise ValueError('Conflicting sprites with the same name: ' + name)
            (output / filename).write_bytes(data)
            sprites[name] = dict(file=filename, width=im.width, height=im.height, type=obj.type.name)
        except Exception as exc:
            failures.append(dict(sprite=name, error=type(exc).__name__, detail=str(exc)[:250]))
    entries = {key: sprite for key, sprite in refs.items() if sprite in sprites}
    missing = {key: sprite for key, sprite in refs.items() if sprite not in sprites}
    if client_version is None:
        from config import APP_VERSION
        client_version = APP_VERSION
    manifest = dict(schema=1, client_version=client_version, unity_version=version[0].decode('ascii'),
                    catalog_sha256=hashlib.sha256(catalog_bytes).hexdigest(),
                    entries=entries, sprites=sprites,
                    coverage=dict(Counter(key.split(':')[0] for key in entries)))
    # Publish the manifest last so a partially written image is never advertised.
    temp = output / 'manifest.tmp'
    temp.write_text(json.dumps(manifest, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    temp.replace(output / 'manifest.json')
    report = dict(sources=sources, missing_bundles=missing_bundles, extracted_sprites=len(sprites),
                  published_entries=len(entries), coverage=manifest['coverage'],
                  missing_references=missing, extraction_failures=failures, game_requests=0)
    (output / 'extraction-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client-data', type=Path, default=Path(
        r'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data'))
    parser.add_argument('--catalog', type=Path, default=ROOT / 'local-validation/2026-11-15/all-interfaces/catalog-current.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'backend/static/game-icons')
    args = parser.parse_args()
    report = export_icons(args.client_data, args.catalog, args.output)
    print(json.dumps({**{key: value for key, value in report.items()
                        if key not in ('missing_references', 'extraction_failures')},
                      'extraction_failure_count': len(report['extraction_failures'])},
                     ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
