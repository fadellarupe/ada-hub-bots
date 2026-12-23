"""python -m ada_hub_bots --channel telegram|whatsapp|consola   (destino: Hub ADA, HUBADA_API_URL)"""

import argparse
import logging
import os
import sys

from . import screenshot, transcribe
from .channels.telegram import TelegramChannel
from .channels.whatsapp import WhatsAppChannel
from .flow import Engine
from .sinks import HubAdaSink


def load_dotenv(path: str = ".env") -> None:
    """Carga KEY=VALUE de un .env local sin pisar variables ya definidas (opcional)."""
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main(argv=None) -> None:
    load_dotenv()
    ap = argparse.ArgumentParser(prog="ada_hub_bots")
    ap.add_argument("--channel", choices=["telegram", "whatsapp", "consola"], default="telegram")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8080")),
                    help="puerto del webhook de WhatsApp")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    url = os.environ.get("HUBADA_API_URL")
    if not url:
        sys.exit("Falta HUBADA_API_URL (la URL de la API del Hub ADA; para probar, el hub de referencia: "
                 "python -m ada_hub_bots.reference_hub)")
    sink = HubAdaSink(url, os.environ.get("HUBADA_TOKEN_FILE", "hubada_tokens.json"))
    allowed = {x.strip() for x in os.environ.get("ALLOWED_CHAT_IDS", "").split(",") if x.strip()}
    engine = Engine(sink, allowed, source=a.channel)
    stt = transcribe.transcribe if transcribe.available() else None
    vkey = os.environ.get("GOOGLE_VISION_API_KEY", "")
    ocr = (lambda img: screenshot.ocr_vision(img, vkey)) if vkey else None
    if a.channel == "telegram":
        TelegramChannel(os.environ.get("TELEGRAM_BOT_TOKEN", ""), engine, stt, ocr).run()
    elif a.channel == "whatsapp":
        WhatsAppChannel(engine, os.environ.get("WHATSAPP_ACCESS_TOKEN", ""), os.environ.get("WHATSAPP_PHONE_NUMBER_ID", ""),
                        os.environ.get("WHATSAPP_VERIFY_TOKEN", ""), os.environ.get("WHATSAPP_APP_SECRET", ""),
                        stt, ocr, graph_version=os.environ.get("WHATSAPP_GRAPH_VERSION", "v21.0")).run(port=a.port)
    else:  # consola: probar el flujo sin cuentas de Telegram ni WhatsApp
        engine.allowed = engine.allowed or {"consola"}
        print("Modo consola. Escribí una operación; 's' guarda, 'n' cancela, 'q' sale. /vincular para empezar.")
        last = link = None
        while True:
            line = input("> ").strip()
            if line == "q":
                break
            if line in ("s", "n") and last:
                reps = engine.handle("consola", action=("ok:" if line == "s" else "no:") + last)
            elif line == "l" and link:
                reps = engine.handle("consola", action=link)
            else:
                reps = engine.handle("consola", text=line)
            for r in reps:
                print(r.text)
                for _, act in r.buttons:
                    if act.startswith("ok:"):
                        last = act[3:]
                        print("   [s] guardar  [n] cancelar")
                    elif act.startswith("link:"):
                        link = act
                        print("   (cuando termines el login escribí 'l' para confirmar)")


if __name__ == "__main__":
    main()
