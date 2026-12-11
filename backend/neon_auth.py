"""Official Firebase/NEON identity exchange, without an installed game.

URLs and form schemas were checked against the shipped SDK and official web
shop. Application protocol parameters are distinct from personal credentials.
Never log request bodies, provider tokens, response bodies or transport errors.
"""
import base64
import gzip
import json
import platform
import re
import secrets
import ssl
import time
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPSHandler, HTTPRedirectHandler

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad
from auth_diagnostics import ENDPOINTS, ROUTES, event, response_code, error_type

FIREBASE_CONFIG = 'https://signin.browndust2.global/__/firebase/init.json'
NEON = 'https://www.neonapi.com'
HOSTS = {'signin.browndust2.global', 'identitytoolkit.googleapis.com',
         'securetoken.googleapis.com', 'www.neonapi.com', 'api.bd2.pmang.cloud', 'mt.bd2.pmang.cloud'}
PROTOCOL_PATH = Path(__file__).with_name('login_protocol.private.json')
PROVIDERS = ('google', 'apple', 'email', 'guest')


class LoginError(ValueError):
    def __init__(self, code, message, *, diagnostics=None):
        super().__init__(message)
        self.code = code
        self.diagnostics = diagnostics if isinstance(diagnostics, dict) else {}


def http_failure(error, endpoint, started):
    """Inspect a bounded error envelope; retain only public enum/numeric codes."""
    official = ''
    try:
        raw = error.read(16385)
        if len(raw) <= 16384: official = response_code(json.loads(raw))
    except (IncompleteRead, OSError, ValueError, TypeError, UnicodeError, RecursionError):
        pass
    finally:
        error.close()
    unavailable = error.code == 404 and endpoint in ('neon_webtoken', 'neon_firebase', 'neon_guest', 'neon_email_login')
    code = ('rate_limited' if error.code == 429 else
            'authorization_endpoint_unavailable' if unavailable else 'authorization_rejected')
    details = dict(endpoint=endpoint, http_status=error.code, code=code, error_type='HTTPError',
                   duration_ms=int((time.monotonic()-started)*1000))
    if official: details['official_code'] = official
    event('request_failed', **details)
    label = ENDPOINTS.get(endpoint, '官方授权请求')
    hint = ('请稍后再试，不会自动重发。' if error.code == 429 else
            '请保留本次诊断编号供排查，先不要连续重新授权。')
    if unavailable:
        hint = '游戏授权接口当前不可用，需要检查项目的接口适配；重新选择 Google 账号或重复提交验证码不能解决。'
    elif official in ('INVALID_ID_TOKEN', 'TOKEN_EXPIRED', 'INVALID_REFRESH_TOKEN', 'INVALID_GRANT'):
        hint = '身份授权已失效或不完整，请重新完成原登录方式。'
    elif official.startswith('API_KEY_') or official in ('INVALID_API_KEY', 'PROJECT_NOT_FOUND'):
        hint = '应用级身份服务配置被限制，需要维护者检查配置；反复重新授权不能解决。'
    return LoginError(code, f'{label}'+('不可用' if unavailable else '被官方拒绝')+f'（HTTP {error.code}'+
        (f'，官方代码 {official}' if official else '')+'）。'+hint, diagnostics=details)


class FixedRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise LoginError('unexpected_redirect', '授权服务器返回了非预期跳转，请稍后重试。')


