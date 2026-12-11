"""Replay completed-match recovery against saved protobufs, never the network.

Copies only local journals/protobuf evidence into a new private directory;
historical evidence and its resume index are not modified. No APIClient exists.
"""
import argparse
import json
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import protos_pb2 as pb
from battle_engine.resume import resume_pvp, recovery_status


def verify(source, settled, output):
    source, settled, output = (Path(p).resolve() for p in (source, settled, output))
    output.mkdir(parents=True, exist_ok=False)
    copied_source, copied_settled, destination = (output / n for n in ('source', 'settled', 'recovery'))
    for origin, target in ((source, copied_source), (settled, copied_settled)):
        target.mkdir()
        for path in origin.iterdir():
            if path.name == 'ledger.private.json' or path.name.endswith('.private.pb'):
                shutil.copyfile(path, target / path.name)
    destination.mkdir()
    (copied_source / 'resume-attempts.private.json').write_text(
        json.dumps([dict(evidence=str(copied_settled))]), encoding='utf-8')
    rows = json.loads((copied_settled / 'ledger.private.json').read_text(encoding='utf-8'))
    values = {}
    for name in ('BattleVerifyState', 'PvpBattleUserInfo', 'ChargeCostInfo'):
        row = next(r for r in reversed(rows) if r.get('path') == '/' + name and r.get('decoded'))
        values[name] = (copied_settled / (row['prefix'] + '.response.private.pb')).read_bytes()

    class FrozenReadAPI:
        def __init__(self):
            self.client = SimpleNamespace(directory=destination)
            self.calls = []

        def call(self, name, **parameters):
            if name not in values:
                raise AssertionError('Recovery attempted a mutation or unexpected read: ' + name)
            self.calls.append(name)
            return getattr(pb, name + 'Response').FromString(values[name])

    api = FrozenReadAPI()
    before = recovery_status(copied_source)
    result = resume_pvp(api, None, copied_source)
    checks = dict(accepted_chain_detected=before['stage'] == 'postcheck',
                  read_only_mode=result['recovery_mode'] == 'postcheck_only',
                  exactly_three_local_reads=api.calls == ['BattleVerifyState', 'PvpBattleUserInfo', 'ChargeCostInfo'],
                  all_business_postconditions=all(result['checks'].values()))
    report = dict(kind='offline saved-evidence recovery replay; not current server validation',
                  passed=all(checks.values()), checks=checks, game_requests_sent=0,
                  original_evidence_modified=False, original_source=str(source), original_settlement=str(settled),
                  local_read_calls=api.calls, business_checks=result['checks'], resource_changes=result['resource_changes'])
    (output / 'report.private.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('settled', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = verify(args.source, args.settled, args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result['passed']: raise SystemExit(1)
