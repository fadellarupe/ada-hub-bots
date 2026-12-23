"""
Lectura de capturas de ordenes P2P de Binance (la pantalla "Orden completada").

1) OCR con Google Cloud Vision por REST (solo biblioteca estandar; clave GOOGLE_VISION_API_KEY).
2) Se reconstruyen las filas del texto con las coordenadas y se leen las etiquetas conocidas
   (Cantidad en fiat, Precio, Cantidad total, Comision, Fecha de creacion, Metodo de pago, Contraparte).
   El numero de orden NUNCA se usa como monto.
3) El resultado es un Draft: la persona lo confirma igual que un mensaje de texto.
"""

from __future__ import annotations

import base64
import json
import re
import urllib.request
from datetime import datetime
from typing import Optional

from .parser import ART, PAYMENTS, PLATFORMS, Draft, fold

VISION_URL = "https://vision.googleapis.com/v1/images:annotate"


# ---------- OCR
def ocr_vision(image: bytes, api_key: str, url: str = VISION_URL, timeout: int = 30) -> list:
    """-> lineas de texto reconstruidas por posicion. Lanza RuntimeError si Vision responde con error."""
    body = {"requests": [{"image": {"content": base64.b64encode(image).decode()},
                          "features": [{"type": "TEXT_DETECTION"}]}]}
    r = urllib.request.Request(url, data=json.dumps(body).encode(),
                               headers={"Content-Type": "application/json", "X-Goog-Api-Key": api_key})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            d = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read())["error"]["message"]
        except Exception:  # noqa: BLE001
            msg = f"HTTP {e.code}"
        raise RuntimeError(f"Google Vision: {msg}") from None
    res = (d.get("responses") or [{}])[0]
    if res.get("error"):
        raise RuntimeError("Google Vision: " + res["error"].get("message", "error"))
    return lines_from_annotations(res.get("textAnnotations") or [])


