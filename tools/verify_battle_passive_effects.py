"""Synthetic passive-rule differential against extracted client C# source.

This checks delegated rule bodies with explicit tables, units and counters;
it is not original-IL verification or complete battle event parity.
"""
import itertools
import json
import re
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace as N

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / 'tools')]
from battle_engine.combatant import Combatant
from battle_engine.effects import EffectParameters, EffectState
from battle_engine.passive_effects import (immune_group_matches,
    duration_change_applies, chain_addition, chain_limit, chain_multiplier,
    reset_chain, change_cooldown)
from verify_battle_advanced_effects import method

BASE = ROOT / 'local-validation/2026-11-16/arena-complete/graphs'
SOURCE = BASE.parent / 'source'
CLIENT = ROOT / 'local-validation/2026-11-15/battle-engine'


def prop(path, token):
    source = path.read_text(encoding='utf-8-sig')
    match = re.search(r'// \(get\) Token: 0x' + token + r'\b[^\n]*', source)
    if match is None:
        raise ValueError(f'Missing property source {token}')
    start = source.find('{', match.end())
    end, depth = start + 1, 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[match.end():end]


SHELL = r'''
using System;
using System.Collections.Generic;
using System.Runtime.CompilerServices;
public enum CharStatType {
 CST_HEALTH=1,CST_PHYSICALDAMAGE=3,CST_MAGICDAMAGE=4,CST_PHYSICALDEFENSE=5,
 CST_MAGICDEFENSE=6,CST_CRITICALCHANCE=7,CST_CRITICALDAMAGERATE=8,
 CST_ELEMENT_DAMAGE=9,CST_ELEMENT_RESIST=10,CST_ELEMENT_RESISTANCE=10
}
public class BuffTable {
 public string ClassType;
 public int SubType,BuffCountType,BuffMakerType,BuffType,StatType;
 public List<int> BuffGroup=new List<int>();
}
public class BuffImmuneGroupTable {
 public List<string> BuffClassType=new List<string>();
 public List<int> BuffSubType=new List<int>(),BuffGroupType=new List<int>(),BuffImmuneApplySkillTextId=new List<int>();
}
public enum s_91419cb1 { BIT_NONE,BIT_EFFECT,BIT_ALL }
public enum s_bebc726d { BS_START_TURN }
public class BattlePlayManager {
 public static BattlePlayManager Instance=new BattlePlayManager();
 public s_bebc726d s_d16cff64;
}
public class s_a9127e9a {
 public static Dictionary<int,BuffImmuneGroupTable> Groups;
 public static BuffImmuneGroupTable s_ee56d843(int id) { return Groups.ContainsKey(id)?Groups[id]:null; }
}
public static class BattleMath { __IMMUNE__ }
public static class s_20149080 {
 public static void s_b9d26e87<T>(IEnumerable<T> values,Action<T> action) {
  if(values!=null) foreach(var value in values) action(value);
 }
 public static void s_39c8f2f5<T>(this IList<T> values,Action<T> action) { s_b9d26e87(values,action); }
 public static int TruncateInteger(this double value) { return (int)decimal.Truncate((decimal)value); }
}
public static class s_fabc9c0f {
 public static void s_b9d26e87<T>(IEnumerable<T> values,Action<T> action) { s_20149080.s_b9d26e87(values,action); }
}
public static class BattleConstants { public static double s_40b2ed34=.1; }
public class CharTable { public int Element; }
public class Stats {
 public double s_797e687d,s_947a770d,s_4a8f4939,s_17e583f5,s_5fb22487,
   s_baff9526,s_2890feb1,s_25a23cdf,s_7f39c7c2;
 public Stats(double value) { s_797e687d=s_947a770d=s_4a8f4939=s_17e583f5=s_5fb22487=
  s_baff9526=s_2890feb1=s_25a23cdf=s_7f39c7c2=value; }
}
public class s_694226da {
 public BuffTable Row; public BuffTable s_a77f0526 { get { return Row; } }
 public double s_a8958bb7,s_ba18f817,s_93b84bad;
 public int s_c8cfc2d3; public s_8318a834.s_9e8fdceb s_b22ce7b7;
 public BattleUnit s_1b4e40ca,s_dc25c7b8,s_6dea6b85,s_08c5d9d7;
 public virtual double GetStat(CharStatType stat) { return 0; }
}
public class s_de3508b9:s_694226da { __STAT__ }
public class s_e12563e4:s_694226da { __BLOOD__ }
public class s_fbb8a9f3:s_694226da {
 public int Level; public int s_a501f5c8() { return Level; }
 __DEATH__
}
public class ElementEffect:s_694226da { __ELEMENT__ }
public class s_fc85fff3:s_694226da {}
public class s_b097f206:s_694226da { public enum s_e0fc65aa { CB_CHAIN_TO,CB_CHAIN_TO_ME } }
public class s_501ebf80:s_694226da {
 public enum s_94d62609 { ATTACK,HIT }
 public s_94d62609 s_28720d11 { get { return (s_94d62609)Row.SubType; } }
}
public class s_08f4bed5:s_694226da { __LIMIT_PROPERTY__ }
public class s_54762684:s_694226da {}
public class s_7837aa96 {
 public enum s_b16dfb1a {WoundedAction_CurrentCostume,WoundedAction_AllCostume,
  BuffAction_MaxCoolDown_AllCostume,BuffAction_CurrentCostume=10,BuffAction_AllCostume}
}
public class s_8318a834:s_694226da {
 public enum s_9e8fdceb { NONE=-1,MY_CREATOR_BUFF,ALL_BUFF,MY_CREATOR_DEBUFF,ALL_DEBUFF }
 public class s_2a6d5d7a {
  public int subType,buffTurnChangeCount; public s_8318a834 parent;
  __DURATION__
 }
}
public class BattleUnit {
 public CharTable s_2d7e4bf1=new CharTable();
 public List<int> s_293b96c1=new List<int>();
 public List<s_694226da> s_82ad4fce=new List<s_694226da>();
 public List<s_fc85fff3> s_09f053c5=new List<s_fc85fff3>();
 public List<s_b097f206> s_837f1ce6=new List<s_b097f206>();
 public List<s_501ebf80> s_a8f99061=new List<s_501ebf80>();
 public List<s_08f4bed5> s_bb9b643a=new List<s_08f4bed5>();
 public List<s_54762684> s_146ce245=new List<s_54762684>();
 public int s_e91642e4,s_be53baa4;
 public Dictionary<int,int> s_eba34e50=new Dictionary<int,int>(),s_1cacc591=new Dictionary<int,int>();
 public Stats s_75a7d4a2=new Stats(.25),s_5f9cce6c=new Stats(.5);
 __PRESSURE__
 __CHAIN_ADD__
 __CHAIN_MULTIPLIER__
 __CHAIN_LIMIT__
 __CHAIN_RESET__
 __COOLDOWN__
 __COOLDOWN_SHIFT__
 __COOLDOWN_CLEAR__
 public class s_a50fbbc3 {
  public CharStatType charStatType; public double enforceValue,weakeningValue,pressureValue;
  __PRESSURE_EFFECT__
  __PRESSURE_FACTOR__
 }
 public class s_9ef9c632 {
  public int resultChainValue; public s_b097f206.s_e0fc65aa chainBuffType;
  __CHAIN_TO__
  __CHAIN_TO_ME__
 }
}
public static class PassiveSourceOracle {
 public static double Pressure(string kind,int statType,int query,double value,double magic,
   double pressure,int pressureStat,bool relative,int stacks,int deathLevel,int element,int elementSubtype) {
  var unit=new BattleUnit(); unit.s_2d7e4bf1.Element=element;
  s_694226da effect;
  if(kind=="StatBuff") effect=new s_de3508b9();
  else if(kind=="BloodBlessing") effect=new s_e12563e4();
  else if(kind=="DeathTime") effect=new s_fbb8a9f3{Level=deathLevel};
  else effect=new ElementEffect();
  effect.Row=new BuffTable{ClassType=kind,StatType=statType,SubType=elementSubtype};
  effect.s_a8958bb7=value*stacks; effect.s_ba18f817=magic*stacks;
  effect.s_93b84bad=value; effect.s_dc25c7b8=unit;
  unit.s_82ad4fce.Add(effect);
  unit.s_82ad4fce.Add(new s_de3508b9{Row=new BuffTable{StatType=statType==0?3:statType},s_a8958bb7=-.125,s_ba18f817=.25});
  if(pressure!=99) {
   unit.s_09f053c5.Add(new s_fc85fff3{Row=new BuffTable{StatType=pressureStat},s_a8958bb7=pressure});
   unit.s_09f053c5.Add(new s_fc85fff3{Row=new BuffTable{StatType=0},s_a8958bb7=.125});
  }
  return unit.s_7d8c2930((CharStatType)query,!relative);
 }
 public static int Immune(string kind,int subtype,int count,int ownGroup,string entryKind,int entrySub,int entryGroup,bool present) {
  var row=new BuffTable{ClassType=kind,SubType=subtype,BuffCountType=count};
  row.BuffGroup.Add(ownGroup);
  s_a9127e9a.Groups=new Dictionary<int,BuffImmuneGroupTable>();
  if(present) s_a9127e9a.Groups[1]=new BuffImmuneGroupTable {
   BuffClassType=new List<string>{"NoMatch",entryKind},BuffSubType=new List<int>{0,entrySub},
   BuffGroupType=new List<int>{0,entryGroup}};
  return (int)BattleMath.s_9de17916(null,1,row,false);
 }
 public static int Duration(int subtype,int maker,int count,int kind,int creator) {
  var owner=new BattleUnit(); var caster=new BattleUnit();
  var parent=new s_8318a834{s_6dea6b85=owner,s_08c5d9d7=caster};
  var effect=new s_694226da{Row=new BuffTable{BuffMakerType=maker,BuffCountType=count,BuffType=kind},
   s_1b4e40ca=creator==0?owner:creator==1?caster:new BattleUnit()};
  new s_8318a834.s_2a6d5d7a {parent=parent,subType=subtype,buffTurnChangeCount=2}.s_f627e973(effect);
  return effect.s_c8cfc2d3;
 }
 public static double[] Chain(double first,double second,int chain) {
  var actor=new BattleUnit(); var target=new BattleUnit{s_e91642e4=chain};
  for(int i=0;i<3;i++) {
   actor.s_837f1ce6.Add(new s_b097f206{Row=new BuffTable{SubType=i},s_a8958bb7=first});
   target.s_837f1ce6.Add(new s_b097f206{Row=new BuffTable{SubType=i},s_a8958bb7=second});
   actor.s_a8f99061.Add(new s_501ebf80{Row=new BuffTable{SubType=i},s_a8958bb7=first});
   target.s_a8f99061.Add(new s_501ebf80{Row=new BuffTable{SubType=i},s_a8958bb7=second});
  }
  target.s_bb9b643a.Add(new s_08f4bed5{s_93b84bad=first});
  target.s_bb9b643a.Add(new s_08f4bed5{s_93b84bad=second});
  target.s_146ce245.Add(new s_54762684{s_a8958bb7=first});
  target.s_146ce245.Add(new s_54762684{s_a8958bb7=second});
  double add=target.s_2460bc20(actor), mult=target.s_d7979259(actor,chain), limit=target.s_c88a5355();
  target.s_985fddad();
  return new double[]{add,mult,limit,target.s_e91642e4};
 }
 public static int[] Cooldown(int subtype,int value,int repeat,int current,bool empty) {
  var unit=new BattleUnit{s_be53baa4=current};
  if(!empty) {unit.s_eba34e50[1]=3;unit.s_eba34e50[2]=7;}
  unit.s_1cacc591[1]=4;unit.s_1cacc591[2]=5;unit.s_1cacc591[9]=99;
  unit.s_d0fd2f08((s_7837aa96.s_b16dfb1a)subtype,value,repeat);
  return new int[]{Get(unit.s_eba34e50,1),Get(unit.s_eba34e50,2),Get(unit.s_1cacc591,1),Get(unit.s_1cacc591,2),Get(unit.s_1cacc591,9)};
 }
 static int Get(Dictionary<int,int> values,int key) {return values.ContainsKey(key)?values[key]:-999;}
}
'''


