"""Generate and compare counter sequences against isolated original client IL."""
import base64
import itertools
import json
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / 'tools')]
from battle_engine.effects import EffectParameters, EffectState
from run_pvp_offline import fixture


def main():
    base, tables, _ = fixture()
    if '--prepare' in sys.argv:
        cases = []
        for count, turns, overlap, maximum, reduce in itertools.product(range(6), (-1,0,1,4), (0,1,3), (0,2,5), (0,1,2)):
            row = tables.get('BuffTable', 103501)
            row.buffCountType, row.buffTurn = count, turns
            row.overLapCount, row.overLapMax, row.overLapRedeucePerTurn = overlap, maximum, reduce
            row.buffValue, row.magicValue = .375, .1
            cases.append({'id': len(cases), 'row_pb': base64.b64encode(row.SerializeToString()).decode(),
                'operations': ['initial','tick','hit','normal','consume','refresh','tick','consume','hit','normal','consume','refresh','tick']})
        (base/'effect-oracle-input.json').write_text(json.dumps(cases),encoding='utf-8')
        print(json.dumps({'prepared':len(cases)}))
        return
    cases = json.loads((base/'effect-oracle-input.json').read_text())
    oracle = json.loads((base/'effect-oracle-output.json').read_text(encoding='utf-8-sig'))
    failures, comparisons = [], 0
    for c, expected in zip(cases,oracle['cases'],strict=True):
        row = type(tables.get('BuffTable',103501)).FromString(base64.b64decode(c['row_pb']))
        e = EffectState(row,EffectParameters.from_table(row))
        for op, step in zip(c['operations'],expected['sequence'],strict=True):
            if op=='tick': e.tick()
            elif op=='hit': e.on_hit()
            elif op=='normal': e.on_normal_attack()
            elif op=='consume': e.after_execute()
            elif op=='refresh': e.refresh(2)
            values = [e.value,e.magic,e.duration,e.expired,e.stacks,e.remaining_stacks,e.elapsed,e.added,e.consumed,e.instant]
            comparisons += len(values)
            if values != step['values']:
                failures.append({'case':c['id'],'op':op,'python':values,'original_IL':step['values']})
    report={'kind':oracle['kind'],'sequences':len(cases),'comparisons':comparisons,'failure_count':len(failures),'failures':failures[:20]}
    (base/'effect-counter-parity.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))
    if failures: raise SystemExit(1)


if __name__=='__main__': main()
