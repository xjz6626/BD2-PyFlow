"""Explicit, owner-bound accounts. Credentials never enter public job evidence."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import hashlib
import json
from pathlib import Path
import threading
import time

from auth_store import AuthStore
from neon_auth import LoginError, NeonAuthClient


def account_id(owner):
    owner = str(owner)
    if not owner.isdecimal() or int(owner) <= 0:
        raise LoginError('invalid_owner', '账号缺少稳定角色标识，请重新验证。')
    return hashlib.sha256(owner.encode()).hexdigest()[:24]


def summary(profile):
    return {key: profile.get(key, '') for key in ('id', 'owner_index', 'nickname', 'provider', 'note')}


class AccountManager:
    def __init__(self, controller, *, store=None, client=None, migrate=False):
        self.controller = controller
        self.store = store or AuthStore()
        install = self.store.load('installation')
        if install is None:
            import secrets
            install = {'udid': secrets.token_hex(16)}
            self.store.save('installation', install)
        self.client = client or NeonAuthClient(installation_id=install['udid'])
        had_index = self.store.exists('accounts')
        self.index = self.store.load('accounts', {'schema': 1, 'selected': None, 'accounts': []})
        if not isinstance(self.index, dict) or self.index.get('schema') != 1 or not isinstance(self.index.get('accounts'), list):
            raise LoginError('invalid_store', '本地账号索引无法读取，请先备份本机授权目录后重新授权。')
        controller.auth_manager = self
        controller.auth_busy = False
        controller.account_epoch = 0
        self.actual = None
        self.reauthorization_required = set()
        if migrate and not had_index and getattr(controller, 'session', None) and getattr(controller, 'user', None):
            self.migrate_legacy()
        selected = self.index.get('selected')
        if selected:
            profile = self.profile(selected)
            self._apply(profile, restore=True)
        elif had_index:
            self._clear()

    def profile(self, ident):
        if not isinstance(ident, str) or not any(a.get('id') == ident for a in self.index['accounts']):
            raise LoginError('account_missing', '找不到所选本地账号，请刷新账号列表。')
        value = self.store.load('account-' + ident)
        if not isinstance(value, dict) or account_id(value.get('owner_index')) != ident:
            raise LoginError('account_corrupt', '该账号的本地授权不完整，请重新授权。')
        return value

    def is_idle(self, *, authorization_reserved=False):
        c = self.controller
        return not (c.active or c.background_active or c.sync_tasks or (c.auth_busy and not authorization_reserved) or c.content_deployment_pending())

    def require_idle(self, *, authorization_reserved=False):
        if not self.is_idle(authorization_reserved=authorization_reserved):
            raise LoginError('account_busy', '当前有任务、后台查询或版本部署正在执行，请等待完成后再验证或切换账号。')

    def require_selected(self, ident, epoch):
        if (not isinstance(ident,str) or ident != self.index.get('selected')
            or type(epoch) is not int or epoch != self.controller.account_epoch):
            raise LoginError('account_busy', '所选账号或游戏会话已改变，本次连接未执行。请刷新状态后登录当前选中的账号。')

    def paths(self, ident):
        root = self.store.root.parent / 'accounts' / ident
        root.mkdir(parents=True, exist_ok=True)
        return {'evidence': root/'live', 'settings_path': root/'settings.private.json',
                'history_path': root/'history.private.json', 'pending_path': root/'pending.private.json',
                'wallet_login_path': root/'wallet-login.private.json'}

    def migrate_legacy(self):
        c = self.controller
        import protos_pb2 as pb
        login = pb.LoginUserResponse()
        login.user_info.CopyFrom(c.user)
        value = self.make_profile(c.session, login, {'provider': 'legacy'})
        paths = self.paths(value['id'])
        # Keep original journals in place. Their explicit absolute references
        # remain attached to this owner; never adopt them for a second account.
        for name in ('settings_path', 'history_path', 'pending_path', 'wallet_login_path'):
            source = getattr(c, name, None)
            if source and source.is_file() and not paths[name].exists():
                paths[name].write_bytes(source.read_bytes())
        self.save_profile(value, select=True)

    @staticmethod
    def make_profile(session, login, credentials):
        owner = str(login.user_info.owner_index)
        if owner != str(session.get('owner_index')):
            raise LoginError('identity_mismatch', '游戏会话与角色标识不一致，未保存授权。')
        nickname = '角色 ' + owner
        return dict(id=account_id(owner), owner_index=owner, nickname=nickname,
                    provider=credentials['provider'], note='', credentials=credentials,
                    session=dict(session), login=base64.b64encode(login.SerializeToString()).decode(),
                    verified_at=datetime.now().astimezone().isoformat())

    def save_profile(self, profile, *, select=False):
        with self.controller.lock:
            existing = next((a for a in self.index['accounts'] if a['id'] == profile['id']), None)
            if existing:
                profile['note'] = existing.get('note', '')
            self.store.save('account-' + profile['id'], profile)
            index = {**self.index, 'accounts': [a for a in self.index['accounts'] if a['id'] != profile['id']] + [summary(profile)]}
            if select: index['selected'] = profile['id']
            self.store.save('accounts', index)
            self.index = index
            self.reauthorization_required.discard(profile['id'])

    def _apply(self, profile, *, restore=False):
        import protos_pb2 as pb
        from assistant_service import settings as normalize_settings, ROUTINE_STEPS
        c = self.controller
        paths = self.paths(profile['id'])
        try:
            login = pb.LoginUserResponse.FromString(base64.b64decode(profile['login'], validate=True))
            if str(login.user_info.owner_index) != profile['owner_index'] or not login.user_info.user_key:
                raise ValueError()
            settings = json.loads(paths['settings_path'].read_text('utf-8')) if paths['settings_path'].is_file() else {'routine_steps': [s['id'] for s in ROUTINE_STEPS if s['default']]}
            preferences = normalize_settings(settings)
            history = json.loads(paths['history_path'].read_text('utf-8')) if paths['history_path'].is_file() else []
            pending = json.loads(paths['pending_path'].read_text('utf-8')) if paths['pending_path'].is_file() else None
            if not isinstance(history, list) or pending is not None and not isinstance(pending, dict): raise ValueError()
        except Exception:
            raise LoginError('account_context_invalid', '该账号的本地状态未通过校验，原记录已保留。请检查本机账号目录或重新授权。') from None
        if not restore:
            self.save_profile(profile, select=True)
        for name, value in paths.items(): setattr(c, name, value)
        c.jobs = {j['id']: j for j in history[-50:] if isinstance(j, dict) and j.get('id') and j.get('state') != 'running'}
        c.preferences = preferences
        c.pending_case = pending
        c.reconciliation_required = bool(pending)
        c.snapshot = None
        c.panels = {}
        c.cache = None
        c.sync_status = {}
        c.intents = {}
        c.session = dict(profile['session'])
        c.user = login.user_info
        c.logged_in_at = profile['verified_at']
        from config import APP_VERSION, BUNDLE_VERSION
        version=c.session.get('version') or dict(app_version=APP_VERSION,bundle_version=BUNDLE_VERSION)
        c.account_version_compatible=(getattr(c.catalog,'ready',True) and version.get('app_version')==APP_VERSION and version.get('bundle_version')==BUNDLE_VERSION)
        c.wallet_current = False
        c.login_context = {'newbie_pass_step': c.user.newbie_pass_step}
        c.bind_login_pack(c.user)
        c.account_epoch += 1
        self.actual = profile['id']
        # Cached selection survives a restart. An expired game session is not
        # advertised as authenticated; reconnect explicitly performs read-only
        # auth and never falls through to another registry account.
        if restore and time.time() - float(c.session.get('timestamp', 0)) > 30 * 60:
            c.logged_in_at = None
            self.actual = None
        elif getattr(c.catalog, 'ready', True):
            c.attach_cache(c.user, c.logged_in_at)

    def activate(self, profile, *, authorization_reserved=False):
        with self.controller.lock:
            if authorization_reserved and not self.controller.auth_busy:
                raise LoginError('account_busy', '游戏连接校验已结束，请刷新状态后重试。')
            self.require_idle(authorization_reserved=authorization_reserved)
            self._apply(profile)
        return summary(profile)

    def list_accounts(self):
        with self.controller.lock:
            return dict(accounts=[dict(a, selected=a['id'] == self.index.get('selected'),
                connected=a['id'] == self.actual,
                needs_reconnection=a['id'] != self.actual,
                needs_reauthorization=a['id'] in self.reauthorization_required)
                for a in self.index['accounts']], selected=self.index.get('selected'), actual=self.actual)

    def note(self, ident, note):
        if not isinstance(note, str) or len(note) > 80 or any(ord(c) < 32 for c in note):
            raise LoginError('invalid_note', '本地备注最多 80 字，不能包含换行或控制字符。')
        with self.controller.lock:
            profile = self.profile(ident)
            profile['note'] = note.strip()
            index = {**self.index, 'accounts': [dict(a, note=profile['note']) if a['id'] == ident else a for a in self.index['accounts']]}
            self.store.save('account-' + ident, profile)
            self.store.save('accounts', index)
            self.index = index
        return summary(profile)

    def remove(self, ident):
        with self.controller.lock:
            self.require_idle()
            self.profile(ident)
            index = {**self.index, 'accounts': [a for a in self.index['accounts'] if a['id'] != ident]}
            selected = self.index.get('selected') == ident
            if selected: index['selected'] = None
            self.store.save('accounts', index)
            self.index = index
            self.store.delete('account-' + ident)
            if selected: self._clear()

    def _clear(self):
        c = self.controller
        for name, value in self.paths('unassigned').items(): setattr(c, name, value)
        c.session = c.user = c.logged_in_at = c.cache = c.snapshot = None
        c.pending_case = None
        c.reconciliation_required = False
        c.wallet_current = False
        c.login_context = {}; c.login_pack_context = {}
        c.panels = {}; c.jobs = {}; c.intents = {}; c.sync_status = {}
        from assistant_service import ROUTINE_STEPS
        c.preferences = {'routine_steps': [s['id'] for s in ROUTINE_STEPS if s['default']]}
        c.account_epoch += 1
        self.actual = None

    def reauthorize(self, profile):
        try:
            return self._reauthorize(profile)
        except LoginError as exc:
            if exc.code in ('authorization_expired', 'reauthorization_needed', 'identity_changed',
                            'refresh_identity_mismatch', 'provider_mismatch', 'invalid_identity'):
                with self.controller.lock:
                    self.reauthorization_required.add(profile['id'])
            raise

    def _reauthorize(self, profile):
        credentials = dict(profile['credentials'])
        provider = credentials['provider']
        token = credentials.get('access_token')
        if credentials.get('refresh_token'):
            renewed = self.client.refresh_firebase(credentials['refresh_token'], credentials['uid'])
            token, _ = self.client.firebase_login(renewed['id_token'], provider, expected_uid=credentials['uid'])
            credentials.update(refresh_token=renewed.get('refresh_token', credentials['refresh_token']), access_token=token)
        elif provider == 'legacy' and not token:
            from login_support import login_credential
            # Only explicitly reauthorize an existing legacy identity. Owner is
            # checked below before any session/client can be replaced.
            try:
                try:
                    from login_module import CACHED_ACCESS_TOKEN
                except ImportError:
                    CACHED_ACCESS_TOKEN = ''
                token, _ = login_credential(legacy=CACHED_ACCESS_TOKEN)
            except Exception: token = None
        if not token:
            raise LoginError('reauthorization_needed', '本机没有可续用的账号授权，请更新此账号的授权后再登录游戏；邮箱账号需要新的验证码。')
        session, login = self.client.game_login(token, retry_incomplete=True)
        if str(login.user_info.owner_index) != profile['owner_index']:
            raise LoginError('identity_changed', '续期结果属于另一个角色，已停止；原账号和待核对记录均保留。请重新选择正确身份授权。')
        credentials['access_token'] = token
        result = self.make_profile(session, login, credentials)
        result['note'] = profile.get('note', '')
        return result

    def refresh_for_workflow(self, directory, existing_client):
        """Use only the active owner's credentials, never a global registry."""
        from captured_api import CapturedAPI
        from relationship_journal import RelationshipJournalClient
        owner = str(existing_client.owner_index)
        if self.actual != account_id(owner):
            raise LoginError('identity_changed', '当前流程的账号绑定已变化，未刷新或执行后续操作。')
        profile = self.reauthorize(self.profile(self.actual))
        self.save_profile(profile)
        c = self.controller
        c.session = profile['session']
        import protos_pb2 as pb
        login = pb.LoginUserResponse.FromString(base64.b64decode(profile['login']))
        api = CapturedAPI(RelationshipJournalClient(c.session, directory))
        api.client.login_response = login
        return api, login.user_info

    def close(self):
        pass
