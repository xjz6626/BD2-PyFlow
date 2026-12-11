"""Extract existing battle-start protobufs for offline original-client parity.

Only the matched response and the five latest successful own-team snapshots
strictly preceding it are copied. Result, verification and settlement packets
are not read. Existing outputs must match byte-for-byte before reuse.
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / 'tools')]

import protos_pb2 as pb
from verify_arena_complete_frozen import ALL_CASES

BASE = ROOT / 'local-validation/2026-11-16/arena-complete/native-parity/cases'
OWN_MESSAGES = ('PvpBattleDeckInfo', 'CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')


def main():
    cases = []
    for source_name, _ in ALL_CASES:
        source = ROOT / source_name
        ledger = json.loads((source / 'ledger.private.json').read_text(encoding='utf-8'))
        positions = [index for index, row in enumerate(ledger)
                     if row['path'] == '/PvpBattleMatching' and row.get('decoded')]
        if len(positions) != 1:
            raise ValueError(f'Expected one successful matching in {source}')
        position = positions[0]
        selected = {'PvpBattleMatching': ledger[position]}
        for name in OWN_MESSAGES:
            candidates = [row for row in ledger[:position]
                          if row['path'] == '/' + name and row.get('decoded')]
            if not candidates:
                raise ValueError(f'Missing preceding {name} in {source}')
            selected[name] = candidates[-1]
        raw = {name: (source / (row['prefix'] + '.response.private.pb')).read_bytes()
               for name, row in selected.items()}
        matching = pb.PvpBattleMatchingResponse.FromString(raw['PvpBattleMatching'])
        seed = matching.battle_random_seed
        destination = BASE / f'seed{seed}' / 'inputs'
        destination.mkdir(parents=True, exist_ok=True)
        messages = []
        for name, content in raw.items():
            # Validate its actual protobuf type, without exposing account data.
            getattr(pb, name + 'Response').FromString(content)
            output = destination / (name + '.input.private.pb')
            if output.exists() and output.read_bytes() != content:
                raise ValueError(f'Refusing to replace different evidence: {output}')
            output.write_bytes(content)
            messages.append(dict(name=name, bytes=len(content),
                                 sha256=hashlib.sha256(content).hexdigest()))
        cases.append(dict(seed=seed, source=source_name,
                          input_directory=str(destination.relative_to(ROOT)), messages=messages))
    report = dict(kind=__doc__.splitlines()[0], cases=cases,
                  only_prebattle_packets_read=True, game_requests=0,
                  settlement_inputs=0, original_evidence_overwritten=False)
    (BASE / 'input-manifest.private.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(dict(cases=[item['seed'] for item in cases],
                         packets=len(cases) * 6, game_requests=0, settlement_inputs=0)))


if __name__ == '__main__':
    main()