def prepare():
    substitutions = {
        'IMMUNE': (CLIENT / 'calculations.readable.cs', '06001063'),
        'STAT': (SOURCE / 'StatBuff.readable.cs', '060013C3'),
        'BLOOD': (SOURCE / 'BloodBlessing.readable.cs', '060013FC'),
        'DEATH': (SOURCE / 'DeathTime.readable.cs', '060013E4'),
        'ELEMENT': (SOURCE / 'ElementBuff.readable.cs', '060013EC'),
        'DURATION': (SOURCE / 'BuffTurnChange.readable.cs', '0600144C')}
    for name, token in (('PRESSURE', '06000E51'), ('PRESSURE_EFFECT', '06000F2C'),
        ('PRESSURE_FACTOR', '06000F2D'), ('CHAIN_ADD', '06000E9B'),
        ('CHAIN_MULTIPLIER', '06000E9F'), ('CHAIN_LIMIT', '06000EA0'),
        ('CHAIN_RESET', '06000D65'), ('CHAIN_TO', '06000F4B'), ('CHAIN_TO_ME', '06000F4C'),
        ('COOLDOWN', '06000E8C'), ('COOLDOWN_SHIFT', '06000F17'), ('COOLDOWN_CLEAR', '06000E87')):
        substitutions[name] = CLIENT / 'character.readable.cs', token
    source = SHELL
    for key, (path, token) in substitutions.items():
        source = source.replace('__' + key + '__', method(path, token))
    source = source.replace('__LIMIT_PROPERTY__', prop(SOURCE / 'ChainLimit.readable.cs', '0600142E'))
    (BASE / 'passive-source-oracle.cs').write_text(source, encoding='utf-8')
    cases = []
    for kind in ('StatBuff', 'BloodBlessing', 'DeathTime', 'ElementBuff'):
        for stat_type, query, pressure, relative in itertools.product(
            (1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14) if kind in ('StatBuff', 'BloodBlessing') else (0,),
            (1, 3, 4, 5, 6, 7, 8, 9, 10), (-.5, 0, .5, 1.25, 99), (False, True)):
            for pressure_stat, stacks, element in ((0, 1, 2), (query, 3, 1), (99, 3, 2)):
                cases.append({'kind': 'Pressure', 'args': [kind, stat_type, query, .375, -.125,
                    pressure, pressure_stat, relative, stacks, 3, element, 2]})
    for kind, subtype, count, own, entry_sub, entry_group, present in itertools.product(
        ('StatBuff', 'KnockBack', 'BuffGroupCancel', 'DotDamage'), (0, 1, 6), range(6),
        (0, 10), (0, 1, 6), (0, 10, 20), (False, True)):
        cases.append({'kind': 'Immune', 'args': [kind, subtype, count, own, kind, entry_sub, entry_group, present]})
    for args in itertools.product((-1, 0, 1, 2, 3, 4), (0, 5), range(6), (0, 1, 2), range(3)):
        cases.append({'kind': 'Duration', 'args': args})
    for args in itertools.product((-.9999999999999999, -.9, 0, .9, .9999999999999999, 1, 2.9),
                                  (-.5, 0, .9999999999999999, 3.9), (0, 1, 4, 10)):
        cases.append({'kind': 'Chain', 'args': args})
    for args in itertools.product((-1, 0, 1, 2, 3, 10, 11, 12), (-2, 0, 2), (0, 1, 3), (1, 3), (False, True)):
        cases.append({'kind': 'Cooldown', 'args': args})
    (BASE / 'passive-source-input.json').write_text(json.dumps(cases), encoding='utf-8')
    print(json.dumps({'cases': len(cases), 'source_tokens': [v[1] for v in substitutions.values()], 'network_requests': 0}))


