"""Offline extraction and staged compatibility checks for the next event rotation.

Only MaintenanceInfo is queried (public/read-only). No account login, gameplay,
package download, old receipt edit, protocol installation or native-host bypass.
"""
from contextlib import closing
from datetime import datetime
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

import runtime_content as runtime

ROOT = runtime.ROOT
LOCAL_OPERATIONS = {'content_update', 'content_scan', 'content_activate', 'content_rollback'}
TRACKED = ('PackTable', 'PackEventStoryTable', 'PackEventBattleTable', 'MissionTable',
           'EventMissionTable', 'EventRewardTable', 'EventShopTable', 'GachaGroupTable',
           'GachaTable', 'GachaRateDisplayTable', 'CharTable', 'CostumeTable',
           'MiniGameRouletteTable', 'MiniGamePuzzleEventTable', 'MiniGameBingoTable',
           'TacticsBingoTable', 'TacticsBingoGroupTable')


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', 'utf-8')
    temp.replace(path)


def normalize(name, params):
    keys = {'candidate'} if name == 'content_activate' else set()
    if name not in LOCAL_OPERATIONS or not isinstance(params, dict) or set(params) != keys:
        raise ValueError('快速对接参数无效；网页不接受文件路径、下载地址或版本覆盖。')
    if keys and (not isinstance(params['candidate'], str) or runtime.IDENT.fullmatch(params['candidate']) is None):
        raise ValueError('候选数据编号无效。')
    return dict(params)


def settings():
    from local_environment import default_content_paths
    values = {key:str(value) for key,value in default_content_paths().items()}
    path = runtime.STORE / 'settings.private.json'
    if path.is_file():
        supplied = json.loads(path.read_text('utf-8'))
        if set(supplied) - set(values):
            raise ValueError('快速对接的本地路径配置包含未知字段。')
        values.update(supplied)
    return {key: Path(value).resolve() for key, value in values.items()}


def decode_descriptors(records, prefix):
    result = descriptor_pb2.FileDescriptorSet()
    seen = {}
    for record in records:
        if not record['type'].startswith(prefix):
            continue
        file = descriptor_pb2.FileDescriptorProto.FromString(base64.b64decode(record['data'], validate=True))
        if not file.name or not file.message_type and not file.enum_type:
            raise ValueError('客户端协议描述符内容为空。')
        encoded = file.SerializeToString()
        if file.name in seen and seen[file.name] != encoded:
            raise ValueError('客户端协议存在同名冲突。')
        if file.name not in seen:
            result.file.add().CopyFrom(file)
            seen[file.name] = encoded
    if not result.file:
        raise ValueError('未找到客户端协议描述符。')
    pool = descriptor_pool.DescriptorPool()
    pending = list(result.file)
    while pending:
        remaining = []
        for file in pending:
            try:
                pool.Add(file)
            except TypeError:
                remaining.append(file)
        if len(remaining) == len(pending):
            raise ValueError('新版协议描述符缺少依赖。')
        pending = remaining
    return result


def descriptor_diff(before, after, *, design=False):
    """Compare design fields by name and protocol fields by wire number."""
    def flatten(schema):
        messages, enums = {}, {}
        def visit(message, full):
            messages[full] = message
            for child in message.nested_type:
                visit(child, full + '.' + child.name)
            for enum in message.enum_type:
                enums[full + '.' + enum.name] = enum
        for file in schema.file:
            for message in file.message_type:
                visit(message, file.package.lower() + '.' + message.name)
            for enum in file.enum_type:
                enums[file.package.lower() + '.' + enum.name] = enum
        return messages, enums
    old, old_enums = flatten(before)
    new, new_enums = flatten(after)
    problems = []
    def signature(field):
        return (field.type, field.label, field.type_name.lower(),
                field.proto3_optional, field.oneof_index if field.HasField('oneof_index') else None,
                field.name if design else None)
    for name, message in old.items():
        target = new.get(name)
        if target is None:
            problems.append(name + ': 消息移除')
            continue
        fields = {f.name if design else f.number: f for f in target.field}
        for field in message.field:
            other = fields.get(field.name if design else field.number)
            if other is None or signature(field) != signature(other):
                problems.append(name + '.' + field.name + ': 字段变化')
    for name, enum in old_enums.items():
        values = {(v.name, v.number) for v in new_enums.get(name, descriptor_pb2.EnumDescriptorProto()).value}
        if not {(v.name, v.number) for v in enum.value} <= values:
            problems.append(name + ': 枚举变化')
    return dict(compatible=not problems, issue_count=len(problems), issues=problems if design else problems[:100],
                new_messages=sorted(new.keys() - old.keys())[:100])


