"""
Conector con Hub ADA segun el contrato propuesto en docs/INTEGRACION_ADA.md.

Importante: este conector NO inicia sesion en Discord ni guarda usuarios o contrasenas de nadie. La persona se
vincula una vez en el sitio de ADA (login de Discord con OAuth2, lo hace ADA) y el hub le entrega al bot un token
propio de esa persona, con permiso solo para cargar y borrar operaciones. Hasta que ADA publique esos endpoints,
este destino no funciona contra el hub real: se prueba contra el servidor simulado de los tests.
"""

import json
import os
import threading
import urllib.error
import urllib.request
import uuid

from .base import Sink


class NotLinked(RuntimeError):
    pass


class HubAdaSink(Sink):
    def __init__(self, base_url: str, token_file: str = "hubada_tokens.json", timeout: int = 15):
        self.base = base_url.rstrip("/")
        self.token_file = token_file
        self.timeout = timeout
        self._lock = threading.Lock()

    # ---- tokens (uno por chat; el archivo queda solo en tu maquina)
    def _tokens(self) -> dict:
        if os.path.exists(self.token_file):
            with open(self.token_file, encoding="utf-8") as f:
                return json.load(f)
        return {}

    def _save_token(self, chat: str, token: str) -> None:
        with self._lock:
            t = self._tokens()
            t[chat] = token
            tmp = self.token_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(t, f)
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, self.token_file)

    def _req(self, method, path, body=None, token=None, headers=None):
        h = {"Content-Type": "application/json", **(headers or {})}
        if token:
            h["Authorization"] = "Bearer " + token
        r = urllib.request.Request(self.base + path, method=method, headers=h,
                                   data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(r, timeout=self.timeout) as resp:
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise NotLinked("Tu vinculación con Hub ADA venció. Usá /vincular de nuevo.") from e
            try:
                msg = json.loads(e.read()).get("error", e.reason)
            except Exception:  # noqa: BLE001
                msg = e.reason
            raise RuntimeError(f"Hub ADA respondió {e.code}: {msg}") from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"No pude conectar con Hub ADA ({self.base})") from e

    # ---- vinculacion
    def link_start(self, chat: str, channel: str) -> dict:
        return self._req("POST", "/v1/links", {"channel": channel, "channel_user_id": chat})

    def link_check(self, chat: str, code: str) -> bool:
        r = self._req("GET", "/v1/links/" + code)
        if r.get("status") == "linked" and r.get("token"):
            self._save_token(chat, r["token"])
            return True
        return False

    def _token(self, chat: str) -> str:
        tok = self._tokens().get(chat)
        if not tok:
            raise NotLinked("Primero vinculá tu cuenta de Hub ADA con /vincular.")
        return tok

    # ---- operaciones
    def add(self, op: dict, chat: str = "") -> str:
        r = self._req("POST", "/v1/operations", op, self._token(chat), {"Idempotency-Key": uuid.uuid4().hex})
        return r["id"]

    def delete(self, op_id: str, chat: str = "") -> None:
        self._req("DELETE", "/v1/operations/" + op_id, token=self._token(chat))

    def summary(self, chat: str = "") -> str:
        return self._req("GET", "/v1/summary/today", token=self._token(chat)).get("text", "")
