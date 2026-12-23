"""
Parser de operaciones P2P escritas en castellano rioplatense.

    "compré 1000 usdt a 1750 en binance, comisión 0,16%"
    "vendí 500 a 1.760 bybit mercadopago con Juan"
    "compré 300 a 1745 y vendí 300 a 1756 en bybit"
    "venta 2k usdt por $3.500.000 binance ayer 14:30"

Devuelve borradores (Draft). Nunca guarda nada: el flujo pide confirmación.
Solo biblioteca estándar.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

ART = timezone(timedelta(hours=-3))

DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b")

NUM = r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?"

PLATFORMS = {
    "binance": "binance", "bybit": "bybit", "okx": "okx", "bingx": "bingx", "bitget": "bitget",
    "letsbit": "letsbit", "fiwind": "fiwind", "cocos": "cocos", "ripio": "ripio", "lemon": "lemon",
    "belo": "belo", "buenbit": "buenbit", "kucoin": "kucoin", "mexc": "mexc",
}
PAYMENTS = {
    "mercadopago": "mercadopago", "mercado pago": "mercadopago", "mp": "mercadopago", "brubank": "brubank",
    "uala": "uala", "naranja": "naranjax", "naranjax": "naranjax", "personalpay": "personalpay",
    "personal pay": "personalpay", "transferencia": "transferencia", "prex": "prex", "belo": "belo",
}
STOP_NAMES = {"comision", "comisiones", "fee", "binance", "bybit", "okx", "ayer", "hoy", "usdt", "pesos", "ars",
              "un", "una", "el", "la", "y", "en", "a", "de", "por", "directo", "cliente", "las", "hs"}

_ACC = str.maketrans("áéíóúüÁÉÍÓÚÜ", "aeiouuaeiouu")  # misma longitud: los indices coinciden con el original


def fold(s: str) -> str:
    return s.translate(_ACC).lower()


def to_float(s: str) -> Optional[float]:
    """Numero es-AR: 1.250,5 / 1250,5 / 1.750 / 1750.5 / 1750."""
    s = s.strip()
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    elif "." in s:
        left, right = s.split(".")
        if len(right) == 3 and 1 <= len(left) <= 3 and left != "0":  # 1.750 -> 1750
            s = left + right
    try:
        return float(s)
    except ValueError:
        return None


@dataclass
class Draft:
    side: str                       # "buy" | "sell"
    usdt: Optional[float] = None
    price: Optional[float] = None
    ars: Optional[float] = None
    platform: str = "otro"
    counterparty: Optional[str] = None
    payment: Optional[str] = None
    fee_type: str = "none"          # none | percent | fixed_usdt | fixed_ars
    fee_value: float = 0.0
    ts: Optional[int] = None        # epoch ms
    op_type: str = "p2p"
    warnings: list = field(default_factory=list)

    def complete(self) -> None:
        if self.usdt and self.price and not self.ars:
            self.ars = self.usdt * self.price
        elif self.ars and self.price and not self.usdt:
            self.usdt = self.ars / self.price
        elif self.ars and self.usdt and not self.price:
            self.price = self.ars / self.usdt

    def missing(self) -> list:
        self.complete()
        out = []
        if not self.usdt:
            out.append("cantidad de USDT")
        if not self.price:
            out.append("precio")
        return out


def _when(text: str, now: datetime) -> Optional[int]:
    t = fold(text)
    day = now
    dm = DATE_RE.search(t)
    if dm:
        dd, mo = int(dm.group(1)), int(dm.group(2))
        yy = int(dm.group(3)) if dm.group(3) else now.year
        yy += 2000 if yy < 100 else 0
        try:
            day = now.replace(year=yy, month=mo, day=dd)
        except ValueError:
            dm = None
    if dm:
        pass
    elif re.search(r"\banteayer\b", t):
        day = now - timedelta(days=2)
    elif re.search(r"\bayer\b", t):
        day = now - timedelta(days=1)
    m = re.search(r"(?:a las\s*)?\b([01]?\d|2[0-3])(?::|\.)([0-5]\d)\s*(?:hs|h)?\b", t) or \
        re.search(r"\ba las\s+([01]?\d|2[0-3])\b(?!\s*usdt)", t)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2)) if m.lastindex and m.lastindex >= 2 else 0
        day = day.replace(hour=hh, minute=mm, second=0, microsecond=0)
    elif day is not now:
        day = day.replace(hour=12, minute=0, second=0, microsecond=0)
    else:
        return None
    return int(day.timestamp() * 1000)


def _strip(seg: str, m: "re.Match") -> str:
    return seg[:m.start()] + " " * (m.end() - m.start()) + seg[m.end():]


def parse_segment(orig: str, seg_fold: str, side: str) -> Draft:
    d = Draft(side=side)
    s = seg_fold
    # 2k -> 2000
    s = re.sub(r"(\d+(?:[.,]\d+)?)\s*k\b", lambda m: str(int((to_float(m.group(1)) or 0) * 1000)), s)

    if re.search(r"sin comision", s):
        s = re.sub(r"sin comision", " ", s)
    m = re.search(r"(?:comision(?:es)?|fee)\s*(?:de|del)?\s*(" + NUM + r")\s*(%|usdt|usd|ars|pesos|\$)?", s)
    if m:
        v = to_float(m.group(1)) or 0.0
        unit = m.group(2)
        if unit == "%":
            d.fee_type = "percent"
        elif unit in ("usdt", "usd"):
            d.fee_type = "fixed_usdt"
        elif unit in ("ars", "pesos", "$"):
            d.fee_type = "fixed_ars"
        else:  # sin unidad: <=1 se toma como %, >1 como USDT (se muestra en la confirmacion)
            d.fee_type = "percent" if v <= 1 else "fixed_usdt"
            d.warnings.append(f"Comisión sin unidad: la tomé como {'%' if v <= 1 else 'USDT'}. Escribí % o usdt si no es así.")
        d.fee_value = v
        s = _strip(s, m)

    for key in sorted(PLATFORMS, key=len, reverse=True):
        if re.search(r"\b" + key + r"\b", s):
            d.platform = PLATFORMS[key]
            break
    if re.search(r"\botc\b", s):
        d.op_type = "otc"
    if re.search(r"\bcliente directo\b|\bcliente\s+[a-z]", s) or re.search(r"\bdirecto\b", s):
        d.op_type, d.platform = "cliente", "cliente_directo"
    for key in sorted(PAYMENTS, key=len, reverse=True):
        mm = re.search(r"\b" + re.escape(key) + r"\b", s)
        if mm:
            d.payment = PAYMENTS[key]
            s = _strip(s, mm)
            break

    # ARS
    m = re.search(r"(?:por|=|total|pesos)\s*\$?\s*(" + NUM + r")\s*(?:pesos|ars)?\b", s) or \
        re.search(r"\$\s*(" + NUM + r")", s) or re.search(r"(" + NUM + r")\s*(?:pesos|ars)\b", s)
    if m:
        d.ars = to_float(m.group(1))
        s = _strip(s, m)
    # USDT
    m = re.search(r"(" + NUM + r")\s*(?:usdt|usd|u\$d|dolares|tether|teter)\b", s)
    if m:
        d.usdt = to_float(m.group(1))
        s = _strip(s, m)
    # precio
    m = re.search(r"(?:\ba\b|\bx\b|@|precio|cotizacion)\s*\$?\s*(" + NUM + r")", s)
    if m:
        d.price = to_float(m.group(1))
        s = _strip(s, m)
    # numeros sueltos
    rest = [to_float(x) for x in re.findall(NUM, re.sub(r"\b\d{1,2}[:.]\d{2}\b", " ", s))]
    rest = [x for x in rest if x]
    if d.usdt is None and rest:
        d.usdt = rest.pop(0)
    if d.price is None and rest:
        d.price = rest.pop(0)

    # contraparte (sobre el texto original, mismas posiciones)
    cm = re.search(r"\b(?i:con|contraparte|cliente|comprador|vendedor|otc)\s+([A-Za-z0-9_][\w.\-]*(?:\s+[A-ZÁÉÍÓÚÑ][\w.\-]*)?)", orig)
    if cm:
        name = cm.group(1).strip()
        first = fold(name.split()[0])
        if first not in STOP_NAMES and first not in PLATFORMS and first not in PAYMENTS and not re.match(r"^\d", first):
            d.counterparty = name
    d.complete()
    return d


def parse_message(text: str, now: Optional[datetime] = None) -> list:
    """-> [Draft]. Cada verbo (compré/vendí/compra/venta) abre una operacion."""
    now = now or datetime.now(ART)
    t = fold(text or "")
    verbs = [(m.start(), "buy" if m.group(0).startswith(("compr", "buy")) else "sell")
             for m in re.finditer(r"\b(?:compr\w*|vend\w*|venta|buy|sell)\b", t)]
    verbs = [(p, s) for p, s in verbs if not re.match(r"vendedor|compradora?", t[p:p + 10])]
    if not verbs:
        return []
    ts = _when(text, now)
    drafts = []
    for i, (pos, side) in enumerate(verbs):
        end = verbs[i + 1][0] if i + 1 < len(verbs) else len(t)
        seg_f, seg_o = t[pos:end], (text or "")[pos:end]
        seg_f = re.sub(r"^\w+\s*", " ", seg_f, count=1)   # saca el verbo
        seg_o = re.sub(r"^\w+\s*", " ", seg_o, count=1)
        # sacar fecha/hora del segmento para que no se confundan con numeros
        seg_f = DATE_RE.sub(" ", seg_f)
        seg_f = re.sub(r"\b(?:anteayer|ayer|hoy)\b", " ", seg_f)
        seg_f = re.sub(r"(?:a las\s*)?\b(?:[01]?\d|2[0-3])[:.][0-5]\d\s*(?:hs|h)?\b", " ", seg_f)
        d = parse_segment(seg_o, seg_f, side)
        d.ts = ts
        drafts.append(d)
    # "compré 300 a 1745 y vendí 300 a 1756 en bybit": la plataforma del final aplica a quien no tenga
    plats = [d.platform for d in drafts if d.platform != "otro"]
    if len(set(plats)) == 1:
        for d in drafts:
            if d.platform == "otro":
                d.platform = plats[0]
    return drafts