def _referenced_design_tables():
    return {name for path in (ROOT/'backend').rglob('*.py')
            if 'tests' not in path.relative_to(ROOT/'backend').parts[:-1]
            for name in re.findall(r'\b[A-Z][A-Za-z0-9]*Table\b', path.read_text('utf-8'))}


def cipher_key(metadata, sample):
    from Crypto.Cipher import AES
    matches = []
    for seed in metadata['cipher_seeds']:
        password = hashlib.sha1(seed.encode('utf-8')).hexdigest().upper().encode('ascii')
        for salt in metadata['cipher_salts']:
            iv = salt.encode('utf-8')[:16]
            if len(iv) != 16:
                continue
            key = hashlib.pbkdf2_hmac('sha1', password, iv, 2010, 32)
            header = AES.new(key, AES.MODE_CBC, iv).decrypt(sample[:32])
            if header[:16] == b'SQLite format 3\0':
                matches.append((key, iv, int.from_bytes(header[16:18], 'big')))
    if len(matches) != 1 or matches[0][2] not in (512, 1024, 2048, 4096, 8192, 16384, 32768):
        raise ValueError('新版设计库加密格式未通过识别，需要重新适配提取器。')
    return matches[0]


def extract_databases(metadata, schema, local_data, output, progress):
    from Crypto.Cipher import AES
    source = Path(local_data) / 'Data/t'
    filelist = source / '.gamedata_filelist'
    original_list = filelist.read_bytes()
    names = original_list.decode('utf-8-sig').splitlines()
    if not names or len(names) != len(set(names)) or any(re.fullmatch(r'[0-9A-Fa-f]{40}', n) is None for n in names):
        raise ValueError('客户端当前设计文件清单无效，请先让游戏完成资源下载。')
    naming = {(r['format'], r['version']) for r in metadata.get('database_naming', [])}
    if len(naming) != 1 or next(iter(naming))[0] != '{0}_v{1}':
        raise ValueError('客户端设计库命名规则已变化，需要适配。')
    _, naming_version = next(iter(naming))
    packages = {f.package.rsplit('.', 1)[-1] for f in schema.file}
    mapping = {hashlib.sha1((p + '_v' + str(naming_version)).encode()).hexdigest().upper(): p for p in packages}
    key, iv, page = cipher_key(metadata, (source / names[0]).read_bytes()[:32])
    output.mkdir()
    index, inputs = [], {}
    for i, name in enumerate(names):
        package = mapping.get(name.upper())
        if package is None:
            raise ValueError('当前设计库无法关联新版描述符；不会猜测卡带命名空间。')
        path = source / name
        encrypted = path.read_bytes()
        inputs[name] = hashlib.sha256(encrypted).hexdigest()
        if not encrypted or len(encrypted) % page:
            raise ValueError('客户端资源尚未完整下载。')
        plain = b''.join(AES.new(key, AES.MODE_CBC, iv).decrypt(encrypted[start:start+page])
                         for start in range(0, len(encrypted), page))
        target = output / (name + '.db')
        target.write_bytes(plain)
        with closing(sqlite3.connect(target.as_uri() + '?mode=ro', uri=True)) as db:
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError('设计数据库完整性检查失败。')
            tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        index.append(dict(database=target.name, package=package, tables=tables))
        progress(i+1, len(names), '提取并校验设计库', 'running')
    if filelist.read_bytes() != original_list or any(runtime.digest(source / n) != sha for n, sha in inputs.items()):
        raise ValueError('扫描期间游戏资源发生变化，请等待游戏更新完成后重新扫描。')
    write_json(output / 'index.json', index)
    return dict(database_count=len(index), source_files=inputs,
                filelist_sha256=hashlib.sha256(original_list).hexdigest())


