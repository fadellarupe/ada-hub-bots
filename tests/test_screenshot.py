import unittest
from datetime import datetime

from ada_hub_bots import screenshot as sc
from ada_hub_bots.channels.telegram import TelegramChannel
from ada_hub_bots.flow import Engine
from ada_hub_bots.parser import ART
from tests.helpers import FakeServer
from tests.helpers import Mem

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=ART)

# Texto de la captura real "Orden completada" (Binance, venta de USDT)
LINEAS = [
    "Orden completada", "Número de orden 10000000000000000001",
    "Venta USDT", "Cantidad en fiat ⓘ $ 22,000.00", "Precio $ 1,507.49", "Cantidad total 14.59 USDT",
    "Comisión ⓘ 0.02 USDT", "Fecha de creación 2026-06-17 20:52:21", "Método de pago Lemon Cash",
    "Nombre de la contraparte JUAN PEREZ",
]


class Numeros(unittest.TestCase):
    def test_formatos(self):
        for s, v in [("22,000.00", 22000), ("1,507.49", 1507.49), ("0.02", 0.02), ("22.000,00", 22000),
                     ("1.507,49", 1507.49), ("14.59", 14.59), ("1,750", 1750), ("3.500.000", 3500000), ("$ 2,5", 2.5)]:
            self.assertEqual(sc.num_any(s), v, s)


class Orden(unittest.TestCase):
    def test_captura_binance(self):
        d = sc.parse_order(LINEAS, "Binance")
        self.assertEqual((d.side, d.ars, d.price, d.usdt, d.platform), ("sell", 22000, 1507.49, 14.59, "binance"))
        self.assertEqual((d.fee_type, d.fee_value, d.payment, d.counterparty), ("fixed_usdt", 0.02, d.payment, "Juan Perez"))
        self.assertIn("lemon", d.payment)
        self.assertEqual(datetime.fromtimestamp(d.ts / 1000, ART).strftime("%Y-%m-%d %H:%M:%S"), "2026-06-17 20:52:21")
        self.assertEqual(d.warnings, [])          # numeros coherentes: 14.59 x 1507.49 ≈ 22000
        self.assertNotEqual(d.ars, 2.290071142035568e19)   # el numero de orden nunca es un monto

    def test_etiqueta_y_valor_en_lineas_separadas(self):
        d = sc.parse_order(["Compra USDT", "Cantidad en fiat", "$ 100,000.00", "Precio", "$ 1,500.00", "Cantidad total", "66.67 USDT"], "")
        self.assertEqual((d.side, d.ars, d.price, d.usdt), ("buy", 100000, 1500, 66.67))
        self.assertTrue(any("binance" in w for w in d.warnings))     # plataforma asumida

    def test_numeros_que_no_cierran_avisa(self):
        d = sc.parse_order(["Venta USDT", "Cantidad en fiat $ 50,000.00", "Precio $ 1,500.00", "Cantidad total 14.59 USDT"], "")
        self.assertTrue(any("no cierran" in w for w in d.warnings))

    def test_no_es_una_orden(self):
        self.assertIsNone(sc.parse_order(["Hola", "esto es una foto de un gato"], ""))

    def test_plataforma_en_pie_de_foto(self):
        d = sc.parse_order(LINEAS, "Bybit otc")
        self.assertEqual((d.platform, d.op_type), ("bybit", "otc"))

    def test_filas_desde_coordenadas(self):
        def w(t, x, y):
            return {"description": t, "boundingPoly": {"vertices": [{"x": x, "y": y}, {"x": x + 40, "y": y}, {"x": x + 40, "y": y + 20}, {"x": x, "y": y + 20}]}}
        ann = [{"description": "ignorado"}, w("$", 300, 103), w("Precio", 10, 100), w("1,507.49", 330, 101), w("14.59", 300, 140), w("USDT", 350, 141), w("total", 60, 139), w("Cantidad", 10, 140)]
        self.assertEqual(sc.lines_from_annotations(ann), ["Precio $ 1,507.49", "Cantidad total 14.59 USDT"])


