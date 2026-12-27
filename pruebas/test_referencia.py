import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from pruebas.simulado import Mundo
from recolector import referencia


def maestro(dia, precios=None, avisos=()):
    g = {"1": {"cat": 3, "p": [[10, "ETB"], [11, "Sobre"]]}, "2": {"cat": 85, "p": [[20, "Caja"]]}, "3": {"cat": 3, "p": []}}
    return SimpleNamespace(dia=dia, grupos=g, precios_=precios or {}, avisos_carga=list(avisos))


class Falsa:
    def __init__(self, fallan=()):
        self.pedidas, self.fallan = [], fallan

    def json(self, url):
        g = url.split("/")[-2]
        self.pedidas.append(g)
        if g in self.fallan:
            raise OSError
        return {"results": {"1": [{"productId": 10, "marketPrice": 50.0, "subTypeName": "Normal"}, {"productId": 99, "marketPrice": 1, "subTypeName": "Normal"},
                                  {"productId": 11, "marketPrice": None, "subTypeName": "Normal"}],
                            "2": [{"productId": 20, "marketPrice": 80.55, "subTypeName": "Normal"}]}[g]}


class Referencia(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="prueba-referencia-"))
        self.addCleanup(shutil.rmtree, self.dir)
        referencia.guarda_base(self.dir, {"2026-01-01": {10: 5000}, "2026-01-08": {10: 5000, 20: 8000}, "2026-01-09": {10: 5000}, "2026-01-10": {20: 8100}})
        self.dia = 20454  # 2026-01-01

    def suma(self, m, red=None):
        red = red or Falsa()
        referencia.actualiza(self.dir, m, red, lambda t: None)
        return red.pedidas

    def test_la_base_no_rellena_huecos(self):
        d = self.dia
        self.assertEqual(referencia.tramos(self.dir), {"10": [[d, d, 5000], [d + 7, d + 8, 5000]], "20": [[d + 7, d + 7, 8000], [d + 9, d + 9, 8100]]})

    def test_agrega_solo_el_dia_nuevo_y_una_vez(self):
        self.assertEqual(self.suma(maestro("2026-01-10")), [])  # ya está en la base
        self.assertEqual(self.suma(maestro("2026-01-11")), ["1", "2"])
        self.assertEqual(self.suma(maestro("2026-01-11")), [])
        self.assertEqual(self.suma(maestro(None)), [])
        self.assertEqual(self.suma(maestro("2026-01-12", avisos=["fecha de tcgcsv: OSError"])), [])
        d, p = self.dia, referencia.publicas(self.dir, maestro("2026-01-11"))
        self.assertEqual(p["tp20"], {"formato": 1, "idioma": "ja", "moneda": "USD", "fuente": "TCGplayer (TCGCSV)",
                                     "tramos": [[d + 7, d + 7, 8000], [d + 9, d + 9, 8100], [d + 10, d + 10, 8055]]})
        self.assertEqual((p["tp10"]["idioma"], set(p)), ("en", {"tp10", "tp20"}))

    def test_no_repite_lo_que_ya_pidio_el_emparejador(self):
        m = maestro("2026-01-11", {"1": {"dia": "2026-01-11", "usd": {"11": 4.99}}, "2": {"dia": "2026-01-01", "usd": {"20": 1}}})
        self.assertEqual(self.suma(m), ["2"])
        self.assertEqual(referencia.tramos(self.dir)["11"], [[self.dia + 10, self.dia + 10, 499]])

    def test_lo_que_falla_se_pide_despues(self):
        self.suma(maestro("2026-01-11"), Falsa(fallan=("2",)))
        self.assertEqual(self.suma(maestro("2026-01-11")), ["2"])
        self.assertEqual(referencia.tramos(self.dir)["20"][-1], [self.dia + 10, self.dia + 10, 8055])

    def test_version_normal_primero(self):
        r = [{"productId": 1, "marketPrice": 9, "subTypeName": "Holofoil"}, {"productId": 1, "marketPrice": 5, "subTypeName": "Normal"}, {"productId": 1, "marketPrice": 7, "subTypeName": "Holofoil"}]
        self.assertEqual(referencia.precios(r, {1}), {1: 500})


class Previo(unittest.TestCase):
    def corre(self, renglones, **vende):
        m = Mundo({"a": {}, "b": {}})
        m.vende = vende or {"a": {"x": 100}}
        if renglones is not None:
            (m.base / "historico").mkdir()
            (m.base / "historico" / "pe.jsonl").write_text("\n".join(r if isinstance(r, str) else json.dumps(r) for r in renglones), "utf-8")
        with mock.patch("pruebas.simulado.resolver", self.resolver):
            return m.corre("2026-01-10")["publica"]["hist"]

    @staticmethod
    def resolver(crudas, maestro, config):
        """Une por título, para probar el camino de lo reconocido."""
        p = {c["id"]: "u-" + c["titulo"].lower().replace(" ", "-") for c in crudas}
        return [{"id": i, "nombre": i} for i in set(p.values())], [{"id": c["id"], "p": p[c["id"]], "idioma": c["idioma"]} for c in crudas], []

    def r(self, precio, dia, **k):
        return {"tienda": "a", "titulo": "Producto x", "url": "http://a.example/viejo", "idioma": "es", "precio": precio, "dia": dia, "fuente": "archive.org", "copia": "c", "categorias": [], **k}

    def test_sin_archivo_no_pasa_nada(self):
        h = self.corre(None)
        self.assertEqual(set(h["u-producto-x"]), {"formato", "desde", "mejor", "ofertas"})

    def test_el_menor_de_cada_dia_por_idioma(self):
        h = self.corre([self.r(300, "2025-05-01"), self.r(250, "2025-05-01", tienda="cerrada", url="https://cerrada.example/1"), self.r(200, "2025-05-01", stock="no"),
                        self.r(400, "2025-05-09"), self.r(500, "2025-05-01", idioma="ja"), self.r(600, "2025-05-02", idioma=None),
                        self.r(1, "2026-01-10"), self.r(1, "2026-02-01"), self.r(0, "2025-05-03"), self.r(5, "2025-05-03", titulo="Otra cosa"), "{roto"])
        h = h["u-producto-x"]
        d = 20209  # 2025-05-01
        self.assertEqual(h["previo"], {"es": [[d, 250, "cerrada", "archive.org"], [d + 8, 400, "a", "archive.org"]], "ja": [[d, 500, "a", "archive.org"]],
                                       "null": [[d + 1, 600, "a", "archive.org"]]})
        self.assertEqual((h["desde"], h["mejor"]), ("2026-01-10", {"null": [[20463, 20463, 100]]}))
        self.assertEqual(len(h["ofertas"]), 1)
