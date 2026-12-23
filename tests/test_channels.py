import hashlib
import hmac
import json
import unittest
from datetime import datetime

from ada_hub_bots.channels.telegram import TelegramChannel
from ada_hub_bots.channels.whatsapp import WhatsAppChannel
from ada_hub_bots.flow import Engine, Reply
from ada_hub_bots.parser import ART
from tests.helpers import FakeServer, Mem

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=ART)


class Telegram(unittest.TestCase):
    def test_mensaje_boton_y_audio(self):
        updates = [
            [{"update_id": 10, "message": {"chat": {"id": 1}, "text": "compré 100 usdt a 1750 binance"}}],
            [],
        ]
        fake = FakeServer({
            ("POST", "/botT/getUpdates"): lambda b, h, p: (200, {"ok": True, "result": updates.pop(0) if updates else []}),
            ("POST", "/botT/sendMessage"): lambda b, h, p: (200, {"ok": True, "result": {}}),
            ("POST", "/botT/answerCallbackQuery"): lambda b, h, p: (200, {"ok": True, "result": True}),
            ("POST", "/botT/getFile"): lambda b, h, p: (200, {"ok": True, "result": {"file_path": "v/a.ogg"}}),
        })
        try:
            e = Engine(Mem(), {"1"}, clock=lambda: NOW)
            ch = TelegramChannel("T", e, transcriber=lambda audio: "vendí 50 usdt a 1760", api_base=fake.url)
            self.assertEqual(ch.poll_once(timeout=0), 1)
            sent = [c for c in fake.calls if c[1] == "/botT/sendMessage"]
            self.assertEqual(len(sent), 1)
            kb = sent[0][2]["reply_markup"]["inline_keyboard"][0]
            self.assertEqual([b["text"] for b in kb], ["✅ Guardar", "✖ Cancelar"])
            self.assertLessEqual(max(len(b["callback_data"].encode()) for b in kb), 64)
            self.assertEqual(ch.offset, 11)
            # boton
            ch.process({"update_id": 11, "callback_query": {"id": "q1", "data": kb[0]["callback_data"],
                                                            "message": {"chat": {"id": 1}}}})
            self.assertEqual(len(e.sink.ops), 1)
            # chat no permitido: no responde
            n = len(fake.calls)
            ch.process({"update_id": 12, "message": {"chat": {"id": 9}, "text": "compré 1 usdt a 1"}})
            self.assertEqual(len(fake.calls), n)
        finally:
            fake.close()

    def test_audio_sin_transcriptor_avisa(self):
        fake = FakeServer({("POST", "/botT/sendMessage"): lambda b, h, p: (200, {"ok": True, "result": {}})})
        try:
            e = Engine(Mem(), {"1"}, clock=lambda: NOW)
            ch = TelegramChannel("T", e, api_base=fake.url)
            ch.process({"update_id": 1, "message": {"chat": {"id": 1}, "voice": {"file_id": "f"}}})
            self.assertIn("faster-whisper", fake.calls[0][2]["text"])
        finally:
            fake.close()

    def test_exige_token(self):
        with self.assertRaises(ValueError):
            TelegramChannel("", Engine(Mem(), {"1"}))


class WhatsApp(unittest.TestCase):
    def setUp(self):
        self.fake = FakeServer({("POST", "/v21.0/PID/messages"): lambda b, h, p: (200, {"messages": [{"id": "x"}]})})
        self.e = Engine(Mem(), {"5491155"}, clock=lambda: NOW)
        self.ch = WhatsAppChannel(self.e, "AT", "PID", "VT", "SECRET", graph_base=self.fake.url)

    def tearDown(self):
        self.fake.close()

    def payload(self, msg):
        return {"object": "whatsapp_business_account", "entry": [{"changes": [{"field": "messages",
                "value": {"messages": [msg]}}]}]}

    def test_firma(self):
        body = b'{"a":1}'
        good = "sha256=" + hmac.new(b"SECRET", body, hashlib.sha256).hexdigest()
        self.assertTrue(self.ch.valid_signature(body, good))
        self.assertFalse(self.ch.valid_signature(body, "sha256=00"))
        self.assertFalse(self.ch.valid_signature(body, ""))

    def test_texto_boton_y_duplicado(self):
        msg = {"from": "5491155", "id": "w1", "type": "text", "text": {"body": "compré 100 usdt a 1750 binance"}}
        self.ch.handle_payload(self.payload(msg))
        self.ch.handle_payload(self.payload(msg))              # reintento de Meta: se ignora
        sent = [c for c in self.fake.calls if c[1].endswith("/messages")]
        self.assertEqual(len(sent), 1)
        body = sent[0][2]
        self.assertEqual(body["type"], "interactive")
        self.assertEqual(sent[0][3]["Authorization"], "Bearer AT")
        btns = body["interactive"]["action"]["buttons"]
        self.assertTrue(all(len(b["reply"]["title"]) <= 20 for b in btns))
        ok = btns[0]["reply"]["id"]
        self.ch.handle_payload(self.payload({"from": "5491155", "id": "w2", "type": "interactive",
                                             "interactive": {"type": "button_reply", "button_reply": {"id": ok, "title": "Guardar"}}}))
        self.assertEqual(len(self.e.sink.ops), 1)

    def test_numero_no_permitido(self):
        self.ch.handle_payload(self.payload({"from": "000", "id": "w9", "type": "text", "text": {"body": "compré 1 usdt a 1"}}))
        self.assertEqual([c for c in self.fake.calls if c[1].endswith("/messages")], [])

    def test_webhook_http(self):
        import threading
        import urllib.request
        from http.server import ThreadingHTTPServer
        srv = ThreadingHTTPServer(("127.0.0.1", 0), self.ch.make_handler())
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            self.assertEqual(urllib.request.urlopen(f"{base}/?hub.mode=subscribe&hub.verify_token=VT&hub.challenge=123").read(), b"123")
            with self.assertRaises(Exception):
                urllib.request.urlopen(f"{base}/?hub.mode=subscribe&hub.verify_token=MAL&hub.challenge=123")
            body = json.dumps(self.payload({"from": "5491155", "id": "w5", "type": "text", "text": {"body": "hola"}})).encode()
            r = urllib.request.Request(base, data=body, headers={"X-Hub-Signature-256": "sha256=bad"})
            with self.assertRaises(Exception):
                urllib.request.urlopen(r)
            sig = "sha256=" + hmac.new(b"SECRET", body, hashlib.sha256).hexdigest()
            r = urllib.request.Request(base, data=body, headers={"X-Hub-Signature-256": sig})
            self.assertEqual(urllib.request.urlopen(r).status, 200)
        finally:
            srv.shutdown()

    def test_exige_secreto(self):
        with self.assertRaises(ValueError):
            WhatsAppChannel(self.e, "AT", "PID", "VT", "")


if __name__ == "__main__":
    unittest.main()
