import json
import unittest
from pathlib import Path
from unittest import mock

from recolector import modelo, red
from recolector.adaptadores import ADAPTADORES
from recolector.red import Bloqueada, ErrorRed, NoExiste, Red, RedGrabada, Robots

M = Path(__file__).parent / "muestras"
TIENDAS = {t["id"]: t for t in json.loads((M / "config/pe/tiendas.json").read_text("utf-8"))["tiendas"]}


def lee(i, **k):
    t = {**(TIENDAS[i] if i else {"id": "x", "nombre": "X"}), **k}
    r = RedGrabada(M, hosts=modelo.dominios(t))
    pares = [modelo.validar(o, t) for o in ADAPTADORES[t["adaptador"]](t, r)]
    return [v for v, _ in pares if v], [m for _, m in pares if m], r


class Adaptadores(unittest.TestCase):
    def test_shopify(self):
        o, malas, r = lee("muestra-shopify")
        self.assertEqual([x["id"] for x in o], ["muestra-shopify:101:1011", "muestra-shopify:102:1021", "muestra-shopify:102:1022"])
        self.assertEqual(o[0]["titulo"], "Pokémon TCG: Prismatic Evolutions Elite Trainer Box & más")
        self.assertEqual((o[0]["precio"], o[0]["antes"], o[0]["stock"]), (59900, 64900, "si"))
        self.assertEqual((o[1]["antes"], o[1]["stock"], o[2]["stock"]), (None, "preventa", "no"))
        self.assertTrue(o[2]["url"].endswith("/products/sobre-ssp?variant=1022"))
        self.assertEqual(malas, ["precio"])

    def test_shopify_otra_moneda_no_se_acepta(self):
        r = RedGrabada(M)
        r.galletas["cart_currency"] = "USD"
        with self.assertRaisesRegex(ErrorRed, "USD"):
            ADAPTADORES["shopify"](TIENDAS["muestra-shopify"], r)

    def test_shopify_seccion_perdida_deja_lectura_incompleta(self):
        o, _, r = lee("muestra-shopify", secciones=["pokemon", "borrada"])
        self.assertEqual(len(o), 3)
        self.assertFalse(r.completa)
        with self.assertRaises(ErrorRed):
            lee("muestra-shopify", secciones=["borrada"])

    def test_woo(self):
        o, malas, _ = lee("muestra-woo")
        d = {x["id"]: x for x in o}
        self.assertEqual(d["muestra-woo:10:0"]["titulo"], "Booster Bundle Destined Rivals – Pokémon")
        self.assertEqual((d["muestra-woo:10:0"]["precio"], d["muestra-woo:10:0"]["antes"]), (17900, 19900))
        self.assertEqual(d["muestra-woo:10:0"]["gtin"], ["0196214108783"])
        self.assertEqual((d["muestra-woo:20:21"]["precio"], d["muestra-woo:20:22"]["stock"]), (5990, "no"))
        self.assertIn("Español", d["muestra-woo:20:22"]["titulo"])
        self.assertEqual(d["muestra-woo:30:0"]["precio"], 2500)  # moneda declarada sin decimales
        self.assertEqual(malas, ["enlace"])

    def test_vtex(self):
        o, _, _ = lee("muestra-vtex")
        self.assertEqual(len(o), 1)
        self.assertEqual((o[0]["precio"], o[0]["antes"], o[0]["vendedor"]), (18990, 21990, "Vendedor Externo"))
        self.assertEqual(o[0]["url"], "https://www.vtex.example/pokemon-bundle/p")

    def test_jsonld(self):
        o, _, _ = lee("muestra-ficha")
        self.assertEqual([(x["precio"], x["moneda"], x["stock"]) for x in o], [(104999, "USD", "si"), (2499, "USD", "preventa")])
        self.assertEqual(o[0]["gtin"], ["196214108783"])

    def test_falabella(self):
        o, _, r = lee(None, adaptador="nextdata", url="https://www.fala.example", listas=["https://www.fala.example/s?page={n}"], propios=["Falabella"])
        self.assertEqual([(x["precio"], x["antes"], x["tarjeta"], x["vendedor"], x["tercero"], x["stock"]) for x in o],
                         [(139990, 189990, 129990, "Vendedor Uno", True, None), (7990, None, None, "Falabella", False, None)])
        self.assertTrue(r.completa)

    def test_ripley(self):
        o, _, _ = lee(None, adaptador="nextdata", formato="ripley", nombre="Ripley", url="https://ripley.example", listas=["https://ripley.example/juegos?page={n}"])
        self.assertEqual([(x["precio"], x["antes"], x["tarjeta"], x["tercero"], x["url"]) for x in o],
                         [(7990, None, 6390, False, "https://ripley.example/juegos/100"), (29900, 35000, None, True, "https://ripley.example/juegos/200")])

    def test_cadena_que_cambia_de_forma(self):
        with self.assertRaises(ErrorRed):
            lee(None, adaptador="nextdata", url="https://mag.example", listas=["https://mag.example/pokemon.html"])

    def test_magento(self):
        o, _, _ = lee(None, adaptador="magento", url="https://mag.example", listas=["https://mag.example/pokemon.html"])
        self.assertEqual([(x["titulo"], x["precio"], x["antes"], x["stock"], x["gtin"]) for x in o],
                         [("Lata & sobres 5", 11990, 13990, "si", ["196214108783"]), ("Lata & sobres 6", 5990, None, "no", [])])
        from recolector.adaptadores.magento import ficha
        f = ficha((M / "magento-ficha.html").read_text("utf-8"), "https://mag.example/f.html", {"id": "x"})[0]
        self.assertEqual((f["titulo"], f["precio"], f["stock"], f["id"]), ("Lata Pokémon Español", 11990, "si", "x:87:0"))

    def test_propias(self):
        una = lambda formato, u, c=None: lee(None, adaptador="propia", formato=formato, url=u, consulta=c)
        o = una("beyond", "https://bey.example", "/api?page={n}")[0][0]
        self.assertEqual((o["precio"], o["antes"], o["idioma"], o["url"]), (6500, 7500, "otro", "https://bey.example/product/details/7/pok-mon-tcg-booster-bundle"))
        o = una("levelup", "https://lev.example", "/t?p={n}")[0]
        self.assertEqual([(x["precio"], x["antes"], x["idioma"], x["stock"], x["url"]) for x in o], [(122000, 125000, "en", "si", "https://lev.example/producto?id=20")])
        o, _, r = una("binder", "https://bin.example", "/s?{n}")
        self.assertEqual((o[0]["precio"], o[0]["tercero"], o[0]["vendedor"], r.completa), (19000, True, "el más barato de 3 vendedores", False))
        o = una("rocket", "https://roc.example")[0][0]
        self.assertEqual((o["precio"], o["stock"]), (20000, "no"))

    def test_precio_sin_impuesto(self):
        o, _, _ = lee("muestra-ficha", sinImpuesto=0.18)
        self.assertEqual(o[1]["precio"], 2949)

    def test_vtex_sin_stock_fiable(self):
        self.assertIsNone(lee("muestra-vtex", stockFiable=False)[0][0]["stock"])

    def test_ajustes_por_tienda(self):
        self.assertTrue(all(x["antes"] is None for x in lee("muestra-woo", sinAntes=True)[0]))
        self.assertEqual(lee("muestra-woo", categorias=["Solo esto"])[0][0]["categorias"][0], "Solo esto")
        self.assertIn("posible falsificación", lee("muestra-woo", _excluye=["mini tin"])[1])

    def test_cerrada(self):
        with self.assertRaises(Bloqueada):
            lee("muestra-cerrada")


