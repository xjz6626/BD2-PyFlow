"""Compare nested-effect dispatch with extracted client C# method bodies.

This is a SOURCE differential, not an original-IL or complete engine oracle.
The C# shell supplies units, normal damage, apply/remove and display callbacks;
the selected source bodies retain their branches and application ordering.
All input cases are synthetic and the runner makes no game requests.
"""
import itertools
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace as N

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from battle_engine.advanced_effects import (aura_update, aura_expiry_removals,
    dispatch_aura_update, chain_add_applications, buff_group_check_applications,
    reactive_damage_specs, reactive_damage_amount)
from battle_engine.effects import EffectDefinition, EffectParameters, EffectState

BASE = ROOT / 'local-validation/2026-11-16/arena-complete/graphs'
SOURCE = BASE.parent / 'source'


def method(path, token):
    source = path.read_text(encoding='utf-8-sig')
    match = re.search(r'// Token: 0x' + token + r'\b[^\n]*', source)
    if match is None:
        raise ValueError(f'Missing source token {token}')
    start = source.find('{', match.end())
    end, depth = start + 1, 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    result = source[match.end():end]
    for before, after in (('CS$<>8__locals1', 'outer'), ('<>4__this', 'parent'),
                          ('<>9__2', 'cachedPredicate'), ('<>9__1', 'cachedBlue'),
                          ('<>9__3', 'cachedRed')):
        result = result.replace(before, after)
    return result


