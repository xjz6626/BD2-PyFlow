"""LAN access authentication is distinct from game authorization."""
import ipaddress
import secrets
import threading
import time
from flask import jsonify, redirect, render_template, request, session
from werkzeug.security import check_password_hash, generate_password_hash


def register_access(app, csrf, password=None):
    if password is not None and (not isinstance(password, str) or len(password) < 16):
        raise ValueError('BD2_WEB_PASSWORD 至少需要 16 个字符；请使用独立的网页访问密码。')
    password_hash = generate_password_hash(password) if password else None
    password = None
    app.secret_key = secrets.token_bytes(32)
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Strict')
    attempts = {}
    lock = threading.Lock()

    def local():
        try: return ipaddress.ip_address(request.remote_addr).is_loopback
        except (ValueError, TypeError): return False

    @app.get('/access')
    def access_page():
        return render_template('web-access.html', csrf=csrf, enabled=bool(password_hash))

    @app.post('/api/access/login')
    def access_login():
        if not password_hash:
            return jsonify(error='未启用局域网访问。请在服务端设置独立的 BD2_WEB_PASSWORD（至少 16 字符）后重启。'), 403
        with lock:
            now = time.monotonic()
            for key in list(attempts):
                attempts[key] = [t for t in attempts[key] if now-t < 300]
                if not attempts[key]: del attempts[key]
            key = request.remote_addr
            if len(attempts) >= 256 and key not in attempts or len(attempts.get(key, [])) >= 5:
                return jsonify(error='网页访问密码尝试过于频繁，请 5 分钟后再试。'), 429
            attempts.setdefault(key, []).append(now)
        value = request.get_json(silent=True)
        candidate = value.get('password') if isinstance(value, dict) else None
        if not isinstance(candidate, str) or len(candidate) > 512 or not check_password_hash(password_hash, candidate):
            return jsonify(error='网页访问密码不正确，请向本机服务的部署者确认。'), 403
        session.clear()
        session['web_access'] = True
        return jsonify(authorized=True)

    @app.post('/api/access/logout')
    def access_logout():
        session.clear()
        return jsonify(authorized=False)

    def guard():
        if local(): return None
        if request.path in ('/access', '/api/access/login', '/static/web-access.js', '/static/app.css'): return None
        if password_hash and session.get('web_access') is True: return None
        if request.path.startswith('/api/'):
            return jsonify(error='需要先通过独立的网页访问认证；游戏账号授权不能代替此认证。', code='web_access_required'), 401
        return redirect('/access')
    return guard
