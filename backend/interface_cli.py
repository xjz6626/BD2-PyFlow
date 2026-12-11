"""List, describe, prepare or explicitly call captured interfaces.

Listing/description/preparation are offline. Only `call` and `workflow` perform
network operations; neither reuses captured asset IDs or battle outcomes.
"""
import argparse
import json
import time
from pathlib import Path
from datetime import datetime
from google.protobuf.json_format import MessageToDict
import config
from api_client import APIClient
from captured_api import CapturedAPI, ROUTES
from game_workflows import MailFlow, RewardFlow

ROOT = Path(__file__).resolve().parents[1]


def private_json(value):
    if isinstance(value, dict):
        return {key: '<credential-redacted>' if any(s in key.lower() for s in ('token', 'user_key', 'cookie', 'password', 'secret'))
                else private_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [private_json(item) for item in value]
    return value


def client(session_file):
    session = json.loads(session_file.read_text(encoding='utf-8'))
    return APIClient(session['user_key'], session['session_cookie'], session.get('owner_index'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    listing = commands.add_parser('list', help='Offline route list')
    listing.add_argument('--module')
    for verb in ('describe', 'prepare', 'call'):
        command = commands.add_parser(verb)
        command.add_argument('name')
        if verb in ('prepare', 'call'):
            command.add_argument('--params-file', type=Path)
        if verb == 'call':
            command.add_argument('--session-file', type=Path, default=Path(config.SESSION_CACHE_FILE))
            command.add_argument('--output', type=Path, default=ROOT / 'local-validation/latest-interface-call.private.json')
    workflow = commands.add_parser('workflow', help='Explicit live state-aware workflow')
    workflow.add_argument('name', choices=('mail', 'dispatch', 'cafeteria'))
    workflow.add_argument('--session-file', type=Path, default=Path(config.SESSION_CACHE_FILE))
    args = parser.parse_args()
    if args.command == 'list':
        rows = [r for r in ROUTES.values() if args.module is None or r['module'] == args.module]
        print('\n'.join(f"{r['module']}.{r['python_method']}  {r['method']} {r['path']}" for r in rows))
        return 0
    if args.command == 'workflow':
        api = CapturedAPI(client(args.session_file))
        if args.name == 'mail':
            receipt = MailFlow(api).claim_all()
            print(json.dumps({'claimed': len(receipt.selected_indices), 'remaining': receipt.remaining_count,
                              'response_count': len(receipt.responses)}))
        else:
            flow = RewardFlow(api)
            result = flow.completed_dispatches() if args.name == 'dispatch' else flow.cafeteria()
            print(json.dumps({'completed': result is not None, 'workflow': args.name}))
        return 0
    route = CapturedAPI.anonymous().contract(args.name)
    if args.command == 'describe':
        print(json.dumps(route, ensure_ascii=False, indent=2))
        return 0
    parameters = json.loads(args.params_file.read_text(encoding='utf-8')) if args.params_file else {}
    api = CapturedAPI.anonymous() if args.command == 'prepare' or route['wire'] != 'session-aes' else CapturedAPI(client(args.session_file))
    prepared = api.build(args.name, **parameters)
    if args.command == 'prepare':
        print(json.dumps({'path': route['path'], 'request_type': route['request'],
                          'fields': private_json(MessageToDict(prepared.request, preserving_proto_field_name=True)),
                          'network_requests_sent': 0}, ensure_ascii=False, indent=2))
        return 0
    response = api.execute(prepared)
    if response is not None and api.client.last_result.get('session_updated'):
        args.session_file.parent.mkdir(parents=True, exist_ok=True)
        args.session_file.write_text(json.dumps({'user_key': api.client.user_key,
            'session_cookie': api.client.session_cookie, 'owner_index': api.client.owner_index,
            'timestamp': time.time()}), encoding='utf-8')
    record = {'checked_at': datetime.now().astimezone().isoformat(), 'path': route['path'],
              'transport': {key: value for key, value in api.client.last_result.items() if key != 'error_message'},
              'response': private_json(MessageToDict(response, preserving_proto_field_name=True)) if response is not None else None}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'path': route['path'], 'http_status': api.client.last_result.get('http_status'),
                      'error_type': api.client.last_result.get('error_type'), 'decoded': response is not None,
                      'result_file': str(args.output)}, ensure_ascii=False))
    return 0 if response is not None else 1


if __name__ == '__main__':
    raise SystemExit(main())
