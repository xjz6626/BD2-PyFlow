"""Browser-bound, single-use official authorization attempts.

No provider credential is ever serialized into a web response or game job.
"""
from concurrent.futures import ThreadPoolExecutor
from collections import deque
from contextlib import contextmanager
import hashlib
import ipaddress
import re
import secrets
import threading
import time
from urllib.parse import urlsplit

from flask import jsonify, render_template, request
from auth_store import AuthStoreError
from neon_auth import LoginError, PROVIDERS
from web_accounts import summary
from auth_diagnostics import AuthLog, ENDPOINTS, ERROR_CODES, event

TTL = 600
COOKIE = 'bd2-auth-browser'
CLIENT_STAGES = frozenset(('popup_opened', 'popup_received', 'popup_failed',
    'popup_closed_waiting', 'popup_recovered', 'popup_result_missing', 'credentials_submitted'))
CLIENT_CODES = frozenset(('', 'auth/popup-blocked', 'auth/popup-closed-by-user',
    'auth/cancelled-popup-request', 'auth/unauthorized-domain', 'auth/operation-not-allowed',
    'auth/network-request-failed', 'auth/web-storage-unsupported', 'auth/too-many-requests',
    'auth/account-exists-with-different-credential', 'auth/user-disabled', 'auth/invalid-api-key',
    'auth/app-not-authorized', 'auth/invalid-credential', 'auth/credential-already-in-use'))