SHELL = r'''
using System;
using System.Collections.Generic;
public class BuffTable {
  public int Id, AddBuffId, SubType, StatType, BuffMakerType;
  public double MagicValue;
  public List<int> BuffGroup = new List<int>();
}
public enum TeamType { TT_NONE, TT_BLUE, TT_RED }
public enum s_d7ee04b7 { BAET_OWNER_BUFF }
public struct s_c1c636fa {}
public enum s_ffe09d8c { ZERO, ONE, TWO, THREE }
public enum s_2f160ef1 { NORMAL }
public class s_5ea29234 { public enum s_f0c93d4d { NONE } }
public class Costume { public int s_f188369d; }
public class BattleUnit {
  public int CharId, Mask; public bool Dead; public double Stat;
  public TeamType Team;
  public TeamType s_2d8d93dd { get { return Team == TeamType.TT_BLUE ? TeamType.TT_RED : TeamType.TT_BLUE; } }
  public Costume s_5632e2a6 = new Costume();
  public List<s_694226da> s_82ad4fce = new List<s_694226da>();
  public List<s_694226da> Pending = new List<s_694226da>();
  public List<s_ef5f2bd5> s_64f6819a = new List<s_ef5f2bd5>();
  public bool IsDead() { return Dead; }
  public bool s_03275f8b(int attack) { return (Mask & (1 << attack)) != 0; }
  public void s_1e279f66(int id) { AdvancedSourceOracle.Events.Add("clear:"+CharId+":"+id); }
  public void s_7d08839f(int id) {
    var found=s_82ad4fce.Find(e=>e.Row.Id==id);
    if(found!=null) { s_82ad4fce.Remove(found); AdvancedSourceOracle.Events.Add("remove:"+CharId+":"+id); }
  }
  public void s_ffe87ebb(int id) {
    foreach(var e in s_82ad4fce) if(e.Row.Id==id && !Pending.Contains(e)) {
      Pending.Add(e); AdvancedSourceOracle.Events.Add("defer:"+CharId+":"+id);
    }
  }
}
public class s_694226da {
  public BuffTable Row;
  public BuffTable s_a77f0526 { get { return Row; } }
  public BuffTable s_f631a54e { get { return Row.AddBuffId==0 ? null : new BuffTable {Id=Row.AddBuffId}; } }
  public BattleUnit s_6dea6b85, s_08c5d9d7;
  public BattleEngine s_32a0af85 = new BattleEngine();
  public int s_7c5cbaf5, s_b1e108b7;
  public bool s_1ae01e40 { get { return false; } }
  public double s_93b84bad, s_ace15d50;
  public int s_7b719b5b() { return Row.Id; }
  public virtual void s_4726d920() {}
}
public class BattlePlayManager {
  public static BattlePlayManager Instance = new BattlePlayManager();
  public bool s_037aaa31;
  public BattleEngine BattleEngine = new BattleEngine();
  public void ExecuteBattleActionEvent(params object[] values) { throw new Exception("Unexpected visual branch"); }
}
public class BattleEngine {
  public static List<BattleUnit> Blue, Red;
  public bool s_d0a7a084() { return false; }
  public void s_eda385bb(params object[] values) {}
  __GROUP_ENGINE__
  public class s_6afd0b08 {
    public int buffGroup, result;
    public Func<s_694226da,bool> cachedBlue, cachedRed;
    __GROUP_BLUE__
    __GROUP_BLUE_PRED__
    __GROUP_RED__
    __GROUP_RED_PRED__
  }
}
public class s_20149080 {
  public static void s_b9d26e87<T>(IEnumerable<T> values, Action<T> action) {
    if(values!=null) foreach(var value in values) action(value);
  }
  public static void s_02f9da59<T>(IList<T> values, bool stop, Func<T,bool> action) {
    foreach(var value in values) if(action(value) && stop) break;
  }
}
public class s_b2e9c05f : s_694226da {
  public class s_c06659b6 {
    public BuffTable buff; public s_b2e9c05f parent;
    public Predicate<s_694226da> cachedPredicate;
    __AURA_ID__
  }
  public class s_872dd866 {
    public BattleUnit charData;
    __AURA_UNIT__
  }
  public class s_1dc0ece9 {
    public s_c06659b6 outer; public List<BattleUnit> addBuffCharList;
    __AURA_UPDATE__
  }
  public class s_2d484c3b {
    public BuffTable buff;
    __AURA_EXPIRE__
  }
}
public class s_84981808 : s_694226da {
  __CHAIN_SELECTOR__
  __CHAIN_APPLY__
}
public class s_b1f4aa39 : s_694226da {
  __GROUP_APPLY__
}
public class s_ef5f2bd5 : s_694226da {
  public BattleUnit s_1b4e40ca;
  public double s_a8958bb7;
}
public class s_fc15fe89 {
  public long s_a9bead4e; public bool s_72a2df38; public BattleUnit s_6ee450b0;
}
public class s_a2e07014 {
  public double Raw;
  public s_a2e07014(s_2f160ef1 type,double raw,BattleUnit creator,BattleUnit target,
      bool a,bool b,bool c,bool d,List<int> groups,s_5ea29234.s_f0c93d4d kind) {
    if(a||b||c||d) throw new Exception("Unexpected damage flags");
    Raw=raw;
    AdvancedSourceOracle.Events.Add("damage:"+creator.CharId+":"+target.CharId+":"+raw);
  }
}
public static class NumericSourceShell {
  public static int s_a1e529a0(this double value) { return (int)value; }
  public static long s_fe09399c(this double value) { return (long)Math.Truncate(value); }
}
public static class BattleMath {
  public static List<BattleUnit> s_b77de4f3(TeamType team,BattleEngine engine) {
    return team==TeamType.TT_BLUE ? BattleEngine.Blue : BattleEngine.Red;
  }
  public static void s_c3fcb029(int id,BattleUnit creator,BattleUnit target,params object[] rest) {
    AdvancedSourceOracle.Events.Add("apply:"+creator.CharId+":"+target.CharId+":"+id);
    target.s_82ad4fce.Add(new s_694226da{Row=new BuffTable{Id=id}});
  }
  public static void s_4a8e278f(int id,BattleUnit creator,BattleUnit target,params object[] rest) {
    s_c3fcb029(id,creator,target,rest);
  }
  public static void s_4a8e278f(BuffTable row,BattleUnit creator,BattleUnit target,params object[] rest) {
    s_c3fcb029(row.Id,creator,target,rest);
  }
  public static double s_6fe49964(BattleUnit unit,s_ffe09d8c stat) { return unit.Stat; }
  public static double s_461d2200(s_a2e07014 spec,out double extra,out bool critical) {
    extra=0; critical=false; return AdvancedSourceOracle.NormalDamage;
  }
  __REACTIVE__
}
public static class AdvancedSourceOracle {
  public static List<string> Events;
  public static double NormalDamage;
  public static string[] Aura(int subtype,int covered,int existing,int child,bool expiry) {
    Events=new List<string>();
    var units=new List<BattleUnit>();
    for(int i=0;i<4;i++) {
      var unit=new BattleUnit{CharId=i==3?0:i+1};
      int count=existing%3; existing/=3;
      for(int j=0;j<count;j++) unit.s_82ad4fce.Add(new s_694226da{Row=new BuffTable{Id=2}});
      units.Add(unit);
    }
    var aura=new s_b2e9c05f {Row=new BuffTable{Id=1,AddBuffId=child,SubType=subtype},s_6dea6b85=units[0]};
    if(child!=0) {
      if(expiry) {
        var closure=new s_b2e9c05f.s_2d484c3b{buff=aura.Row};
        foreach(var unit in units) closure.s_6c7c2c9f(unit);
      } else {
        var closure=new s_b2e9c05f.s_1dc0ece9 {
          outer=new s_b2e9c05f.s_c06659b6{buff=aura.Row,parent=aura},
          addBuffCharList=new List<BattleUnit>()};
        for(int i=0;i<4;i++) if((covered&(1<<i))!=0) closure.addBuffCharList.Add(units[i]);
        foreach(var unit in units) closure.s_554f5405(unit);
      }
    }
    return Events.ToArray();
  }
  public static string[] Chain(int gain,double magic,bool dead,int child,bool missing) {
    Events=new List<string>();
    var owner=missing?null:new BattleUnit{CharId=1,Dead=dead};
    var effect=new s_84981808 {Row=new BuffTable{Id=1,AddBuffId=child,MagicValue=magic},
      s_6dea6b85=owner,s_08c5d9d7=new BattleUnit{CharId=9}};
    effect.s_dc09b39c(gain);
    return Events.ToArray();
  }
  public static string[] Group(double selector,double group,int matches,int deaths,bool red,int child) {
    Events=new List<string>();
    BattleEngine.Blue=new List<BattleUnit>(); BattleEngine.Red=new List<BattleUnit>();
    var units=new List<BattleUnit>();
    for(int i=0;i<3;i++) {
      var unit=new BattleUnit {CharId=i+1,Dead=(deaths&(1<<i))!=0,
        Team=(i<2)^red?TeamType.TT_BLUE:TeamType.TT_RED};
      if((matches&(1<<i))!=0) for(int j=0;j<2;j++)
        unit.s_82ad4fce.Add(new s_694226da{Row=new BuffTable{BuffMakerType=0,BuffGroup=new List<int>{10}}});
      unit.s_82ad4fce.Add(new s_694226da{Row=new BuffTable{BuffMakerType=5,BuffGroup=new List<int>{10}}});
      units.Add(unit);
      (unit.Team==TeamType.TT_BLUE?BattleEngine.Blue:BattleEngine.Red).Add(unit);
    }
    var effect=new s_b1f4aa39 {Row=new BuffTable{AddBuffId=child},
      s_6dea6b85=units[0],s_93b84bad=group,s_ace15d50=selector};
    effect.s_4726d920();
    return Events.ToArray();
  }
  public static string[] Reactive(int mask,double normal,double multiplier) {
    Events=new List<string>(); NormalDamage=normal;
    var target=new BattleUnit{CharId=1,Mask=mask};
    for(int i=0;i<3;i++) {
      var creator=new BattleUnit{CharId=i+2,Stat=100*(i+1)};
      creator.s_5632e2a6.s_f188369d=i%2;
      target.s_64f6819a.Add(new s_ef5f2bd5 {Row=new BuffTable{StatType=3},
        s_1b4e40ca=creator,s_a8958bb7=multiplier*(i+1)});
    }
    foreach(var result in BattleMath.s_7b000f16(target))
      Events.Add("result:"+result.s_6ee450b0.CharId+":"+result.s_a9bead4e);
    return Events.ToArray();
  }
}
'''


