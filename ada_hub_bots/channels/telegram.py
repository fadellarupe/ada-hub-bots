"""Canal Telegram por long polling (getUpdates). Solo biblioteca estandar."""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("ada_hub_bots.telegram")


class TelegramChannel:
    def __init__(self, token: str, engine, transcriber=None, ocr=None, api_base: str = "https://api.telegram.org"):
        if not token:
            raise ValueError("Falta TELEGRAM_BOT_TOKEN")
        self.token, self.engine, self.transcriber, self.ocr = token, engine, transcriber, ocr
        self.api_base = api_base.rstrip("/")
        self.offset = 0
        self.stop = False

    # ---- API
    def api(self, method: str, params: dict | None = None, timeout: int = 60):
        url = f"{self.api_base}/bot{self.token}/{method}"
        r = urllib.request.Request(url, data=json.dumps(params or {}).encode(),
                                   headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            d = json.loads(resp.read())
        if not d.get("ok"):
            raise RuntimeError(d.get("description", "error de Telegram"))
        return d["result"]

    def send(self, chat_id, reply) -> None:
        p = {"chat_id": chat_id, "text": reply.text}
        if reply.buttons:
            p["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": a} for t, a in reply.buttons]]}
        self.api("sendMessage", p)

    def download(self, file_id: str) -> bytes:
        path = self.api("getFile", {"file_id": file_id})["file_path"]
        with urllib.request.urlopen(f"{self.api_base}/file/bot{self.token}/{path}", timeout=60) as r:
            return r.read()

    # ---- procesamiento
    def process(self, upd: dict) -> None:
        if "callback_query" in upd:
            cb = upd["callback_query"]
            chat = cb["message"]["chat"]["id"]
            try:
                self.api("answerCallbackQuery", {"callback_query_id": cb["id"]})
            except Exception:  # noqa: BLE001
                pass
            replies = self.engine.handle(chat, action=cb.get("data", ""))
        elif "message" in upd:
            msg = upd["message"]
            chat = msg["chat"]["id"]
            text = msg.get("text") or ""
            img = (msg.get("photo") or [None])[-1] or (msg.get("document") if str((msg.get("document") or {}).get("mime_type", "")).startswith("image/") else None)
            if img:
                for r in self._image(chat, img, msg.get("caption") or ""):
                    self.send(chat, r)
                return
            if not text and (msg.get("voice") or msg.get("audio")):
                text = self._voice(chat, msg.get("voice") or msg.get("audio"))
                if text is None:
                    return
            replies = self.engine.handle(chat, text=text)
        else:
            return
        for r in replies:
            self.send(chat, r)

    def _image(self, chat, img, caption):
        from .. import flow, screenshot
        if not self.engine.allowed_chat(chat):
            return self.engine.handle(chat, text="")
        if not self.ocr:
            return [flow.Reply("Para leer capturas falta GOOGLE_VISION_API_KEY en el .env. Mientras tanto escribí la operación.")]
        try:
            self.api("sendMessage", {"chat_id": chat, "text": "🔍 Leyendo la captura…"})
            d, aviso = screenshot.read_order(self.download(img["file_id"]), caption, self.ocr)
        except Exception as e:  # noqa: BLE001
            log.exception("captura")
            return [flow.Reply(f"No pude leer la captura: {e}")]
        if aviso:
            return [flow.Reply(aviso)]
        return self.engine.handle_drafts(chat, [d])

    def _voice(self, chat, voice):
        from .. import flow
        if not self.transcriber:
            if str(chat) in self.engine.allowed:
                self.send(chat, flow.Reply("Los audios necesitan faster-whisper (pip install faster-whisper). "
                                           "Mientras tanto escribí la operación."))
            return None
        try:
            text = self.transcriber(self.download(voice["file_id"]))
        except Exception as e:  # noqa: BLE001
            log.exception("transcripcion")
            self.send(chat, flow.Reply(f"No pude transcribir el audio: {e}"))
            return None
        if not text:
            self.send(chat, flow.Reply("No pude entender el audio. Probá de nuevo o escribilo."))
            return None
        if str(chat) in self.engine.allowed:
            self.send(chat, flow.Reply(f'Escuché: "{text}"'))
        return text

    def poll_once(self, timeout: int = 50) -> int:
        ups = self.api("getUpdates", {"offset": self.offset, "timeout": timeout,
                                      "allowed_updates": ["message", "callback_query"]}, timeout=timeout + 15)
        for u in ups:
            self.offset = u["update_id"] + 1
            try:
                self.process(u)
            except Exception:  # noqa: BLE001 - un mensaje malo no debe tirar el bot
                log.exception("error procesando update %s", u.get("update_id"))
        return len(ups)

    def run(self) -> None:
        log.info("Bot de Telegram escuchando (Ctrl+C para salir)")
        wait = 1
        while not self.stop:
            try:
                self.poll_once()
                wait = 1
            except (urllib.error.URLError, TimeoutError, OSError, RuntimeError) as e:
                log.warning("Telegram no responde (%s); reintento en %ss", e, wait)
                time.sleep(wait)
                wait = min(wait * 2, 60)
