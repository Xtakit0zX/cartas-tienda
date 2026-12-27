import unittest
from datetime import date, datetime, timedelta, timezone

from pruebas.simulado import ErrorRed, Mundo
from recolector.historial import anota, mejor, publicos
from recolector.modelo import a_dia, hoy_en


class Tramos(unittest.TestCase):
    def test_alarga_corta_y_deja_huecos(self):
        t = []
        for d, p in ((1, 10), (2, 10), (3, 12), (6, 12)):
            anota(t, d, p)
        self.assertEqual(publicos(t), [[1, 2, 10], [3, 3, 12], [6, 6, 12]])

    def test_segunda_corrida_corrige(self):
        t = []
        anota(t, 1, 10), anota(t, 2, 10), anota(t, 2, 15)
        self.assertEqual(publicos(t), [[1, 1, 10], [2, 2, 15]])
        anota(t, 2, 10)  # vuelve atrás: el tramo se recompone
        self.assertEqual(publicos(t), [[1, 2, 10]])
        anota(t, 1, 99)  # reloj atrasado: no toca lo escrito
        self.assertEqual(publicos(t), [[1, 2, 10]])

    def test_sin_stock_no_parte_la_serie_publica(self):
        t = []
        anota(t, 1, 10), anota(t, 2, 10, False)
        self.assertEqual(publicos(t), [[1, 2, 10]])
        self.assertEqual(mejor([{"t": "a", "tramos": t}], {"a": [[1, 2]]}, 2), [[1, 1, 10]])

    def test_mejor_calla_si_falta_quien_tenia_el_minimo(self):
        barata, cara = {"t": "a", "tramos": [[1, 3, 10, 1], [8, 8, 10, 1]]}, {"t": "b", "tramos": [[1, 8, 20, 1]]}
        lecturas = {"a": [[1, 3], [8, 8]], "b": [[1, 8]]}
        # días 4-6 sin punto; el 7 ya pasaron más de tres días y la barata deja de contar
        self.assertEqual(mejor([barata, cara], lecturas, 8), [[1, 3, 10], [7, 7, 20], [8, 8, 10]])
        # si se cae la cara no cambia nada
        self.assertEqual(mejor([{"t": "a", "tramos": [[1, 3, 10, 1]]}, {"t": "b", "tramos": [[1, 1, 20, 1]]}], {"a": [[1, 3]], "b": [[1, 1]]}, 3), [[1, 3, 10]])
        # si la tienda se leyó bien y la oferta ya no estaba, el mínimo sube de verdad
        self.assertEqual(mejor([{"t": "a", "tramos": [[1, 1, 10, 1]]}, {"t": "b", "tramos": [[1, 2, 20, 1]]}], {"a": [[1, 2]], "b": [[1, 2]]}, 2), [[1, 1, 10], [2, 2, 20]])

    def test_dia_de_lima(self):
        self.assertEqual(hoy_en(ahora=datetime(2026, 12, 28, 3, 0, tzinfo=timezone.utc)), date(2026, 12, 27))


