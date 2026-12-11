"""Bounded authorization traces with an allowlist at the disk/API boundary.

Never accept URLs, headers, request/response bodies, exception messages, email,
account identifiers, authorization material or arbitrary client dictionaries.
This sink intentionally does not use Python logging (disabled by WebUI).
"""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
from pathlib import Path
import re
import secrets
import threading
import time

STAGES = frozenset(('authorization_started', 'validation_started', 'validation_failed',
    'authorization_verified', 'activation_completed', 'activation_failed',
    'authorization_cancelled', 'request_started', 'request_completed', 'request_failed',
    'popup_opened', 'popup_received', 'popup_failed', 'popup_closed_waiting',
    'popup_recovered', 'popup_result_missing', 'credentials_submitted', 'email_sent'))
ENDPOINTS = {
    'firebase_config': '官方身份组件配置', 'firebase_domains': '授权来源检查',
    'firebase_lookup': 'Firebase 身份核验', 'firebase_refresh': 'Firebase 授权续期',
    'neon_account': 'NEON 身份交换', 'neon_webtoken': 'NEON 游戏授权交换',
    'neon_firebase': 'NEON Firebase 游戏授权', 'neon_email_login': 'NEON 邮箱游戏授权',
    'neon_guest': 'NEON 访客授权', 'neon_email_send': '官方邮箱验证码发送',
    'neon_email_verify': '官方邮箱验证码核验', 'game_version': '游戏版本检查',
    'game_login': '游戏角色只读登录', 'account_save': '本机账号保存',
    'local_request': '本机授权参数与状态检查',
}
ROUTES = {
    ('signin.browndust2.global', '/__/firebase/init.json'): 'firebase_config',
    ('identitytoolkit.googleapis.com', '/v1/projects'): 'firebase_domains',
    ('identitytoolkit.googleapis.com', '/v1/accounts:lookup'): 'firebase_lookup',
    ('securetoken.googleapis.com', '/v1/token'): 'firebase_refresh',
    ('www.neonapi.com', '/api/accounts/v3/weblogin/account'): 'neon_account',
    ('www.neonapi.com', '/api/accounts/v3/weblogin/login/webtoken'): 'neon_webtoken',
    ('www.neonapi.com', '/api/accounts/v3/firebase/login'): 'neon_firebase',
    ('www.neonapi.com', '/api/accounts/v3/weblogin/sendAuthEmail'): 'neon_email_send',
    ('www.neonapi.com', '/api/accounts/v3/weblogin/login/web/emailpincode'): 'neon_email_verify',
    ('www.neonapi.com', '/api/accounts/v3/weblogin/login/emailpincode'): 'neon_email_login',
    ('mt.bd2.pmang.cloud', '/MaintenanceInfo'): 'game_version',
    ('api.bd2.pmang.cloud', '/LoginUser'): 'game_login',
}
OFFICIAL_CODES = frozenset(('INVALID_ID_TOKEN', 'TOKEN_EXPIRED', 'USER_DISABLED',
    'USER_NOT_FOUND', 'INVALID_REFRESH_TOKEN', 'INVALID_GRANT', 'INVALID_API_KEY',
    'API_KEY_INVALID', 'API_KEY_EXPIRED', 'API_KEY_HTTP_REFERRER_BLOCKED',
    'API_KEY_SERVICE_BLOCKED', 'API_KEY_IP_ADDRESS_BLOCKED', 'PERMISSION_DENIED',
    'INVALID_ARGUMENT', 'TOO_MANY_ATTEMPTS_TRY_LATER', 'QUOTA_EXCEEDED',
    'OPERATION_NOT_ALLOWED', 'PROJECT_NOT_FOUND', 'CONFIGURATION_NOT_FOUND',
    'MISSING_REFRESH_TOKEN', 'CREDENTIAL_TOO_OLD_LOGIN_AGAIN',
    'PIN_CODE_NOT_MATCHED_ERROR', 'PIN_CODE_NOT_FOUND_ERROR', 'LIMIT_EXCEEDED_ERROR',
    'INVALID_TOKEN', 'INVALID_APP_ID', 'INVALID_APP_KEY', 'INVALID_APP_SECRET',
    'INVALID_PARAMETER', 'INVALID_PROVIDER', 'UNAUTHORIZED', 'FORBIDDEN', 'FAIL', 'UNKNOWN'))
