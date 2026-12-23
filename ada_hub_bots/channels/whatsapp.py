"""
Canal WhatsApp con la API oficial (WhatsApp Business Cloud API de Meta). Solo biblioteca estandar.

Necesita una URL publica HTTPS para el webhook (en pruebas: cloudflared o ngrok apuntando a este servidor).
No usa WhatsApp Web ni librerias no oficiales (violan los terminos de WhatsApp y pueden banear el numero).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

log = logging.getLogger("ada_hub_bots.whatsapp")


class WhatsAppChannel:
    def __init__(self, engine, access_token: str, phone_number_id: str, verify_token: str, app_secret: str,
                 transcriber=None, ocr=None, graph_base: str = "https://graph.facebook.com", graph_version: str = "v21.0"):
        if not (access_token and phone_number_id and verify_token and app_secret):
            raise ValueError("Faltan WHATSAPP_ACCESS_TOKEN, WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_VERIFY_TOKEN o WHATSAPP_APP_SECRET")
        self.engine, self.transcriber, self.ocr = engine, transcriber, ocr
        self.token, self.phone_id = access_token, phone_number_id
        self.verify_token, self.app_secret = verify_token, app_secret.encode()
        self.graph = f"{graph_base.rstrip('/')}/{graph_version}"
        self.seen: dict = {}
        self._lock = threading.Lock()

    # ---- envio
    def _post(self, payload: dict):
        r = urllib.request.Request(f"{self.graph}/{self.phone_id}/messages", data=json.dumps(payload).encode(),
                                   headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.token})
        with urllib.request.urlopen(r, timeout=20) as resp:
            return json.loads(resp.read() or b"{}")

    def send(self, to: str, reply) -> None:
        base = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to}
        if reply.buttons:  # hasta 3 botones, titulo de hasta 20 caracteres
            btns = [{"type": "reply", "reply": {"id": a[:256], "title": t[:20]}} for t, a in reply.buttons[:3]]
            self._post({**base, "type": "interactive", "interactive": {
                "type": "button", "body": {"text": reply.text[:1024]}, "action": {"buttons": btns}}})
        else:
            self._post({**base, "type": "text", "text": {"body": reply.text[:4096]}})

    def download_media(self, media_id: str) -> bytes:
        r = urllib.request.Request(f"{self.graph}/{media_id}", headers={"Authorization": "Bearer " + self.token})
        with urllib.request.urlopen(r, timeout=20) as resp:
            url = json.loads(resp.read())["url"]
        r = urllib.request.Request(url, headers={"Authorization": "Bearer " + self.token})
        with urllib.request.urlopen(r, timeout=60) as resp:
            return resp.read()

    # ---- recepcion
    def valid_signature(self, body: bytes, header: str) -> bool:
        if not header or not header.startswith("sha256="):
            return False
        want = hmac.new(self.app_secret, body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(want, header[7:])

    def handle_payload(self, payload: dict) -> None:
        for entry in payload.get("entry", []):
            for ch in entry.get("changes", []):
                for m in ch.get("value", {}).get("messages", []) or []:
                    with self._lock:
                        if m.get("id") in self.seen:   # Meta reintenta si tardas: no procesar dos veces
                            continue
                        self.seen[m.get("id")] = True
                        if len(self.seen) > 2000:
                            self.seen.pop(next(iter(self.seen)))
                    try:
                        self._message(m)
                    except Exception:  # noqa: BLE001
                        log.exception("error procesando mensaje de WhatsApp")

    def _message(self, m: dict) -> None:
        from .. import flow
        sender = m.get("from") or m.get("from_user_id") or ""
        kind = m.get("type")
        if kind == "text":
            replies = self.engine.handle(sender, text=m["text"]["body"])
        elif kind == "interactive" and m["interactive"].get("type") == "button_reply":
            replies = self.engine.handle(sender, action=m["interactive"]["button_reply"]["id"])
        elif kind == "image":
            if str(sender) not in self.engine.allowed:
                replies = self.engine.handle(sender, text="")
            elif not self.ocr:
                replies = [flow.Reply("Para leer capturas falta GOOGLE_VISION_API_KEY en el .env. Mientras tanto escribí la operación.")]
            else:
                from .. import screenshot
                try:
                    d, aviso = screenshot.read_order(self.download_media(m["image"]["id"]), m["image"].get("caption", ""), self.ocr)
                except Exception as e:  # noqa: BLE001
                    d, aviso = None, f"No pude leer la captura: {e}"
                replies = [flow.Reply(aviso)] if aviso else self.engine.handle_drafts(sender, [d])
        elif kind == "audio":
            if str(sender) not in self.engine.allowed:
                replies = self.engine.handle(sender, text="")
            elif not self.transcriber:
                replies = [flow.Reply("Los audios necesitan faster-whisper. Mientras tanto escribí la operación.")]
            else:
                text = self.transcriber(self.download_media(m["audio"]["id"]))
                if not text:
                    replies = [flow.Reply("No pude entender el audio. Probá de nuevo o escribilo.")]
                else:
                    replies = [flow.Reply(f'Escuché: "{text}"')] + self.engine.handle(sender, text=text)
        else:
            replies = [flow.Reply("Por ahora entiendo texto, audios y capturas de órdenes.")] if str(sender) in self.engine.allowed else []
        for r in replies:
            self.send(sender, r)

    def make_handler(self):
        ch = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: D401
                pass

            def _out(self, code, body=b"", ctype="text/plain"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                if q.get("hub.mode", [""])[0] == "subscribe" and \
                        hmac.compare_digest(q.get("hub.verify_token", [""])[0], ch.verify_token):
                    return self._out(200, q.get("hub.challenge", [""])[0].encode())
                self._out(403, b"forbidden")

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(min(n, 1_000_000))
                if not ch.valid_signature(body, self.headers.get("X-Hub-Signature-256", "")):
                    return self._out(403, b"bad signature")
                try:
                    payload = json.loads(body)
                except ValueError:
                    return self._out(400, b"bad json")
                self._out(200, b"ok")  # responder rapido; procesar aparte
                threading.Thread(target=ch.handle_payload, args=(payload,), daemon=True).start()

        return H

    def run(self, host: str = "127.0.0.1", port: int = 8080) -> None:
        srv = ThreadingHTTPServer((host, port), self.make_handler())
        log.info("Webhook de WhatsApp en http://%s:%s/ (publicalo por HTTPS)", host, port)
        srv.serve_forever()