def derived_data(tables, version, sha):
    from game_catalog import key_string
    result = dict(client_version=version, assembly_sha256=sha,
                  source='Quick content adapter; installed client metadata + verified local design databases',
                  gacha_groups={str(k): dict(single_id=r.oneTimeGachaId, ten_id=r.tenTimeGachaId)
                                for k, r in tables.rows('GachaGroupTable').items()},
                  gacha_products={str(k): dict(count=r.gachaCount, ticket_ids=list(r.gachaTicketId), daily_free=r.freeCountDay)
                                  for k, r in tables.rows('GachaTable').items()},
                  hunt_dispatches={key_string(k): dict(ap_per_time=r.apPerTime, pack_id=r.packId)
                                   for k, r in tables.rows('HuntDispatchTable').items()}, monster_groups={})
    records = json.loads((tables.directory / 'index.json').read_text('utf-8'))
    for record in records:
        pack = re.fullmatch(r'pack([0-9]+)', record.get('package', ''))
        if pack and 'FieldMonsterRegenTable' in record['tables']:
            path = tables.directory / record['database']
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
                result['monster_groups'][str(int(pack[1]))] = [r[0] for r in db.execute('SELECT id FROM FieldMonsterRegenTable ORDER BY id')]
    for group in result['gacha_groups'].values():
        for field in ('single_id', 'ten_id'):
            if group[field] and str(group[field]) not in result['gacha_products']:
                raise ValueError('新卡池关联的抽卡商品缺失。')
    return result


def table_changes(before, after, catalog):
    result = []
    for name in TRACKED:
        if name not in after.databases and name not in before.databases:
            continue
        old = before.rows(name) if name in before.databases else {}
        new = after.rows(name) if name in after.databases else {}
        added, removed = new.keys() - old.keys(), old.keys() - new.keys()
        changed = [key for key in new.keys() & old.keys()
                   if new[key].SerializeToString(deterministic=True) != old[key].SerializeToString(deterministic=True)]
        def label(key):
            row = new[key]
            for field, text in (('costumeNameTextId', 'NameTextTable'), ('charNameTextId', 'NameTextTable'),
                                ('gachaNameTextId', 'NameTextTable'), ('packNameTextId', 'NameTextTable'),
                                ('titleLocalTextId', 'LocalTextTable')):
                if getattr(row, field, 0):
                    value = catalog.text(text, getattr(row, field))[0]
                    if value:
                        return value
            return '配置 ' + str(key)
        result.append(dict(table=name, before=len(old), after=len(new), added=len(added),
            changed=len(changed), removed=len(removed),
            examples=[dict(id=str(key), name=label(key)) for key in sorted(added, key=str)[:12]]))
    return result


def source_manifest_sha():
    active = runtime.active_bundle()
    if active:
        return active['manifest']['assembly_sha256']
    return json.loads((ROOT/'docs/interfaces/client-inventory.json').read_text('utf-8'))['assembly_sha256'].lower()


def installed_versions(options):
    """Compare official versions with actual PlayerSettings and completed local patch prefs."""
    import UnityPy
    import winreg
    manager = options['assembly'].parent.parent/'globalgamemanagers'
    env = UnityPy.load(str(manager))
    app = [o.read_typetree().get('bundleVersion') for o in env.objects if o.type.name == 'PlayerSettings']
    if len(app) != 1 or not isinstance(app[0], str):
        raise ValueError('无法确认本机已安装客户端版本。')
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Gamfs\BrownDust II') as key:
        found = []
        for index in range(winreg.QueryInfoKey(key)[1]):
            name, value, _ = winreg.EnumValue(key, index)
            if name.startswith('bundle_version_h'):
                value = value.rstrip(b'\0').decode('utf-8') if isinstance(value, bytes) else str(value)
                found.extend(re.findall(r'(?<![0-9])20[0-9]{12}(?![0-9])', value))
    if not found or len(set(found)) != 1:
        raise ValueError('本机资源版本未确认或下载尚未完成，请先启动游戏完成更新。')
    return dict(app_version=app[0], bundle_version=found[0])


