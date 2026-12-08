"""Accounts and revocable, opaque sessions for Beyond Odds."""
import argparse
from contextlib import closing, contextmanager
from getpass import getpass
import hashlib
from hmac import compare_digest
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

AUTH_DIR = Path.home() / ".beyond-odds-auth"
DB = AUTH_DIR / "auth.sqlite3"
ENABLED = AUTH_DIR / "enforce"
COOKIE = "__Host-bo_session"
CSRF_COOKIE = "__Host-bo_csrf"
SESSION_SECONDS = 12 * 60 * 60
WINDOW_SECONDS = 10 * 60
USERNAME = re.compile(r"[a-z0-9_.-]{3,32}", re.ASCII)
EMAIL = re.compile(r"[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+")
OPAQUE = re.compile(r"[A-Za-z0-9_-]{43}", re.ASCII)
SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE,
    email TEXT UNIQUE, salt BLOB NOT NULL, password_hash BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    digest TEXT PRIMARY KEY, account INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS session_account ON sessions(account);
CREATE TABLE IF NOT EXISTS login_attempts (
    bucket TEXT NOT NULL, window INTEGER NOT NULL, attempts INTEGER NOT NULL,
    PRIMARY KEY (bucket, window)
);
"""


@contextmanager
def database():
    with closing(sqlite3.connect(DB, timeout=5)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        with conn:
            yield conn


def initialize():
    AUTH_DIR.mkdir(mode=0o700, exist_ok=True)
    AUTH_DIR.chmod(0o700)
    fd = os.open(DB, os.O_WRONLY | os.O_CREAT, 0o600)
    os.close(fd)
    DB.chmod(0o600)
    with database() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)


def normalized(value):
    return value.strip().casefold()


def valid_email(value):
    return len(value) <= 254 and EMAIL.fullmatch(value) is not None


def password_ok(password):
    return 12 <= len(password) and len(password.encode("utf-8")) <= 256


def password_hash(password, salt):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=32768, r=8, p=1,
                          dklen=32, maxmem=64 * 1024 * 1024)


def fingerprint(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def find_session(token):
    if not OPAQUE.fullmatch(token or ""):
        return None
    with database() as conn:
        return conn.execute("""
            SELECT accounts.username FROM sessions JOIN accounts ON accounts.id = sessions.account
            WHERE sessions.digest = ? AND sessions.expires > ?
        """, (fingerprint(token), int(time.time()))).fetchone()


def logout_proof(token):
    return fingerprint("logout:" + token)


def revoke_session(token):
    if OPAQUE.fullmatch(token or ""):
        with database() as conn:
            conn.execute("DELETE FROM sessions WHERE digest = ?", (fingerprint(token),))


def reserve_attempt(ip, identity):
    current = int(time.time()) // WINDOW_SECONDS
    buckets = [("ip:" + ip, 30), ("pair:" + ip + ":" + identity, 7)]
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = [
            conn.execute("SELECT attempts FROM login_attempts WHERE bucket=? AND window=?",
                         (key, current)).fetchone()
            for key, _ in buckets
        ]
        if any(count and count[0] >= limit for count, (_, limit) in zip(existing, buckets)):
            return False
        conn.executemany("""
            INSERT INTO login_attempts VALUES (?,?,1)
            ON CONFLICT(bucket, window) DO UPDATE SET attempts = attempts + 1
        """, ((key, current) for key, _ in buckets))
        conn.execute("DELETE FROM login_attempts WHERE window < ?", (current - 1,))
    return True


def verify_password(identity, password):
    with database() as conn:
        account = conn.execute("""
            SELECT id, salt, password_hash FROM accounts WHERE username = ? OR email = ?
        """, (identity, identity)).fetchone()
    digest = password_hash(password, account["salt"] if account else bytes(16))
    verified = compare_digest(digest, account["password_hash"] if account else bytes(32))
    return account if verified else None


def issue_session(account, prior_token):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        # Recheck the credential version in case the password was changed during verification.
        current = conn.execute("SELECT password_hash FROM accounts WHERE id=?", (account["id"],)).fetchone()
        if not current or not compare_digest(current[0], account["password_hash"]):
            return None
        conn.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
        if OPAQUE.fullmatch(prior_token or ""):
            conn.execute("DELETE FROM sessions WHERE digest = ?", (fingerprint(prior_token),))
        conn.execute("INSERT INTO sessions VALUES (?,?,?)",
                     (fingerprint(token), account["id"], now + SESSION_SECONDS))
    return token


def put_user(username, email, password):
    if not USERNAME.fullmatch(username) or (email and not valid_email(email)) or not password_ok(password):
        raise ValueError("请检查用户名、邮箱和密码格式。")
    salt = secrets.token_bytes(16)
    hashed = password_hash(password, salt)
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""
            INSERT INTO accounts (username, email, salt, password_hash) VALUES (?,?,?,?)
            ON CONFLICT(username) DO UPDATE SET email=excluded.email, salt=excluded.salt,
                password_hash=excluded.password_hash
        """, (username, email or None, salt, hashed))
        conn.execute("DELETE FROM sessions WHERE account = (SELECT id FROM accounts WHERE username=?)",
                     (username,))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("ensure-account", "add-user"))
    args = parser.parse_args()
    initialize()
    with database() as conn:
        if args.action == "ensure-account" and conn.execute("SELECT id FROM accounts LIMIT 1").fetchone():
            return
    print("设置 Beyond Odds 登录账号。add-user 可用同一个用户名重设密码。")
    username = normalized(input("用户名（3–32 位字母、数字、点、横线或下划线）: "))
    email = normalized(input("邮箱（希望通过邮箱登录时填写）: "))
    password = getpass("登录密码（至少 12 字符，输入隐藏）: ")
    if password != getpass("再输入一次密码: "):
        parser.exit(1, "两次输入的密码不一致。\n")
    try:
        put_user(username, email, password)
    except sqlite3.IntegrityError:
        parser.exit(1, "这个邮箱已被其他账号使用。\n")
    except ValueError as error:
        parser.exit(1, str(error) + "\n")
    print(f"账号已保存：{username}")


if __name__ == "__main__":
    main()
