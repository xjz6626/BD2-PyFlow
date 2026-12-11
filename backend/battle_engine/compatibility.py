"""Report native-battle readiness separately from data/protocol readiness.

A readable assembly, equal protobuf layouts, or a successful data extraction
does not prove that this version's obfuscated native battle entry points match
the audited worker.  This module never promotes a new client on those facts.
"""
from pathlib import Path
import re


SHA256 = re.compile(r'[0-9a-f]{64}')


def validate_client_compatibility(assembly_sha, *, data_root=None):
    """Return an honest local capability report without making game requests.

    The legacy source has executable host validators.  A changed source stays
    unavailable until its own rebuilt workers and regression evidence are
    installed, while its independent non-battle data can still be enabled.
    """
    sha = str(assembly_sha).lower()
    if SHA256.fullmatch(sha) is None:
        raise ValueError('客户端程序集指纹无效。')
    from .native_pve import CLIENT_SHA
    from .native_registry import registered_entry, local_path
    entry = registered_entry(sha)
    if sha != CLIENT_SHA and entry is None:
        return dict(ready=False, status='review_required', assembly_sha256=sha,
                    reason='新版客户端的战斗类型、方法和字段入口需要重新核对并重建原生宿主；活动、卡池数据可独立启用，战斗暂不可用。',
                    game_requests_sent=0)
    try:
        if data_root is not None:
            import json
            data = json.loads((Path(data_root) / 'client_data.json').read_text('utf-8'))
            if data.get('assembly_sha256', '').lower() != sha:
                raise ValueError('设计数据和战斗客户端版本不一致。')
        from .native_pve import validate_host
        from .permanent import validate_field_host
        from .roguelike import validate_roguelike_host
        from .totalwar import validate_totalwar_host
        for check in (validate_host, validate_field_host, validate_roguelike_host, validate_totalwar_host):
            check(local_path(entry['base'])) if entry is not None else check()
    except Exception:
        return dict(ready=False, status='review_required', assembly_sha256=sha,
                    reason='原生战斗宿主未通过已安装客户端、设计数据或审计链校验；未进入战斗。',
                    game_requests_sent=0)
    return dict(ready=True, status='ready', assembly_sha256=sha,
                modes=['event', 'monster_hunt', 'field', 'towers', 'roguelike', 'totalwar'],
                game_requests_sent=0)