class JsonTransport:
    """Use Windows/system trust roots; never turn off TLS verification."""
    def __init__(self):
        self.opener = build_opener(HTTPSHandler(context=ssl.create_default_context()), FixedRedirects())

    def __call__(self, url, *, data=None, form=False, method=None, headers=None):
        parts = urlsplit(url)
        endpoint = ROUTES.get((parts.hostname, parts.path))
        if parts.scheme != 'https' or parts.hostname not in HOSTS or parts.username or parts.password:
            raise LoginError('invalid_destination', '授权服务器地址校验失败，未发送请求。')
        payload = None
        request_headers = {'Accept': 'application/json', 'User-Agent': 'BD2-PyFlow/1'}
        if data is not None:
            payload = (urlencode(data) if form else json.dumps(data)).encode('utf-8')
            request_headers['Content-Type'] = ('application/x-www-form-urlencoded' if form else 'application/json')
        request_headers.update(headers or {})
        started = time.monotonic()
        status = None
        event('request_started', endpoint=endpoint)
        try:
            request = Request(url, data=payload, headers=request_headers, method=method)
            with self.opener.open(request, timeout=25) as response:
                status = response.status
                raw = response.read(2 * 1024 * 1024 + 1)
                if response.headers.get('Content-Encoding') == 'gzip':
                    raw = gzip.decompress(raw)
            if len(raw) > 2 * 1024 * 1024:
                raise ValueError()
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise ValueError()
            fields = dict(endpoint=endpoint, http_status=status, duration_ms=int((time.monotonic()-started)*1000))
            official = response_code(value)
            if official: fields['official_code'] = official
            event('request_completed', **fields)
            return value
        except HTTPError as error:
            raise http_failure(error, endpoint, started) from None
        except (IncompleteRead, URLError, ssl.SSLError, TimeoutError, OSError) as error:
            details = dict(endpoint=endpoint, code='network_error', error_type=error_type(error), http_status=status,
                           duration_ms=int((time.monotonic()-started)*1000))
            event('request_failed', **details)
            raise LoginError('network_error', ENDPOINTS.get(endpoint, '官方授权服务')+'连接失败，请检查网络、代理和系统证书后重试；不会自动重发。', diagnostics=details) from None
        except LoginError as error:
            event('request_failed', endpoint=endpoint, code=error.code, error_type='LoginError',
                  duration_ms=int((time.monotonic()-started)*1000))
            raise
        except (ValueError, UnicodeError, EOFError):
            event('request_failed', endpoint=endpoint, code='invalid_response', error_type='InvalidResponse',
                  duration_ms=int((time.monotonic()-started)*1000))
            raise LoginError('invalid_response', '官方授权响应格式发生变化，请更新项目后重试。') from None


def load_protocol(path=None):
    try:
        value = json.loads(Path(path or PROTOCOL_PATH).read_text('utf-8'))
        keys = {'schema', 'app_id', 'app_key', 'app_secret', 'game_fixed_key'}
        if set(value) != keys or value['schema'] != 1 or str(value['app_id']) != '5063':
            raise ValueError()
        if any(not isinstance(value[k], str) or not value[k] or len(value[k]) > 512
               for k in ('app_key', 'app_secret', 'game_fixed_key')):
            raise ValueError()
        if len(value['game_fixed_key'].encode()) not in (16, 24, 32):
            raise ValueError()
        return value
    except (OSError, ValueError, TypeError, KeyError):
        raise LoginError('protocol_missing', '缺少应用级登录协议参数。请使用完整发行包，或由维护者运行登录参数准备工具；不需要填写个人令牌。') from None


def encrypt_payload(raw, key):
    cipher = AES.new(key.encode(), AES.MODE_CBC, b'\0' * 16)
    return base64.b64encode(cipher.encrypt(pad(base64.b64encode(raw), 16))).decode('ascii')


def decrypt_payload(raw, key):
    cipher = AES.new(key.encode(), AES.MODE_CBC, b'\0' * 16)
    return base64.b64decode(unpad(cipher.decrypt(base64.b64decode(raw)), 16), validate=True)


