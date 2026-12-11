"""Allowlisted release, never a ZIP of the developer working directory."""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import re
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
JSON_FILES={'archived_routes.json','captured_routes.json','client_data.json','event_routes.json',
    'field_scenes.json','gacha_mapping.json','relationship_routes.json','routine_routes.json',
    'startup_routes.json','todo_routes.json','fish_routes.json'}
ROOT_FILES={'requirements-webui.txt','install-webui.ps1','start-webui.ps1','start-webui.cmd',
    'stop-webui.cmd','restart-webui.ps1','restart-webui.cmd'}
CONTENT_FILES={'client_data.json','current-client-protocol.pb','current-design-protocol.pb',
    'field_scenes.json','design-db/index.json','game-icons/manifest.json',
    'game-icons/artwork-manifest.json','game-icons/growth-catalog.json'}
CONTENT_PATH=re.compile(r'(?:design-db/[A-Fa-f0-9]{40}\.db|game-icons/[a-f0-9]{24}\.webp)')


def encode_json(value):
    return (json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode('utf-8')


def public_json(value):
    """Fail closed on personal data or machine paths in prepared static JSON."""
    if isinstance(value,dict):
        for key,item in value.items():
            if re.fullmatch(r'(?:access_token|refresh_token|id_token|session_cookie|user_key|owner_index|password|email)',key,re.I):
                raise ValueError('Personal field in prepared content')
            public_json(key)
            public_json(item)
    elif isinstance(value,list):
        for item in value:public_json(item)
    elif isinstance(value,str) and re.search(r'(?:^[A-Za-z]:[\\/]|file://|^\\\\|[/\\]Users[/\\]|local-validation[/\\]|\.private\.)',value,re.I):
        raise ValueError('Machine-specific data in prepared content')


def content_files(root):
    """Repackage only hash-verified static data, never reports or evidence."""
    from runtime_content import verify_bundle
    local=Path(root)/'local-validation/content-adapter'
    bundled=Path(root)/'data/content'
    pointer_path=local/'active.private.json'
    if not pointer_path.is_file():pointer_path=bundled/'active.json'
    if not pointer_path.is_file():
        raise ValueError('Missing verified game-data baseline')
    pointer=json.loads(pointer_path.read_text('utf-8'))
    ident=pointer.get('candidate')
    expected=pointer.get('manifest_sha256')
    if not isinstance(expected,str) or re.fullmatch(r'[a-f0-9]{64}',expected) is None:
        raise ValueError('Missing baseline checksum')
    base,manifest=verify_bundle(ident,expected,store=local,bundled_store=bundled)
    # Locally extracted candidates must have passed the existing compatibility
    # checks. A bundled baseline already passed this check at its first build.
    if base.parent == (local/'candidates').resolve():
        report=json.loads((base/'report.json').read_text('utf-8'))
        if report.get('ready') is not True or report.get('blockers') or report.get('manifest_sha256') != expected:
            raise ValueError('Game-data baseline is not qualified')
    versions={key:manifest[key] for key in ('app_version','bundle_version','assembly_sha256')}
    if (not isinstance(versions['app_version'],str) or re.fullmatch(r'\d+(?:\.\d+){1,3}',versions['app_version']) is None
        or not isinstance(versions['bundle_version'],str) or re.fullmatch(r'\d{8,20}',versions['bundle_version']) is None
        or not isinstance(versions['assembly_sha256'],str) or re.fullmatch(r'[a-f0-9]{64}',versions['assembly_sha256']) is None):
        raise ValueError('Invalid game-data baseline version')
    source=manifest['files']
    if not CONTENT_FILES <= source.keys():
        raise ValueError('Incomplete game-data baseline')
    payload={}
    for name in sorted(source):
        if name not in CONTENT_FILES and CONTENT_PATH.fullmatch(name) is None:continue
        data=(base/name).read_bytes()
        if hashlib.sha256(data).hexdigest() != source[name]:
            raise ValueError('Game-data baseline changed during build')
        if name.endswith('.json'):
            value=json.loads(data)
            if name=='design-db/index.json':
                value=[dict(database=Path(record['database']).name,package=record['package'],tables=record['tables']) for record in value]
                if not value or any(CONTENT_PATH.fullmatch('design-db/'+record['database']) is None
                    or 'design-db/'+record['database'] not in source for record in value):
                    raise ValueError('Missing baseline design database')
            public_json(value)
            data=encode_json(value)
        payload[name]=data
    for record in json.loads(payload['design-db/index.json']):
        if 'design-db/'+record['database'] not in payload:
            raise ValueError('Missing packaged design database')
    for name in ('game-icons/manifest.json','game-icons/artwork-manifest.json'):
        value=json.loads(payload[name])
        for sprite in value['sprites'].values():
            if 'game-icons/'+sprite['file'] not in payload:
                raise ValueError('Missing packaged game artwork')
    prepared=dict(schema=1,id=ident,**versions,
                  files={name:hashlib.sha256(data).hexdigest() for name,data in payload.items()})
    payload['bundle.json']=encode_json(prepared)
    prefix=f'data/content/candidates/{ident}/'
    result={prefix+name:data for name,data in payload.items()}
    result['data/content/active.json']=encode_json(dict(candidate=ident,
        manifest_sha256=hashlib.sha256(payload['bundle.json']).hexdigest()))
    return result


def files(root=ROOT):
    root=Path(root);backend=root/'backend'
    # Parse all local import nodes, including function-local and fallback
    # imports. Private login_module is intentionally absent; api_client uses
    # the prepared, credential-free login_transport fallback in releases.
    pending=['webui'];seen=set();result={}
    while pending:
        module=pending.pop()
        if module in seen or module in ('login_module','config'):continue
        seen.add(module)
        path=backend.joinpath(*module.split('.')).with_suffix('.py')
        if not path.is_file():
            path=backend.joinpath(*module.split('.'))/'__init__.py'
        if not path.is_file():continue
        source=path.read_text('utf-8-sig');tree=ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node,ast.Assign) and isinstance(node.value,ast.Constant) and isinstance(node.value.value,str):
                for target in node.targets:
                    if isinstance(target,ast.Name) and re.fullmatch(r'(?:DYNAMIC_)?(?:CACHED_ACCESS_TOKEN|ACCESS_TOKEN|USER_KEY|SESSION_COOKIE)',target.id,re.I) and node.value.value:
                        raise ValueError('Private literal in runtime source')
            if isinstance(node,ast.Import):pending.extend(alias.name for alias in node.names)
            if isinstance(node,ast.ImportFrom) and node.module:pending.append(node.module)
        result[path.relative_to(root).as_posix()]=path.read_bytes()
    for path in (backend/'battle_engine').glob('*.py'):
        # Some adapters are loaded dynamically by mechanism name.
        result[path.relative_to(root).as_posix()]=path.read_bytes()
    result['backend/config.py']=(backend/'config.example.py').read_bytes()
    result['backend/config.example.py']=(backend/'config.example.py').read_bytes()
    result['backend/protos.proto']=(backend/'protos.proto').read_bytes()
    sys.path.insert(0,str(backend))
    from neon_auth import load_protocol
    protocol=load_protocol(backend/'login_protocol.private.json')
    # Re-serialize an exact five-field schema. No source/capture is copied.
    result['backend/login_protocol.private.json']=json.dumps(protocol,indent=2).encode()
    for name in JSON_FILES:result['backend/'+name]=(backend/name).read_bytes()
    for folder in ('templates','static'):
        for path in (backend/folder).rglob('*'):
            if path.is_file() and 'game-icons' not in path.relative_to(backend/folder).parts and path.suffix in ('.html','.js','.css','.svg'):
                result[path.relative_to(root).as_posix()]=path.read_bytes()
    for name in ROOT_FILES:result[name]=(root/name).read_bytes()
    result['docs/web-login.md']=(root/'docs/web-login.md').read_bytes()
    result.update(content_files(root))
    result['README.md']=b'# BD2-PyFlow WebUI\n\n'+ 'Windows：双击 start-webui.cmd 自动安装依赖，再访问 http://localhost:8772/login。完整说明见 docs/web-login.md。\n\n本包包含已校验的游戏设计库、协议、地图数据、图标和立绘，首次启动自动加载 data/content 中的基线，无需复制维护者的 local-validation 或安装游戏来准备这份基线。官方版本变化时仍需更新匹配数据。\n\n账号、会话、操作证据、完整客户端资源和原生战斗程序集不随包分发。原生战斗与后续本机数据提取仍需对应客户端、工具及经审计宿主。\n'.encode()
    tool_names=('extract_content_source.ps1','extract_ui_icons.py','extract_ui_artwork.py',
                'export_growth_catalog.py','export_field_scenes.py','requirements-icons.txt',
                'apply_content_update.py')
    for name in tool_names:
        path=root/'tools'/name
        result['tools/'+name]=path.read_bytes()
    forbidden=('captures/','local-validation/','.venv/','/session_cache','/login_module.py','/tests/','.dpapi')
    if any(any(word in name for word in forbidden) for name in result):raise ValueError('Private release path')
    return result


def build(output,root=ROOT):
    output=Path(output)
    if output.exists():raise ValueError('Refusing to overwrite an existing release')
    payload=files(root)
    output.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(output,'x',compression=zipfile.ZIP_DEFLATED) as archive:
        for name,data in sorted(payload.items()):archive.writestr('BD2-PyFlow/'+name,data)
    return len(payload)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'dist/BD2-PyFlow-webui.zip')
    args=parser.parse_args()
    try:count=build(args.output)
    except Exception:
        print('发行包构建失败：请检查应用级协议参数、已通过兼容校验的完整游戏数据基线与白名单文件；已有文件不会被覆盖。',file=sys.stderr)
        sys.exit(1)
    print(f'发行包已生成，白名单文件 {count} 个；未包含账号、会话、抓包和本机证据。')
