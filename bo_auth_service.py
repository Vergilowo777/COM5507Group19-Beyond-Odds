"""Loopback-only Beyond Odds authentication service for Nginx."""
from hmac import compare_digest
from html import escape
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
import json
from pathlib import Path
import secrets
import socketserver
from threading import BoundedSemaphore
from urllib.parse import parse_qs
from wsgiref.simple_server import WSGIServer, WSGIRequestHandler, make_server

import bo_auth_store as store

HOST = "beyondoddslab.duckdns.org"
ORIGIN = "https://" + HOST
TEMPLATE = Path(__file__).with_name("bo_login.html")
HASH_SLOTS = BoundedSemaphore(2)


class LocalServer(socketserver.ThreadingMixIn, WSGIServer):
    daemon_threads = True
    request_queue_size = 32


class Handler(WSGIRequestHandler):
    def get_environ(self):
        self.connection.settimeout(15)
        return super().get_environ()

    def log_message(self, format, *args):
        # Avoid logging cookies, input, and form payloads.
        pass


def cookies(environ):
    values = SimpleCookie()
    try:
        values.load(environ.get("HTTP_COOKIE", ""))
    except CookieError:
        return {}
    return {k: v.value for k, v in values.items()}


def cookie(name, value, age, same_site):
    return ("Set-Cookie", f"{name}={value}; Path=/; Max-Age={age}; Secure; HttpOnly; SameSite={same_site}")


def reply(start, code, data=b"", headers=(), mime="text/plain; charset=utf-8"):
    start(f"{code} {HTTPStatus(code).phrase}", [
        ("Content-Type", mime), ("Content-Length", str(len(data))),
        ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
        ("Referrer-Policy", "no-referrer"), *headers,
    ])
    return [data]


def json_reply(start, code, payload, headers=()):
    return reply(start, code, json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers,
                 "application/json; charset=utf-8")


def redirect(start, location, headers=()):
    return reply(start, 303, headers=[("Location", location), *headers])


def form(environ):
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
        if not 0 <= length <= 8192:
            raise ValueError
        if environ.get("CONTENT_TYPE", "").split(";", 1)[0] != "application/x-www-form-urlencoded":
            raise ValueError
        values = parse_qs(environ["wsgi.input"].read(length).decode("utf-8"),
                          keep_blank_values=True, max_num_fields=8)
        return {k: v[0] for k, v in values.items()}
    except (UnicodeError, ValueError, OSError):
        return {}


def valid_origin(environ):
    return (environ.get("HTTP_ORIGIN", ORIGIN) == ORIGIN
            and environ.get("HTTP_SEC_FETCH_SITE", "same-origin") in {"same-origin", "none"})


def login_page(start):
    nonce = secrets.token_urlsafe(24)
    proof = secrets.token_urlsafe(32)
    page = TEMPLATE.read_text(encoding="utf-8").replace("__NONCE__", nonce).replace("__LOGIN_PROOF__", escape(proof))
    csp = ("default-src 'none'; "
           f"script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
           "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
    return reply(start, 200, page.encode("utf-8"),
                 [("Content-Security-Policy", csp), cookie(store.CSRF_COOKIE, proof, 1800, "Strict")],
                 "text/html; charset=utf-8")


def login(environ, start, browser):
    fields = form(environ)
    proof = browser.get(store.CSRF_COOKIE, "")
    submitted = fields.get("csrf", "")
    if not valid_origin(environ) or not store.OPAQUE.fullmatch(proof) or not secrets.compare_digest(proof.encode(), submitted.encode()):
        return json_reply(start, 403, {"message": "登录页面已过期，请刷新后重试。"})
    username = store.normalized(fields.get("identity", ""))
    password = fields.get("password", "")
    errors = {}
    if not username:
        errors["identity"] = "请输入邮箱或用户名。"
    elif "@" in username and not store.valid_email(username):
        errors["identity"] = "请输入有效的邮箱地址。"
    elif len(username) > 254:
        errors["identity"] = "邮箱或用户名过长。"
    if not password:
        errors["password"] = "请输入密码。"
    elif len(password.encode("utf-8")) > 256:
        errors["password"] = "密码过长。"
    if errors:
        return json_reply(start, 400, {"fields": errors})
    if not HASH_SLOTS.acquire(blocking=False):
        return json_reply(start, 503, {"message": "登录服务繁忙，请稍后重试。"})
    try:
        ip = environ.get("HTTP_X_REAL_IP") or environ.get("REMOTE_ADDR", "")
        if not store.reserve_attempt(ip, username):
            return json_reply(start, 429, {"message": "尝试次数过多，请稍后再试。"})
        account = store.verify_password(username, password)
        token = store.issue_session(account, browser.get(store.COOKIE)) if account else None
    finally:
        HASH_SLOTS.release()
    if not token:
        return json_reply(start, 401, {"message": "账号或密码错误，请重新输入。"})
    return json_reply(start, 200, {"ok": True}, [
        cookie(store.COOKIE, token, store.SESSION_SECONDS, "Lax"),
        cookie(store.CSRF_COOKIE, "", 0, "Strict"),
    ])


def application(environ, start):
    path, method = environ["PATH_INFO"], environ["REQUEST_METHOD"]
    browser = cookies(environ)
    token = browser.get(store.COOKIE, "")
    if path == "/_verify" and method == "GET":
        return reply(start, 204 if store.find_session(token) else 401)
    if path == "/login":
        if method == "GET":
            return redirect(start, "/") if store.find_session(token) else login_page(start)
        if method == "POST":
            return login(environ, start, browser)
        return reply(start, 405, headers=[("Allow", "GET, POST")])
    if path == "/logout":
        if method != "POST":
            return reply(start, 405, headers=[("Allow", "POST")])
        proof = form(environ).get("logout_proof", "")
        allowed = (valid_origin(environ) and store.OPAQUE.fullmatch(token)
                   and compare_digest(store.logout_proof(token).encode(), proof.encode()))
        if not allowed:
            return json_reply(start, 403, {"message": "退出请求已过期，请刷新页面重试。"})
        store.revoke_session(token)
        return redirect(start, "/login", [
            cookie(store.COOKIE, "", 0, "Lax"),
            cookie(store.CSRF_COOKIE, "", 0, "Strict"),
        ])
    return reply(start, 404)


if __name__ == "__main__":
    store.initialize()
    with make_server("127.0.0.1", 8511, application, server_class=LocalServer, handler_class=Handler) as server:
        server.serve_forever()
