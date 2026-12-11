"""Explicit read-only version/design compatibility check; never installs data."""
from datetime import datetime
import hashlib
import json
from pathlib import Path

from config import APP_VERSION, BUNDLE_VERSION

ROOT = Path(__file__).resolve().parents[1]
from content_adapter import settings as content_settings
ASSEMBLY = content_settings()['assembly']


def _digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            value.update(chunk)
    return value.hexdigest()


def local_versions(tables):
    from assistant_cache import data_version
    from runtime_content import active_bundle
    active = active_bundle()
    manifest = (active['manifest'] if active else
                json.loads((ROOT/'docs/interfaces/client-inventory.json').read_text(encoding='utf-8')))
    files = sorted({p for values in tables.databases.values() for p in values})
    return dict(app_version=APP_VERSION, bundle_version=BUNDLE_VERSION,
                data_version=data_version(tables), protocol_sha256=_digest(ROOT/'backend/protos.proto'),
                source_assembly_sha256=manifest['assembly_sha256'].lower(),
                installed_assembly_sha256=_digest(ASSEMBLY) if ASSEMBLY.is_file() else None,
                design_files=[dict(name=p.name, bytes=p.stat().st_size,
                    modified_at=datetime.fromtimestamp(p.stat().st_mtime).astimezone().isoformat()) for p in files])


def assess(local, remote):
    notices = []
    market = remote.market_info
    server = dict(app_version=market.version, bundle_version=market.bundle_version,
                  connect_type=remote.connect_type)
    if not market.version or not market.bundle_version:
        notices.append(dict(level='error', code='missing_version', message='官方响应缺少客户端或资源版本，无法确认兼容性。'))
    for key, label in (('app_version', '客户端'), ('bundle_version', '资源')):
        if server[key] and server[key] != local[key]:
            notices.append(dict(level='warning', code=key+'_changed',
                message=f'{label}版本不同：本地 {local[key]}，官方 {server[key]}。先更新客户端并重新提取设计表、核对协议与战斗宿主，再执行消费或战斗。'))
    installed = local.get('installed_assembly_sha256')
    if installed is None:
        notices.append(dict(level='warning', code='assembly_missing', message='未找到已安装游戏程序集，无法校验源码与当前游戏是否一致。'))
    elif installed.lower() != local['source_assembly_sha256'].lower():
        notices.append(dict(level='warning', code='assembly_changed', message='已安装游戏程序集已变化；接口、设计表与原生引擎需要重新审计和回归。'))
    return dict(local=local, official=server, compatible=not notices,
                status='current' if not notices else 'review_required', notices=notices,
                guidance=['客户端完成更新后，在“快速对接新活动”扫描并准备候选数据。',
                          '先比对旧协议字段与消息 API，再运行协议、离线工作流和原生引擎回归。',
                          '保留旧版本账本；待原操作核对完成后再切换数据版本。'],
                automatic_install=False, mutation_requests_sent=0,
                checked_at=datetime.now().astimezone().isoformat())


def check_updates(tables):
    from get_catalog import get_maintenance_status
    return assess(local_versions(tables), get_maintenance_status())
