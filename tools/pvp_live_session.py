"""Current-session PvP evidence; credentials never enter console output.

Preflight only by default. Each call is journaled before transport and is sent
once. No old consuming script or captured result is used by this tool.
"""
import argparse
import contextlib
import hashlib
import io
import json
import logging
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
logging.disable(logging.CRITICAL)
import config
from api_client import APIClient
from captured_api import CapturedAPI


class EvidenceClient(APIClient):
    def __init__(self, session, directory):
        super().__init__(session['user_key'], session['session_cookie'], session.get('owner_index'))
        self.directory = directory
        self.ledger = directory / 'ledger.private.json'
        self.rows = json.loads(self.ledger.read_text(encoding='utf-8')) if self.ledger.exists() else []

    def save(self):
        self.ledger.write_text(json.dumps(self.rows, indent=2), encoding='utf-8')

    def send_request(self, endpoint, request_proto, response_proto_class, **kwargs):
        prefix = f'{len(self.rows) + 1:03d}-{endpoint.strip("/")}'
        row = {'time': datetime.now().astimezone().isoformat(), 'path': endpoint,
               'prefix': prefix, 'status': 'pending'}
        self.rows.append(row)
        self.save()
        (self.directory / (prefix + '.request.private.pb')).write_bytes(request_proto.SerializeToString())
        response = super().send_request(endpoint, request_proto, response_proto_class, retries=1)
        (self.directory / (prefix + '.request.private.pb')).write_bytes(request_proto.SerializeToString())
        row.update(status='returned', transport={k: v for k, v in self.last_result.items()
                   if k != 'error_message'}, decoded=response is not None)
        if response is not None:
            (self.directory / (prefix + '.response.private.pb')).write_bytes(response.SerializeToString())
        self.save()
        print(json.dumps({'path': endpoint, 'code': self.last_result.get('error_type'),
                          'decoded': response is not None}), flush=True)
        if response is None:
            raise RuntimeError('Request unsuccessful: ' + endpoint)
        return response