def effect(kind, *, stat=0, subtype=0, value=0, magic=0, stacks=1, creator=None):
    row = N(classType=kind, statType=stat, subType=subtype, overLapMax=5 if stacks > 1 else 0,
        overLapCount=stacks)
    return EffectState(row, EffectParameters(value, magic, 1, stacks, 0, row.overLapMax), creator=creator)


def actual(case):
    args = case['args']
    if case['kind'] == 'Pressure':
        kind, stat_type, query, value, magic, pressure, pressure_stat, relative, stacks, level, element, subtype = args
        unit = Combatant(identity=1, hp=1, char_id=1, element=element)
        unit.additive, unit.relative = {s: .25 for s in range(1, 11)}, {s: .5 for s in range(1, 11)}
        first = effect(kind, stat=stat_type, subtype=subtype, value=value, magic=magic, stacks=stacks)
        first.death_time_stacks = level
        unit.effects = [first, effect('StatBuff', stat=stat_type or 3, value=-.125, magic=.25)]
        if pressure != 99:
            unit.effects += [effect('Pressure', stat=pressure_stat, value=pressure), effect('Pressure', value=.125)]
        return [unit.buff_stat(query, relative=relative)]
    if case['kind'] == 'Immune':
        kind, subtype, count, own, entry_kind, entry_sub, entry_group, present = args
        row = N(classType=kind, subType=subtype, buffCountType=count, buffGroup=[own])
        group = N(buffClassType=['NoMatch', entry_kind], buffSubType=[0, entry_sub], buffGroupType=[0, entry_group])
        tables = N(rows=lambda _: {1: group} if present else {})
        return [immune_group_matches(tables, 1, row)]
    if case['kind'] == 'Duration':
        subtype, maker, count, kind, creator = args
        target, caster, other = object(), object(), object()
        change = N(row=N(subType=subtype), creator=caster)
        changed = N(row=N(buffMakerType=maker, buffCountType=count, buffType=kind), creator=(target, caster, other)[creator])
        return [2 if duration_change_applies(change, changed, target) else 0]
    if case['kind'] == 'Chain':
        first, second, chain = args
        actor, target = N(effects=[]), N(effects=[], chain=chain)
        for owner, value in ((actor, first), (target, second)):
            for subtype in range(3):
                owner.effects += [effect('ChainBuff', subtype=subtype, value=value),
                    effect('ChainBonusBuff', subtype=subtype, value=value)]
        target.effects += [effect('ChainLimit', value=first), effect('ChainLimit', value=second),
                          effect('ChainKeeperBuff', value=first), effect('ChainKeeperBuff', value=second)]
        result = [chain_addition(actor, target), chain_multiplier(actor, target, N(chainDamageValue=.1)), chain_limit(target)]
        reset_chain(target)
        return result + [target.chain]
    subtype, value, repeat, current, empty = args
    target = N(skill_state=N(current_costume=current, last_used={} if empty else {1: 3, 2: 7}),
               cooldown_recorded={1: 4, 2: 5, 9: 99})
    change_cooldown(target, subtype, value, repeat)
    return [target.skill_state.last_used.get(1, -999), target.skill_state.last_used.get(2, -999),
            *(target.cooldown_recorded.get(key, -999) for key in (1, 2, 9))]


def main():
    if '--prepare' in sys.argv:
        prepare()
        return
    cases = json.loads((BASE / 'passive-source-input.json').read_text())
    oracle = json.loads((BASE / 'passive-source-output.json').read_text(encoding='utf-8-sig'))
    failures, counts, comparisons = [], {}, 0
    for index, (case, expected) in enumerate(zip(cases, oracle['cases'], strict=True)):
        result = actual(case)
        counts[case['kind']] = counts.get(case['kind'], 0) + 1
        comparisons += len(result)
        # Operation order is identical; tolerate only representation noise
        # in independently emitted JSON doubles, never integer/count changes.
        if len(result) != len(expected) or any(a != b and abs(a - b) > 1e-13 for a, b in zip(result, expected)):
            failures.append({'case': index, **case, 'actual': result, 'expected': expected})
    report = {'kind': oracle['kind'], 'cases': counts, 'comparisons': comparisons,
              'failure_count': len(failures), 'failure_classes': dict(Counter(f['kind'] for f in failures)),
              'failures': failures[:20], 'network_requests': 0}
    (BASE / 'passive-source-parity.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    if failures:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