class AuthBroker:
    def __init__(self, manager):
        self.manager = manager
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='bd2-authorization')
        self.lock = threading.RLock()
        self.attempts = {}
        self.cooldowns = {}
        self.beginnings = {}
        # Short-lived, bounded, whitelisted telemetry. Never store client text,
        # URLs, tokens, identities or exception bodies, even in diagnostic logs.
        self.client_events = deque(maxlen=128)
        self.log = AuthLog(manager.store.root.parent/'logs')

    def _event(self, attempt, stage, **fields):
        self.log.emit(attempt['trace_id'], attempt['browser'], attempt['provider'], stage, **fields)

    def step(self, attempt, endpoint, operation):
        with self.lock: attempt['endpoint'] = endpoint
        self._event(attempt, 'validation_started', endpoint=endpoint)
        return operation()

    def client_event(self, ident, browser, stage, code):
        if not isinstance(stage, str) or stage not in CLIENT_STAGES or not isinstance(code, str) or code not in CLIENT_CODES:
            raise LoginError('invalid_request', '授权诊断参数无效，请刷新页面重试。')
        with self.lock:
            attempt = self.get(ident, browser)
            if attempt.get('client_event_count', 0) >= 20:
                raise LoginError('rate_limited', '本次授权诊断已达上限，请查看已有结果。')
            attempt['client_event_count'] = attempt.get('client_event_count', 0) + 1
            self.client_events.append(dict(browser=browser, at=time.monotonic(),
                timestamp=int(time.time()), provider=attempt['provider'], stage=stage, code=code))
            self._event(attempt, stage, code=code)

    def diagnostics(self, browser):
        with self.lock:
            now = time.monotonic()
            return [{k: event[k] for k in ('timestamp', 'provider', 'stage', 'code')}
                for event in self.client_events if event['browser'] == browser and now-event['at'] < TTL][-30:]

    def _prune(self):
        now = time.monotonic()
        self.attempts = {k: v for k, v in self.attempts.items() if now - v['created'] < TTL}
        self.cooldowns = {k: v for k, v in self.cooldowns.items() if v > now}
        self.beginnings = {k: v for k, v in self.beginnings.items() if now - v < 3}

    def begin(self, browser, provider, **extra):
        if provider not in PROVIDERS:
            raise LoginError('invalid_provider', '此客户端未开放所选登录方式，请选择列表中的方式。')
        self.manager.client.protocol
        with self.lock:
            self._prune()
            if browser in self.beginnings:
                raise LoginError('rate_limited', '点击过于频繁，请稍候再试。')
            if len(self.attempts) >= 64:
                raise LoginError('rate_limited', '待处理授权较多，请稍后重试。')
            # A browser gets one active authorization. Old callbacks become
            # harmless even when the provider popup completes late.
            for ident, attempt in list(self.attempts.items()):
                if attempt['browser'] == browser and attempt['state'] != 'working':
                    del self.attempts[ident]
            ident = secrets.token_urlsafe(32)
            self.attempts[ident] = dict(browser=browser, provider=provider, created=time.monotonic(),
                state='pending', phase='等待官方授权', message='请完成所选登录方式。', trace_id=secrets.token_hex(12), **extra)
            self._event(self.attempts[ident], 'authorization_started')
            self.beginnings[browser] = time.monotonic()
            return ident

    def get(self, ident, browser):
        with self.lock:
            self._prune()
            value = self.attempts.get(ident) if isinstance(ident, str) else None
            if not value or not secrets.compare_digest(value['browser'], browser):
                raise LoginError('attempt_expired', '本次授权已取消、过期或不属于当前浏览器，请重新选择登录方式。')
            return value

    def public(self, ident, browser):
        with self.lock:
            a = self.get(ident, browser)
            return {**{k: a[k] for k in ('state', 'phase', 'message')},
                    'trace_id': a['trace_id'], 'code': a.get('failure_code'),
                    'account': summary(a['profile']) if a.get('profile') else None}

    @contextmanager
    def reserve(self):
        c = self.manager.controller
        with c.lock:
            self.manager.require_idle()
            c.auth_busy = True
        try:
            yield
        finally:
            with c.lock: c.auth_busy = False

    def complete(self, ident, browser, operation):
        with self.lock:
            a = self.get(ident, browser)
            if a['state'] not in ('pending', 'awaiting_code'):
                raise LoginError('attempt_used', '本次授权已提交，请查看验证结果，不要重复提交。')
            a.update(state='working', phase='正在验证角色身份', message='仅建立游戏会话并读取已有角色，不执行签到或游戏任务。')
            self.pool.submit(self._worker, ident, a, operation)

    def _worker(self, ident, attempt, operation):
        with self.log.scope(attempt['trace_id'], attempt['browser'], attempt['provider']):
            self._worker_logged(ident, attempt, operation)

    def _worker_logged(self, ident, attempt, operation):
        try:
            with self.reserve():
                profile = operation()
                if attempt.get('purpose') == 'reconnect':
                    # A reconnect is explicitly authorized for the already
                    # selected identity. Keep the reservation through apply;
                    # cancellation or a stale page must not change a session.
                    with self.lock:
                        if self.attempts.get(ident) is not attempt or time.monotonic()-attempt['created'] >= TTL:
                            return
                        with self.manager.controller.lock:
                            self.manager.require_selected(attempt['selected_id'],attempt['account_epoch'])
                            if profile['id'] != attempt['selected_id']:
                                raise LoginError('identity_mismatch','游戏身份与所选账号不一致，本次未连接。请更新原账号的授权。')
                            self.manager.activate(profile,authorization_reserved=True)
                        self._event(attempt,'activation_completed',endpoint='account_save')
                        attempt.update(state='connected',profile=profile,phase='游戏已连接',
                            message='已使用本机保存的账号授权重新登录游戏，未执行签到、领奖或日常。')
                    return
            with self.lock:
                if self.attempts.get(ident) is attempt and time.monotonic()-attempt['created'] < TTL:
                    self._event(attempt, 'authorization_verified')
                    attempt.update(state='verified', profile=profile, phase='身份已验证',
                        message='请核对角色标识，然后点击使用此账号。尚未执行签到、领奖或日常。')
        except (LoginError, AuthStoreError) as error:
            details = getattr(error, 'diagnostics', {})
            code = getattr(error, 'code', 'protected_storage')
            if not isinstance(code, str) or code not in ERROR_CODES: code = 'internal_error'
            self._event(attempt, 'validation_failed', code=code,
                endpoint=details.get('endpoint', attempt.get('endpoint')),
                http_status=details.get('http_status'), official_code=details.get('official_code'),
                error_type=details.get('error_type') or ('LoginError' if isinstance(error, LoginError) else 'AuthStoreError'))
            with self.lock:
                if self.attempts.get(ident) is attempt:
                    attempt.update(state='role_required' if getattr(error,'code',None)=='role_required' else 'failed', phase='需要完成首次注册' if getattr(error,'code',None)=='role_required' else '授权未完成', message=str(error), failure_code=code)
        except Exception:
            # Never place exception strings/tracebacks or provider response
            # bodies in Flask/Werkzeug logs, diagnostics, attempts or history.
            self._event(attempt, 'validation_failed', code='internal_error',
                        endpoint=attempt.get('endpoint'), error_type='UnexpectedError')
            with self.lock:
                if self.attempts.get(ident) is attempt:
                    attempt.update(state='failed', phase='授权未完成', message='授权响应未通过安全校验，请更新项目或重新授权。原账号状态保留。', failure_code='internal_error')

    def firebase(self, ident, browser, id_token, refresh_token):
        a = self.get(ident, browser)
        provider = a['provider']
        if provider not in ('google', 'apple', 'guest') or not isinstance(refresh_token, str) or not 20 <= len(refresh_token) <= 16384:
            raise LoginError('invalid_identity', '官方身份结果不完整，请重新授权。')

        def operation():
            identity = self.step(a, 'firebase_lookup', lambda: self.manager.client.validate_firebase(id_token, provider))
            # Bind the refresh credential to the verified provider identity.
            # Do not persist a client-supplied refresh token for another user.
            renewed = self.step(a, 'firebase_refresh', lambda: self.manager.client.refresh_firebase(refresh_token, identity['uid']))
            token, identity = self.step(a, 'neon_firebase',
                lambda: self.manager.client.firebase_login(renewed['id_token'], provider, expected_uid=identity['uid']))
            session, login = self.step(a, 'game_login', lambda: self.manager.client.game_login(token))
            credentials = dict(provider=provider, uid=identity['uid'], access_token=token,
                refresh_token=renewed.get('refresh_token', refresh_token))
            return self.manager.make_profile(session, login, credentials)
        self.complete(ident, browser, operation)

    def email_send(self, browser, email, language):
        email = self.manager.client.email_address(email)
        key = hashlib.sha256(email.casefold().encode()).hexdigest()
        with self.lock:
            self._prune()
            if self.cooldowns.get(key, 0) > time.monotonic():
                raise LoginError('email_cooldown', '此邮箱验证码刚刚请求过，请等待 60 秒后再试，并检查垃圾邮件。')
            self.cooldowns[key] = time.monotonic() + 60
        ident = self.begin(browser, 'email', email=email)
        a = self.get(ident, browser)
        try:
            with self.log.scope(a['trace_id'], browser, 'email'):
                self.step(a, 'neon_email_send', lambda: self.manager.client.send_email(email, language))
            self._event(a, 'email_sent')
        except Exception as exc:
            self._event(a, 'validation_failed', endpoint='neon_email_send', code=getattr(exc, 'code', 'internal_error'))
            if isinstance(exc, LoginError): exc.trace_id = a['trace_id']
            with self.lock: self.attempts.pop(ident, None)
            raise
        with self.lock: a.update(state='awaiting_code', phase='等待邮箱验证码', message='请输入本次邮件中的六位验证码。')
        return ident

    def email_complete(self, ident, browser, code):
        a = self.get(ident, browser)
        if a['provider'] != 'email' or a['state'] != 'awaiting_code' or not isinstance(code, str) or not re.fullmatch(r'\d{6}', code):
            raise LoginError('invalid_code', '请输入本次授权邮件中的六位数字验证码。')
        email = a['email']
        def operation():
            token = self.step(a, 'neon_email_login', lambda: self.manager.client.email_login(email, code))
            session, login = self.step(a, 'game_login', lambda: self.manager.client.game_login(token))
            return self.manager.make_profile(session, login, {'provider': 'email', 'access_token': token})
        self.complete(ident, browser, operation)

    def activate(self, ident, browser):
        with self.lock:
            a = self.get(ident, browser)
            if a['state'] != 'verified' or not a.get('profile'):
                raise LoginError('not_verified', '账号尚未验证成功，请完成身份验证后再连接。')
            # Failed activation (e.g. a running task) is retryable without
            # repeating third-party authorization or consuming the attempt.
            try:
                account = self.manager.activate(a['profile'])
            except Exception as exc:
                self._event(a, 'activation_failed', endpoint='account_save', code=getattr(exc, 'code', 'internal_error'))
                raise
            self._event(a, 'activation_completed', endpoint='account_save')
            self.attempts.pop(ident, None)
            return account

    def cancel(self, ident, browser):
        with self.lock:
            attempt = self.get(ident, browser)
            self._event(attempt, 'authorization_cancelled')
            self.attempts.pop(ident, None)

    def close(self):
        self.pool.shutdown(wait=True)