def version_blockers(installed, official):
    if not official.get('app_version') or not official.get('bundle_version'):
        return ['未能确认官方客户端和资源版本；本机版本已单独提取，未判断为版本不一致。请重新扫描确认官方版本。']
    if installed != {key: official[key] for key in ('app_version', 'bundle_version')}:
        return ['官方与本机客户端／资源版本不一致，请先让游戏完成更新，再重新扫描。']
    return []


def scan_validation(report):
    if not report.get('ready'):
        return '候选已提取，但兼容检查尚未全部通过；新版数据未启用。请查看待适配项。'
    message = '候选数据已通过完整性、协议和设计表检查；尚未启用，请启用后重启服务。未发送游戏变更。'
    if report.get('native_battle', {}).get('ready') is False:
        message += '新版原生战斗宿主仍待适配，战斗入口保持阻塞；登录、活动与卡池数据可独立更新。'
    return message


def native_battle_status(assembly_sha, data_root):
    """Native code compatibility is a capability, not a login/data-install gate.

    Every native battle still validates its audited host before BattleEnter.
    A changed game DLL must not strand compatible read-only and shop data.
    """
    try:
        from battle_engine.compatibility import validate_client_compatibility
        result = validate_client_compatibility(assembly_sha, data_root=Path(data_root))
        if not isinstance(result, dict) or type(result.get('ready')) is not bool:
            raise ValueError('Native compatibility status missing')
        return dict(result)
    except Exception as exc:
        return dict(ready=False, status='review_required', failure_type=type(exc).__name__,
                    reason='当前客户端的原生战斗宿主尚未通过源码审计、重建与离线回归；战斗前校验会阻止进场。')


