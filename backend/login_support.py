"""Read the game's current local credential and describe safe login failures.

Reading PlayerPrefs never starts the game, changes its login, or makes a
network request. Credentials stay opaque and must never enter public receipts.
"""


def client_access_token(registry=None):
    if registry is None:
        try:
            import winreg as registry
        except ImportError:
            return None
    try:
        with registry.OpenKey(registry.HKEY_CURRENT_USER, r'Software\Gamfs\BrownDust II') as key:
            # Unity's PlayerPrefs hash for the SDK's neon_access_token key.
            for name in ('neon_access_token_h1862384816', 'neon_access_token'):
                try:
                    value, kind = registry.QueryValueEx(key, name)
                except FileNotFoundError:
                    continue
                if kind == registry.REG_BINARY and isinstance(value, bytes):
                    value = value.decode('utf-8').rstrip('\x00')
                elif kind != registry.REG_SZ or not isinstance(value, str):
                    continue
                value = value.strip()
                if value and len(value) <= 8192 and not any(ord(c) < 33 or ord(c) == 127 for c in value):
                    return value
    except (OSError, UnicodeError):
        pass
    return None


def login_credential(explicit=None, *, legacy=''):
    """Explicit callers win; otherwise read current PlayerPrefs on every login."""
    if explicit is not None:
        return explicit, 'explicit'
    current = client_access_token()
    return (current, 'game_client') if current else (legacy, 'legacy_config')


def login_failure_details(diagnostics):
    """Only authored messages and allow-listed numeric codes reach the UI."""
    code = diagnostics.get('error_type')
    http = diagnostics.get('http_status')
    failure = diagnostics.get('failure_type')
    if failure == 'AccountMismatch':
        return dict(category='local_validation', message='游戏客户端当前账号与正在执行任务的账号不同，已停止切换并保留原会话缓存。'
                    '请在游戏客户端登录目标账号后再继续；未发送后续任务请求。')
    if code == -15:
        source = ('当前读取的游戏客户端登录凭据' if diagnostics.get('credential_source') == 'game_client'
                  else '当前配置的游戏登录凭据')
        return dict(category='business_rejected', message=source + '已过期（业务码 -15）。'
                    '请先在官方游戏客户端完成一次登录，再点击网页登录；网页会重新读取最新凭据。未执行后续签到或任务。')
    if type(code) is int and code != 0:
        return dict(category='business_rejected', message=f'游戏服务器拒绝登录（HTTP {http if type(http) is int else "?"}，业务码 {code}）。'
                    '本次未建立新会话，未执行后续签到或任务。')
    if failure == 'SSLError':
        return dict(category='query_failed', message='登录服务器的 HTTPS／TLS 连接失败（SSLError），未取得登录业务响应。'
                    '请检查当前代理和证书连接后重新登录；未执行后续签到或任务。')
    if failure in ('ConnectTimeout', 'ReadTimeout', 'Timeout', 'ConnectionError', 'ProxyError'):
        return dict(category='query_failed', message='登录服务器连接失败或超时，未确认本次登录结果。'
                    '未自动重发，未执行后续签到或任务。')
    return dict(category='query_failed', message='本次登录未取得完整有效的会话响应；旧缓存不能作为本次登录成功的依据。'
                '未执行后续签到或任务，请查看登录请求记录。')