def register_auth(app, controller, csrf, manager=None, error=None):
    broker = AuthBroker(manager) if manager else None
    app.extensions['bd2_auth'] = broker

    def browser():
        value = request.cookies.get(COOKIE, '')
        if not re.fullmatch(r'[A-Za-z0-9_-]{40,64}', value):
            raise LoginError('browser_required', '请先重新打开登录页面，再进行授权。')
        return value

    def payload(allowed):
        value = request.get_json(silent=True)
        if not isinstance(value, dict) or set(value)-set(allowed):
            raise LoginError('invalid_request', '授权参数无效，请刷新登录页面重试。')
        if broker is None:
            raise LoginError('auth_unavailable', error or '本机授权环境尚未准备好，请检查启动提示。')
        return value

    def record_route_failure(code):
        if broker is None or not request.path.startswith('/api/auth/') or request.path in ('/api/auth/client-event', '/api/auth/logs'):
            return None
        value = request.get_json(silent=True)
        ident = value.get('attempt') if isinstance(value, dict) else None
        cookie = request.cookies.get(COOKIE, '')
        if not re.fullmatch(r'[A-Za-z0-9_-]{40,64}', cookie): cookie = ''
        safe_code = code if isinstance(code, str) and code in ERROR_CODES else 'internal_error'
        with broker.lock:
            attempt = broker.attempts.get(ident) if isinstance(ident, str) else None
            if attempt and secrets.compare_digest(attempt['browser'], cookie):
                broker._event(attempt, 'validation_failed', endpoint='local_request', code=safe_code)
                return attempt['trace_id']
        trace = secrets.token_hex(12)
        broker.log.emit(trace, cookie, 'environment', 'validation_failed', endpoint='local_request', code=safe_code)
        return trace

    @app.errorhandler(LoginError)
    def login_error(exc):
        trace = getattr(exc, 'trace_id', None) or record_route_failure(exc.code)
        return jsonify(error=str(exc), code=exc.code,
            trace_id=trace if isinstance(trace, str) and re.fullmatch(r'[a-f0-9]{24}', trace) else None), 409 if exc.code in ('account_busy', 'attempt_used') else 400

    @app.errorhandler(AuthStoreError)
    def storage_error(exc):
        return jsonify(error=str(exc), code='protected_storage', trace_id=record_route_failure('protected_storage')), 400

    @app.get('/login')
    def login_page():
        return app.make_response(render_template('web-login.html', csrf=csrf))

    @app.after_request
    def game_login_browser_cookie(response):
        # The console's game-login button uses the same browser-bound flow as
        # the account page, including on a new browser after a service restart.
        if request.method != 'GET' or request.path not in ('/','/login') or response.status_code >= 400:
            return response
        value = request.cookies.get(COOKIE, '')
        if not re.fullmatch(r'[A-Za-z0-9_-]{40,64}', value):
            value = secrets.token_urlsafe(32)
            response.set_cookie(COOKIE, value, httponly=True, samesite='Strict', secure=request.is_secure, max_age=86400)
        return response

    @app.get('/api/auth/config')
    def auth_config():
        available, message, firebase, domains = bool(manager), error or '', None, []
        trace = secrets.token_hex(12)
        failure_trace = None
        if manager:
            cookie = request.cookies.get(COOKIE, '')
            if not re.fullmatch(r'[A-Za-z0-9_-]{40,64}', cookie): cookie = ''
            with broker.log.scope(trace, cookie, 'environment'):
                try:
                    manager.client.protocol
                except (LoginError, AuthStoreError) as exc:
                    available, message, failure_trace = False, str(exc), trace
                    event('validation_failed', code=getattr(exc, 'code', 'protected_storage'))
                if available:
                    try:
                        firebase = manager.client.firebase_config()
                        domains = manager.client.authorized_domains()
                    except LoginError as exc:
                        failure_trace = trace
                        event('validation_failed', code=exc.code, **{
                            key:value for key,value in exc.diagnostics.items()
                            if key in ('endpoint', 'http_status', 'official_code')})
                        message = str(exc)+' 邮箱验证码入口可单独使用。'
        origin_allowed = request.host.split(':')[0] in domains
        connected = next((a for a in manager.list_accounts()['accounts'] if a['connected']), None) if manager else None
        if not getattr(controller.catalog, 'ready', True):
            message += ' 当前缺少游戏设计数据：可以先完成账号授权，游戏功能需要准备与官方版本匹配的数据后重启。详见 docs/web-login.md。'
        return jsonify(available=available, csrf=csrf, firebase=firebase, origin_allowed=origin_allowed,
            message=message, connected=connected, trace_id=failure_trace,
            providers=[dict(id=p, enabled=available and (p == 'email' or firebase is not None)) for p in PROVIDERS])

    @app.post('/api/auth/begin')
    def begin():
        value = payload(('provider', 'confirm_new_guest'))
        provider = value.get('provider')
        if provider == 'email': raise LoginError('email_send_required', '邮箱登录请先点击发送验证码。')
        if provider in ('google', 'apple') and (urlsplit(request.host_url).hostname != 'localhost' or not (request.is_secure or request.remote_addr in ('127.0.0.1', '::1'))):
            raise LoginError('origin_not_allowed', '请在运行服务的电脑使用 http://localhost:8772/login 完成 Google 或 Apple 授权。')
        if provider == 'guest' and value.get('confirm_new_guest') is not True:
            raise LoginError('guest_confirmation', '请先确认：新访客授权无法恢复已有访客角色，且本项目不会自动创建游戏角色。')
        ident = broker.begin(browser(), provider)
        return jsonify(attempt=ident, expires_in=TTL)

    @app.post('/api/auth/complete')
    def complete():
        value = payload(('attempt', 'id_token', 'refresh_token'))
        broker.firebase(value.get('attempt'), browser(), value.get('id_token'), value.get('refresh_token'))
        return jsonify(attempt=value['attempt'], state='working'), 202

    @app.post('/api/auth/client-event')
    def client_event():
        value = payload(('attempt', 'stage', 'code'))
        broker.client_event(value.get('attempt'), browser(), value.get('stage'), value.get('code', ''))
        return jsonify(recorded=True)

    @app.post('/api/auth/email/send')
    def email_send():
        value = payload(('email', 'language'))
        ident = broker.email_send(browser(), value.get('email'), value.get('language', 'cn'))
        return jsonify(attempt=ident, resend_after=60)

    @app.post('/api/auth/email/complete')
    def email_complete():
        value = payload(('attempt', 'code'))
        broker.email_complete(value.get('attempt'), browser(), value.get('code'))
        return jsonify(attempt=value['attempt'], state='working'), 202

    @app.get('/api/auth/attempt/<ident>')
    def attempt(ident):
        if broker is None: raise LoginError('auth_unavailable', error or '本机授权环境未准备好。')
        return jsonify(broker.public(ident, browser()))

    @app.post('/api/auth/activate')
    def activate():
        value = payload(('attempt',))
        return jsonify(connected=True, account=broker.activate(value.get('attempt'), browser()))

    @app.post('/api/auth/cancel')
    def cancel():
        value = payload(('attempt',))
        broker.cancel(value.get('attempt'), browser())
        return jsonify(cancelled=True)

    @app.get('/api/auth/accounts')
    def accounts():
        return jsonify(**(manager.list_accounts() if manager else dict(accounts=[], selected=None, actual=None)),
            account_epoch=getattr(controller,'account_epoch',0))

    @app.get('/setup')
    def setup_page():
        return render_template('web-setup.html',csrf=csrf)

    @app.get('/api/auth/environment')
    def environment():
        from local_environment import environment_status
        return jsonify(environment_status())

    @app.post('/api/auth/environment')
    def configure_environment():
        from local_environment import save_content_paths
        from ipaddress import ip_address
        if not ip_address(request.remote_addr).is_loopback:
            raise LoginError('local_configuration_only','游戏数据路径只能在运行服务的电脑上配置，请使用 localhost 访问。')
        value=payload(('assembly','local_data','dnlib'))
        with controller.lock:
            manager.require_idle()
            try:return jsonify(save_content_paths(value))
            except (ValueError,OSError):
                raise LoginError('invalid_content_paths','路径无效。请选择已有的 Assembly-CSharp.dll、dnlib.dll，以及含 Data/t/.gamedata_filelist 的游戏资源目录。') from None

    @app.get('/api/auth/diagnostics')
    def diagnostics():
        from local_environment import environment_status
        from config import APP_VERSION,BUNDLE_VERSION
        value=environment_status()
        diagnostic_browser = request.cookies.get(COOKIE, '')
        # Diagnostic exports deliberately omit local paths, identities,
        # credentials, sessions, provider response bodies and evidence files.
        return jsonify(schema=1,python=value['python'],windows=value['windows'],
            data_ready=value['data_ready'],tools=value['tools'],
            paths_ready={k:v['exists'] for k,v in value['paths'].items()},
            app_version=APP_VERSION,bundle_version=BUNDLE_VERSION,
            restart_required=value['restart_required'],account_count=len(manager.index['accounts']) if manager else 0,
            connected=bool(manager and manager.actual),
            authorization_events=broker.diagnostics(diagnostic_browser) if broker else [])

    @app.get('/api/auth/logs')
    def authorization_logs():
        if broker is None:
            return jsonify(schema=1, logs=[], persistent=False, available=False, scope='current_browser')
        # The local service owner may inspect all sanitized traces after a
        # restart. Authenticated LAN browsers see only their own traces.
        local = ipaddress.ip_address(request.remote_addr).is_loopback
        value = None if local else browser()
        return jsonify(schema=1, logs=broker.log.recent(value), persistent=broker.log.persistent, available=True,
                       scope='local_service' if local else 'current_browser')

    @app.post('/api/auth/reconnect')
    def reconnect():
        value=payload(('id','account_epoch'))
        with controller.lock:
            manager.require_idle()
            manager.require_selected(value.get('id'),value.get('account_epoch'))
            profile=manager.profile(value['id'])
        cookie=browser()
        ident=broker.begin(cookie,profile['provider'] if profile['provider'] in PROVIDERS else 'email',
            purpose='reconnect',selected_id=value['id'],account_epoch=value['account_epoch'])
        def restore():
            with controller.lock:
                manager.require_selected(value['id'],value['account_epoch'])
            return manager.reauthorize(profile)
        broker.complete(ident,cookie,restore)
        return jsonify(attempt=ident,state='working'),202

    @app.post('/api/auth/accounts/switch')
    def switch():
        value = payload(('id',))
        with controller.lock:
            manager.require_idle()
            profile = manager.profile(value.get('id'))
        ident = broker.begin(browser(), profile['provider'] if profile['provider'] in PROVIDERS else 'email')
        broker.complete(ident, browser(), lambda: manager.reauthorize(profile))
        return jsonify(attempt=ident, state='working'), 202

    @app.post('/api/auth/accounts/note')
    def note():
        value = payload(('id', 'note'))
        return jsonify(account=manager.note(value.get('id'), value.get('note')))

    @app.post('/api/auth/accounts/remove')
    def remove():
        value = payload(('id',))
        manager.remove(value.get('id'))
        return jsonify(removed=True)

    return broker