class NeonAuthClient:
    def __init__(self, *, transport=None, protocol=None, installation_id=None):
        self.transport = transport or JsonTransport()
        self._protocol = protocol
        self.installation_id = installation_id or secrets.token_hex(16)
        self._firebase = None

    @property
    def protocol(self):
        return self._protocol if self._protocol is not None else load_protocol()

    def firebase_config(self):
        if self._firebase is None:
            value = self.transport(FIREBASE_CONFIG)
            if value.get('projectId') != 'browndust2-839cf' or value.get('authDomain') not in ('signin.browndust2.global', 'browndust2-839cf.firebaseapp.com'):
                raise LoginError('firebase_config_changed', '官方身份项目配置发生变化，请更新项目后重试。')
            fields = ('apiKey', 'appId', 'authDomain', 'projectId', 'storageBucket', 'messagingSenderId')
            if not all(isinstance(value.get(k), str) and value[k] for k in fields[:4]):
                raise LoginError('firebase_config_missing', '官方身份配置不完整，请稍后重试。')
            self._firebase = {k: value[k] for k in fields if k in value}
        return dict(self._firebase)

    def authorized_domains(self):
        config = self.firebase_config()
        value = self.transport('https://identitytoolkit.googleapis.com/v1/projects?' + urlencode({'key': config['apiKey']}))
        return value.get('authorizedDomains', [])

    def validate_firebase(self, id_token, provider):
        if provider not in ('google', 'apple', 'guest') or not isinstance(id_token, str) or not 20 <= len(id_token) <= 16384:
            raise LoginError('invalid_identity', '身份授权结果无效，请重新登录。')
        config = self.firebase_config()
        value = self.transport('https://identitytoolkit.googleapis.com/v1/accounts:lookup?' + urlencode({'key': config['apiKey']}),
                               data={'idToken': id_token})
        users = value.get('users', [])
        if not isinstance(users, list) or len(users) != 1 or not users[0].get('localId'):
            raise LoginError('invalid_identity', '官方未确认该身份，请重新授权。')
        user = users[0]
        providers = user.get('providerUserInfo', [])
        try:
            part = id_token.split('.')[1]
            claims = json.loads(base64.urlsafe_b64decode(part + '=' * (-len(part) % 4)))
            sign_in_provider = claims.get('firebase', {}).get('sign_in_provider')
        except (ValueError, IndexError, TypeError):
            raise LoginError('invalid_identity', '官方身份令牌格式不完整，请重新授权。') from None
        if provider == 'guest':
            # lookup verifies the token; its signed claims must describe an
            # anonymous Firebase identity, never another provider's token.
            if providers or sign_in_provider != 'anonymous':
                raise LoginError('provider_mismatch', '访客授权与返回身份不一致，未登录游戏。')
            return {'uid': user['localId'], 'provider': provider}
        identity = next((p for p in providers if p.get('providerId') == provider + '.com'), None)
        if not identity or not identity.get('rawId') or sign_in_provider != provider+'.com':
            raise LoginError('provider_mismatch', '所选登录方式与官方返回身份不一致，请重新授权。')
        return {'uid': user['localId'], 'provider': provider, 'provider_uid': identity['rawId']}

    def refresh_firebase(self, refresh_token, expected_uid):
        config = self.firebase_config()
        value = self.transport('https://securetoken.googleapis.com/v1/token?' + urlencode({'key': config['apiKey']}),
                               data={'grant_type': 'refresh_token', 'refresh_token': refresh_token}, form=True)
        if value.get('user_id') != expected_uid or not value.get('id_token'):
            raise LoginError('refresh_identity_mismatch', '续期身份不一致，已停止；请重新授权。')
        return value

    def _common(self):
        p = self.protocol
        return dict(app_id=str(p['app_id']), app_key=p['app_key'], app_secret=p['app_secret'],
                    udid=self.installation_id, device_cd='WINPC', locale='KR')

    def _game_auth_fields(self):
        # NeonAuthService.LoginAsync in the current shipped SDK. These are
        # installation properties, never another user's captured device data.
        return {**self._common(), 'platform_cd': 'WINDOWS', 'device_cd': 'WINDOWS',
                'os_ver': platform.release(), 'app_signature': '', 'jailbreak_yn': 'N',
                'ad_yn': 'N', 'ad_night_yn': 'N', 'mob_svc_yn': 'N',
                'privacy_yn': 'N', 'release_ymd': '230307'}

    @staticmethod
    def _package_headers(package):
        return {'x-neo-package-name': package, 'x-neo-package-version': '1.0.0',
                'x-neo-app-store': 'GooglePlay'}

    def _result(self, value):
        nested_error = isinstance(value.get('value'), dict) and bool(value['value'].get('error'))
        if str(value.get('result_code')) != '000' or nested_error:
            code = str(value.get('result_code', ''))
            safe = response_code(value) or 'UNKNOWN'
            details = dict(http_status=200, official_code=safe)
            if code in ('PIN_CODE_NOT_MATCHED_ERROR', 'PIN_CODE_NOT_FOUND_ERROR', 'LIMIT_EXCEEDED_ERROR'):
                raise LoginError('invalid_code', '验证码错误、已过期或尝试次数过多（官方代码 '+safe+'），请重新获取验证码。', diagnostics=details)
            raise LoginError('neon_rejected', 'NEON 未接受本次授权（官方代码 '+safe+'）。请保留诊断编号供排查；未执行签到或游戏任务。', diagnostics=details)
        return value.get('value')

    def _access_token(self, response):
        value = self._result(response)
        if (not isinstance(value, dict) or not isinstance(value.get('access_token'), str)
                or not 1 <= len(value['access_token']) <= 16384):
            raise LoginError('missing_access_token', '官方未返回完整游戏授权，请重新登录。')
        return value['access_token']

    def firebase_login(self, id_token, provider, *, expected_uid=None):
        identity = self.validate_firebase(id_token, provider)
        if expected_uid and identity['uid'] != expected_uid:
            raise LoginError('identity_changed', '授权身份发生变化，请重新选择账号。')
        # NeonAuthFirebaseInternal.LoginAndLinkAsync: the game consumes the
        # verified Firebase JWT directly. The shop's /weblogin/account token
        # and historical /login/webtoken route are not part of this flow.
        body = {**self._game_auth_fields(), 'provider_jwt': id_token,
                'provider': 'GUEST' if provider == 'guest' else 'FIREBASE'}
        if provider != 'guest':
            body['provider_user_srl'] = identity['uid']
        package = 'neon.auth.firebase' + ('' if provider == 'guest' else '.' + provider)
        token = self._access_token(self.transport(NEON + '/api/accounts/v3/firebase/login',
            form=True, headers=self._package_headers(package), data=body))
        return token, identity

    @staticmethod
    def email_address(email):
        if not isinstance(email, str) or len(email) > 254 or not re.fullmatch(r'[^\s@\x00-\x1f]+@[^\s@\x00-\x1f]+\.[^\s@\x00-\x1f]+', email):
            raise LoginError('invalid_email', '请输入完整有效的邮箱地址。')
        return email.strip()

    def send_email(self, email, language='cn'):
        email = self.email_address(email)
        language = {'cn': 'cn', 'tw': 'tw', 'en': 'en', 'jp': 'ja', 'kr': 'ko'}.get(language, 'cn')
        self.protocol  # Fail before sending an unusable verification email.
        value = self.transport(NEON + '/api/accounts/v3/weblogin/sendAuthEmail',
                               data={'email': email, 'lang': language, 'app_id': '5063'}, form=True)
        if value.get('value') != 'SUCCESS':
            raise LoginError('email_not_sent', '官方未确认验证码已发送，请检查邮箱或稍后再试。')

    def email_login(self, email, code):
        email = self.email_address(email)
        if not isinstance(code, str) or not re.fullmatch(r'[0-9]{6}', code):
            raise LoginError('invalid_code', '请输入邮件中的六位验证码。')
        # NeonAuthEmailInternal.LoginWithVerifyPinCodeAsync uses the game
        # endpoint directly; never redeem the same PIN twice through fallbacks.
        return self._access_token(self.transport(NEON + '/api/accounts/v3/weblogin/login/emailpincode',
            form=True, headers=self._package_headers('neon.auth.email'),
            data={**self._game_auth_fields(), 'email': email, 'pin_number': code}))

    def server_version(self):
        import protos_pb2 as pb
        from config import APP_VERSION, BUNDLE_VERSION, get_default_headers
        from google.protobuf.message import DecodeError
        request = pb.MaintenanceInfoRequest(market_type=4, version=APP_VERSION, bundle_version=BUNDLE_VERSION)
        started = time.monotonic()
        event('request_started', endpoint='game_version')
        # Public game config uses base64 protobuf, not the encrypted login wire.
        fetch = getattr(self.transport, 'maintenance', None)
        status = 200
        if fetch:
            value = fetch(request)
        else:
            req = Request('https://mt.bd2.pmang.cloud/MaintenanceInfo',
                data=base64.b64encode(request.SerializeToString()), headers=get_default_headers(), method='PUT')
            try:
                with self.transport.opener.open(req, timeout=25) as response:
                    status = response.status
                    value = json.loads(response.read(2 * 1024 * 1024))
            except HTTPError as error:
                raise http_failure(error, 'game_version', started) from None
            except (IncompleteRead, OSError, ValueError, URLError, ssl.SSLError) as error:
                event('request_failed', endpoint='game_version', code='version_check_failed', error_type=error_type(error),
                      duration_ms=int((time.monotonic()-started)*1000))
                raise LoginError('version_check_failed', '无法读取官方版本信息，请检查网络后重新验证账号。') from None
        event('request_completed', endpoint='game_version', http_status=status, official_code=response_code(value),
              duration_ms=int((time.monotonic()-started)*1000))
        try:
            if value.get('errorType') != 0: raise ValueError()
            info = pb.MaintenanceInfoResponse.FromString(base64.b64decode(value['data'], validate=True)).market_info
            if not re.fullmatch(r'\d+\.\d+\.\d+', info.version) or not re.fullmatch(r'\d{10,20}', info.bundle_version): raise ValueError()
            return {'app_version': info.version, 'bundle_version': info.bundle_version}
        except (ValueError, KeyError, TypeError, DecodeError):
            raise LoginError('version_check_failed', '官方版本响应不完整，请更新项目后重试。') from None

    def game_login(self, access_token, *, version=None, retry_incomplete=False):
        import protos_pb2 as pb
        from config import get_default_headers
        from google.protobuf.message import DecodeError
        version = version or self.server_version()
        request = pb.LoginUserRequest(seq=int(time.time()), access_token=access_token,
                                      market_type=4, version=version['app_version'], user_os='pc', language_type=1)
        request.env_info.is_live = True
        request.env_info.use_sdk = True
        headers = get_default_headers()
        headers.update(b2_app_version=version['app_version'],b2_bundle_version=version['bundle_version'])
        # LoginUser's response cookie is part of the session, kept only in the
        # protected result. A tiny custom transport also supports offline tests.
        transport = getattr(self.transport, 'game_login', None)
        for attempt in range(2 if retry_incomplete else 1):
            raw = encrypt_payload(request.SerializeToString(), self.protocol['game_fixed_key'])
            started = time.monotonic()
            event('request_started', endpoint='game_login')
            status = None
            try:
                if transport:
                    value, cookie = transport(raw, headers)
                    status = 200
                else:
                    req = Request('https://api.bd2.pmang.cloud/LoginUser', data=raw.encode(),
                                  headers=headers, method='PUT')
                    with self.transport.opener.open(req, timeout=35) as response:
                        status = response.status
                        cookie = response.headers.get('Set-Cookie', '')
                        value = json.loads(response.read(4 * 1024 * 1024))
            except HTTPError as error:
                raise http_failure(error, 'game_login', started) from None
            except LoginError:
                raise
            except (IncompleteRead, OSError, ValueError, URLError, ssl.SSLError) as error:
                details = dict(endpoint='game_login', code='game_connection_failed', error_type=error_type(error),
                               http_status=status, duration_ms=int((time.monotonic()-started)*1000))
                event('request_failed', **details)
                # Only a truncated HTTP 200 body can repeat the already authorized session read.
                if retry_incomplete and attempt == 0 and status == 200 and isinstance(error, IncompleteRead):
                    time.sleep(1)
                    request.seq = max(request.seq+1, int(time.time()))
                    continue
                message = ('游戏登录响应传输中断，未取得完整的游戏账户数据。' if isinstance(error, IncompleteRead)
                           else '身份已授权，但游戏会话未建立。请检查网络和版本后重新验证；未执行签到或任务。')
                raise LoginError('game_connection_failed', message, diagnostics=details) from None
            break
        event('request_completed', endpoint='game_login', http_status=status, official_code=response_code(value),
              duration_ms=int((time.monotonic()-started)*1000))
        code = value.get('errorType')
        if type(code) is not int:
            raise LoginError('invalid_response','游戏登录响应格式不完整，请更新项目后重试。')
        if code == -15:
            raise LoginError('authorization_expired', '游戏授权已过期，请重新完成网页登录。')
        if code == 1:
            raise LoginError('role_required', '此身份尚无游戏角色。原版首次注册还包含地区、条款和年龄验证，当前网页不会跳过这些流程或自动创建角色；请先通过官方完成首次注册，再使用同一身份登录。')
        if code != 0:
            raise LoginError('game_login_rejected', '游戏服务器未接受本次登录，请检查账号资格和版本兼容；未执行签到或任务。')
        try:
            login = pb.LoginUserResponse.FromString(decrypt_payload(value['data'], self.protocol['game_fixed_key']))
            if not cookie or not login.HasField('user_info') or login.user_info.owner_index <= 0 or not login.user_info.user_key:
                raise ValueError()
        except (ValueError, KeyError, TypeError, DecodeError):
            raise LoginError('game_identity_missing', '尚未取得已有游戏角色的完整身份。项目不会自动创建角色，请确认所用账号和版本。') from None
        if login.needs_age_verification:
            raise LoginError('age_verification_required', '该角色需要完成官方年龄验证。请先通过官方完成验证，再回到网页重新授权；未开放游戏操作。')
        user = login.user_info
        return {'user_key': user.user_key, 'session_cookie': cookie,
                'owner_index': str(user.owner_index), 'timestamp': time.time(), 'version': version}, login