class Corridas(unittest.TestCase):
    def setUp(self):
        self.m = Mundo({"a": {}, "b": {}})
        self.m.vende = {"a": {k: 1000 + k for k in range(1, 11)}, "b": {1: 5000}}
        self.addCleanup(__import__("shutil").rmtree, self.m.base)

    def tramos(self, h, i):
        return h["publica"]["hist"]["u-" + i.replace(":", "-")]["ofertas"].get(i)

    def oferta(self, h, i):
        return next((o for o in h["publica"]["ofertas"] if o["id"] == i), None)

    def test_tienda_caida_conserva_y_no_escribe(self):
        d = a_dia("2027-01-10")
        self.m.corre("2027-01-10")
        self.m.vende["a"] = ErrorRed("HTTP 500")
        h = self.m.corre("2027-01-11")
        self.assertEqual(self.tramos(h, "a:1:1"), [[d, d, 1001]])
        self.assertEqual(self.oferta(h, "a:1:1")["visto"], "2027-01-10")
        self.assertEqual({t["id"]: t["estado"] for t in h["publica"]["tiendas"]}, {"a": "caida", "b": "bien"})
        self.assertEqual(self.tramos(h, "b:1:1"), [[d, d + 1, 5000]])
        self.m.vende["a"] = {k: 1000 + k for k in range(1, 11)}
        self.assertEqual(self.tramos(self.m.corre("2027-01-12"), "a:1:1"), [[d, d, 1001], [d + 2, d + 2, 1001]])

    def test_formato_inesperado_no_tumba_la_corrida(self):
        self.m.vende["a"] = KeyError("x")
        h = self.m.corre("2027-01-10")
        self.assertEqual(h["salud"]["tiendas"]["a"]["estado"], "caida")
        self.assertIsNotNone(self.oferta(h, "b:1:1"))

    def test_caida_del_60(self):
        self.m.corre("2027-01-10")
        self.m.vende["a"] = {1: 1, 2: 2, 3: 3}
        h = self.m.corre("2027-01-11")
        self.assertEqual(h["salud"]["tiendas"]["a"]["estado"], "caida")
        self.assertEqual(self.oferta(h, "a:1:1")["precio"], 1001)
        self.m.corre("2027-01-11"), self.m.corre("2027-01-12")  # dos corridas del mismo día cuentan una vez
        h = self.m.corre("2027-01-13")  # tercer día igual: la tienda de verdad se achicó
        self.assertEqual((h["salud"]["tiendas"]["a"]["estado"], self.oferta(h, "a:1:1")["precio"]), ("bien", 1))

    def test_baja_del_60_justo_se_acepta(self):
        self.m.corre("2027-01-10")
        self.m.vende["a"] = {k: 1 for k in range(1, 5)}
        self.assertEqual(self.m.corre("2027-01-11")["salud"]["tiendas"]["a"]["estado"], "bien")

    def test_desaparecida_agotada_y_retirada(self):
        self.m.corre("2027-01-10")
        del self.m.vende["a"][1]
        h = self.m.corre("2027-01-11")
        self.assertEqual((self.oferta(h, "a:1:1")["stock"], self.oferta(h, "a:1:1")["visto"]), ("no", "2027-01-10"))
        self.assertEqual(len(self.tramos(h, "a:1:1")), 1)
        self.assertIsNotNone(self.oferta(self.m.corre("2027-02-09"), "a:1:1"))
        h = self.m.corre("2027-02-10")
        self.assertIsNone(self.oferta(h, "a:1:1"))
        self.assertIn("a:1:1", h["historia"]["ofertas"])  # su historia no se borra
        self.m.vende["a"][1] = 900
        self.assertEqual(len(self.tramos(self.m.corre("2027-02-20"), "a:1:1")), 2)

    def test_lectura_incompleta_no_da_por_agotado(self):
        self.m.corre("2027-01-10")
        del self.m.vende["a"][1]
        self.m.incompletas = {"a"}
        self.assertEqual(self.oferta(self.m.corre("2027-01-11"), "a:1:1")["stock"], "si")

    def test_se_oculta_a_los_21_dias(self):
        self.m.corre("2027-01-10")
        self.m.vende["a"] = ErrorRed("x")
        self.assertIsNotNone(self.oferta(self.m.corre("2027-01-31"), "a:1:1"))
        self.assertIsNone(self.oferta(self.m.corre("2027-02-01"), "a:1:1"))

    def test_segunda_corrida_y_version(self):
        d = a_dia("2027-01-10")
        self.assertEqual(self.m.corre("2027-01-10")["publica"]["version"], "20270110-1")
        self.m.vende["b"] = {1: 4000}
        h = self.m.corre("2027-01-10")
        self.assertEqual(self.tramos(h, "b:1:1"), [[d, d, 4000]])
        self.assertEqual(h["publica"]["version"], "20270110-2")

    def test_segunda_corrida_fallida_conserva_la_primera(self):
        d = a_dia("2027-01-10")
        self.m.corre("2027-01-10")
        self.m.vende["b"] = ErrorRed("x")
        self.assertEqual(self.tramos(self.m.corre("2027-01-10"), "b:1:1"), [[d, d, 5000]])

    def test_todas_fallan(self):
        self.m.corre("2027-01-10")
        self.m.vende = {"a": ErrorRed("x"), "b": ErrorRed("y")}
        h = self.m.corre("2027-01-11")
        self.assertIsNone(h["publica"])
        self.assertEqual(h["salud"]["tiendas"]["b"]["fallos"], 1)

    def test_solo_una_tienda_no_marca_las_demas(self):
        self.m.corre("2027-01-10")
        h = self.m.corre("2027-01-11", solo="b")
        self.assertEqual(h["salud"]["tiendas"]["a"]["estado"], "bien")
        self.assertEqual(self.oferta(h, "a:1:1")["visto"], "2027-01-10")


if __name__ == "__main__":
    unittest.main()