def prepare():
    engine = ROOT / 'local-validation/2026-11-15/battle-engine/engine.readable.cs'
    calculations = ROOT / 'local-validation/2026-11-15/battle-engine/calculations.readable.cs'
    substitutions = {
        'AURA_ID': ('Aura', '0600139C'), 'AURA_UNIT': ('Aura', '060013A0'),
        'AURA_UPDATE': ('Aura', '0600139E'), 'AURA_EXPIRE': ('Aura', '060013A2'),
        'CHAIN_SELECTOR': ('ChainAddBuff', '06001425'), 'CHAIN_APPLY': ('ChainAddBuff', '06001426'),
        'GROUP_APPLY': ('BuffGroupCheckAddBuff', '0600145A'),
        'GROUP_ENGINE': (engine, '0600123A'), 'GROUP_BLUE': (engine, '06001305'),
        'GROUP_BLUE_PRED': (engine, '06001306'), 'GROUP_RED': (engine, '06001307'),
        'GROUP_RED_PRED': (engine, '06001308'), 'REACTIVE': (calculations, '06001091')}
    source = SHELL
    for key, (path, token) in substitutions.items():
        if isinstance(path, str):
            path = SOURCE / (path + '.readable.cs')
        source = source.replace('__' + key + '__', method(path, token))
    (BASE / 'advanced-source-oracle.cs').write_text(source, encoding='utf-8')
    cases = []
    for values in itertools.product((0, 1), range(16), range(27), (0, 2), (False, True)):
        cases.append({'kind': 'Aura', 'args': values})
    for values in itertools.product((-1, 0, 1, 3), (-1.1, -.9, 0, .9, 1), (False, True), (0, 2), (False, True)):
        cases.append({'kind': 'Chain', 'args': values})
    for values in itertools.product((-1, 0, 1, 2, 3), (0, 10.9), range(8), range(8), (False, True), (0, 2)):
        cases.append({'kind': 'Group', 'args': values})
    for values in itertools.product(range(4), (0, 1, 1.9, 8, 8.5, 100, 2048), (-.375, 0, .125, .5, .75, 2)):
        cases.append({'kind': 'Reactive', 'args': values})
    (BASE / 'advanced-source-input.json').write_text(json.dumps(cases), encoding='utf-8')
    print(json.dumps({'cases': len(cases), 'source_tokens': [v[1] for v in substitutions.values()],
                      'kind': 'decompiled source with explicit environment stubs', 'network_requests': 0}))


