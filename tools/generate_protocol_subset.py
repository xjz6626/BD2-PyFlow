import copy
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from google.protobuf import descriptor_pb2, descriptor_pool

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / 'local-validation/2026-11-15/all-interfaces'
parser = argparse.ArgumentParser(description='Generate candidate client protocol dependency closure without installing it')
parser.add_argument('--output-dir', type=Path, default=REPO / 'local-validation/2026-11-15/client-audit/generated')
parser.add_argument('--descriptor-set', type=Path, default=OUT / 'current-client-protocol.pb',
                    help='Newly extracted candidate descriptors; never silently substitute old inputs')
args = parser.parse_args()
CANDIDATE = args.output_dir
CANDIDATE.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(REPO / 'backend'))
import protos_pb2 as old_pb
old = descriptor_pb2.FileDescriptorProto.FromString(old_pb.DESCRIPTOR.serialized_pb)
current = descriptor_pb2.FileDescriptorSet.FromString(args.descriptor_set.read_bytes())
types = {}
for file in current.file:
    for descriptor in file.message_type:
        types['.proto.net.' + descriptor.name] = ('message', descriptor)
    for descriptor in file.enum_type:
        types['.proto.net.' + descriptor.name] = ('enum', descriptor)

roots = {'.proto.net.' + descriptor.name for descriptor in old.message_type if '.proto.net.' + descriptor.name in types}
roots.update('.proto.net.' + descriptor.name for descriptor in old.enum_type if '.proto.net.' + descriptor.name in types)
extras = ['EventMissionInfoRequest', 'CafeteriaInfoRequest', 'CafeteriaInfoResponse', 'DispatchInfoRequest', 'DispatchInfoResponse', 'HuntDispatchInfoRequest', 'HuntDispatchInfoResponse', 'MissionInfoRequest', 'MissionInfoResponse', 'ItemInfoRequest', 'ItemInfoResponse', 'CharInfoRequest', 'CharInfoResponse']
extras += [name + suffix for name in ['EquipInfo', 'CostumeInfo', 'EquipLock', 'ItemLock', 'EquipBreak', 'EquipUpgrade'] for suffix in ['Request', 'Response']]
startup = json.loads((REPO / 'backend/startup_routes.json').read_text(encoding='utf-8'))
extras += [route[key] for route in startup['routes'] for key in ('request', 'response')]
extras += ['LoginUserResponse', 'JoinUserResponse', 'Notify']
captured_path = REPO / 'backend/captured_routes.json'
if captured_path.exists():
    captured = json.loads(captured_path.read_text(encoding='utf-8'))
    extras += [route[key] for route in captured['routes'] for key in ('request', 'response')]
source_path = REPO / 'backend/relationship_routes.json'
if source_path.exists():
    source_routes = json.loads(source_path.read_text(encoding='utf-8'))
    extras += [route[key] for route in source_routes['routes'] for key in ('request', 'response')]
roots.update('.proto.net.' + name for name in extras)
event_path = REPO / 'backend/event_routes.json'
if event_path.exists():
    event_routes = json.loads(event_path.read_text(encoding='utf-8'))
    roots.update('.proto.net.' + route[key] for route in event_routes['routes'] for key in ('request', 'response'))
archive_path = REPO / 'backend/archived_routes.json'
if archive_path.exists():
    archives = json.loads(archive_path.read_text(encoding='utf-8'))
    roots.update('.proto.net.' + route[key] for route in archives['routes'] for key in ('request','response'))
roots.update('.proto.net.' + name for name in ['MaintenanceInfoRequest', 'MaintenanceInfoResponse', 'ServerInfoRequest', 'ServerInfoResponse'])
routine_path = REPO / 'backend/routine_routes.json'
if routine_path.exists():
    routine = json.loads(routine_path.read_text(encoding='utf-8'))
    roots.update('.proto.net.' + route[key] for route in routine['routes'] for key in ('request', 'response'))
todo_path = REPO / 'backend/todo_routes.json'
if todo_path.exists():
    todo = json.loads(todo_path.read_text(encoding='utf-8'))
    roots.update('.proto.net.' + route[key] for route in todo['routes'] for key in ('request', 'response'))
fish_path = REPO / 'backend/fish_routes.json'
if fish_path.exists():
    fish = json.loads(fish_path.read_text(encoding='utf-8'))
    roots.update('.proto.net.' + name for route in fish['routes'] for name in (route['request'], route['response']))
selected = set()
pending = list(roots)


def root_type(name):
    parts = name.removeprefix('.proto.net.').split('.')
    return '.proto.net.' + parts[0]


def dependencies(descriptor):
    for field in descriptor.field:
        if field.type_name:
            yield root_type(field.type_name)
    for nested in descriptor.nested_type:
        yield from dependencies(nested)


while pending:
    name = pending.pop()
    if name in selected:
        continue
    if name not in types:
        raise RuntimeError('Missing current client type: ' + name)
    selected.add(name)
    kind, descriptor = types[name]
    if kind == 'message':
        pending.extend(dependencies(descriptor))

merged = descriptor_pb2.FileDescriptorProto(name='protos.proto', package='Proto.Net', syntax='proto3')
aliases = {
    ('PlatformLoginResponse', 1): 'user_db_info',
    ('GachaScheduleDBInfo', 1): 'id',
    ('GachaScheduleDBInfo', 2): 'start_date',
    ('GachaScheduleDBInfo', 3): 'end_date',
    ('EventMissionInfoResponse', 1): 'event_mission_info',
    ('ItemDBInfo', 1): 'item_unique_id',
    ('ItemDBInfo', 2): 'item_id',
    ('ItemDBInfo', 4): 'item_count',
    ('RewardDBInfo', 1): 'reward_id',
    ('RewardDBInfo', 2): 'reward_type',
    ('RewardDBInfo', 3): 'reward_count',
}
applied_aliases = []


