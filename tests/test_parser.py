import unittest
from datetime import datetime

from ada_hub_bots.parser import ART, parse_message, to_float

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=ART)


class Numeros(unittest.TestCase):
    def test_formatos(self):
        for s, v in [("1750", 1750), ("1.750", 1750), ("1.250,5", 1250.5), ("1250,5", 1250.5), ("1750.5", 1750.5),
                     ("3.500.000", 3_500_000), ("0,16", 0.16)]:
            self.assertEqual(to_float(s), v, s)


class Parser(unittest.TestCase):
    def one(self, t):
        d = parse_message(t, NOW)
        self.assertEqual(len(d), 1, t)
        return d[0]

    def test_compra_basica(self):
        d = self.one("compré 1000 usdt a 1750 en binance, comisión 0,16%")
        self.assertEqual((d.side, d.usdt, d.price, d.platform), ("buy", 1000, 1750, "binance"))
        self.assertEqual((d.fee_type, d.fee_value), ("percent", 0.16))
        self.assertEqual(d.ars, 1_750_000)

    def test_venta_con_pago_y_contraparte(self):
        d = self.one("vendí 500 a 1.760 bybit mercadopago con Juan")
        self.assertEqual((d.side, d.usdt, d.price, d.platform, d.payment, d.counterparty),
                         ("sell", 500, 1760, "bybit", "mercadopago", "Juan"))

    def test_dos_operaciones(self):
        a, b = parse_message("compré 300 a 1745 y vendí 300 a 1756 en bybit", NOW)
        self.assertEqual((a.side, a.price, a.platform), ("buy", 1745, "bybit"))
        self.assertEqual((b.side, b.price, b.platform), ("sell", 1756, "bybit"))

    def test_pesos_y_k_y_ayer(self):
        d = self.one("venta 2k usdt por $3.500.000 binance ayer 14:30")
        self.assertEqual((d.usdt, d.ars, d.price), (2000, 3_500_000, 1750))
        t = datetime.fromtimestamp(d.ts / 1000, ART)
        self.assertEqual((t.day, t.hour, t.minute), (22, 14, 30))

    def test_comision_fija_y_decimales(self):
        d = self.one("compra de 1.250,5 usdt x 1.762 binance comision 0,05 usdt")
        self.assertEqual((d.usdt, d.price, d.fee_type, d.fee_value), (1250.5, 1762, "fixed_usdt", 0.05))

    def test_cliente_directo(self):
        d = self.one("vendi 800 usdt a 1755 a las 18:45 cliente Marta Gomez")
        self.assertEqual((d.op_type, d.platform, d.counterparty), ("cliente", "cliente_directo", "Marta Gomez"))
        self.assertEqual(datetime.fromtimestamp(d.ts / 1000, ART).hour, 18)

    def test_comision_no_es_contraparte(self):
        d = self.one("vendí 100 usdt a 1750 binance con comisión 0,16%")
        self.assertIsNone(d.counterparty)

    def test_sin_unidad_avisa(self):
        d = self.one("compré 100 usdt a 1750 binance comisión 0,16")
        self.assertEqual(d.fee_type, "percent")
        self.assertTrue(d.warnings)

    def test_faltantes(self):
        d = self.one("compré 100 usdt")
        self.assertEqual(d.missing(), ["precio"])
        self.assertEqual(parse_message("hola, ¿cómo andás?", NOW), [])

    def test_otc_con_fecha_y_pesos(self):
        d = self.one("COMPRA OTC Matias  de 500.000ARS a 1730  ARS por usdt  destino binance  fecha 1/12/2026")
        self.assertEqual((d.op_type, d.platform, d.counterparty, d.price, d.ars), ("otc", "binance", "Matias", 1730, 500000))
        self.assertAlmostEqual(d.usdt, 289.0173, 3)
        t = datetime.fromtimestamp(d.ts / 1000, ART)
        self.assertEqual((t.year, t.month, t.day), (2026, 12, 1))

    def test_vendedor_no_es_verbo(self):
        self.assertEqual(parse_message("el vendedor me escribió", NOW), [])


if __name__ == "__main__":
    unittest.main()
