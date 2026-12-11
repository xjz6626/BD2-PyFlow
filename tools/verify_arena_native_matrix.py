"""Execute original125C and compare frozen pre-battle inputs, entirely offline.

The native process receives only design rows and battle-start protobufs. Each
case has its own evidence directory. No historical outcome is loaded here.
"""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'local-validation/2026-11-16/arena-complete/native-parity'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-native', action='store_true')
    parser.add_argument('--seeds', type=int, nargs='+', default=[13631, 5521, 15531, 4372, 3603])
    args = parser.parse_args()
    oracle = BASE / 'action/bootstrap-action-oracle.dll'
    source_index = BASE / 'action/frozen/source-index.json'
    source = json.loads(source_index.read_text(encoding='utf-8-sig'))
    if source.get('oracle_sha256') and source['oracle_sha256'].lower() != digest(oracle):
        raise ValueError('Oracle hash differs from the source-method audit')
    cases = []
    for seed in args.seeds:
        case = BASE / 'cases' / f'seed{seed}'
        bootstrap = case / 'bootstrap'
        output = case / 'action'
        output.mkdir(parents=True, exist_ok=True)
        bootstrap.mkdir(parents=True, exist_ok=True)
        if seed == 13631:
            shutil.copyfile(BASE / 'bootstrap/input.private.json', bootstrap / 'input.private.json')
        data = json.loads((bootstrap / 'input.private.json').read_text(encoding='utf-8-sig'))
        if data['seed'] != seed:
            raise ValueError(f'Mismatched input seed: {seed}')
        native_code = None
        started = datetime.now(timezone.utc).isoformat()
        if args.run_native:
            shutil.copyfile(BASE / 'bootstrap/source-index.private.json', bootstrap / 'source-index.private.json')
            shutil.copyfile(source_index, output / 'source-index.json')
            native = subprocess.run(['pwsh', '-NoProfile', '-File',
                str(ROOT / 'tools/native_battle_frozen_actions.ps1'), '-Run', '-Phase', 'turn',
                '-BootstrapBase', str(bootstrap), '-Base', str(output)], cwd=ROOT,
                capture_output=True, text=True, encoding='utf-8', errors='replace')
            native_code = native.returncode
            (output / 'native-execution.private.log').write_text(
                native.stdout + '\n' + native.stderr, encoding='utf-8')
        compare_code, parity = None, None
        if native_code in (None, 0):
            compared = subprocess.run([sys.executable, '-X', 'utf8',
                str(ROOT / 'tools/verify_native_battle_turn.py'), '--base', str(output),
                '--input', str(bootstrap / 'input.private.json')], cwd=ROOT,
                capture_output=True, text=True, encoding='utf-8', errors='replace')
            compare_code = compared.returncode
            (output / 'comparison-execution.private.log').write_text(
                compared.stdout + '\n' + compared.stderr, encoding='utf-8')
            if (output / 'turn-parity.private.json').exists():
                parity = json.loads((output / 'turn-parity.private.json').read_text(encoding='utf-8-sig'))
        row = dict(seed=seed, native_exit_code=native_code, compare_exit_code=compare_code,
            passed=native_code in (None, 0) and compare_code == 0,
            started_at=started, input_sha256=digest(bootstrap / 'input.private.json'),
            oracle_sha256=digest(oracle),
            evidence=str(output.relative_to(ROOT)),
            **({key: parity[key] for key in ('actions_compared', 'turn_boundaries_compared',
                'exact_comparisons', 'difference_count', 'winner', 'final_turn',
                'python_rng_draws')} if parity else {}))
        cases.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        report = dict(kind=__doc__.splitlines()[0], cases=cases,
            all_requested_cases_finished=len(cases) == len(args.seeds),
            passed=len(cases) == len(args.seeds) and all(item['passed'] for item in cases),
            game_requests=0, settlement_inputs=0,
            arbitrary_input_equivalence_proven=False)
        (BASE / 'cases/matrix-parity.private.json').write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    if not report['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