def rewrite_message(descriptor):
    for field in descriptor.field:
        if field.type_name:
            field.type_name = field.type_name.replace('.proto.net.', '.Proto.Net.')
        if (descriptor.name, field.number) in aliases:
            original = field.name
            field.name = aliases[(descriptor.name, field.number)]
            field.ClearField('json_name')
            if field.name != original:
                applied_aliases.append({'message': descriptor.name, 'field_number': field.number, 'client_name': original, 'project_name': field.name})
    for nested in descriptor.nested_type:
        rewrite_message(nested)


for name in sorted(selected):
    kind, descriptor = types[name]
    if kind == 'message':
        added = merged.message_type.add()
        added.CopyFrom(descriptor)
        rewrite_message(added)
    else:
        merged.enum_type.add().CopyFrom(descriptor)

# Retain unused legacy declarations so existing imports keep working. They are
# explicitly excluded from current-client compatibility claims.
legacy = []
for descriptor in old.message_type:
    if '.proto.net.' + descriptor.name not in types:
        merged.message_type.add().CopyFrom(descriptor)
        legacy.append(descriptor.name)

pool = descriptor_pool.DescriptorPool()
pool.Add(merged)
scalar_types = {1: 'double', 2: 'float', 3: 'int64', 4: 'uint64', 5: 'int32', 6: 'fixed64', 7: 'fixed32', 8: 'bool', 9: 'string', 12: 'bytes', 13: 'uint32', 15: 'sfixed32', 16: 'sfixed64', 17: 'sint32', 18: 'sint64'}


def render_enum(enum, indent=''):
    lines = [indent + 'enum ' + enum.name + ' {']
    if enum.options.allow_alias:
        lines.append(indent + '  option allow_alias = true;')
    for value in enum.value:
        lines.append(indent + f'  {value.name} = {value.number};')
    lines.append(indent + '}')
    return lines


def render_message(message, indent=''):
    lines = [indent + 'message ' + message.name + ' {']
    map_entries = {nested.name: nested for nested in message.nested_type if nested.options.map_entry}
    for enum in message.enum_type:
        lines.extend(render_enum(enum, indent + '  '))
    for nested in message.nested_type:
        if not nested.options.map_entry:
            lines.extend(render_message(nested, indent + '  '))

    def render_field(field, oneof=False):
        type_name = field.type_name or scalar_types[field.type]
        entry = map_entries.get(type_name.rsplit('.', 1)[-1]) if field.type == field.TYPE_MESSAGE else None
        if entry:
            key, value = entry.field
            type_name = f'map<{key.type_name or scalar_types[key.type]}, {value.type_name or scalar_types[value.type]}>'
            label = ''
        else:
            label = 'repeated ' if field.label == field.LABEL_REPEATED else 'optional ' if field.proto3_optional else ''
        options = ''
        if field.options.HasField('packed'):
            options = ' [packed = ' + str(field.options.packed).lower() + ']'
        return f'{label}{type_name} {field.name} = {field.number}{options};'

    grouped = {}
    for field in message.field:
        if field.HasField('oneof_index') and not field.proto3_optional:
            grouped.setdefault(field.oneof_index, []).append(field)
        else:
            alias = next((a for a in applied_aliases if a['message'] == message.name and a['field_number'] == field.number), None)
            if alias:
                lines.append(indent + '  // Client field: ' + alias['client_name'] + '; wire number retained.')
            lines.append(indent + '  ' + render_field(field))
    for index, fields in grouped.items():
        lines.append(indent + '  oneof ' + message.oneof_decl[index].name + ' {')
        lines.extend(indent + '    ' + render_field(field, True) for field in fields)
        lines.append(indent + '  }')
    lines.append(indent + '}')
    return lines


import hashlib
lines = ['syntax = "proto3";', '', 'package Proto.Net;', '',
         '// Candidate dependency closure from explicitly selected extracted client descriptors.',
         '// Descriptor SHA-256: ' + hashlib.sha256(args.descriptor_set.read_bytes()).hexdigest(),
         '// Selected current messages and their dependencies; explicit aliases retain project APIs.', '']
for enum in merged.enum_type:
    lines.extend(render_enum(enum) + [''])
for descriptor in merged.message_type:
    if descriptor.name in legacy:
        lines.append('// Legacy declaration, not present in the current client.')
    lines.extend(render_message(descriptor) + [''])
proto_path = CANDIDATE / 'protos.proto'
proto_path.write_text('\n'.join(lines), encoding='utf-8')
subprocess.run([sys.executable, '-m', 'grpc_tools.protoc', '-I' + str(CANDIDATE), '--python_out=' + str(CANDIDATE), '--descriptor_set_out=' + str(CANDIDATE / 'compiled-protocol.pb'), str(proto_path)], check=True)
compiled = descriptor_pb2.FileDescriptorSet.FromString((CANDIDATE / 'compiled-protocol.pb').read_bytes()).file[0]
# Compilation is the authoritative syntax and reference check for the generated .proto.
report = {'selected_current_types': len(selected), 'message_count': len(compiled.message_type), 'enum_count': len(compiled.enum_type), 'legacy_declarations': legacy, 'aliases': applied_aliases, 'proto_bytes': proto_path.stat().st_size, 'oneof_messages': [item.name for item in merged.message_type if item.oneof_decl], 'candidate_directory': str(CANDIDATE)}
(CANDIDATE / 'protocol-regeneration.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps(report, ensure_ascii=True, indent=2))
