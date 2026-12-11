"""Run only the four evidenced inventory queries using an existing session."""
import argparse
import json
from datetime import datetime
from pathlib import Path
from google.protobuf.json_format import MessageToDict

import config
from api_client import APIClient
from account_inventory_module import AccountInventory, InventoryRefreshError


def verify(output, client_subset=False):
    cache = json.loads(Path(config.SESSION_CACHE_FILE).read_text(encoding='utf-8'))
    output.mkdir(parents=True, exist_ok=True)
    checks = []

    class RecordingClient(APIClient):
        def send_batch_request(self, batch_list, **kwargs):
            result = super().send_batch_request(batch_list, **kwargs)
            checks.append(dict(self.last_batch_result))
            if result:
                for path, response in result.items():
                    if response is not None:
                        (output / (path[1:] + '.batch.private.pb')).write_bytes(response.SerializeToString())
            return result

        def send_request(self, endpoint, request_proto, response_proto_class, **kwargs):
            result = super().send_request(endpoint, request_proto, response_proto_class, **kwargs)
            check = dict(self.last_result)
            check.update(decoded=result is not None, request_type=request_proto.DESCRIPTOR.name,
                         response_type=response_proto_class.DESCRIPTOR.name)
            if result is not None:
                check['response_bytes'] = result.ByteSize()
                check['record_counts'] = {f.name: len(v) for f, v in result.ListFields() if f.is_repeated}
                check['populated_fields'] = [f.name for f, _ in result.ListFields()]
                # Private responses stay under ignored local-validation, never under docs.
                (output / (endpoint[1:] + '.private.pb')).write_bytes(result.SerializeToString())
                (output / (endpoint[1:] + '.private.json')).write_text(
                    json.dumps(MessageToDict(result, preserving_proto_field_name=True), ensure_ascii=False, indent=2),
                    encoding='utf-8')
            checks.append(check)
            return result

    client = RecordingClient(cache['user_key'], cache['session_cookie'], cache.get('owner_index'))
    error = None
    try:
        inventory = AccountInventory(client)
        if client_subset:
            inventory.refresh_client_subset()
        else:
            inventory.refresh()
    except InventoryRefreshError as exc:
        error = str(exc)
    report = {'checked_at': datetime.now().astimezone().isoformat(), 'consuming_actions_executed': False,
              'state_mutations_executed': [], 'checks': checks, 'error': error,
              'flow': 'client-inventory-subset' if client_subset else 'sequential-queries'}
    filename = 'inventory-batch-results.json' if client_subset else 'inventory-results.json'
    (output / filename).write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parents[1] /
                        'local-validation/2026-11-15/client-audit')
    parser.add_argument('--client-subset', action='store_true', help='Use the evidenced inventory batch subset, then EquipInfo')
    args = parser.parse_args()
    report = verify(args.output, args.client_subset)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report['error'] is None else 1)