def connect(directory, refresh=False):
    cache = Path(config.SESSION_CACHE_FILE)
    if refresh:
        if cache.exists():
            shutil.copy2(cache, directory / 'session-before.private.json')
        from login_module import perform_game_login
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            key, cookie = perform_game_login()
        result = dict(perform_game_login.last_result)
        (directory / 'login-result.private.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        print(json.dumps({'login': result, 'authenticated': bool(key and cookie)}), flush=True)
        if not key or not cookie:
            raise RuntimeError('Login refresh unsuccessful')
        session = {'user_key': key, 'session_cookie': cookie,
                   'owner_index': perform_game_login.last_owner_index, 'timestamp': time.time()}
        cache.write_text(json.dumps(session), encoding='utf-8')
    else:
        session = json.loads(cache.read_text(encoding='utf-8'))
    return CapturedAPI(EvidenceClient(session, directory))


def design_tables():
    from battle_engine.tables import DesignTables
    return DesignTables(ROOT / 'local-validation/2026-11-15/all-interfaces/design-db',
                        ROOT / 'local-validation/2026-11-15/all-interfaces/current-design-protocol.pb')


def read_response(directory, rows, name, first=False):
    import protos_pb2 as pb
    candidates = [r for r in rows if r['path'] == '/' + name and r.get('decoded')]
    r = candidates[0 if first else -1]
    return getattr(pb, name + 'Response').FromString(
        (directory / (r['prefix'] + '.response.private.pb')).read_bytes())


def calculate(directory, api, matched, state, inputs):
    from battle_engine.provider import PythonPvpResultProvider
    provider = PythonPvpResultProvider(design_tables(), *inputs)
    error = None
    try:
        finish = provider(matched, state)
        return finish
    except Exception as exc:
        error = {'type': type(exc).__name__, 'message': str(exc)}
        raise
    finally:
        report = provider.report()
        report['error'] = error
        payload = json.dumps(report, indent=2).encode('utf-8')
        destination = directory / 'calculation.private.json'
        if destination.exists():
            # Keep the previous independent evidence during resumed implementation.
            backup = directory / ('calculation-' + hashlib.sha256(destination.read_bytes()).hexdigest()[:12] + '.private.json')
            if not backup.exists():
                shutil.copy2(destination, backup)
        destination.write_bytes(payload)
        print(json.dumps({'calculation_sha256': hashlib.sha256(payload).hexdigest(),
                          'outcome': report['outcome'], 'error': error}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--refresh', action='store_true')
    parser.add_argument('--match', action='store_true', help='Consume exactly one current PvP ticket; calculate, do not settle yet')
    parser.add_argument('--settle-from', type=Path, help='Recompute a saved CURRENT match, settle once, exit, verify')
    args = parser.parse_args()
    if args.settle_from:
        if args.refresh or args.match:
            parser.error('Resume must not refresh login or start another match')
        directory = args.settle_from.resolve()
        expected_root = (ROOT / 'local-validation/2026-11-15/battle-engine/live-pvp').resolve()
        if expected_root not in directory.parents:
            raise ValueError('Evidence must be inside the dedicated live-pvp directory')
        api = connect(directory)
        rows = list(api.client.rows)
        if any(r['path'] == '/PvpBattleEnd' for r in rows):
            raise RuntimeError('An end request already exists. Reconcile; never resend it automatically.')
        matched = read_response(directory, rows, 'PvpBattleMatching')
        matched_state = read_response(directory, rows, 'BattleVerifyState')
        current = api.call('BattleVerifyState')
        if current.SerializeToString() != matched_state.SerializeToString():
            raise RuntimeError('Server battle state changed since matching; cannot submit this snapshot')
        inputs = [read_response(directory, rows, name) for name in
                  ('PvpBattleDeckInfo', 'CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')]
        finish = calculate(directory, api, matched, current, inputs)
        # Frozen computation exists on disk before the only consuming end call.
        ended = api.call('PvpBattleEnd', **finish)
        if ended.battle_result != finish['battle_result']:
            raise RuntimeError('Server result does not agree with computed winner')
        api.call('BattleExit', is_resume_cancel=False)
        final = api.call('BattleVerifyState')
        info = api.call('PvpBattleUserInfo')
        summary = {'online_settlement_accepted': True, 'battle_result': ended.battle_result,
                   'change_vp': ended.change_vp, 'final_state': final.state,
                   'vp': info.base_info.vp, 'win_count': info.base_info.win_count}
        (directory / 'completion.private.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
        print(json.dumps(summary), flush=True)
        return
    directory = ROOT / 'local-validation/2026-11-15/battle-engine/live-pvp' / datetime.now().strftime('%Y%m%d-%H%M%S')
    directory.mkdir(parents=True, exist_ok=False)
    print(json.dumps({'evidence': str(directory.relative_to(ROOT))}), flush=True)
    api = connect(directory, args.refresh)
    state = api.call('BattleVerifyState')
    print(json.dumps({'battle_state': state.state, 'team_type': state.team_type,
                      'blue_char_count': len(state.blue_char_info), 'red_char_count': len(state.red_char_info)}), flush=True)
    info = api.call('PvpBattleUserInfo')
    print(json.dumps({'engine_type': info.engine_type,
                      'base_info_fields': [f.name for f, _ in info.base_info.ListFields()]}), flush=True)
    inputs = [api.call(name) for name in ('PvpBattleDeckInfo', 'CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')]
    if args.match:
        if state.state != 3 or state.blue_char_info or state.red_char_info:
            raise RuntimeError('Preflight is not the observed idle state; reconcile before matching')
        if info.engine_type != 1:
            raise RuntimeError('Current server PvP engine is not V2')
        matched = api.call('PvpBattleMatching', boost_pvp_ticket=1)
        verified = api.call('BattleVerifyState')
        print(json.dumps({'matched_seed': matched.battle_random_seed, 'state': verified.state,
                          'blue_count': len(verified.blue_char_info), 'red_count': len(verified.red_char_info)}), flush=True)
        calculate(directory, api, matched, verified, inputs)


if __name__ == '__main__':
    main()
