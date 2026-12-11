"""Pin the source-statistics presentation bridge before entering a battle."""
import hashlib

CONTRACT = 'original_EC1_isolated_CB7_confirmed_1287_v1'
FILES = {
    'runtime_sha256': 'native_source_statistics.cs',
    'build_sha256': 'native_source_statistics.ps1',
    'projection_sha256': 'native_display_projection.cs',
}


def validate_source_statistics(root, audit):
    value = audit.get('source_statistics')
    if (not isinstance(value, dict) or value.get('schema') != 1
            or value.get('contract') != CONTRACT
            or value.get('observer') != '0x060007FC'
            or value.get('source_receiver') != '0x06000EC1 unchanged'
            or value.get('source_import') != '0x06001287 unchanged'):
        raise ValueError('Original source statistics bridge is absent or changed')
    for field, name in FILES.items():
        wanted = value.get(field)
        if (not isinstance(wanted, str) or len(wanted) != 64
                or hashlib.sha256((root / 'tools' / name).read_bytes()).hexdigest() != wanted):
            raise ValueError('Original source statistics helper changed: ' + name)
    return value