class Unit:
    def __init__(self, char_id, *, team='blue', dead=False, stat=100, attack=0):
        self.char_id, self.team, self.dead = char_id, team, dead
        self.stat, self.attack_type = stat, attack
        self.effects, self.parent_subtypes = [], set()

    def is_dead(self):
        return self.dead

    def get_stat(self, stat):
        return self.stat


def state(key=1, *, child=2, kind='Aura', subtype=0, magic=0, value=0,
          creator=None, maker=0, groups=()):
    row = N(id=key, AddBuffId=child, classType=kind, subType=subtype,
            magicValue=magic, buffMakerType=maker, buffGroup=groups,
            overLapMax=0, overLapCount=0, statType=3)
    parameters = EffectParameters(value, magic, 1, 0, 0, 0)
    definition = EffectDefinition(row, parameters, -1,
        additional=EffectDefinition(N(id=child), parameters, -1) if child else None)
    return EffectState(row, parameters, creator=creator, definition=definition)


def actual(case):
    events = []
    def apply(creator, target, definition, count=1):
        events.append(f'apply:{creator.char_id}:{target.char_id}:{definition.row.id}')
        target.effects.append(state(definition.row.id))
    if case['kind'] == 'Aura':
        subtype, mask, existing, child, expiry = case['args']
        units = [Unit(1), Unit(2), Unit(3), Unit(0)]
        for unit in units:
            unit.effects = [state(2) for _ in range(existing % 3)]
            existing //= 3
        effect = state(child=child, subtype=subtype)
        if expiry:
            for unit, candidate in aura_expiry_removals(effect, units):
                events.append(f'defer:{unit.char_id}:{candidate.row.id}')
        else:
            result = aura_update(units[0], effect, units,
                [unit for i, unit in enumerate(units) if mask & (1 << i)])
            def remove(unit, candidate):
                unit.effects.remove(candidate)
                events.append(f'remove:{unit.char_id}:{candidate.row.id}')
            dispatch_aura_update(result, apply=apply, remove=remove,
                clear_suppressed=lambda unit, key: events.append(f'clear:{unit.char_id}:{key}'))
    elif case['kind'] == 'Chain':
        gain, magic, dead, child, missing = case['args']
        owner = None if missing else Unit(1, dead=dead)
        requests = chain_add_applications(owner,
            state(child=child, magic=magic, kind='ChainAddBuff', creator=Unit(9)), gain)
        for request in requests:
            apply(request.creator, request.target, request.definition)
    elif case['kind'] == 'Group':
        selector, group, matches, deaths, red, child = case['args']
        teams, units = {'blue': [], 'red': []}, []
        for index in range(3):
            unit = Unit(index + 1, team='blue' if ((index < 2) ^ red) else 'red',
                        dead=bool(deaths & (1 << index)))
            if matches & (1 << index):
                unit.effects.extend([state(groups=[10]), state(groups=[10])])
            unit.effects.append(state(maker=5, groups=[10]))
            units.append(unit)
            teams[unit.team].append(unit)
        requests = buff_group_check_applications(units[0],
            state(child=child, magic=selector, value=group, kind='BuffGroupCheckAddBuff'), teams)
        for request in requests:
            apply(request.creator, request.target, request.definition)
    else:
        mask, normal, multiplier = case['args']
        target = Unit(1)
        target.parent_subtypes = {7 + index for index in range(2) if mask & (1 << index)}
        for index in range(3):
            target.effects.append(state(kind='HitCountReactiveBuff',
                creator=Unit(index + 2, stat=100 * (index + 1), attack=index % 2),
                value=multiplier * (index + 1)))
        results = []
        for spec in reactive_damage_specs(target):
            events.append(f'damage:{spec.creator.char_id}:1:{spec.raw_damage}')
            results.append(f'result:{spec.creator.char_id}:{reactive_damage_amount(spec, normal)}')
        events.extend(results)
    return events


def main():
    if '--prepare' in sys.argv:
        prepare()
        return
    cases = json.loads((BASE / 'advanced-source-input.json').read_text())
    oracle = json.loads((BASE / 'advanced-source-output.json').read_text(encoding='utf-8-sig'))
    failures, counts, comparisons = [], {}, 0
    for index, (case, expected) in enumerate(zip(cases, oracle['cases'], strict=True)):
        result = actual(case)
        counts[case['kind']] = counts.get(case['kind'], 0) + 1
        comparisons += max(len(result), len(expected), 1)
        if result != expected:
            failures.append({'case': index, **case, 'actual': result, 'expected': expected})
    report = {'kind': oracle['kind'], 'cases': counts, 'event_comparisons': comparisons,
              'failure_count': len(failures), 'failures': failures[:20], 'network_requests': 0}
    (BASE / 'advanced-source-parity.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    if failures:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
