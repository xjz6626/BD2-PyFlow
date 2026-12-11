"""Verify audited startup query workflows with the current authenticated session."""
import argparse
import json
import logging
from datetime import datetime
from pathlib import Path
from google.protobuf.json_format import MessageToDict
import config
from api_client import APIClient
from startup_module import StartupState, ROUTES


def verify(output, names=None):
    output.mkdir(parents=True, exist_ok=True)
    session = json.loads(Path(config.SESSION_CACHE_FILE).read_text(encoding='utf-8'))
    checks = []

    class Recorder(APIClient):
        def send_request(self, endpoint, request, response_type, **kwargs):
            result = super().send_request(endpoint, request, response_type, **kwargs)
            check = dict(self.last_result)
            check.update(request_type=request.DESCRIPTOR.name, response_type=response_type.DESCRIPTOR.name,
                         decoded=result is not None, populated_fields=[], response_bytes=None)
            if result is not None:
                check['populated_fields'] = [f.name for f, _ in result.ListFields()]
                check['response_bytes'] = result.ByteSize()
                check['result'] = 'online-query-data' if result.ListFields() else 'online-query-empty-branch'
                (output / (endpoint[1:] + '.private.pb')).write_bytes(result.SerializeToString())
                (output / (endpoint[1:] + '.private.json')).write_text(json.dumps(
                    MessageToDict(result, preserving_proto_field_name=True), ensure_ascii=False, indent=2), encoding='utf-8')
            else:
                check['result'] = 'business-condition-or-transport-failure'
            checks.append(check)
            return result

    client = Recorder(session['user_key'], session['session_cookie'], session.get('owner_index'))
    results = StartupState(client).refresh(names)
    report = {'checked_at': datetime.now().astimezone().isoformat(), 'consuming_actions': [], 'state_mutations': [],
              'requested_routes': list(ROUTES) if names is None else names, 'queried_routes': list(results), 'checks': checks,
              'scope': 'audited startup subset, individual queries in client relative order; not full startup batch'}
    filename = 'startup-results.json' if names is None else 'startup-selected-results.json'
    (output / filename).write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parents[1] /
                        'local-validation/2026-11-15/startup-validation')
    parser.add_argument('--names', nargs='+', help='Run only these already-audited routes')
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    report = verify(args.output, args.names)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if len(report['queried_routes']) == len(report['requested_routes']) and all(c['decoded'] for c in report['checks']) else 1)
