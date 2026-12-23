import json
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

from ada_hub_bots.reference_hub.server import Config, make_handler, validate_op
from tests.helpers import FakeServer

OP = {"side": "buy", "price": 1750, "usdtAmount": 100, "arsAmount": 175000, "platform": "binance",
      "feeType": "percent", "feeValue": 0.16, "ts": 1797960600000, "source": "telegram"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def call(method, url, body=None, headers=None):
    r = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=method,
                               headers={"Content-Type": "application/json", **(headers or {})})
    op = urllib.request.build_opener(NoRedirect)
    try:
        with op.open(r, timeout=10) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if resp.headers.get("Content-Type", "").startswith("application/json") else raw.decode()), dict(resp.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw), dict(e.headers)
        except ValueError:
            return e.code, raw.decode(), dict(e.headers)


class Validacion(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(validate_op(OP, now=1798000000)["platform"], "binance")

    def test_rechaza(self):
        for k, v in [("side", "x"), ("price", -1), ("usdtAmount", "100"), ("arsAmount", 1), ("ts", 5),
                     ("feeType", "raro"), ("feeValue", -1), ("opType", "x"), ("platform", "x" * 99)]:
            with self.assertRaises(ValueError, msg=k):
                validate_op({**OP, k: v}, now=1798000000)
        with self.assertRaises(ValueError):
            validate_op({**OP, "feeValue": 50}, now=1798000000)
        with self.assertRaises(ValueError):
            validate_op({**OP, "price": float("inf")}, now=1798000000)


class Hub(unittest.TestCase):
    def setUp(self):
        # Discord simulado: /oauth2/token y /users/@me
        self.discord = FakeServer({
            ("POST", "/oauth2/token"): lambda b, h, p: (200, {"access_token": "AT"}),
            ("GET", "/users/@me"): lambda b, h, p: (200, {"id": "111", "username": "usuario_prueba"}),
        })
        # el token va como formulario, no JSON: el simulador lo tolera igual (cuerpo no JSON -> error). Ver abajo.
        self.srv = None

    def start(self):
        self.cfg = Config("http://127.0.0.1:0", "CID", "SECRET", discord_api=self.discord.url,
                          discord_authorize="https://discord.example/authorize")
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.cfg))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.cfg.base_url = self.base
        self.cfg.redirect_uri = self.base + "/auth/discord/callback"

    def tearDown(self):
        if self.srv:
            self.srv.shutdown()
        self.discord.close()

    def link(self):
        c, d, _ = call("POST", self.base + "/v1/links", {"channel": "telegram", "channel_user_id": "42"})
        self.assertEqual(c, 201)
        c, _, h = call("GET", self.base + f"/auth/discord/start?code={d['code']}")
        self.assertEqual(c, 302)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(h["Location"]).query)
        self.assertEqual((q["scope"], q["client_id"]), (["identify"], ["CID"]))
        return d["code"], q["state"][0]

    def test_flujo_completo(self):
        self.discord.routes[("POST", "/oauth2/token")] = lambda b, h, p: (200, {"access_token": "AT"})
        self.start()
        code, state = self.link()
        self.assertEqual(call("GET", self.base + f"/v1/links/{code}")[1], {"status": "pending"})
        # Discord redirige de vuelta con code + state
        c, page, _ = call("GET", self.base + f"/auth/discord/callback?code=XYZ&state={state}")
        self.assertEqual(c, 200)
        tok_call = [x for x in self.discord.calls if x[1] == "/oauth2/token"][0]
        self.assertTrue(tok_call[3]["Authorization"].startswith("Basic "))
        c, d, _ = call("GET", self.base + f"/v1/links/{code}")
        token = d["token"]
        self.assertEqual(d["status"], "linked")
        self.assertEqual(call("GET", self.base + f"/v1/links/{code}")[1], {"status": "expired"})   # el token se entrega una sola vez
        H = {"Authorization": "Bearer " + token, "Idempotency-Key": "clave-123456"}
        c, d, _ = call("POST", self.base + "/v1/operations", OP, H)
        self.assertEqual(c, 201)
        op_id = d["id"]
        c, d2, _ = call("POST", self.base + "/v1/operations", OP, H)        # reintento: no duplica
        self.assertEqual((c, d2["id"]), (200, op_id))
        self.assertEqual(len(call("GET", self.base + "/v1/operations", None, H)[1]["ops"]), 1)
        self.assertEqual(call("POST", self.base + "/v1/operations", {**OP, "side": "x"}, {**H, "Idempotency-Key": "otra-clave-1"})[0], 400)
        self.assertEqual(call("POST", self.base + "/v1/operations", OP, {"Authorization": "Bearer " + token})[0], 400)  # sin clave
        self.assertEqual(call("DELETE", self.base + f"/v1/operations/{op_id}", None, H)[0], 200)
        self.assertEqual(call("DELETE", self.base + f"/v1/operations/{op_id}", None, H)[0], 404)
        self.assertIn("Hoy", call("GET", self.base + "/v1/summary/today", None, H)[1]["text"])
        # revocar
        self.assertEqual(call("POST", self.base + "/v1/tokens/revoke", {}, H)[0], 200)
        self.assertEqual(call("GET", self.base + "/v1/operations", None, H)[0], 401)

    def test_seguridad(self):
        self.start()
        self.assertEqual(call("GET", self.base + "/v1/operations")[0], 401)
        self.assertEqual(call("GET", self.base + "/v1/operations", None, {"Authorization": "Bearer inventado"})[0], 401)
        self.assertEqual(call("POST", self.base + "/v1/links", {"channel": "sms", "channel_user_id": "1"})[0], 400)
        # state inventado en el callback (CSRF)
        self.assertEqual(call("GET", self.base + "/auth/discord/callback?code=X&state=falso")[0], 400)
        # el usuario rechaza en Discord
        code, state = self.link()
        self.assertEqual(call("GET", self.base + f"/auth/discord/callback?error=access_denied&state={state}")[0], 400)
        self.assertEqual(call("GET", self.base + f"/v1/links/{code}")[1], {"status": "pending"})

    def test_un_usuario_no_toca_operaciones_de_otro(self):
        self.start()
        toks = []
        for did in ("111", "222"):
            self.discord.routes[("GET", "/users/@me")] = (lambda d: lambda b, h, p: (200, {"id": d, "username": "u" + d}))(did)
            code, state = self.link()
            call("GET", self.base + f"/auth/discord/callback?code=X&state={state}")
            toks.append(call("GET", self.base + f"/v1/links/{code}")[1]["token"])
        a = {"Authorization": "Bearer " + toks[0], "Idempotency-Key": "clave-aaaaaa"}
        b = {"Authorization": "Bearer " + toks[1], "Idempotency-Key": "clave-bbbbbb"}
        op_id = call("POST", self.base + "/v1/operations", OP, a)[1]["id"]
        self.assertEqual(call("DELETE", self.base + f"/v1/operations/{op_id}", None, b)[0], 404)
        self.assertEqual(call("GET", self.base + "/v1/operations", None, b)[1]["ops"], [])

    def test_limite_de_pedidos(self):
        self.start()
        self.discord.routes[("POST", "/oauth2/token")] = lambda b, h, p: (200, {"access_token": "AT"})
        code, state = self.link()
        call("GET", self.base + f"/auth/discord/callback?code=X&state={state}")
        tok = call("GET", self.base + f"/v1/links/{code}")[1]["token"]
        H = {"Authorization": "Bearer " + tok}
        codes = [call("GET", self.base + "/v1/operations", None, H)[0] for _ in range(62)]
        self.assertEqual(codes[:60], [200] * 60)
        self.assertEqual(codes[-1], 429)


if __name__ == "__main__":
    unittest.main()