def scan(tables, *, progress=lambda *args: None, paths=None, official=None):
    from battle_engine.tables import DesignTables
    from game_catalog import NameCatalog
    options = paths or settings()
    ident = secrets.token_hex(8)
    base = runtime.STORE / 'candidates' / ident
    base.mkdir(parents=True)
    report = dict(schema=1, id=ident, created_at=datetime.now().astimezone().isoformat(),
                  status='scanning', ready=False, blockers=[], notices=[], changes=[],
                  mutation_requests_sent=0, game_requests_sent=0, automatic_native_upgrade=False)
    try:
        report['installed_versions'] = installed_versions(options)
        report['versions'] = dict(report['installed_versions'])
        if official is None:
            import requests
            from get_catalog import get_maintenance_status
            # This public query has no account or mutations. Retry transient
            # network failures here only; never retry LoginUser or gameplay.
            for attempt in range(3):
                progress(attempt, 3, '查询官方客户端与资源版本', 'running')
                report['game_requests_sent'] += 1
                try:
                    market = get_maintenance_status(**report['installed_versions']).market_info
                    official = dict(app_version=market.version, bundle_version=market.bundle_version)
                    break
                except Exception as exc:
                    if (attempt < 2 and isinstance(exc, (requests.Timeout, requests.ConnectionError))
                            and not isinstance(exc, requests.exceptions.SSLError)):
                        continue
                    report['official_check'] = dict(status='failed', failure_type=type(exc).__name__)
                    official = {}
                    break
        report['official_versions'] = dict(official)
        report['blockers'].extend(version_blockers(report['installed_versions'], official))
        if 'official_check' not in report:
            report['official_check'] = dict(status='confirmed' if not version_blockers(report['installed_versions'], official) else 'review_required')
        source = base / 'source.private.json'
        progress(0, 1, '读取已安装客户端元数据', 'running')
        powershell = shutil.which('pwsh')
        if not powershell:
            raise ValueError('需要 PowerShell 7 才能离线读取客户端元数据。')
        command = [powershell, '-NoProfile', '-File', str(ROOT/'tools/extract_content_source.ps1'),
                   '-Assembly', str(options['assembly']), '-Output', str(source), '-Dnlib', str(options['dnlib'])]
        completed = subprocess.run(command, capture_output=True, timeout=300)
        if completed.returncode:
            (base / 'extraction-error.private.log').write_bytes(completed.stdout + completed.stderr)
            raise ValueError('客户端元数据提取失败，请查看候选目录中的私有日志。')
        metadata = json.loads(source.read_text('utf-8-sig'))
        sha = metadata['assembly_sha256']
        report['assembly_sha256'] = sha
        design = decode_descriptors(metadata['descriptors'], 'Proto.Design.')
        protocol = decode_descriptors(metadata['descriptors'], 'Proto.Net.')
        (base / 'current-design-protocol.pb').write_bytes(design.SerializeToString())
        (base / 'current-client-protocol.pb').write_bytes(protocol.SerializeToString())
        report['extraction'] = extract_databases(metadata, design, options['local_data'], base/'design-db', progress)
        # Static cipher material is not needed by a prepared bundle.
        source.unlink()
        if runtime.digest(options['assembly']) != sha:
            raise ValueError('扫描期间客户端程序集发生变化，请更新完成后重试。')
        before = descriptor_pb2.FileDescriptorSet.FromString((runtime.data_root()/'current-design-protocol.pb').read_bytes())
        full_design = descriptor_diff(before, design, design=True)
        referenced = _referenced_design_tables()
        issues, unused_issues = [], []
        for issue in full_design['issues']:
            name, change = issue.split(': ', 1)
            message = name if change == '消息移除' else name.rsplit('.', 1)[0]
            (issues if message.rsplit('.', 1)[-1] in referenced else unused_issues).append(issue)
        report['design_schema'] = dict(
            compatible=not issues, issue_count=len(issues), issues=issues[:100],
            unused_issue_count=len(unused_issues), unused_issues=unused_issues[:100],
            new_messages=full_design['new_messages'])
        if unused_issues:
            report['notices'].append('未引用设计表存在字段变更，不影响当前功能。')
        import protos_pb2
        local = descriptor_pb2.FileDescriptorSet()
        local.file.add().ParseFromString(protos_pb2.DESCRIPTOR.serialized_pb)
        # Legacy imports outside the current-source schema are not used to claim compatibility.
        original = descriptor_pb2.FileDescriptorSet.FromString((runtime.data_root()/'current-client-protocol.pb').read_bytes())
        current_names = {m.name for f in original.file for m in f.message_type}
        retained = [m for m in local.file[0].message_type if m.name in current_names]
        del local.file[0].message_type[:]
        local.file[0].message_type.extend(retained)
        report['protocol'] = descriptor_diff(local, protocol)
        # The runtime intentionally imports a subset. Only compare full snapshots
        # when labelling messages as newly introduced by an update.
        report['protocol']['new_messages'] = descriptor_diff(original, protocol)['new_messages']
        for key, label in (('protocol', '接口协议'), ('design_schema', '设计表字段')):
            if not report[key]['compatible']:
                report['blockers'].append(label + '存在不兼容变更，请先完成适配。')
        candidate = DesignTables(base/'design-db', base/'current-design-protocol.pb')
        catalog = NameCatalog(candidate)
        derived = derived_data(candidate, report['versions']['app_version'], sha)
        write_json(base/'client_data.json', derived)
        report['changes'] = table_changes(tables, candidate, catalog)
        report['configured_content'] = {r['table']: r['after'] for r in report['changes']}
        report['capabilities'] = [
            '沿用现有规则的活动剧情、任务、奖励、商店自动读取新配置',
            '转盘／拼图／普通宾果按新费用、奖池和规则读取',
            '新卡池商品、免费次数、概率与新服装目录重新生成',
            '普通／困难活动挑战和日常使用新日程；旧暂停计划不替换活动绑定']
        report['notices'].append('设计表含预载、未开放和历史内容；实际活动、卡池和免费次数仍以服务器当前日程与账号状态为准。')
        report['notices'].append('数据启用与原生战斗兼容分别校验；新玩法与新请求顺序仍需代码适配，战斗宿主未通过校验时不会进场。')
        progress(0, 1, '生成新版图标、立绘与角色筛选目录', 'running')
        report['assets'] = export_assets(base, candidate, options, report['versions']['app_version'])
        progress(0, 1, '提取新版地图场景与日常交互对象', 'running')
        report['field_scenes'] = export_scene_data(base, candidate, options, sha)
        report['notices'].extend(report['field_scenes'].get('notices', []))
        report['native_battle'] = native_battle_status(sha, base)
        if installed_versions(options) != report['installed_versions']:
            raise ValueError('扫描期间本机客户端或资源版本发生变化，请重新扫描。')
        files = {str(p.relative_to(base)).replace('\\', '/'): runtime.digest(p)
                 for p in base.rglob('*') if p.is_file() and p.suffix in ('.db', '.pb', '.json', '.webp')}
        # Do not include transient private extraction diagnostics in activation input.
        files = {k: v for k, v in files.items() if not k.endswith('.private.json')}
        manifest = dict(schema=1, id=ident, assembly_sha256=sha, files=files, **report['versions'])
        write_json(base/'bundle.json', manifest)
        report['manifest_sha256'] = runtime.digest(base/'bundle.json')
        report['ready'] = not report['blockers']
        changed = any(r['added'] or r['changed'] or r['removed'] for r in report['changes'])
        report['status'] = 'ready' if report['ready'] and changed else 'current' if report['ready'] else 'review_required'
        report['validation'] = scan_validation(report)
    except Exception as exc:
        report.update(status='failed', ready=False, error=str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
        report['blockers'].append(report['error'])
    finally:
        # Never retain cipher seeds, even when schema/database extraction fails.
        (base/'source.private.json').unlink(missing_ok=True)
        write_json(base/'report.json', report)
        write_json(runtime.STORE/'latest.json', dict(candidate=ident))
    return report


def export_assets(base, tables, options, version):
    sys.path.insert(0, str(ROOT/'tools'))
    from export_growth_catalog import growth_catalog
    from extract_ui_icons import export_icons
    from extract_ui_artwork import export_artwork
    output = base/'game-icons'
    output.mkdir()
    write_json(output/'growth-catalog.json', growth_catalog(tables))
    catalog = options['local_data']/'com.unity.addressables/catalog_alpha.json'
    if not catalog.is_file():
        catalog = options['assembly'].parent.parent/'StreamingAssets/aa/catalog.json'
    result = dict(icons=False, artwork=False, notices=[])
    if not catalog.is_file():
        result['notices'].append('本地图片目录尚未下载，保留名称并使用默认图标。')
        return result
    installed = options['assembly'].parent.parent
    catalog_sha = runtime.digest(catalog)
    previous_assets = (runtime.active_bundle() or {}).get('base', ROOT/'backend/static')/'game-icons'
    for filename, exporter, key in (('manifest.json', export_icons, 'icons'),
                                    ('artwork-manifest.json', export_artwork, 'artwork')):
        try:
            # Equal catalog AND equal design references can reuse immutable hashed images.
            from extract_ui_icons import icon_references
            from extract_ui_artwork import artwork_references
            refs = icon_references(tables) if key == 'icons' else artwork_references(tables)
            prior = previous_assets/filename
            old = json.loads(prior.read_text('utf-8')) if prior.is_file() else {}
            same_refs = all(k in old.get('entries', {}) and (old['entries'][k] == v if isinstance(v, str)
                            else old['entries'][k] in v) for k, v in refs.items())
            if old.get('catalog_sha256') == catalog_sha and same_refs:
                shutil.copy2(prior, output/filename)
                for sprite in old['sprites'].values():
                    image = previous_assets/sprite['file']
                    if not image.is_file():
                        image = ROOT/'backend/static/game-icons'/sprite['file']
                    if image.is_file():
                        shutil.copy2(image, output/image.name)
                result[key] = True
            else:
                extra = dict(client_version=version) if key == 'icons' else {}
                report = exporter(installed, catalog, output, tables=tables, **extra)
                result[key] = bool(report.get('published_entries'))
        except Exception as exc:
            result['notices'].append(('图标' if key == 'icons' else '立绘') + '提取未完成：' + type(exc).__name__ + '，名称和业务功能仍可使用。')
    return result


def export_scene_data(base, tables, options, assembly_sha):
    """Pin authored map objects to the same immutable candidate as designs."""
    sys.path.insert(0, str(ROOT/'tools'))
    from export_field_scenes import export
    catalog = options['local_data']/'com.unity.addressables/catalog_alpha.json'
    installed = options['assembly'].parent.parent
    if not catalog.is_file():
        catalog = installed/'StreamingAssets/aa/catalog.json'
    output = base/'field_scenes.json'
    try:
        result = export(installed, catalog, output, tables=tables, assembly_sha=assembly_sha)
        return dict(result, ready=bool(result['maps']), notices=[] if not result['missing'] else
                    ['部分本机地图资源未下载；缺少已核实场景的地图操作保持阻塞。'])
    except Exception as exc:
        output.unlink(missing_ok=True)
        return dict(ready=False, failure_type=type(exc).__name__,
                    notices=['地图交互索引提取未完成，相关地图操作仍需单独校验；登录、活动和卡池数据可更新。'])


def validate_activation(ident):
    base, manifest = runtime.verify_bundle(ident)
    report = json.loads((base/'report.json').read_text('utf-8'))
    if report.get('ready') is not True or runtime.digest(base/'bundle.json') != report.get('manifest_sha256'):
        raise ValueError('该候选尚未通过兼容校验，请先完成待适配项。')
    options = settings()
    if runtime.digest(options['assembly']) != manifest['assembly_sha256']:
        raise ValueError('客户端在扫描后已变化，需要重新扫描。')
    if installed_versions(options) != {k: manifest[k] for k in ('app_version', 'bundle_version')}:
        raise ValueError('本机版本在扫描后发生变化，需要重新扫描。')
    source = options['local_data']/'Data/t'
    extracted = report.get('extraction', {})
    if (runtime.digest(source/'.gamedata_filelist') != extracted.get('filelist_sha256') or
        not extracted.get('source_files') or
        any(runtime.digest(source/name) != sha for name,sha in extracted['source_files'].items())):
        raise ValueError('本机活动配置在扫描后发生变化，需要重新扫描。')
    return base, manifest


def activate(ident):
    base, manifest = validate_activation(ident)
    previous = runtime.read_pointer()
    if (previous or {}).get('candidate') == ident:
        return dict(candidate=ident, restart_required=runtime.restart_required(), validation='此候选已经选中。')
    write_json(runtime.POINTER, dict(candidate=ident, manifest_sha256=runtime.digest(base/'bundle.json'), previous=previous))
    return dict(candidate=ident, restart_required=True, mutation_requests_sent=0,
                native_battle=native_battle_status(manifest['assembly_sha256'], base),
                validation='已原子切换本地数据指针；请重启服务加载，旧数据和原操作记录已保留。原生战斗另行校验。')


def rollback():
    current = runtime.read_pointer()
    if current is None:
        raise ValueError('当前尚未启用任何候选数据。')
    if not runtime.POINTER.is_file():
        raise ValueError('当前使用随包初始数据基线，没有更早版本可回滚。')
    previous = current.get('previous')
    if previous and previous.get('candidate'):
        runtime.verify_bundle(previous['candidate'], previous.get('manifest_sha256'))
    write_json(runtime.POINTER, dict(previous or {}, previous={k: v for k, v in current.items() if k != 'previous'}))
    needed = runtime.restart_required()
    return dict(restart_required=needed, mutation_requests_sent=0,
                validation='已恢复上一份数据指针；请重启服务加载。' if needed else '已撤销待加载的数据切换，当前运行数据无需重启。')


def status():
    latest = runtime.STORE/'latest.json'
    report = None
    if latest.is_file():
        ident = json.loads(latest.read_text('utf-8')).get('candidate', '')
        if isinstance(ident, str) and runtime.IDENT.fullmatch(ident):
            path = runtime.STORE/'candidates'/ident/'report.json'
            if path.is_file():
                report = json.loads(path.read_text('utf-8'))
                report.pop('extraction', None)  # Private filesystem facts are unnecessary in the UI.
    from content_update import public_status
    pointer=runtime.read_pointer()
    return dict(latest=report, active=(pointer or {}).get('candidate'),
                restart_required=runtime.restart_required(), can_rollback=runtime.POINTER.is_file() and pointer is not None,
                deployment=public_status())