ERROR_CODES = frozenset(('authorization_expired', 'authorization_rejected', 'rate_limited',
    'authorization_endpoint_unavailable',
    'network_error', 'invalid_response', 'invalid_destination', 'unexpected_redirect',
    'protocol_missing', 'firebase_config_changed', 'firebase_config_missing',
    'invalid_identity', 'provider_mismatch', 'refresh_identity_mismatch', 'identity_changed',
    'invalid_code', 'neon_rejected', 'invalid_web_token', 'missing_access_token',
    'invalid_email', 'email_not_sent', 'version_check_failed', 'game_connection_failed',
    'role_required', 'game_login_rejected', 'game_identity_missing', 'age_verification_required',
    'account_busy', 'account_context_invalid', 'account_corrupt', 'account_missing',
    'identity_mismatch', 'invalid_note', 'invalid_owner', 'invalid_store',
    'reauthorization_needed', 'protected_storage', 'internal_error',
    'attempt_expired', 'attempt_used', 'auth_unavailable', 'browser_required', 'email_cooldown',
    'email_send_required', 'guest_confirmation', 'invalid_content_paths', 'invalid_provider',
    'invalid_request', 'local_configuration_only', 'not_verified', 'origin_not_allowed',
    'auth/popup-blocked', 'auth/popup-closed-by-user', 'auth/cancelled-popup-request',
    'auth/unauthorized-domain', 'auth/operation-not-allowed', 'auth/network-request-failed',
    'auth/web-storage-unsupported', 'auth/too-many-requests',
    'auth/account-exists-with-different-credential', 'auth/user-disabled',
    'auth/invalid-api-key', 'auth/app-not-authorized', 'auth/invalid-credential',
    'auth/credential-already-in-use'))
ERROR_TYPES = frozenset(('HTTPError', 'URLError', 'SSLError', 'TimeoutError',
    'OSError', 'ConnectionError', 'IncompleteRead', 'InvalidResponse', 'LoginError', 'AuthStoreError', 'UnexpectedError'))
_CURRENT = ContextVar('bd2_authorization_diagnostic', default=None)
MAX_FILE_BYTES = 512 * 1024


def official_code(value):
    if type(value) is int and -99999999 <= value <= 99999999:
        return str(value)
    if isinstance(value, str):
        if value in OFFICIAL_CODES or re.fullmatch(r'-?\d{1,8}', value):
            return value
    return 'UNKNOWN'


def response_code(value):
    if not isinstance(value, dict):
        return ''
    # Some NEON HTTP errors wrap {code: FAIL, error: ...} inside a nominal
    # result_code 000 envelope. Do not report that outer default as success.
    nested = value.get('value')
    if value.get('result_code') == '000' and isinstance(nested, dict) and nested.get('error'):
        return official_code(nested.get('code'))
    for key in ('result_code', 'errorType'):
        if key in value:
            return official_code(value[key])
    error = value.get('error')
    if isinstance(error, dict):
        details = error.get('details')
        for detail in details if isinstance(details, list) else []:
            if isinstance(detail, dict) and official_code(detail.get('reason')) != 'UNKNOWN':
                return official_code(detail['reason'])
        message = error.get('message')
        # Firebase sometimes appends human text. Only an exact known prefix
        # is retained; the description/metadata is never logged.
        if isinstance(message, str):
            candidate = message.split(' : ', 1)[0]
            if candidate in OFFICIAL_CODES:
                return candidate
        if isinstance(error.get('status'), str) and error['status'] in OFFICIAL_CODES:
            return error['status']
    return ''


def error_type(error):
    name = type(error).__name__
    return name if name in ERROR_TYPES else 'UnexpectedError'


