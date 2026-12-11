"""Audit every current project message against independent client descriptors."""
import json
import sys
from pathlib import Path
from google.protobuf import descriptor_pb2 as pb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import protos_pb2


def audit():
    source = pb.FileDescriptorSet.FromString((ROOT / 'local-validation/2026-11-15/all-interfaces/current-client-protocol.pb').read_bytes())
    current = {m.name: m for f in source.file for m in f.message_type}
    local = pb.FileDescriptorProto.FromString(protos_pb2.DESCRIPTOR.serialized_pb)
    mismatches = []
    legacy = []
    checked = []

    def signature(message):
        return [(f.number, f.type, f.label, f.type_name.lower(), f.proto3_optional,
                 f.oneof_index if f.HasField('oneof_index') else None) for f in message.field]

    def compare(actual, expected, name):
        if signature(actual) != signature(expected):
            mismatches.append(name + ': fields')
        if [n.name for n in actual.nested_type] != [n.name for n in expected.nested_type]:
            mismatches.append(name + ': nested types')
        for nested, target in zip(actual.nested_type, expected.nested_type):
            compare(nested, target, name + '.' + nested.name)
        if [[(v.name, v.number) for v in e.value] for e in actual.enum_type] != [
                [(v.name, v.number) for v in e.value] for e in expected.enum_type]:
            mismatches.append(name + ': enums')

    for message in local.message_type:
        if message.name not in current:
            legacy.append(message.name)
            continue
        checked.append(message.name)
        compare(message, current[message.name], message.name)
    report = {'current_messages_checked': len(checked), 'legacy_excluded': legacy,
              'wire_mismatches': mismatches, 'checked_types': checked,
              'note': 'Project field aliases intentionally preserved; field names are not wire identifiers.'}
    path = ROOT / 'local-validation/2026-11-15/client-audit/schema-audit.json'
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k != 'checked_types'}, ensure_ascii=False))
    return not mismatches


if __name__ == '__main__':
    raise SystemExit(0 if audit() else 1)
