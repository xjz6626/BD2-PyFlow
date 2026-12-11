"""Audit saved Fiddler MCP sessions offline against the current client schema.

Reads account capture files only. Never replays a game request. Credentials are
used in memory and redacted from decoded artifacts and reports.
"""
import argparse
import base64
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from google.protobuf.json_format import MessageToDict

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import config
import login_module
from capture_audit import (MASK, unwrap_result, resource_body, decode_protobuf,
                           decrypt_plaintext, load_pool, parse_message)

PUBLIC = {'MaintenanceInfo', 'ServerInfo', 'ServerNowTime', 'NoticeInfo'}
SENSITIVE = re.compile(r'token|user_?key|(?:session|access|private|refresh)_?key|cookie|password|secret|authorization', re.I)


def redact(value):
    if isinstance(value, dict):
        return {key: '<credential-redacted>' if SENSITIVE.search(key) else redact(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def cookie_identity(value):
    if isinstance(value, list):
        value = ';'.join(value)
    match = re.search(r'(?:^|[;,]\s*)s=([^;,\s]+)', str(value or ''))
    return match[1] if match else None


class Audit:
    def __init__(self, source, output):
        self.source = Path(source)
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=True)
        self.pool = load_pool(ROOT / 'local-validation/2026-11-15/all-interfaces/current-client-protocol.pb')
        self.sessions = json.loads((self.source / 'manifest.json').read_text(encoding='utf-8'))['sessions']
        self.contexts = []
        self.results = []
        self.login_evidence = []

    def read(self, row):
        return json.loads((ROOT / row['file']).read_text(encoding='utf-8'))

    def collect_contexts(self):
        for row in self.sessions:
            if row['path'] != '/LoginUser':
                continue
            reply = self.read(row)
            meta = unwrap_result(reply)
            evidence = {'session': row['id'], 'path': '/LoginUser'}
            try:
                outer = json.loads(resource_body(reply, 'response'))
                evidence['error_type'] = outer.get('errorType')
                data = outer.get('data')
                if data == MASK:
                    evidence['result'] = 'response-masked'
                elif outer.get('errorType') == 0:
                    payload = decode_protobuf(data.encode('ascii'), login_module.FIXED_KEY)
                    obj, issues = parse_message(self.pool, 'LoginUserResponse', payload)
                    key = obj.user_info.user_key
                    if not key:
                        raise ValueError('Missing dynamic key')
                    headers = {k.lower(): v for k, v in meta.get('responseHeaders', {}).items()}
                    self.contexts.append({'source': 'captured-login-' + str(row['id']), 'key': key,
                                          'cookie': cookie_identity(headers.get('set-cookie'))})
                    evidence.update(result='login-response-decoded', wire_issues=issues)
            except Exception as exc:
                evidence.update(result='login-context-unavailable', failure_type=type(exc).__name__)
            self.login_evidence.append(evidence)
        cache_file = Path(config.SESSION_CACHE_FILE)
        if cache_file.exists():
            cache = json.loads(cache_file.read_text(encoding='utf-8'))
            if cache.get('user_key'):
                self.contexts.append({'source': 'local-session-cache', 'key': cache['user_key'],
                                      'cookie': cookie_identity(cache.get('session_cookie'))})

    def keys(self, meta):
        headers = {k.lower(): v for k, v in meta.get('requestHeaders', {}).items()}
        cookie = cookie_identity(headers.get('cookie'))
        return sorted(self.contexts, key=lambda ctx: not (cookie and ctx['cookie'] == cookie))

    def save_decoded(self, tag, obj):
        value = MessageToDict(obj, preserving_proto_field_name=True)
        (self.output / (tag + '.decoded.private.json')).write_text(
            json.dumps(redact(value), ensure_ascii=False, indent=2), encoding='utf-8')

    def parse(self, path, wire, direction, meta, tag, plain=False):
        name = path.strip('/')
        message = name + ('Request' if direction == 'request' else 'Response')
        contexts = ([{'source': 'public-base64', 'key': None}] if plain or name in PUBLIC else
                    [{'source': 'client-fixed-login-key', 'key': login_module.FIXED_KEY}] if name in ('LoginUser', 'JoinUser')
                    else self.keys(meta))
        result = {'message': message, 'decoded': False}
        try:
            self.pool.FindMessageTypeByName('proto.net.' + message)
        except KeyError:
            result['result'] = 'no-current-client-schema'
            return result
        failures = []
        for context in contexts:
            try:
                payload = decode_protobuf(wire, context['key'])
                obj, issues = parse_message(self.pool, message, payload)
                fields = [field.name for field, _ in obj.ListFields()]
                result.update(decoded=True, key_source=context['source'], bytes=len(payload),
                              populated_fields=fields, wire_issues=issues,
                              result='schema-match-data' if fields and not issues else
                                     'schema-match-empty' if not fields and not issues else 'schema-needs-review',
                              base64_protobuf_length=len(base64.b64encode(payload)),
                              explicit_defaults_only=bool(payload) and not fields and not issues)
                self.save_decoded(tag, obj)
                result['artifact'] = str(self.output / (tag + '.decoded.private.json')).replace('\\', '/')
                # Only game identifiers and flags used to link workflows are surfaced;
                # inventory IDs and detailed state remain in the private artifact.
                selectors = ('seq', 'pack_id', 'battle_id', 'group_id', 'id', 'buy_type', 'count',
                             'hunt_dispatch_group_id', 'hunt_dispatch_id', 'group_type', 'is_all')
                result['selectors'] = {field: getattr(obj, field) for field in selectors
                                       if field in obj.DESCRIPTOR.fields_by_name and
                                       obj.DESCRIPTOR.fields_by_name[field].type in (3, 4, 5, 8, 13, 14, 17, 18)
                                       and not obj.DESCRIPTOR.fields_by_name[field].is_repeated}
                return result
            except Exception as exc:
                failures.append(type(exc).__name__)
        result.update(result='decryption-or-schema-failure', failure_types=sorted(set(failures)))
        return result

    def response(self, path, outer, meta, tag):
        if not isinstance(outer, dict):
            return {'decoded': False, 'result': 'unexpected-response-envelope'}
        info = {'error_type': outer.get('errorType'), 'packet_code': outer.get('packetCode'),
                'declared_length': outer.get('length'), 'decoded': False}
        data = outer.get('data')
        if data == MASK:
            info['result'] = 'response-masked'
        elif outer.get('errorType') != 0:
            info['result'] = 'business-rejected'
            info['error_message_present'] = bool(outer.get('errorMessage'))
        elif not isinstance(data, str):
            info['result'] = 'missing-response-data'
        else:
            info.update(self.parse(path, data.encode('ascii'), 'response', meta, tag))
            info['declared_length_matches_base64_protobuf'] = outer.get('length') == info.get('base64_protobuf_length')
        notify = outer.get('notify')
        if notify and isinstance(notify, str) and notify != MASK:
            try:
                obj, issues = parse_message(self.pool, 'Notify', base64.b64decode(notify, validate=True))
                self.save_decoded(tag + '-notify', obj)
                info['notify'] = {'decoded': True, 'wire_issues': issues,
                                  'populated_fields': [f.name for f, _ in obj.ListFields()]}
            except Exception as exc:
                info['notify'] = {'decoded': False, 'failure_type': type(exc).__name__}
        return info

    def batch(self, row, reply, meta):
        tag = str(row['id'])
        output = {'request': {'decoded': False}, 'response': {'decoded': False}, 'children': []}
        requests = {}
        request_positions = {}
        try:
            request_wire = resource_body(reply, 'request')
            for ctx in self.keys(meta):
                try:
                    items = json.loads(decrypt_plaintext(request_wire, ctx['key']))
                    if not isinstance(items, list):
                        continue
                    output['request'] = {'decoded': True, 'result': 'encrypted-json-batch', 'key_source': ctx['source'], 'count': len(items)}
                    for position, item in enumerate(items):
                        path = item['path']
                        request_positions[path] = position
                        raw = item['requestData'].encode('ascii')
                        requests[path] = self.parse(path, raw, 'request', meta, tag + '-batch-' + path.strip('/') + '-request', plain=True)
                    break
                except Exception:
                    continue
            items = json.loads(resource_body(reply, 'response'))
            if not isinstance(items, list):
                output['response']['result'] = 'unexpected-batch-envelope'
                return output
            output['response'] = {'decoded': True, 'result': 'json-batch-envelope', 'count': len(items)}
            for index, item in enumerate(items):
                path = item.get('path', '')
                data = item.get('responseData', {})
                if isinstance(data, str):
                    data = json.loads(data)
                output['children'].append({'session': row['id'], 'path': path, 'batch_index': index,
                    'request_index': request_positions.get(path),
                    'request': requests.get(path, {'decoded': False, 'result': 'missing-batch-request'}),
                    'response': self.response(path, data, meta, tag + '-batch-' + path.strip('/') + '-response')})
        except Exception as exc:
            output['failure_type'] = type(exc).__name__
        return output

    def run(self):
        self.collect_contexts()
        for row in self.sessions:
            reply = self.read(row)
            meta = unwrap_result(reply) or {}
            item = {key: row[key] for key in ('id', 'path', 'method', 'http_status', 'started_at', 'new_after_baseline')}
            item['source_file'] = row['file']
            item['source_sha256'] = hashlib.sha256((ROOT / row['file']).read_bytes()).hexdigest()
            versions = {k.lower(): v for k, v in meta.get('requestHeaders', {}).items()}
            item['app_version'] = versions.get('b2_app_version')
            item['bundle_version'] = versions.get('b2_bundle_version')
            if row['path'] == '/BatchRequest':
                item.update(self.batch(row, reply, meta))
            else:
                for direction in ('request', 'response'):
                    try:
                        body = resource_body(reply, direction)
                        if body is None:
                            item[direction] = {'decoded': False, 'result': 'body-missing'}
                        elif direction == 'request':
                            item[direction] = self.parse(row['path'], body, direction, meta, str(row['id']) + '-request')
                        else:
                            item[direction] = self.response(row['path'], json.loads(body), meta, str(row['id']) + '-response')
                    except Exception as exc:
                        item[direction] = {'decoded': False, 'result': 'body-or-envelope-failure', 'failure_type': type(exc).__name__}
            self.results.append(item)
        leaves = []
        for item in self.results:
            leaves.extend(item.get('children', [item]))
        counts = Counter(item['response'].get('result', 'unknown') for item in leaves)
        routes = {}
        for item in leaves:
            route = routes.setdefault(item['path'], {'sessions': [], 'request_decoded': 0, 'response_decoded': 0,
                'business_codes': {}, 'wire_issues': [], 'response_results': {}})
            route['sessions'].append(item.get('id', item.get('session')))
            route['request_decoded'] += bool(item['request'].get('decoded'))
            route['response_decoded'] += bool(item['response'].get('decoded'))
            code = str(item['response'].get('error_type'))
            route['business_codes'][code] = route['business_codes'].get(code, 0) + 1
            status = item['response'].get('result', 'unknown')
            route['response_results'][status] = route['response_results'].get(status, 0) + 1
            for direction in ('request', 'response'):
                route['wire_issues'].extend({'direction': direction, **issue} for issue in item[direction].get('wire_issues', []))
        report = {'checked_at': datetime.now().astimezone().isoformat(), 'source_directory': str(self.source),
            'network_game_requests_sent': 0, 'login_contexts': self.login_evidence,
            'top_level_sessions': len(self.results), 'new_after_baseline': sum(r['new_after_baseline'] for r in self.results),
            'leaf_messages_including_batch': len(leaves), 'distinct_paths_including_batch': len(routes),
            'response_results': dict(counts), 'routes': routes, 'sessions': self.results}
        (self.output / 'capture-audit.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps({key: report[key] for key in ('top_level_sessions', 'new_after_baseline',
            'leaf_messages_including_batch', 'distinct_paths_including_batch', 'response_results')}, ensure_ascii=False))
        return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / 'captures/current-2026-11-15/live-clicks-unmasked')
    parser.add_argument('--output', type=Path, default=ROOT / 'local-validation/2026-11-15/capture-audit')
    args = parser.parse_args()
    Audit(args.source, args.output).run()