def event(stage, **fields):
    current = _CURRENT.get()
    if current:
        sink, trace, browser, provider = current
        sink.emit(trace, browser, provider, stage, **fields)


def sanitize(row, *, internal=False):
    if not isinstance(row, dict) or not isinstance(row.get('stage'), str) or row['stage'] not in STAGES:
        return None
    trace, ident, browser = row.get('trace_id'), row.get('event_id'), row.get('browser_hash')
    if not isinstance(trace, str) or not re.fullmatch(r'[a-f0-9]{24}', trace): return None
    if not isinstance(ident, str) or not re.fullmatch(r'[a-f0-9]{16}', ident): return None
    if not isinstance(browser, str) or not re.fullmatch(r'[a-f0-9]{64}', browser): return None
    stamp = row.get('timestamp')
    if type(stamp) is not int or not 0 <= stamp < 10**14: return None
    provider = row.get('provider')
    if provider not in ('google', 'apple', 'email', 'guest', 'environment'): return None
    result = dict(timestamp=stamp, event_id=ident, trace_id=trace, provider=provider, stage=row['stage'])
    endpoint = row.get('endpoint')
    if isinstance(endpoint, str) and endpoint in ENDPOINTS: result['endpoint'] = endpoint
    code = row.get('code')
    if isinstance(code, str) and code in ERROR_CODES: result['code'] = code
    external = row.get('official_code')
    if external is not None: result['official_code'] = official_code(external)
    for key, lower, upper in (('http_status', 100, 599), ('duration_ms', 0, 3600000)):
        if type(row.get(key)) is int and lower <= row[key] <= upper: result[key] = row[key]
    if isinstance(row.get('error_type'), str) and row['error_type'] in ERROR_TYPES: result['error_type'] = row['error_type']
    if internal: result['browser_hash'] = browser
    return result


class AuthLog:
    def __init__(self, directory):
        self.path = Path(directory)/'authorization.jsonl'
        self.previous = self.path.with_suffix('.previous.jsonl')
        self.lock = threading.RLock()
        self.memory = deque(maxlen=256)
        self.persistent = True

    @contextmanager
    def scope(self, trace, browser, provider):
        token = _CURRENT.set((self, trace, browser, provider))
        try: yield
        finally: _CURRENT.reset(token)

    def emit(self, trace, browser, provider, stage, **fields):
        row = sanitize(dict(timestamp=int(time.time()*1000), event_id=secrets.token_hex(8),
            trace_id=trace, browser_hash=hashlib.sha256(browser.encode()).hexdigest(),
            provider=provider, stage=stage, **fields), internal=True)
        if row is None: return
        encoded = (json.dumps(row, ensure_ascii=True, separators=(',', ':'))+'\n').encode('utf-8')
        with self.lock:
            self.memory.append(row)
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if self.path.exists() and self.path.stat().st_size+len(encoded) > MAX_FILE_BYTES:
                    self.path.replace(self.previous)
                with self.path.open('ab') as output:
                    output.write(encoded)
                self.persistent = True
            except OSError:
                # Diagnostics must not interrupt authorization. Expose this
                # state explicitly in the UI; never print filesystem errors.
                self.persistent = False

    def recent(self, browser=None, *, limit=120):
        digest = hashlib.sha256(browser.encode()).hexdigest() if browser else None
        with self.lock:
            records = {}
            for path in (self.previous, self.path):
                try:
                    with path.open('rb') as source:
                        raw = source.read(MAX_FILE_BYTES+1)
                    if len(raw) > MAX_FILE_BYTES: continue
                    for line in raw.splitlines():
                        if len(line) > 2048: continue
                        try: row = sanitize(json.loads(line), internal=True)
                        except (ValueError, TypeError, RecursionError): continue
                        if row: records[row['event_id']] = row
                except FileNotFoundError: pass
                except OSError: self.persistent = False
            records.update({row['event_id']: row for row in self.memory})
            selected = sorted((row for row in records.values() if not digest or row['browser_hash'] == digest),
                              key=lambda row: row['timestamp'])[-max(1, min(500, limit)):]
            return [sanitize(row) for row in selected]
