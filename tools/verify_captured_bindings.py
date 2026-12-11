"""Exercise every captured module method and BatchRequest with mocked HTTP.

Real captured bodies are read only from ignored directories. No game packets
leave this process, and credentials/decoded account bodies are not reported.
"""
import base64
import json
import logging
import sys
import tempfile
import argparse
from pathlib import Path
from unittest.mock import Mock, patch
from collections import Counter
from google.protobuf.json_format import MessageToDict
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / 'tools')]
import protos_pb2 as pb
from api_client import APIClient, PUBLIC_ENDPOINTS, FIXED_LOGIN_ENDPOINTS
from captured_api import CapturedAPI, ROUTES, MANIFEST, SOURCE_MANIFEST, ARCHIVE_MANIFEST
from capture_audit import resource_body, unwrap_result, decode_protobuf, decrypt_plaintext, parse_message
from audit_fiddler_capture import Audit
from login_module import FIXED_KEY


def main():
    logging.disable(logging.CRITICAL)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / 'captures/current-2026-11-15/implementation-mail')
    parser.add_argument('--output', type=Path, default=ROOT / 'local-validation/2026-11-15/implementation/binding-replay')
    parser.add_argument('--required-set',choices=('current','archived','all'),default='current')
    args = parser.parse_args()
    source, output = args.source, args.output
    output.mkdir(parents=True, exist_ok=True)
    auditor = Audit(source, output)
    auditor.collect_contexts()
    results = []
    batch_results = []

    def select_context(path, body, outer, meta):
        # Old SAZ archives span several logins and some use cookie formats other
        # than s=. Select by successful decryption AND independent wire parsing,
        # never by the first cached key or by a business test's success.
        candidates=auditor.keys(meta)
        if path in PUBLIC_ENDPOINTS | FIXED_LOGIN_ENDPOINTS:
            return candidates[0]
        for context in candidates:
            try:
                if path=='/BatchRequest':
                    items=json.loads(decrypt_plaintext(body,context['key']))
                    if not isinstance(items,list):continue
                    checks=[(r['path'][1:]+'Request',base64.b64decode(r['requestData'])) for r in items]
                    checks += [(r['path'][1:]+'Response',decode_protobuf(r['responseData']['data'].encode(),context['key'])) for r in outer]
                else:
                    checks=[(path[1:]+'Request',decode_protobuf(body,context['key'])),
                            (path[1:]+'Response',decode_protobuf(outer['data'].encode(),context['key']))]
                if all(not parse_message(auditor.pool,name,payload)[1] for name,payload in checks):
                    return context
            except Exception:
                continue
        raise ValueError('No captured login context matches this request and response')

    def run_one(path, request_payload, outer, context, session, store):
        name = path[1:]
        route = ROUTES[name]
        request_type = getattr(pb, route['request'])
        response_type = getattr(pb, route['response'])
        original = request_type.FromString(request_payload)
        client = APIClient(context['key'], 'offline-test-cookie', sequence_store=store)
        api = CapturedAPI(client)
        # Also exercise construction from the client's real JSON field names,
        # including nested ItemDBInfo aliases and map fields.
        independent, _ = parse_message(auditor.pool, route['request'], request_payload)
        parameters = MessageToDict(
            independent, preserving_proto_field_name=True)
        parameters.pop('seq', None)
        built = api.build(name, **parameters).request
        if 'seq' in original.DESCRIPTOR.fields_by_name:
            built.seq = original.seq
        if built.SerializeToString(deterministic=True) != original.SerializeToString(deterministic=True):
            raise AssertionError('Parameter builder mismatch')
        response = Mock(status_code=200, headers={'Set-Cookie': 'offline-response-cookie'})
        response.raise_for_status.return_value = None
        response.json.return_value = outer
        seq = original.seq if 'seq' in original.DESCRIPTOR.fields_by_name else 0
        binding = getattr(getattr(api, route['module']), route['python_method'])
        with patch.object(client, '_next_sequence', return_value=seq), patch('api_client.requests.put', return_value=response) as put:
            actual = binding(request=original)
        if actual is None or put.call_count != 1:
            raise AssertionError('Binding failed to perform exactly one transport call')
        sent = put.call_args.kwargs['data']
        key = None if path in PUBLIC_ENDPOINTS else FIXED_KEY if path in FIXED_LOGIN_ENDPOINTS else context['key']
        reconstructed = request_type.FromString(decode_protobuf(sent, key))
        if reconstructed.SerializeToString(deterministic=True) != original.SerializeToString(deterministic=True):
            raise AssertionError('Transport request mismatch')
        expected = response_type.FromString(decode_protobuf(outer['data'].encode(), key))
        if actual.SerializeToString(deterministic=True) != expected.SerializeToString(deterministic=True):
            raise AssertionError('Binding response mismatch')
        if not put.call_args.args[0].endswith(path):
            raise AssertionError('Wrong route')
        return {'path': path, 'session': session, 'passed': True, 'module': route['module'],
                'method': route['python_method'], 'request_type': route['request'], 'response_type': route['response']}

    with tempfile.TemporaryDirectory() as directory:
        store = Path(directory) / 'sequence.sqlite3'
        for row in auditor.sessions:
            reply = auditor.read(row)
            meta = unwrap_result(reply)
            body = resource_body(reply, 'request')
            outer = json.loads(resource_body(reply, 'response'))
            context = select_context(row['path'],body,outer,meta)
            if row['path'] == '/BatchRequest':
                requests = json.loads(decrypt_plaintext(body, context['key']))
                original_by_path = {r['path']: r for r in requests}
                for response in outer:
                    path = response['path']
                    try:
                        results.append(run_one(path, base64.b64decode(original_by_path[path]['requestData']),
                                               response['responseData'], context, row['id'], store))
                    except Exception as exc:
                        results.append({'path': path, 'session': row['id'], 'passed': False, 'failure_type': type(exc).__name__})
                try:
                    client = APIClient(context['key'], 'offline-test-cookie', sequence_store=store)
                    api = CapturedAPI(client)
                    calls = []
                    sequences = []
                    for req in requests:
                        name = req['path'][1:]
                        request = getattr(pb, ROUTES[name]['request']).FromString(base64.b64decode(req['requestData']))
                        calls.append(api.build(name, request=request))
                        if 'seq' in request.DESCRIPTOR.fields_by_name:
                            sequences.append(request.seq)
                    fake = Mock(status_code=200, headers={})
                    fake.json.return_value = outer
                    with patch.object(client, '_next_sequence', side_effect=sequences), patch('api_client.requests.put', return_value=fake) as put:
                        parsed = api.batch(calls)
                    sent = json.loads(decrypt_plaintext(put.call_args.kwargs['data'], context['key']))
                    assert [x['path'] for x in sent] == [x['path'] for x in requests]
                    assert parsed is not None and all(parsed.get(call.path) is not None for call in calls)
                    batch_results.append({'session': row['id'], 'children': len(calls), 'passed': True})
                except Exception as exc:
                    batch_results.append({'session': row['id'], 'passed': False, 'failure_type': type(exc).__name__})
            else:
                try:
                    key = None if row['path'] in PUBLIC_ENDPOINTS else FIXED_KEY if row['path'] in FIXED_LOGIN_ENDPOINTS else context['key']
                    results.append(run_one(row['path'], decode_protobuf(body, key), outer, context, row['id'], store))
                except Exception as exc:
                    results.append({'path': row['path'], 'session': row['id'], 'passed': False, 'failure_type': type(exc).__name__})
    expected = (MANIFEST['routes'] if args.required_set=='current' else ARCHIVE_MANIFEST['routes']
                if args.required_set=='archived' else MANIFEST['routes']+ARCHIVE_MANIFEST['routes'])
    report = {'network_game_requests_sent': 0, 'required_set': args.required_set,'cases': results, 'batches': batch_results,
              'route_count': len(set(r['path'] for r in results)), 'module_count': len(set(r.get('module') for r in results if r['passed'])),
              'passed': sum(r['passed'] for r in results), 'failed': sum(not r['passed'] for r in results),
              'missing_routes': sorted({r['name'] for r in expected} - {r['path'][1:] for r in results if r['passed']}),
              'source_only_routes_not_counted_as_captures': sorted(r['name'] for r in SOURCE_MANIFEST['routes'])}
    (output / 'results.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key not in ('cases', 'batches')}, ensure_ascii=False))
    print(json.dumps({'batch_results': batch_results, 'failures': [r for r in results if not r['passed']]}, ensure_ascii=False))
    return not report['failed'] and not report['missing_routes'] and all(r['passed'] for r in batch_results)


if __name__ == '__main__':
    raise SystemExit(0 if main() else 1)
