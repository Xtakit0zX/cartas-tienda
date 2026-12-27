import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pruebas.simulado import Mundo, programa, resolver
from recolector import publicar
from recolector.modelo import revisar_tiendas

RAIZ = Path(__file__).resolve().parent.parent
TIENDA = {"id", "nombre", "url", "ambito", "pais", "lugar", "moneda", "modo", "canal", "envio", "estado", "visto", "busca"}
OFERTA = {"id", "p", "t", "titulo", "url", "precio", "antes", "moneda", "idioma", "stock", "origen", "cert", "visto"}


class Publicar(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="prueba-publicar-"))
        self.addCleanup(shutil.rmtree, self.dir)

    def lee(self, ruta):
        return json.loads((self.dir / "publico/v1" / ruta).read_text("utf-8"))

    def test_corrida_grabada_cumple_el_contrato(self):
        with mock.patch.object(programa.emparejar, "resolver", resolver), mock.patch.object(programa.maestro, "cargar", lambda r, e: None), \
                mock.patch("builtins.print"):
            self.assertEqual(programa.principal(["--sin-red", "--salida", str(self.dir)]), 0)
        indice, c = self.lee("indice.json"), self.lee("pe/catalogo.json")
        self.assertEqual(set(indice["paises"][0]), {"id", "nombre", "moneda", "zona", "desde", "version"})
        self.assertEqual(indice["paises"][0]["version"], c["version"])
        self.assertEqual(len(c["ofertas"]), 10)
        for t in c["tiendas"]:
            self.assertEqual(set(t), TIENDA)
        estados = {t["id"]: (t["modo"], t["estado"]) for t in c["tiendas"]}
        self.assertEqual(estados["muestra-cerrada"], ("web", "caida"))
        self.assertEqual({t["id"]: t["envio"] for t in c["tiendas"]}["muestra-shopify"], "muestra-shopify")
        self.assertEqual(estados["muestra-enlace"], ("enlace", "enlace"))
        for o in c["ofertas"]:
            self.assertEqual(set(o) - {"vendedor", "tercero", "tarjeta"}, OFERTA)
            archivo = self.dir / f"publico/v1/pe/hist/{o['p']}.json"
            self.assertEqual(archivo.exists(), o["moneda"] == "PEN")  # lo extranjero no se mezcla con la serie peruana
            if archivo.exists():
                self.assertEqual(json.loads(archivo.read_text())["ofertas"][o["id"]][0][2], o["precio"])
        self.assertNotIn(str(self.dir), json.dumps(c))

    def test_oferta_de_red(self):
        m = Mundo({"a": {}, "ig": {"adaptador": "red", "canal": "instagram", "url": "https://www.instagram.com/ejemplo/",
                                  "ciudad": "Lima", "perfiles": [{"canal": "instagram", "url": "https://www.instagram.com/ejemplo/"}]}})
        self.addCleanup(shutil.rmtree, m.base)
        m.vende = {"a": {1: 1000}}
        x = {"id": "1", "tienda": "ig", "titulo": "ETB 151", "url": "https://www.instagram.com/p/abc/", "publicado": "2027-01-01",
             "caduca": "2027-12-01", "chat": "https://wa.me/51900000000"}
        m._pon("ofertas-manuales.json", {"ofertas": [x, dict(x, id="2", precio="99.90"), dict(x, id="3", url="https://malo.com/p")]})
        h = m.corre("2027-01-15")
        o = [o for o in h["publica"]["ofertas"] if o["t"] == "ig"]
        self.assertEqual([(i["precio"], i["origen"], i["cert"], i["caduca"], i["canal"]) for i in o],
                         [(None, "red", "baja", "2027-01-15", "instagram"), (9990, "red", "baja", "2027-01-15", "instagram")])
        self.assertNotIn("ig:2:1", h["historia"]["ofertas"])
        self.assertEqual({t["id"]: t["modo"] for t in h["publica"]["tiendas"]}, {"a": "web", "ig": "red"})
        self.assertFalse([o for o in m.corre("2027-01-16")["publica"]["ofertas"] if o["t"] == "ig"])

    def test_tarifas_de_envio(self):
        config = Path(__file__).parent.parent / "config" / "pe"
        reglas = set(json.loads((config / "reglas.json").read_text("utf-8"))["envios"])
        tiendas = json.loads((config / "tiendas.json").read_text("utf-8"))["tiendas"]
        self.assertTrue(all("envio" in t for t in tiendas))
        self.assertEqual({t["envio"] for t in tiendas if t["envio"]}, reglas)

    def test_repetidas_entre_cadenas(self):
        T = [{"id": "a", "nombre": "Plaza", "grupo": "g"}, {"id": "b", "nombre": "Otra", "grupo": "g"}, {"id": "c", "nombre": "Suelta"}]
        def o(i, t, precio, vendedor, tercero, titulo="ETB 151", **k):
            return {"id": f"{t}:{i}:1", "t": t, "p": f"u-{t}-{i}", "titulo": titulo, "precio": precio, "vendedor": vendedor, "tercero": tercero,
                    "stock": "si", "origen": "web", "idioma": "en", **k}
        ve = lambda *x: [i["id"] for i in publicar.sin_repetir(list(x), T)]
        self.assertEqual(ve(o(1, "b", 100, "PLAZA", True), o(2, "a", 100, "Plaza", False)), ["a:2:1"])  # a igual precio, el dueño
        self.assertEqual(ve(o(1, "b", 90, "Plaza", True), o(2, "a", 100, "Plaza", False)), ["b:1:1"])  # si no, la más barata
        self.assertEqual(len(ve(o(1, "b", 90, "Otro", True), o(2, "a", 100, "Plaza", False))), 2)
        self.assertEqual(len(ve(o(1, "a", 90, "Plaza", False), o(2, "a", 100, "Plaza", False))), 2)  # misma tienda: no se tocan
        self.assertEqual(len(ve(o(1, "c", 90, "Plaza", True), o(2, "a", 100, "Plaza", False))), 2)
        self.assertEqual(ve(o(1, "b", 100, "Plaza", True, "x", gtin=["1"]), o(2, "a", 100, "Plaza", False, "y", gtin=["1"])), ["a:2:1"])

    def test_repetidas_en_la_misma_tienda(self):
        def o(i, precio, **k):
            return {"id": i, "t": "s", "p": "u-" + i.replace(":", "-"), "titulo": "ETB 151", "precio": precio, "vendedor": "V", "tercero": True,
                    "stock": "si", "origen": "web", "idioma": "en", **k}
        ve = lambda *x: [i["id"] for i in publicar.sin_repetir(list(x), [{"id": "s", "nombre": "S"}])]
        self.assertEqual(ve(o("s:1:1", 159), o("s:1:2", 149)), ["s:1:2"])
        self.assertEqual(ve(o("s:1:1", 159, p="tp1"), o("s:2:2", 149, p="tp1")), ["s:2:2"])
        for otra in ({"vendedor": "W"}, {"titulo": "ETB 151 - Azul"}, {"idioma": "es"}):
            self.assertEqual(len(ve(o("s:1:1", 159), o("s:1:2", 149, **otra))), 2)
        self.assertEqual(len(ve(o("s:1:1", 159), o("s:2:2", 149))), 2)

    def test_tienda_que_tambien_vende_en_cadenas(self):
        T = [{"id": "u", "nombre": "Uno", "vendeComo": ["Uno Internacional"]}, {"id": "r", "nombre": "R", "grupo": "g"}, {"id": "s", "nombre": "S"}]
        def o(i, precio, **k):
            return {"id": i, "t": i[0], "p": "tp1", "titulo": "ETB " + i, "precio": precio, "stock": "si", "origen": "web", "idioma": "en", **k}
        ve = lambda *x: [i["id"] for i in publicar.sin_repetir(list(x), T)]
        cadena = dict(vendedor="UNO INTERNACIONAL", tercero=True)
        self.assertEqual(ve(o("u:1:1", 90), o("r:1:1", 100, **cadena), o("s:1:1", 95, **cadena)), ["u:1:1"])
        self.assertEqual(ve(o("u:1:1", 90), o("r:1:1", 100, vendedor="Otro", tercero=True), o("s:1:1", 95)), ["r:1:1", "s:1:1", "u:1:1"])

    def test_entrega_y_stock_confirmados(self):
        m = Mundo({"a": {"simula": {"zonas": ["1"]}}, "b": {}})
        m.vende = {"a": {"x": 100, "y": 200}, "b": {"z": 300}}
        leer = m.leer
        m.leer = lambda t, red: [dict(o, sim=["1", "1"]) for o in leer(t, red)]
        dice = lambda ofertas, t, red: {"a:x:1": {"stock": "no", "entrega": None}, "a:y:1": {"stock": "si", "entrega": "recojo"}}
        with mock.patch.object(programa.vtex, "confirma", dice):
            h = m.corre("2026-01-01")
        O = {o["id"]: o for o in h["publica"]["ofertas"]}
        self.assertEqual((O["a:x:1"]["stock"], O["a:y:1"]["entrega"]), ("no", "recojo"))
        self.assertFalse("entrega" in O["a:x:1"] or "entrega" in O["b:z:1"])
        self.assertEqual(h["ofertas"]["a:x:1"]["stock"], "no")
        with mock.patch.object(programa.vtex, "confirma", side_effect=ValueError):
            self.assertIsNotNone(m.corre("2026-01-02")["publica"])

    def test_tienda_que_deja_de_leerse_conserva_historial(self):
        m = Mundo({"a": {}, "b": {}})
        m.vende = {"a": {"x": 100, "y": 5}, "b": {"z": 300}}
        m.corre("2026-01-01")
        m.tiendas[0].update(adaptador="enlace")
        m.tiendas[1].update(idsViejos="^b:z:")
        m._pon("tiendas.json", {"tiendas": m.tiendas})
        m.vende = {"b": {"w": 1}}
        h = m.corre("2026-01-02")
        self.assertEqual([o["id"] for o in h["publica"]["ofertas"]], ["b:w:1"])
        self.assertEqual({"a:x:1", "a:y:1", "b:z:1", "b:w:1"}, set(h["historia"]["ofertas"]))

    def test_mejor_prefiere_a_la_propia_tienda(self):
        T = [{"id": "a"}, {"id": "b"}]
        h = lambda t, precio, tercero: {"p": "u-1", "t": t, "idioma": "en", "moneda": "PEN", "tercero": tercero, "tramos": [[5, 5, precio, 1]]}
        H = {"lecturas": {"a": [[5, 5]], "b": [[5, 5]]}, "ofertas": {"a:1:1": h("a", 100, False), "b:1:1": h("b", 80, True)}}
        O = [{"id": i, "p": "u-1"} for i in H["ofertas"]]
        x = publicar.historiales(O, H, T, "PEN", 5)["u-1"]
        self.assertEqual((x["mejor"], x.get("terceros"), len(x["ofertas"])), ({"en": [[5, 5, 100]]}, None, 2))
        x = publicar.historiales(O[1:], H, T, "PEN", 5)["u-1"]
        self.assertEqual(x["terceros"], ["en"])

    def test_si_todas_fallan_no_se_toca_lo_publicado(self):
        (self.dir / "publico/v1").mkdir(parents=True)
        (self.dir / "publico/v1/indice.json").write_text("viejo")
        salida = self.dir / "salida"
        with mock.patch.dict(programa.ADAPTADORES, {k: mock.Mock(side_effect=OSError) for k in ("shopify", "woo", "vtex", "jsonld")}), \
                mock.patch("builtins.print"), mock.patch.dict("os.environ", GITHUB_OUTPUT=str(salida)):
            self.assertEqual(programa.principal(["--sin-red", "--salida", str(self.dir)]), 2)
        self.assertEqual((self.dir / "publico/v1/indice.json").read_text(), "viejo")
        self.assertEqual(salida.read_text(), "publicar=no\n")
        self.assertTrue((self.dir / "estado/salud.json").exists())

    def test_no_borra_carpetas_ajenas(self):
        (self.dir / "ajena").mkdir()
        (self.dir / "ajena/foto.txt").write_text("x")
        with self.assertRaises(ValueError):
            publicar.publica(self.dir / "ajena", [], "x")
        self.assertTrue((self.dir / "ajena/foto.txt").exists())

    def test_revisa(self):
        t, p = [{"id": "a"}], [{"id": "u-1"}]
        o = {"id": "a:1:1", "p": "u-1", "t": "a", "url": "https://a.pe/"}
        publicar.revisa(p, [o], t)
        for ps, os in (([{"id": "../x"}], []), (p, [dict(o, p="otro")]), (p, [o, o]), (p + p, []), (p, [dict(o, url="http://a.pe")])):
            with self.assertRaises(ValueError):
                publicar.revisa(ps, os, t)

    def test_configuracion_real(self):
        for archivo in (RAIZ / "config").glob("*/tiendas.json"):
            self.assertEqual(revisar_tiendas(json.loads(archivo.read_text("utf-8"))["tiendas"]), [])

    def test_sin_datos_personales(self):
        for f in RAIZ.rglob("*"):
            if f.is_file() and f.suffix in (".py", ".json", ".md", ".yml") and "publico" not in f.parts:
                self.assertIsNone(re.search(r"/ho[m]e/\w|/tm[p]/cl|[\w.]+@(gmail|hotmail|outlook)\.", f.read_text("utf-8")), f)


if __name__ == "__main__":
    unittest.main()
