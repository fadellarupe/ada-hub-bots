"""
Flujo de conversacion independiente del canal (Telegram, WhatsApp, consola).

El canal le pasa texto o una accion de boton y recibe una lista de Reply para mostrar.
Nada se guarda hasta que la persona toca "Guardar". Solo se atiende a los chats permitidos.
"""

from __future__ import annotations

import secrets
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from .parser import ART, Draft, parse_message

AYUDA = (
    "Mandame la operación como la dirías:\n"
    "• compré 1000 usdt a 1750 en binance, comisión 0,16%\n"
    "• vendí 500 a 1760 bybit mercadopago con Juan\n"
    "• compré 300 a 1745 y vendí 300 a 1756 en bybit\n"
    "• venta 2k usdt por $3.500.000 binance ayer 14:30\n\n"
    "También podés mandar la captura de la orden de Binance (con el nombre de la plataforma en el pie si no es Binance).\n"
    "Te muestro un resumen y se guarda recién cuando tocás Guardar.\n"
    "Comandos: /deshacer (borra lo último guardado), /resumen (hoy), /id, /ayuda"
)


@dataclass
class Reply:
    text: str
    buttons: list = field(default_factory=list)   # [(etiqueta, accion)]


def ar(x: float, d: int = 2) -> str:
    return f"{x:,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def describe(d: Draft) -> str:
    lado = "COMPRA" if d.side == "buy" else "VENTA"
    parts = [f"{lado} {ar(d.usdt)} USDT a $ {ar(d.price)} = $ {ar(d.ars, 0)}", d.platform]
    if d.payment:
        parts.append(d.payment)
    if d.counterparty:
        parts.append("con " + d.counterparty)
    if d.fee_type == "percent":
        parts.append(f"comisión {ar(d.fee_value)}%")
    elif d.fee_type == "fixed_usdt":
        parts.append(f"comisión {ar(d.fee_value)} USDT")
    elif d.fee_type == "fixed_ars":
        parts.append(f"comisión $ {ar(d.fee_value)}")
    if d.ts:
        parts.append(datetime.fromtimestamp(d.ts / 1000, ART).strftime("%d/%m %H:%M"))
    return " · ".join(parts)


def to_op(d: Draft, source: str, now_ms: int) -> dict:
    """Operacion en el esquema de operaciones del Hub ADA (ver docs/openapi.yaml)."""
    d.complete()
    return {"side": d.side, "price": d.price, "usdtAmount": d.usdt, "arsAmount": d.ars, "asset": "USDT",
            "platform": d.platform, "opType": d.op_type, "counterparty": d.counterparty,
            "paymentMethod": d.payment, "feeType": d.fee_type, "feeValue": d.fee_value,
            "ts": d.ts or now_ms, "source": source}