class Vision(unittest.TestCase):
    def test_ocr_y_error(self):
        ok = {"responses": [{"textAnnotations": [{"description": "Venta USDT\nPrecio 1"}]}]}
        fake = FakeServer({("POST", "/v1/images:annotate"): lambda b, h, p: (200, ok)})
        try:
            self.assertEqual(sc.ocr_vision(b"x", "K", fake.url + "/v1/images:annotate"), ["Venta USDT", "Precio 1"])
            self.assertEqual(fake.calls[0][3].get("X-Goog-Api-Key"), "K")      # la clave va en cabecera, no en la URL
        finally:
            fake.close()
        bad = FakeServer({("POST", "/v1/images:annotate"): lambda b, h, p: (403, {"error": {"message": "API desactivada"}})})
        try:
            with self.assertRaisesRegex(RuntimeError, "API desactivada"):
                sc.ocr_vision(b"x", "K", bad.url + "/v1/images:annotate")
        finally:
            bad.close()


class TelegramFoto(unittest.TestCase):
    def setUp(self):
        self.fake = FakeServer({
            ("POST", "/botT/sendMessage"): lambda b, h, p: (200, {"ok": True, "result": {}}),
            ("POST", "/botT/getFile"): lambda b, h, p: (200, {"ok": True, "result": {"file_path": "p/x.jpg"}}),
            ("GET", "/file/botT/p/x.jpg"): lambda b, h, p: (200, {}),
        })
        self.e = Engine(Mem(), {"1"}, clock=lambda: NOW)

    def tearDown(self):
        self.fake.close()

    def foto(self, ch):
        ch.process({"update_id": 1, "message": {"chat": {"id": 1}, "caption": "Binance", "photo": [{"file_id": "a"}, {"file_id": "b"}]}})

    def test_foto_propone_y_confirma(self):
        ch = TelegramChannel("T", self.e, ocr=lambda img: LINEAS, api_base=self.fake.url)
        ch.download = lambda fid: b"img"
        self.foto(ch)
        sent = [c[2] for c in self.fake.calls if c[1] == "/botT/sendMessage"]
        self.assertIn("VENTA 14,59 USDT", sent[-1]["text"])
        ok = sent[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        self.assertEqual(self.e.sink.ops, {})                  # nada se guarda sin confirmar
        ch.process({"update_id": 2, "callback_query": {"id": "q", "data": ok, "message": {"chat": {"id": 1}}}})
        op = next(iter(self.e.sink.ops.values()))
        self.assertEqual((op["side"], op["usdtAmount"], op["price"], op["arsAmount"]), ("sell", 14.59, 1507.49, 22000))

    def test_sin_clave_avisa(self):
        ch = TelegramChannel("T", self.e, api_base=self.fake.url)
        self.foto(ch)
        self.assertIn("GOOGLE_VISION_API_KEY", [c[2] for c in self.fake.calls if c[1] == "/botT/sendMessage"][-1]["text"])

    def test_error_de_vision_se_avisa(self):
        def rota(img):
            raise RuntimeError("Google Vision: API desactivada")
        ch = TelegramChannel("T", self.e, ocr=rota, api_base=self.fake.url)
        ch.download = lambda fid: b"img"
        self.foto(ch)
        self.assertIn("API desactivada", [c[2] for c in self.fake.calls if c[1] == "/botT/sendMessage"][-1]["text"])

    def test_chat_ajeno_no_gasta_ocr(self):
        usados = []
        ch = TelegramChannel("T", self.e, ocr=lambda i: usados.append(1) or LINEAS, api_base=self.fake.url)
        ch.process({"update_id": 1, "message": {"chat": {"id": 9}, "photo": [{"file_id": "a"}]}})
        self.assertEqual((usados, self.fake.calls), ([], []))


if __name__ == "__main__":
    unittest.main()
