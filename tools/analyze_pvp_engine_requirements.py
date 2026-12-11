"""Analyze actual pre-match inputs and required effects; never sends packets.

This validates supported pre-match programs and summarizes saved evidence.
Missing execution features remain explicit; no network requests are sent.
"""
import json
import sys
from collections import Counter
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import protos_pb2 as pb
from battle_engine.tables import DesignTables
from battle_engine.inputs import PvpInput
from battle_engine.stats import initial_stats
from battle_engine.runtime import PvpBattle

def main():
    base = ROOT / 'local-validation/2026-11-15/battle-engine'
    tables = DesignTables(ROOT / 'local-validation/2026-11-15/all-interfaces/design-db',
                          ROOT / 'local-validation/2026-11-15/all-interfaces/current-design-protocol.pb')
    names = ['PvpBattleMatching', 'PvpBattleDeckInfo', 'CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo']
    snapshot = PvpInput.from_messages(tables, *[getattr(pb, name + 'Response').FromString(
        (base / (name + '.input.private.pb')).read_bytes()) for name in names])
    # Validate the actual profile programs, including selected breakthrough.
    # This does not calculate or assert a result from an effect-name checklist.
    PvpBattle(tables, snapshot)
    skills, actors, effects = [], [], Counter()
    for name in ('blue', 'red'):
        team = getattr(snapshot, name)
        for actor in team.actors:
            actors.append({'team': name, 'character_id': actor.character.id,
                           'initial_prebuff_stats': initial_stats(tables, actor, team),
                           'runtime_buff_and_cap_parity_verified': False})
            for costume in actor.available_costumes:
                costume_row = tables.get('CostumeTable', costume.id)
                skill = tables.get('SkillTable', (costume_row.skillGroupId, costume.level))
                definitions = [tables.get('BuffTable', index) for index in skill.buffId]
                effects.update(row.classType for row in definitions)
                skills.append({'team': name, 'costume_id': costume.id, 'costume_level': costume.level,
                    'skill_group': skill.groupId, 'skill_level': skill.id, 'sp': skill.spReqCount,
                    'cooldown': skill.cooldown, 'repeat_count': skill.repeatCount,
                    'attack_range': skill.attackRange, 'target_type': skill.targetType,
                    'main_target_type': skill.mainTargetType, 'buff_ids': list(skill.buffId),
                    'effect_classes': [row.classType for row in definitions],
                    'configured_effect_program_supported': True,
                    'every_effect_client_parity_verified': False})
    evidence = {
        'current_client_version': '2.38.11', 'seed': snapshot.seed,
        'blue_actors': len(snapshot.blue.actors), 'red_actors': len(snapshot.red.actors),
        'costume_skill_profiles': len(skills), 'required_primary_effects': dict(effects),
        'executed_full_battles': 0, 'game_requests_sent': 0, 'settlement_packets_read': 0,
        'complete_pvp_resolver': False,
        'implemented': ['client PRNG', 'numeric conversions/truncation', 'design-table reader',
            'base attributes', 'equipment/potential/collection/awakening contributions',
            'pre-match input reference validation', 'critical decision and ordered normal-damage calculation',
            'ordinary PvP full turn executor and winner detection',
            'normal costume queue, SP and cooldown execution',
            'runtime stats, critical overflow, focused/taunted targets',
            '11 primary effect classes with explicit supported subtype checks',
            'potential and breakthrough effect parameters; chain-condition replacements',
            'PythonPvpResultProvider and optional automatic PvpFlow integration'],
        'still_required': ['DeathTime from ordinary PvP turn 11',
            'knockback, summons and death-trigger effects',
            'additional/nested AddBuff graphs and breakthrough inserted programs',
            'conditional predicates beyond supported chain thresholds',
            'range shapes outside 0..13 and 25',
            'non-guaranteed skill-use Unity random stream and nonzero elemental dodge',
            'broader match and individual mechanism differential coverage'],
        'source_tokens': {'random': ['0x06019E9C', '0x06019EA1'], 'numeric_truncation': '0x06019C31',
            'base_attributes': '0x06002F8B', 'equipment_option': '0x060031F0',
            'potential': '0x0600147D', 'collection': '0x0600147E', 'awakening': '0x06002F09',
            'normal_damage': '0x0600108E', 'critical': '0x06001092', 'main_turn_entry': '0x060011E4',
            'end_check': '0x060011F2', 'v2_turn_entry': '0x0600125C',
            'normal_costume_queue': ['0x06001046','0x06001118'],
            'empty_queue_burst': '0x06000ED6', 'survivor_settlement': ['0x06007BCB','0x06007C0C'],
            'effect_counters': ['0x0600134E','0x06001377','0x0600137C','0x0600137D','0x0600137F','0x06001384','0x06001385'],
            'energy_guard': ['0x060013F2','0x060013F5','0x060013F7','0x060013F8','0x06000EDA'],
            'vulnerable': ['0x06000E98','0x06001094'], 'condition_replace':'0x06001076'},
        'skills': skills,
    }
    for file in ('random-parity.json', 'math-parity.json', 'base-stat-parity.json', 'equipment-parity.json'):
        value = json.loads((base / file).read_text(encoding='utf-8'))
        evidence[file.removesuffix('.json')] = {k: value[k] for k in ('cases', 'profiles', 'comparisons', 'failure_count') if k in value}
        assert not value.get('failures') and not value.get('failure_count')
    evidence['execution_primitives'] = {
        'modules': ['targeting.py', 'actions.py', 'skills.py','effects.py','combatant.py','conditions.py','runtime.py','provider.py'],
        'implemented': ['ordered eligible actor selection', 'front/skip target with hidden fallback',
            'resolved range shapes 0..13 and 25, retaining visit order',
            'normal queue position selection; priority ordering only for SAT_PRIORITY_USE',
            'status/SP/cooldown readiness',
            'SP reserve/flush and cooldown turn history',
            'potential/burst SP, cooldown, range and repeat configuration'],
        'source_tokens': ['0x0600108B', '0x0600109D', '0x060010A1', '0x060010A4',
            '0x060010A5', '0x060010A6', '0x060010A7', '0x0600104F', '0x060012C1',
            '0x06000EAB', '0x060011F4', '0x060011F5', '0x06003EF2', '0x06003EF5',
            '0x06003F09', '0x060030D5'],
        'integrated_full_turn': True,
        'not_implemented': evidence['still_required'],
    }
    for filename, key in [('targeting-source-parity.json', 'targeting-source-parity'),
                          ('action-input-validation.private.json', 'action-input-validation')]:
        path = base / filename
        if path.exists():
            value = json.loads(path.read_text(encoding='utf-8-sig'))
            evidence[key] = {k: value[k] for k in ('validation_kind', 'kind', 'cases',
                'profiles', 'failure_count', 'full_battles', 'game_requests', 'settlement_packets_read') if k in value}
    for filename, key in [('effect-counter-parity.json','effect-counter-original-il-parity'),
                          ('unit-test-summary.json','unit-tests')]:
        path=base/filename
        if path.exists():
            value=json.loads(path.read_text(encoding='utf-8-sig'))
            evidence[key]={k:v for k,v in value.items() if k!='failures'}
    parity=base/'full-battle-parity.private.json'
    if parity.exists():
        value=json.loads(parity.read_text(encoding='utf-8'))
        evidence['historical-full-battle-parity']={k:value[k] for k in
            ('kind','seed','client_settlement_session','event_by_event_parity','turn_count_parity','limitation')}
        evidence['historical-full-battle-parity']['passed']=all(r['passed'] for r in value['calculations'])
        evidence['executed_full_battles']+=1
        evidence['settlement_packets_read']=2
    evidence['live_full_settlements']=[]
    for path in sorted((base/'live-pvp').glob('*/live-verification.private.json')):
        value=json.loads(path.read_text(encoding='utf-8'))
        if value.get('passed'):
            evidence['live_full_settlements'].append({k:v for k,v in value.items() if k!='checks'})
            evidence['executed_full_battles']+=1
            evidence['settlement_packets_read']+=1
    evidence['online_complete_matches']=len(evidence['live_full_settlements'])
    evidence['one_match_python_online_complete']=bool(evidence['online_complete_matches'])
    evidence['final_code_live_snapshot_recomputations']=[]
    for path in sorted((base/'live-pvp').glob('*/final-code-recomputation.private.json')):
        value=json.loads(path.read_text(encoding='utf-8'))
        evidence['final_code_live_snapshot_recomputations'].append(value)
    authenticated_calls=0
    for path in (base/'live-pvp').glob('*/ledger.private.json'):
        authenticated_calls+=len(json.loads(path.read_text(encoding='utf-8')))
    login_calls=sum(1 for _ in (base/'live-pvp').glob('*/login-result.private.json'))
    evidence['game_requests_sent']=authenticated_calls+login_calls
    evidence['request_accounting']={'scope':'durably journaled calls in live-pvp; excludes the earlier single failed cache preflight (-6)',
        'authenticated_calls':authenticated_calls,'login_refresh_calls':login_calls,
        'earlier_failed_cache_preflight':1,'including_earlier_preflight':authenticated_calls+login_calls+1}
    evidence['settlement_packets_read_definition']='two historical captured end packets, plus one live server end response per completed match; computed requests are not outcome inputs'
    evidence['executed_full_battles_definition']='distinct real pre-match snapshots run to terminal; repeated regression executions are not counted again'
    (base / 'initial-stats.private.json').write_text(json.dumps(actors, indent=2), encoding='utf-8')
    (base / 'progress.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding='utf-8')
    (ROOT / 'docs/interfaces/battle-engine-progress.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: evidence[k] for k in ('blue_actors', 'red_actors', 'costume_skill_profiles',
                    'required_primary_effects', 'complete_pvp_resolver', 'game_requests_sent')}, ensure_ascii=False))

if __name__ == '__main__':
    main()
