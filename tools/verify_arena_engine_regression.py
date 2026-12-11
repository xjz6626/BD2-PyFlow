"""Recompute three completed matches from pre-match inputs only, without API calls."""
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'backend'))
import protos_pb2 as pb
from battle_engine.provider import PythonPvpResultProvider
from game_catalog import default_tables

BASE = ROOT/'local-validation/2026-11-16/webui-logic-replan/arena-engine'
CASES = (
    ('local-validation/2026-11-15/battle-engine/live-pvp/20261115-145019',
     'local-validation/2026-11-15/battle-engine/live-pvp/20261115-145019'),
    ('local-validation/2026-11-16/webui/live/20261116-111708-384069-587dabcb0c6a3235',
     'local-validation/2026-11-16/webui/live/20261116-113742-833272-4c46be59304d4d29'),
    ('local-validation/2026-11-16/webui/live/20261116-125740-185394-a51dce7c40ba0c25',
     'local-validation/2026-11-16/webui/live/20261116-130839-849733-21998ec21de5dc5f'),
)


def main():
    BASE.mkdir(parents=True, exist_ok=True)
    tables = default_tables()
    results = []
    for source_name, completed_name in CASES:
        source = ROOT/source_name
        rows = json.loads((source/'ledger.private.json').read_text(encoding='utf-8'))
        matching = [i for i, r in enumerate(rows) if r['path']=='/PvpBattleMatching' and r.get('decoded')]
        if len(matching) != 1:
            raise ValueError('Expected one frozen successful match')
        position = matching[0]
        def read(name, subset, *, first=False):
            candidates = [r for r in subset if r['path']=='/'+name and r.get('decoded')]
            selected = candidates[0] if first else candidates[-1]
            return getattr(pb, name+'Response').FromString(
                (source/(selected['prefix']+'.response.private.pb')).read_bytes())
        names = ('PvpBattleDeckInfo','CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo')
        provider = PythonPvpResultProvider(tables, *[read(name,rows[:position]) for name in names])
        preflight = provider.validate_own_team()
        matched = read('PvpBattleMatching', [rows[position]])
        state = read('BattleVerifyState', rows[position+1:], first=True)
        provider(matched, state)
        calculation = provider.report()
        raw = json.dumps(calculation, ensure_ascii=False, indent=2).encode('utf-8')
        # Prior computation is read only AFTER recomputation, as an oracle.
        prior = (ROOT/completed_name/'calculation.private.json').read_bytes()
        prior_value = json.loads(prior)
        # The 2026-11-15 runner included error:null on success; the later
        # provider report omits it. Preserve that execution annotation only.
        legacy_annotation = (set(prior_value) == set(calculation) | {'error'}
                             and prior_value.get('error') is None)
        if legacy_annotation:
            raw = json.dumps(dict(calculation, error=None), ensure_ascii=False, indent=2).encode('utf-8')
        (BASE/f'seed{matched.battle_random_seed}-recomputed.private.json').write_bytes(raw)
        results.append(dict(seed=matched.battle_random_seed,
            byte_identical=raw==prior, sha256=hashlib.sha256(raw).hexdigest(),
            preserved_legacy_error_null=legacy_annotation,
            events=len(provider.battle.trace), random_draws=provider.battle.rng.draws,
            final_turn=provider.outcome.final_turn, source=source_name, preflight=preflight))
    report = dict(kind='deterministic regression from frozen pre-match inputs; references read only after calculation',
        cases=results, passed=all(r['byte_identical'] for r in results), game_requests=0,
        settlement_packets_read=0)
    (BASE/'frozen-regression.private.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))
    if not report['passed']:
        raise SystemExit(1)


if __name__=='__main__':
    main()