def lines_from_annotations(ann: list) -> list:
    """Agrupa las palabras (con caja) por fila y las ordena de izquierda a derecha."""
    words = []
    for a in ann[1:]:
        v = (a.get("boundingPoly") or {}).get("vertices") or []
        if len(v) < 4 or not a.get("description"):
            continue
        ys, xs = [p.get("y", 0) for p in v], [p.get("x", 0) for p in v]
        words.append({"t": a["description"], "x": min(xs), "yc": (min(ys) + max(ys)) / 2, "h": max(ys) - min(ys)})
    if not words:
        return [l for l in (ann[0].get("description", "").splitlines() if ann else []) if l.strip()]
    hs = sorted(w["h"] for w in words)
    tol = max(4.0, hs[len(hs) // 2] * 0.6)
    rows: list = []
    for w in sorted(words, key=lambda w: w["yc"]):
        if rows and abs(rows[-1]["yc"] - w["yc"]) <= tol:
            rows[-1]["w"].append(w)
            rows[-1]["yc"] = sum(x["yc"] for x in rows[-1]["w"]) / len(rows[-1]["w"])
        else:
            rows.append({"yc": w["yc"], "w": [w]})
    return [" ".join(x["t"] for x in sorted(r["w"], key=lambda x: x["x"])) for r in rows]


# ---------- numeros
def num_any(s: str) -> Optional[float]:
    """Acepta 22,000.00 (Binance en ingles) y 22.000,00 (es-AR). Un solo separador + 3 digitos = miles."""
    s = re.sub(r"[^\d.,]", "", s or "")
    if not s or not re.search(r"\d", s):
        return None
    if "." in s and "," in s:
        dec = "." if s.rfind(".") > s.rfind(",") else ","
        thou = "," if dec == "." else "."
        s = s.replace(thou, "").replace(dec, ".")
    elif "," in s or "." in s:
        sep = "," if "," in s else "."
        parts = s.split(sep)
        if len(parts) > 2 or (len(parts[-1]) == 3 and 1 <= len(parts[0]) <= 3 and parts[0] != "0"):
            s = "".join(parts)                  # miles
        else:
            s = parts[0] + "." + parts[1]       # decimal
    try:
        return float(s)
    except ValueError:
        return None


NUMTOK = r"\d[\d.,]*"


def _after(lines: list, label: str) -> Optional[str]:
    """Texto a la derecha de la etiqueta; si esta vacio, la linea siguiente."""
    rx = re.compile(label, re.I)
    for i, ln in enumerate(lines):
        m = rx.search(fold(ln))
        if m:
            rest = ln[m.end():].strip(" :·|")
            rest = re.sub(r"^[\(\[]?[ⓘiI]?[\)\]]?\s*", "", rest) if re.match(r"^[\(\[]?[ⓘiI][\)\]]?\s", rest) else rest
            if rest:
                return rest
            if i + 1 < len(lines):
                return lines[i + 1].strip()
    return None


def parse_order(lines: list, caption: str = "", now: Optional[datetime] = None) -> Optional[Draft]:
    """Devuelve un Draft o None si el texto no parece una orden P2P de Binance."""
    flat = [fold(l) for l in lines]
    text = " | ".join(flat)
    side = None
    for l in flat:
        m = re.search(r"\b(venta|compra)\s+(?:de\s+)?(?:usdt|usd|tether)\b", l)
        if m:
            side = "sell" if m.group(1) == "venta" else "buy"
            break
    if side is None or not re.search(r"cantidad total|cantidad en fiat|precio", text):
        return None
    d = Draft(side=side)

    v = _after(lines, r"cantidad en fiat")
    if v and (m := re.search(NUMTOK, v)):
        d.ars = num_any(m.group(0))
    v = _after(lines, r"^\W*precio\b")
    if v and (m := re.search(NUMTOK, v)):
        d.price = num_any(m.group(0))
    v = _after(lines, r"cantidad total")
    if v and (m := re.search(NUMTOK, v)):
        d.usdt = num_any(m.group(0))

    v = _after(lines, r"^\W*comision(?:es)?\b")
    if v and (m := re.search(r"(" + NUMTOK + r")\s*([A-Za-z$%]+)?", v)):
        val = num_any(m.group(1))
        unit = fold(m.group(2) or "")
        if val is not None:
            d.fee_value = val
            d.fee_type = "percent" if unit == "%" else "fixed_ars" if unit in ("ars", "$") else "fixed_usdt"
            if val == 0:
                d.fee_type, d.fee_value = "none", 0.0

    v = _after(lines, r"fecha de creacion")
    if v and (m := re.search(r"(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?", v)):
        y, mo, da, hh, mi, ss = (int(x or 0) for x in m.groups())
        try:
            d.ts = int(datetime(y, mo, da, hh, mi, ss, tzinfo=ART).timestamp() * 1000)
        except ValueError:
            pass

    v = _after(lines, r"metodo de pago")
    if v:
        fv = fold(v)
        d.payment = next((PAYMENTS[k] for k in sorted(PAYMENTS, key=len, reverse=True) if k in fv), None) \
            or re.sub(r"\s+", " ", v).strip().lower()
    v = _after(lines, r"nombre de la contraparte|contraparte")
    if v:
        d.counterparty = re.sub(r"\s+", " ", v).strip().title()

    cap = fold(caption or "")
    for k in sorted(PLATFORMS, key=len, reverse=True):
        if re.search(r"\b" + k + r"\b", cap):
            d.platform = PLATFORMS[k]
            break
    if d.platform == "otro":
        d.platform = "binance"
        d.warnings.append("Plataforma: asumí binance. Para otra, escribila en el pie de foto (ej. Bybit).")
    if re.search(r"\botc\b", cap):
        d.op_type = "otc"

    d.complete()
    # control de coherencia: pesos ≈ precio × USDT
    if d.ars and d.price and d.usdt and abs(d.price * d.usdt - d.ars) > 0.02 * d.ars:
        d.warnings.append("Los números de la captura no cierran (pesos ≠ precio × USDT). Revisalos antes de guardar.")
    return d


def read_order(image: bytes, caption: str, ocr, now: Optional[datetime] = None):
    """ocr: funcion bytes -> lineas. -> (Draft | None, aviso | None)."""
    lines = ocr(image)
    d = parse_order(lines, caption, now)
    if d is None:
        return None, "No reconocí una orden de Binance en la imagen. Probá con la captura completa de «Orden completada»."
    miss = d.missing()
    if miss:
        return None, "Leí la captura pero me falta " + " y ".join(miss) + ". Escribí la operación a mano."
    return d, None
