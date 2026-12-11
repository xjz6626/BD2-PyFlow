"""Offline Fiddler MCP body parsing and independent client protocol auditing.

No network requests, session changes or credential logging are performed here.
"""
import base64
import gzip
import json
import re
import zlib
from pathlib import Path
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

MASK = '!!!sanitized!!!'


def unwrap_result(reply):
    result = reply.get('result', reply)
    value = result.get('structuredContent')
    if value is not None:
        return value
    for block in result.get('content', []):
        if block.get('type') == 'text':
            try:
                return json.loads(block['text'])
            except (ValueError, TypeError):
                continue
    return None


def dechunk(body):
    """MCP can return transfer-coded bytes even for a text resource."""
    first = body.split(b'\r\n', 1)[0]
    if not re.fullmatch(rb'[0-9a-fA-F]+(?:;[^\r\n]*)?', first):
        return body
    position = 0
    chunks = []
    while True:
        end = body.find(b'\r\n', position)
        if end < 0:
            raise ValueError('Incomplete chunk size')
        size = int(body[position:end].split(b';', 1)[0], 16)
        position = end + 2
        if size == 0:
            return b''.join(chunks)
        if position + size + 2 > len(body) or body[position + size:position + size + 2] != b'\r\n':
            raise ValueError('Incomplete chunk data')
        chunks.append(body[position:position + size])
        position += size + 2


def resource_body(reply, direction):
    meta = unwrap_result(reply) or {}
    for block in reply.get('result', {}).get('content', []):
        if block.get('type') != 'resource':
            continue
        resource = block['resource']
        if not resource.get('uri', '').endswith('/' + direction + '-body'):
            continue
        body = base64.b64decode(resource['blob']) if 'blob' in resource else resource.get('text', '').encode('utf-8')
        body = dechunk(body)
        headers = {k.lower(): str(v) for k, v in meta.get(direction + 'Headers', {}).items()}
        if body.startswith(b'\x1f\x8b'):
            body = gzip.decompress(body)
        elif headers.get('content-encoding') == 'deflate':
            body = zlib.decompress(body)
        elif headers.get('content-encoding') == 'br':
            import brotli
            body = brotli.decompress(body)
        return body
    return None


def decrypt_plaintext(wire, key):
    encrypted = base64.b64decode(wire, validate=True)
    return unpad(AES.new(key.encode('utf-8'), AES.MODE_CBC, b'\0' * 16).decrypt(encrypted), 16)


def decode_protobuf(wire, key=None):
    plaintext = decrypt_plaintext(wire, key) if key else wire
    return base64.b64decode(plaintext, validate=True)


def load_pool(path):
    source = descriptor_pb2.FileDescriptorSet.FromString(Path(path).read_bytes())
    pool = descriptor_pool.DescriptorPool()
    pending = list(source.file)
    while pending:
        remaining = []
        for file in pending:
            try:
                pool.Add(file)
            except Exception:
                remaining.append(file)
        if len(remaining) == len(pending):
            raise ValueError('Unresolved client descriptor dependencies')
        pending = remaining
    return pool


def _varint(payload, position):
    value = 0
    for shift in range(0, 70, 7):
        if position >= len(payload):
            raise ValueError('Truncated varint')
        byte = payload[position]
        position += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, position
    raise ValueError('Oversized varint')


def wire_issues(payload, descriptor, prefix='', depth=0):
    """Do not mistake protobuf's acceptance of unknown fields for schema match."""
    issues = []
    position = 0
    while position < len(payload):
        tag, position = _varint(payload, position)
        number, wire = tag >> 3, tag & 7
        if number == 0:
            raise ValueError('Invalid field zero')
        field = descriptor.fields_by_number.get(number)
        label = prefix + (field.name if field else '#' + str(number))
        if wire == 0:
            _, end = _varint(payload, position)
            data = payload[position:end]
        elif wire in (1, 5):
            end = position + (8 if wire == 1 else 4)
            data = payload[position:end]
        elif wire == 2:
            size, start = _varint(payload, position)
            end = start + size
            data = payload[start:end]
        else:
            raise ValueError('Unsupported protobuf wire type')
        if end > len(payload):
            raise ValueError('Truncated protobuf field')
        if field is None:
            issues.append({'field': label, 'issue': 'unknown-field', 'wire': wire})
        else:
            expected = (1 if field.type in (1, 6, 16) else 5 if field.type in (2, 7, 15)
                        else 2 if field.type in (9, 11, 12) else 0)
            packed = field.is_repeated and expected in (0, 1, 5) and wire == 2
            if wire != expected and not packed:
                issues.append({'field': label, 'issue': 'wire-type-mismatch', 'wire': wire, 'expected': expected})
            elif field.message_type and wire == 2 and depth < 32:
                issues.extend(wire_issues(data, field.message_type, label + '.', depth + 1))
        position = end
    return issues


def parse_message(pool, name, payload):
    descriptor = pool.FindMessageTypeByName('proto.net.' + name)
    obj = message_factory.GetMessageClass(descriptor).FromString(payload)
    return obj, wire_issues(payload, descriptor)
