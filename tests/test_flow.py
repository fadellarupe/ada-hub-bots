import os
import tempfile
import unittest
from datetime import datetime

from ada_hub_bots.flow import Engine
from ada_hub_bots.parser import ART
from ada_hub_bots.sinks import HubAdaSink
from tests.helpers import FakeServer

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=ART)


class Flujo(unittest.TestCase):
    def test_sin_lista_no_guarda_y_dice_el_id(self):
        e = Engine(HubAdaSink("http://127.0.0.1:1", os.devnull), set())
        self.assertIn("77", e.handle("77", text="compré 100 usdt a 1750")[0].text)

    def test_chat_no_permitido_se_ignora(self):
        e = Engine(HubAdaSink("http://127.0.0.1:1", os.devnull), {"1"})
        self.assertEqual(e.handle("9", text="compré 100 usdt a 1750"), [])

    def test_vinculacion_con_servidor_simulado(self):
        state = {"linked": False}
        fake = FakeServer({
            ("POST", "/v1/links"): lambda b, h, p: (201, {"code": "C1", "url": "https://ada.example/vincular/C1"}),
            ("GET", "/v1/links/C1"): lambda b, h, p: (200, {"status": "linked", "token": "tok"} if state["linked"] else {"status": "pending"}),
            ("POST", "/v1/operations"): lambda b, h, p: (201, {"id": "op1"}) if h.get("Authorization") == "Bearer tok" else (401, {}),
            ("DELETE", "/v1/operations/op1"): lambda b, h, p: (200, {}),
        })
        try:
            with tempfile.TemporaryDirectory() as d:
                tf = os.path.join(d, "t.json")
                e = Engine(HubAdaSink(fake.url, tf), {"1"}, source="telegram", clock=lambda: NOW)
                ok = e.handle("1", text="compré 100 usdt a 1750")[0].buttons[0][1]
                self.assertIn("vinculá", e.handle("1", action=ok)[0].text)
                r = e.handle("1", text="/vincular")
                self.assertIn("https://ada.example/vincular/C1", r[0].text)
                self.assertIn("Todavía no", e.handle("1", action=r[0].buttons[0][1])[0].text)
                state["linked"] = True
                self.assertIn("Vinculado", e.handle("1", action=r[0].buttons[0][1])[0].text)
                self.assertIn("Guardado", e.handle("1", action=ok)[0].text)
                self.assertIn("Deshecho", e.handle("1", text="/deshacer")[0].text)
        finally:
            fake.close()


if __name__ == "__main__":
    unittest.main()