class Validacion(unittest.TestCase):
    T = {"id": "a", "url": "https://www.a.pe", "nombre": "A"}

    def mala(self, **k):
        o = modelo.oferta(self.T, 1, 1, "Sobre Pokémon", "https://a.pe/x", 1000)
        return modelo.validar({**o, **k}, self.T)[1]

    def test_rechazos(self):
        self.assertIsNone(self.mala())
        for u in ("http://a.pe/x", "https://b.pe/x", "https://a.pe.malo.com/x", "https://a.pe@malo.com/", "javascript:alert(1)", None, "https://a.pe:8080/x"):
            self.assertEqual(self.mala(url=u), "enlace", u)
        for p in (0, -5, None, 12.5, True, 10**15):
            self.assertEqual(self.mala(precio=p), "precio", p)
        self.assertEqual(self.mala(moneda="XXX"), "moneda")
        self.assertEqual(self.mala(id="a:../../x:1"), "identificador")
        self.assertIsNone(self.mala(origen="red", precio=None))

    def test_unica_excepcion_a_robots(self):
        class R(Red):
            def _robots(self, url):
                return Robots("User-agent: *\nDisallow: /")

            def _intenta(self, url, cabeceras, espera):
                return b"{}", None
        self.assertEqual(R().json("https://api.tcgdex.net/v2/es/sets"), {})
        for u in ("https://api.tcgdex.net/", "https://api.tcgdex.net/v1/x", "https://tcgdex.net/v2/", "https://api.tcgdex.net.example/v2/"):
            with self.assertRaises(Bloqueada):
                R().json(u)

    def test_codigos_de_barras(self):
        self.assertEqual(modelo.gtin_limpio(["2800012345678", "280001234567", None, "", "196214108783", "196214108783", "abc", "0000000000000"]), ["196214108783"])

    def test_texto_ajeno(self):
        self.assertEqual(modelo.limpio("&lt;script&gt;x()&lt;/script&gt;Lata <img src=x onerror=y> <b>roja</b>\n\u202e\x00"), "Lata roja")
        self.assertEqual(len(modelo.limpio("a" * 5000)), modelo.MAX_TITULO)
        self.assertEqual(modelo.limpio("precio < 50 soles"), "precio < 50 soles")

    def test_dinero(self):
        self.assertEqual(modelo.centimos("599.9", "PEN"), 59990)
        self.assertEqual(modelo.centimos("4980", "JPY"), 4980)
        self.assertEqual(modelo.centimos("59990", "PEN", 2), 59990)
        self.assertEqual(modelo.centimos("498000", "JPY", 2), 4980)
        for v in ("", "NaN", "Infinity", "gratis", None, "0", True):
            self.assertIsNone(modelo.centimos(v, "PEN"), v)