class Engine:
    def __init__(self, sink, allowed: Optional[set] = None, source: str = "chat", clock=None):
        self.sink = sink
        self.allowed = {str(a) for a in allowed} if allowed else set()
        self.source = source
        self.clock = clock or (lambda: datetime.now(ART))
        self.pending: dict = {}       # token -> (chat, [Draft])
        self.saved: dict = {}         # chat -> [[ids], ...] (lotes)
        self.done: set = set()
        self._lock = threading.Lock()

    # ---- entrada
    def handle(self, chat_id, text: str = "", action: str = "") -> list:
        chat = str(chat_id)
        if not self.allowed:
            return [Reply(f"Todavía no hay chats autorizados. Tu id de chat es {chat}. Agregalo a ALLOWED_CHAT_IDS "
                          "y reiniciá el bot. No se guardó nada.")]
        if chat not in self.allowed:
            return []
        with self._lock:
            if action:
                return self._action(chat, action)
            text = (text or "").strip()
            if text.startswith("/"):
                return self._command(chat, text)
            return self._message(chat, text)

    def _command(self, chat: str, text: str) -> list:
        cmd = text.split()[0].split("@")[0].lower()
        if cmd in ("/start", "/ayuda", "/help"):
            return [Reply(AYUDA)]
        if cmd == "/id":
            return [Reply(f"Tu id de chat es {chat}")]
        if cmd == "/deshacer":
            return self._undo(chat)
        if cmd == "/resumen":
            try:
                s = self.sink.summary(chat=chat)
            except Exception as e:  # noqa: BLE001
                return [Reply(f"No pude obtener el resumen: {e}")]
            return [Reply(s or "Este destino no tiene resumen.")]
        if cmd == "/vincular":
            if not hasattr(self.sink, "link_start"):
                return [Reply("Este destino no necesita vincular una cuenta.")]
            try:
                r = self.sink.link_start(chat, self.source)
            except Exception as e:  # noqa: BLE001
                return [Reply(f"No pude iniciar la vinculación: {e}")]
            return [Reply("Abrí este enlace, entrá con tu Discord en el sitio de ADA y autorizá el bot:\n" + r["url"] +
                          "\nCuando termines tocá el botón.", [("✅ Ya vinculé", "link:" + r["code"])])]
        if cmd == "/cancelar":
            for t in [t for t, (c, _) in self.pending.items() if c == chat]:
                self.pending.pop(t)
            return [Reply("Listo, descarté lo pendiente.")]
        return [Reply("No conozco ese comando. /ayuda")]

    def _message(self, chat: str, text: str) -> list:
        now = self.clock()
        drafts = parse_message(text, now)
        if not drafts:
            return [Reply("No encontré una operación en tu mensaje.\n\n" + AYUDA)]
        bad = [(i, d.missing()) for i, d in enumerate(drafts, 1) if d.missing()]
        if bad:
            lines = [f"Operación {i}: me falta {' y '.join(m)}." for i, m in bad]
            return [Reply("\n".join(lines) + "\nEscribila de nuevo completa (ej: compré 1000 usdt a 1750 en binance).")]
        return self._propose(chat, drafts)

    def _propose(self, chat: str, drafts: list) -> list:
        token = secrets.token_hex(4)
        self.pending[token] = (chat, drafts)
        lines = [describe(d) for d in drafts]
        warns = [w for d in drafts for w in d.warnings]
        body = "¿Guardo esto?\n" + "\n".join(lines) + ("\n⚠️ " + "\n⚠️ ".join(warns) if warns else "")
        return [Reply(body, [("✅ Guardar", "ok:" + token), ("✖ Cancelar", "no:" + token)])]

    def allowed_chat(self, chat_id) -> bool:
        return str(chat_id) in self.allowed

    def handle_drafts(self, chat_id, drafts: list) -> list:
        """Para canales que ya armaron borradores (p. ej. desde una captura). Misma confirmacion y mismos permisos."""
        chat = str(chat_id)
        if not self.allowed:
            return self.handle(chat_id)
        if chat not in self.allowed:
            return []
        with self._lock:
            return self._propose(chat, drafts)

    def _action(self, chat: str, action: str) -> list:
        kind, _, token = action.partition(":")
        if kind == "link":
            try:
                ok = self.sink.link_check(chat, token)
            except Exception as e:  # noqa: BLE001
                return [Reply(f"No pude confirmar la vinculación: {e}")]
            return [Reply("Vinculado ✅ Ya podés cargar operaciones." if ok else
                          "Todavía no veo la autorización. Terminá el login en el enlace y tocá de nuevo.",
                          [] if ok else [("✅ Ya vinculé", "link:" + token)])]
        if kind == "undo":
            return self._undo(chat)
        entry = self.pending.get(token)
        if token in self.done:
            return [Reply("Eso ya estaba guardado.")]
        if not entry or entry[0] != chat:
            return [Reply("Esa operación ya no está pendiente.")]
        if kind == "no":
            self.pending.pop(token)
            return [Reply("Cancelado, no se guardó nada.")]
        if kind != "ok":
            return []
        _, drafts = self.pending.pop(token)
        now_ms = int(self.clock().timestamp() * 1000)
        ids = []
        try:
            for d in drafts:
                ids.append(self.sink.add(to_op(d, self.source, now_ms), chat=chat))
        except Exception as e:  # noqa: BLE001 - se informa y se deja la operacion pendiente
            for i in ids:
                try:
                    self.sink.delete(i, chat=chat)
                except Exception:  # noqa: BLE001
                    pass
            self.pending[token] = (chat, drafts)
            return [Reply(f"No pude guardar: {e}\nNo se guardó nada. Probá de nuevo con el botón.",
                          [("↻ Reintentar", "ok:" + token), ("✖ Cancelar", "no:" + token)])]
        self.done.add(token)
        self.saved.setdefault(chat, []).append(ids)
        return [Reply(f"Guardado ✅ ({len(ids)} operación{'es' if len(ids) != 1 else ''}).", [("↩ Deshacer", "undo:")])]

    def _undo(self, chat: str) -> list:
        batches = self.saved.get(chat) or []
        if not batches:
            return [Reply("No tengo nada guardado en esta sesión para deshacer.")]
        ids = batches.pop()
        failed = []
        for i in ids:
            try:
                self.sink.delete(i, chat=chat)
            except Exception as e:  # noqa: BLE001
                failed.append(str(e))
        if failed:
            batches.append(ids)
            return [Reply("No pude deshacer: " + failed[0])]
        return [Reply(f"Deshecho: borré {len(ids)} operación{'es' if len(ids) != 1 else ''}.")]
