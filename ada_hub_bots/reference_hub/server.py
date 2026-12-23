"""
Hub de referencia (lado del servidor) para ada-hub-bots.

Implementa docs/openapi.yaml con login de Discord (OAuth2 authorization code). Esta pensado como ejemplo funcional
para que el equipo de ADA lo adapte a su hub real: la logica importante es la vinculacion, la validacion de datos y el manejo de tokens.

    DISCORD_CLIENT_ID=... DISCORD_CLIENT_SECRET=... HUB_BASE_URL=https://tu-hub.example \
    python -m ada_hub_bots.reference_hub --port 8090

En la app de Discord (Developer Portal > OAuth2) hay que registrar el redirect: <HUB_BASE_URL>/auth/discord/callback
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import math
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .store import Store

ART = timezone(timedelta(hours=-3))
CHANNELS = {"telegram", "whatsapp"}
FEE_TYPES = {"none", "percent", "fixed_usdt", "fixed_ars"}
OP_TYPES = {"p2p", "otc", "cliente"}
RATE_PER_MIN = 60


def validate_op(p: dict, now: float | None = None) -> dict:
    """Valida del lado servidor. El bot ya valida, pero el hub nunca debe confiar en el cliente."""
    if not isinstance(p, dict):
        raise ValueError("El cuerpo debe ser un objeto JSON.")
    now = now or time.time()

    def pos(k):
        v = p.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
            raise ValueError(f"{k} debe ser un número positivo.")
        return float(v)

    if p.get("side") not in ("buy", "sell"):
        raise ValueError("side debe ser buy o sell.")
    price, usdt, ars = pos("price"), pos("usdtAmount"), pos("arsAmount")
    if abs(price * usdt - ars) > 0.01 * ars:
        raise ValueError("arsAmount no coincide con price × usdtAmount (tolerancia 1 %).")
    ts = p.get("ts")
    if isinstance(ts, bool) or not isinstance(ts, int) or not (1_577_836_800_000 <= ts <= (now + 86400) * 1000):
        raise ValueError("ts debe ser epoch en milisegundos, entre 2020 y mañana.")
    ftype = p.get("feeType", "none")
    fval = p.get("feeValue", 0)
    if ftype not in FEE_TYPES or isinstance(fval, bool) or not isinstance(fval, (int, float)) or not (0 <= fval <= 1e9):
        raise ValueError("Comisión inválida.")
    if ftype == "percent" and fval > 10:
        raise ValueError("Comisión en % demasiado alta.")
    otype = p.get("opType", "p2p")
    if otype not in OP_TYPES:
        raise ValueError("opType inválido.")
    out = {"side": p["side"], "price": price, "usdtAmount": usdt, "arsAmount": ars, "asset": "USDT",
           "opType": otype, "feeType": ftype, "feeValue": float(fval), "ts": ts}
    for k, n in (("platform", 40), ("counterparty", 60), ("paymentMethod", 40)):
        v = p.get(k)
        if v is not None and (not isinstance(v, str) or len(v) > n):
            raise ValueError(f"{k} inválido.")
        out[k] = v.strip() if isinstance(v, str) else None
    out["platform"] = (out["platform"] or "otro").lower()
    src = p.get("source")
    out["source"] = src if src in CHANNELS else None
    return out


class Config:
    def __init__(self, base_url, client_id, client_secret, db_path=":memory:",
                 discord_api="https://discord.com/api/v10", discord_authorize="https://discord.com/oauth2/authorize"):
        self.base_url = base_url.rstrip("/")
        self.client_id, self.client_secret = client_id, client_secret
        self.redirect_uri = self.base_url + "/auth/discord/callback"
        self.discord_api, self.discord_authorize = discord_api.rstrip("/"), discord_authorize
        self.store = Store(db_path)
        self.hits: dict = defaultdict(deque)

    def rate_ok(self, key: str) -> bool:
        q, now = self.hits[key], time.time()
        while q and q[0] < now - 60:
            q.popleft()
        if len(q) >= RATE_PER_MIN:
            return False
        q.append(now)
        return True

    # ---- Discord
    def discord_user(self, code: str) -> dict:
        data = urllib.parse.urlencode({"grant_type": "authorization_code", "code": code,
                                       "redirect_uri": self.redirect_uri}).encode()
        cred = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        r = urllib.request.Request(self.discord_api + "/oauth2/token", data=data,
                                   headers={"Content-Type": "application/x-www-form-urlencoded",
                                            "Authorization": "Basic " + cred})
        with urllib.request.urlopen(r, timeout=15) as resp:
            tok = json.loads(resp.read())["access_token"]
        r = urllib.request.Request(self.discord_api + "/users/@me", headers={"Authorization": "Bearer " + tok})
        with urllib.request.urlopen(r, timeout=15) as resp:
            u = json.loads(resp.read())
        return {"id": str(u["id"]), "username": u.get("global_name") or u.get("username") or ""}


def page(title: str, body: str) -> bytes:
    return (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{html.escape(title)}</title><body style='font-family:system-ui;max-width:32rem;margin:3rem auto;padding:0 1rem'>"
            f"<h1>{html.escape(title)}</h1>{body}</body>").encode()


def make_handler(cfg: Config):
    st = cfg.store

    class H(BaseHTTPRequestHandler):
        server_version = "ada-hub-reference"

        def log_message(self, *a):
            pass

        def out(self, code, body, ctype="application/json", headers=None):
            if not isinstance(body, (bytes, bytearray)):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype != "application/json" else ""))
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > 65536:
                raise ValueError("Cuerpo demasiado grande.")
            raw = self.rfile.read(n) if n else b""
            try:
                return json.loads(raw) if raw else {}
            except ValueError as e:
                raise ValueError("JSON inválido.") from e

        def token(self):
            h = self.headers.get("Authorization", "")
            return h[7:] if h.startswith("Bearer ") else None

        def authed(self):
            t = self.token()
            row = st.auth(t) if t else None
            if not row:
                self.out(401, {"error": "token inválido, vencido o revocado"})
                return None
            if not cfg.rate_ok(row["hash"]):
                self.out(429, {"error": "demasiadas solicitudes"}, headers={"Retry-After": "60"})
                return None
            return row

        def route(self):
            u = urllib.parse.urlparse(self.path)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            p, m = u.path, self.command
            try:
                if m == "GET" and p == "/":
                    return self.out(200, page("Hub ADA · referencia", "<p>Hub de referencia para ada-hub-bots.</p>"), "text/html")
                if m == "POST" and p == "/v1/links":
                    b = self.body()
                    if b.get("channel") not in CHANNELS or not isinstance(b.get("channel_user_id"), str) \
                            or not 0 < len(b["channel_user_id"]) <= 64:
                        return self.out(400, {"error": "channel o channel_user_id inválido"})
                    l = st.new_link(b["channel"], b["channel_user_id"])
                    return self.out(201, {"code": l["code"], "url": f"{cfg.base_url}/vincular/{l['code']}"})
                if m == "GET" and p.startswith("/vincular/"):
                    code = p.split("/", 2)[2]
                    l = st.link(code)
                    if not l or l["expires"] < time.time() or l["status"] != "pending":
                        return self.out(404, page("Enlace vencido", "<p>Pedí uno nuevo con /vincular en el chat.</p>"), "text/html")
                    return self.out(200, page("Vincular bot", (
                        f"<p>El bot de <b>{html.escape(l['channel'])}</b> quiere cargar operaciones en tu cuenta del Hub ADA. "
                        "Solo podrá <b>crear y borrar operaciones</b>; no ve tus datos.</p>"
                        f"<p><a href='/auth/discord/start?code={urllib.parse.quote(code)}'>Continuar con Discord</a></p>"
                        "<p>Si no pediste esto, cerrá la página.</p>")), "text/html")
                if m == "GET" and p == "/auth/discord/start":
                    l = st.link(q.get("code", ""))
                    if not l or l["expires"] < time.time() or l["status"] != "pending":
                        return self.out(404, page("Enlace vencido", "<p>Pedí uno nuevo con /vincular.</p>"), "text/html")
                    params = urllib.parse.urlencode({"response_type": "code", "client_id": cfg.client_id, "scope": "identify",
                                                     "state": l["state"], "redirect_uri": cfg.redirect_uri,
                                                     "prompt": "consent"}, quote_via=urllib.parse.quote)
                    return self.out(302, b"", "text/plain", {"Location": f"{cfg.discord_authorize}?{params}"})
                if m == "GET" and p == "/auth/discord/callback":
                    l = st.link_by_state(q.get("state", ""))
                    if q.get("error") or not q.get("code"):
                        return self.out(400, page("No autorizado", "<p>No diste permiso. Podés intentarlo de nuevo con /vincular.</p>"), "text/html")
                    if not l or l["expires"] < time.time() or l["status"] != "pending":
                        return self.out(400, page("Enlace vencido", "<p>Pedí uno nuevo con /vincular.</p>"), "text/html")
                    try:
                        du = cfg.discord_user(q["code"])
                    except (urllib.error.URLError, KeyError, ValueError):
                        return self.out(502, page("Discord no respondió", "<p>Probá de nuevo en un minuto.</p>"), "text/html")
                    st.complete_link(l, du["id"], du["username"])
                    return self.out(200, page("Listo", f"<p>Cuenta vinculada: {html.escape(du['username'])}. Volvé al chat y tocá «Ya vinculé».</p>"), "text/html")
                if m == "GET" and p.startswith("/v1/links/"):
                    code = p.rsplit("/", 1)[1]
                    l = st.link(code)
                    if not l or l["expires"] < time.time():
                        return self.out(200, {"status": "expired"})
                    if l["status"] == "pending":
                        return self.out(200, {"status": "pending"})
                    return self.out(200, {"status": "linked", "token": st.take_token(code)})
                if p.startswith("/v1/"):
                    tok = self.authed()
                    if not tok:
                        return
                    if m == "POST" and p == "/v1/operations":
                        key = self.headers.get("Idempotency-Key", "")
                        if not 8 <= len(key) <= 128:
                            return self.out(400, {"error": "falta la cabecera Idempotency-Key"})
                        op = validate_op(self.body())
                        op_id, created = st.add_op(tok, uuid.uuid4().hex[:16], op, key)
                        return self.out(201 if created else 200, {"id": op_id})
                    if m == "DELETE" and p.startswith("/v1/operations/"):
                        ok = st.delete_op(tok, p.rsplit("/", 1)[1])
                        return self.out(200, {"ok": True}) if ok else self.out(404, {"error": "no existe o no es tuya"})
                    if m == "GET" and p == "/v1/operations":
                        return self.out(200, {"ops": st.list_ops(tok["discord_id"])})
                    if m == "GET" and p == "/v1/summary/today":
                        d0 = datetime.now(ART).replace(hour=0, minute=0, second=0, microsecond=0)
                        ops = st.list_ops(tok["discord_id"], int(d0.timestamp() * 1000), 1000)
                        buy = sum(o["usdtAmount"] for o in ops if o["side"] == "buy")
                        sell = sum(o["usdtAmount"] for o in ops if o["side"] == "sell")
                        return self.out(200, {"text": f"Hoy: {len(ops)} operaciones · compraste {buy:,.2f} USDT · vendiste {sell:,.2f} USDT"})
                    if m == "POST" and p == "/v1/tokens/revoke":
                        st.revoke(self.token())
                        return self.out(200, {"ok": True})
                return self.out(404, {"error": "no encontrado"})
            except ValueError as e:
                return self.out(400, {"error": str(e)})
            except Exception:  # noqa: BLE001
                return self.out(500, {"error": "error interno"})

        do_GET = do_POST = do_DELETE = route

    return H


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="reference_hub")
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args(argv)
    cid, secret = os.environ.get("DISCORD_CLIENT_ID", ""), os.environ.get("DISCORD_CLIENT_SECRET", "")
    if not cid or not secret:
        raise SystemExit("Faltan DISCORD_CLIENT_ID y DISCORD_CLIENT_SECRET (Discord Developer Portal > tu app > OAuth2).")
    base = os.environ.get("HUB_BASE_URL", f"http://{a.host}:{a.port}")
    cfg = Config(base, cid, secret, os.environ.get("HUB_DB", "hub_reference.sqlite"))
    print(f"Hub de referencia en {base}  (redirect de Discord: {cfg.redirect_uri})")
    ThreadingHTTPServer((a.host, a.port), make_handler(cfg)).serve_forever()


if __name__ == "__main__":
    main()