class Descargas(unittest.TestCase):
    def test_robots(self):
        r = Robots("User-agent: otro\nDisallow: /\n\nUser-agent: *\nDisallow: /collections/*+*\nDisallow: /cart\nAllow: /cart/x$\nCrawl-delay: 5\nSitemap: https://a.pe/s.xml")
        self.assertTrue(r.permite("https://a.pe/collections/a/products.json?limit=250"))
        self.assertFalse(r.permite("https://a.pe/collections/a+b"))
        self.assertFalse(r.permite("https://a.pe/cart.js"))
        self.assertTrue(r.permite("https://a.pe/cart/x"))
        self.assertEqual((r.espera, r.mapas), (5.0, ["https://a.pe/s.xml"]))
        self.assertFalse(Robots("User-agent: card-index\nDisallow: /\nUser-agent: *\nAllow: /").permite("https://a.pe/"))

    def red(self, respuestas):
        r = Red(hosts={"a.pe"})
        r.robots["https://a.pe"] = Robots()
        cola = list(respuestas)

        def una(url, cabeceras):
            x = cola.pop(0)
            if isinstance(x, Exception):
                raise x
            return x
        r._una = una
        return r

    def test_reintentos_y_bloqueo(self):
        with mock.patch.object(red.time, "sleep") as duerme:
            r = self.red([red._Espera("HTTP 503", 7), OSError(), (b'{"a":1}', None)])
            self.assertEqual(r.json("https://a.pe/x"), {"a": 1})
            self.assertIn(mock.call(7), duerme.mock_calls)
            r = self.red([Bloqueada("HTTP 403"), (b"{}", None)])
            with self.assertRaises(Bloqueada):
                r.json("https://a.pe/x")
            self.assertEqual(r.peticiones, 1)  # ante un bloqueo no se insiste
            with self.assertRaises(ErrorRed):
                self.red([OSError()] * 3).bytes("https://a.pe/x")

    def test_no_sale_del_dominio(self):
        with mock.patch.object(red.time, "sleep"):
            for destino in ("https://malo.com/", "http://a.pe/", "file:///etc/passwd", "https://127.0.0.1/"):
                with self.assertRaises(ErrorRed):
                    self.red([(b"", destino)]).bytes("https://a.pe/x")

    def test_captcha(self):
        with mock.patch.object(red.time, "sleep"), self.assertRaises(Bloqueada):
            self.red([(b"<html>comprueba que eres humano", None)]).json("https://a.pe/x")

    def test_una_por_segundo(self):
        r = self.red([(b"", None)] * 3)
        with mock.patch.object(red.time, "sleep") as duerme, mock.patch.object(red.time, "monotonic", return_value=5e6):
            r.bytes("https://a.pe/1"), r.bytes("https://a.pe/2")
        self.assertGreaterEqual(duerme.mock_calls[-1].args[0], 1.0)

    def test_muestra_que_falta(self):
        with self.assertRaises(NoExiste):
            RedGrabada(M).bytes("https://nada.example/")


if __name__ == "__main__":
    unittest.main()
