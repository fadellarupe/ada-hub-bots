"""Almacenamiento SQLite del hub de referencia. Los tokens se guardan solo como hash SHA-256."""

import hashlib
import json
import secrets
import sqlite3
import threading
import time

LINK_TTL = 600                 # 10 minutos
TOKEN_TTL = 90 * 86400         # 90 dias

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(discord_id TEXT PRIMARY KEY, username TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS links(code TEXT PRIMARY KEY, state TEXT UNIQUE, channel TEXT, channel_user_id TEXT,
  status TEXT, discord_id TEXT, token_once TEXT, expires INTEGER);
CREATE TABLE IF NOT EXISTS tokens(hash TEXT PRIMARY KEY, discord_id TEXT, channel TEXT, channel_user_id TEXT,
  created INTEGER, expires INTEGER, revoked INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS ops(id TEXT PRIMARY KEY, discord_id TEXT, token_hash TEXT, payload TEXT, ts INTEGER, created INTEGER);
CREATE TABLE IF NOT EXISTS idem(token_hash TEXT, key TEXT, op_id TEXT, PRIMARY KEY(token_hash, key));
"""


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


class Store:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.db.executescript(SCHEMA)

    def q(self, sql, args=(), one=False):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            rows = cur.fetchall()
        return (rows[0] if rows else None) if one else rows

    # ---- vinculos
    def new_link(self, channel: str, channel_user_id: str) -> dict:
        code, state = secrets.token_urlsafe(16), secrets.token_urlsafe(24)
        self.q("INSERT INTO links VALUES(?,?,?,?,?,?,?,?)",
               (code, state, channel, channel_user_id, "pending", None, None, int(time.time()) + LINK_TTL))
        return {"code": code, "state": state}

    def link(self, code: str):
        return self.q("SELECT * FROM links WHERE code=?", (code,), one=True)

    def link_by_state(self, state: str):
        return self.q("SELECT * FROM links WHERE state=?", (state,), one=True)

    def complete_link(self, link, discord_id: str, username: str) -> None:
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        self.q("INSERT INTO users VALUES(?,?,?) ON CONFLICT(discord_id) DO UPDATE SET username=excluded.username",
               (discord_id, username, now))
        self.q("INSERT INTO tokens VALUES(?,?,?,?,?,?,0)",
               (sha(token), discord_id, link["channel"], link["channel_user_id"], now, now + TOKEN_TTL))
        self.q("UPDATE links SET status='linked', discord_id=?, token_once=? WHERE code=?",
               (discord_id, token, link["code"]))

    def take_token(self, code: str):
        """Entrega el token una unica vez y borra el vinculo."""
        row = self.link(code)
        if not row or row["status"] != "linked":
            return None
        self.q("DELETE FROM links WHERE code=?", (code,))
        return row["token_once"]

    # ---- tokens
    def auth(self, token: str):
        row = self.q("SELECT * FROM tokens WHERE hash=?", (sha(token),), one=True)
        if not row or row["revoked"] or row["expires"] < time.time():
            return None
        return row

    def revoke(self, token: str) -> None:
        self.q("UPDATE tokens SET revoked=1 WHERE hash=?", (sha(token),))

    # ---- operaciones
    def add_op(self, tok, op_id: str, payload: dict, idem_key: str):
        prev = self.q("SELECT op_id FROM idem WHERE token_hash=? AND key=?", (tok["hash"], idem_key), one=True)
        if prev:
            return prev["op_id"], False
        self.q("INSERT INTO ops VALUES(?,?,?,?,?,?)",
               (op_id, tok["discord_id"], tok["hash"], json.dumps(payload), payload["ts"], int(time.time())))
        self.q("INSERT INTO idem VALUES(?,?,?)", (tok["hash"], idem_key, op_id))
        return op_id, True

    def delete_op(self, tok, op_id: str) -> bool:
        with self.lock:
            cur = self.db.execute("DELETE FROM ops WHERE id=? AND discord_id=?", (op_id, tok["discord_id"]))
            self.db.commit()
            return cur.rowcount > 0

    def list_ops(self, discord_id: str, since_ms: int = 0, limit: int = 100):
        rows = self.q("SELECT id, payload FROM ops WHERE discord_id=? AND ts>=? ORDER BY ts DESC LIMIT ?",
                      (discord_id, since_ms, limit))
        return [{"id": r["id"], **json.loads(r["payload"])} for r in rows]
