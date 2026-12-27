"""Emparejado: ante la duda, producto suelto. Una unión falsa es el peor error posible."""
import json
import re
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from recolector import emparejar, maestro, texto

AQUI = Path(__file__).parent
CONFIG = AQUI.parent / "config"
MAESTRO = maestro.Maestro(json.loads((AQUI / "maestro-prueba.json").read_text("utf-8")))
CAJA = "Pokemon TCG Pitch Black Booster Box Inglés"


def oferta(titulo, i="t:1:1", **k):
    return {"id": i, "tienda": i.split(":")[0], "titulo": titulo, "url": "https://tienda.example/p", "precio": None, "antes": None, "moneda": "PEN", "stock": "si",
            "gtin": [], "img": None, "categorias": [], "origen": "web", "idioma": None, "vendedor": None, **k}


def resolver(*crudas, config=CONFIG):
    return emparejar.resolver(list(crudas), MAESTRO, config)


def uno(titulo, **k):
    """('tp…', 'suelto' o 'descartado', idioma)."""
    _, o, _ = resolver(oferta(titulo, **k))
    if not o:
        return "descartado", None
    return (o[0]["p"] if o[0]["p"].startswith("tp") else "suelto"), o[0]["idioma"]


def casos():
    return json.loads((AQUI / "titulos.json").read_text("utf-8"))["titulos"]


class Cartuchera(unittest.TestCase):
    def test_pencil_case_no_es_caja_de_varias(self):
        p, _, _ = resolver(oferta("Pokemon TCG Back to School Pencil Case 2030 2 sobres", categorias=["Pokémon"]))
        self.assertEqual([None], [x.get("envase") for x in p])


class Titulos(unittest.TestCase):
    def test_titulos_reales(self):
        cs = casos()
        self.assertGreaterEqual(sum(not c.get("inventado") for c in cs), 150)
        crudas = [oferta(c["titulo"], f"t:{i}:1", precio=c.get("precio"), gtin=c.get("gtin", []), categorias=c.get("categorias", [])) for i, c in enumerate(cs)]
        sale = {o["id"]: o for o in resolver(*crudas)[1]}
        for i, c in enumerate(cs):
            with self.subTest(c["titulo"]):
                o = sale.get(f"t:{i}:1")
                self.assertEqual("descartado" if not o else o["p"] if o["p"].startswith("tp") else "suelto", c["espera"])
                if "idioma" in c:
                    self.assertEqual(o["idioma"], c["idioma"])


class Reglas(unittest.TestCase):
    def test_unidad_caja_y_case_son_distintos(self):
        v = [uno(f"Pokemon TCG Pitch Black {x} Inglés")[0] for x in ("Booster Pack", "Sleeved Booster Pack", "Booster Bundle", "Booster Box", "Booster Box Case")]
        self.assertTrue(all(x.startswith("tp") for x in v), v)
        self.assertEqual(len(set(v)), 5)

    def test_el_idioma_no_se_mezcla(self):
        en, es = uno(CAJA), uno("Pokemon TCG Tinieblas Umbrías Booster Box Español")
        self.assertEqual((en[1], es[1]), ("en", "es"))
        self.assertEqual(en[0], es[0])  # el mismo producto; cada oferta dice su idioma
        for otro in ("Japonés", "Coreano", "Chino", "Portugués"):
            self.assertEqual(uno(f"Pokemon TCG Pitch Black Booster Box {otro}")[0], "suelto", otro)

    def test_el_codigo_de_barras_no_manda_sobre_el_titulo(self):
        etb = next(p for g in MAESTRO.grupos.values() for p in g["p"] if p[1] == "Pitch Black Elite Trainer Box")
        self.assertTrue(etb[2])
        self.assertEqual(uno("Pokemon TCG Pitch Black Elite Trainer Box", gtin=etb[2])[0], f"tp{etb[0]}")
        self.assertNotEqual(uno("Pokemon TCG Chaos Rising Elite Trainer Box", gtin=etb[2])[0], f"tp{etb[0]}")
        self.assertNotEqual(uno(CAJA, gtin=etb[2])[0], f"tp{etb[0]}")

    def test_codigos_que_no_son_de_barras(self):
        for malo in ("2800012345678", "0212345678903", "123", "", None, "abc", "TCG-PITCH06", "9" * 400):
            self.assertIsNone(texto.gtin14(malo), malo)

    def test_colecciones_dobles_displays_y_cases_no_son_la_unidad(self):
        unidad = uno("Pokemon TCG 30th Celebration Ultra Premium Collection Umbreon Ingles", precio=110000)[0]
        self.assertEqual(unidad, "tp704191")
        self.assertEqual(uno("Pokemon TCG 30th Celebration Ultra Premium Collection Espeon Ingles", precio=110000)[0], "tp704190")
        for t in ("Promoción – 2 Pokemon TCG 30th UltraPremium Collection Night & Day – Inglés", "Pokemon – 30th Celebration – Ultra Premium Collection – Day & Night",
                  "Pokemon TCG 30th Celebration Ultra Premium Collection - Umbreon/Espeon Ex", "Pokemon TCG 30th Celebration Ultra Premium Collection Umbreon Case",
                  "Pokemon TCG 30th Celebration Ultra Premium Collection Umbreon Display", "Pokemon TCG Chaos Rising Mega Greninja ex Premium Collection 6 unidades",
                  "Pokemon TCG Chaos Rising Mega Greninja ex Premium Collection Display"):
            self.assertEqual(uno(t)[0], "suelto", t)
        self.assertNotEqual(uno("Pokemon TCG Delta Reign 3 Pack Blister Case")[0], "tp712093")

    def test_cantidad_escrita_como_ct(self):
        self.assertEqual(uno("Pokemon TCG Pitch Black Booster Bundle (6 ct.)"), uno("Pokemon TCG Pitch Black Booster Bundle"))
        self.assertEqual(uno("Pokemon TCG Pitch Black Display (36.ct)")[0], uno(CAJA)[0])
        self.assertEqual(uno("Pokemon TCG Pitch Black Booster Bundle (10ct.)")[0], "suelto")
        self.assertEqual(uno("Pokemon TCG Pitch Black Booster Box 18 packs")[0], "suelto")

    def test_coleccion_de_mas_o_personaje_callado(self):
        self.assertEqual(uno("Chaos Rising – Mega Greninja Ex Premium Collection Box")[0], "tp" + self.id("Mega Greninja ex Premium Collection"))
        self.assertEqual(uno("Delta Reign Tripack ESPAÑOL – Pokemon TCG")[0], "tp712093")
        for t in ("Pokemon TCG Phantasmal Flames 3 Pack Blister", "Pokemon TCG Delta Reign 3 Pack Blister Surtido", "Pokemon TCG Delta Reign 3 Pack Blister Pikachu",
                  "Pokemon TCG Delta Reign Checklane Blister"):  # hay varios, o el que nombra no existe
            self.assertEqual(uno(t)[0], "suelto", t)
        self.assertEqual(uno("Pokemon TCG Mega Evolution Elite Trainer Box Lucario")[0], "tp648394")
        self.assertEqual(uno("Pokemon TCG Mega Evolution Elite Trainer Box")[0], "suelto")
        self.assertEqual(uno("Pokemon TCG Delta Reign Tripack", precio=1500)[0], "suelto")  # estas uniones exigen además un precio normal

    def id(self, nombre):
        return next(str(p[0]) for g in MAESTRO.grupos.values() for p in g["p"] if p[1] == nombre)

    def test_descartes_recuperados_y_los_que_siguen(self):
        for t in ("30th Celebration Pack", "TCG Pokemon Kit para entrenadores Fezandipiti Ex", "Colección Erika", "Colección Larry"):
            self.assertEqual(uno(t)[0], "suelto", t)
        for t in ("Pokemon Center Lonchera Pokemon Bulbasaur", "Pokemon Jazwares Pack 3 Unidades Kabuto Team", "TCG Ponyta Gem Pack Vol.4 Chinese Ver.",
                  "Pokemon Folder 9 Pocket 990 Cartas Pokeball Charizard", "Mazo de cartas Pokémon 100 cartas surtidas con caja oficial",
                  "TCG Blind Box Eevee & Evolutions Quicksand Card Display Pendant Gifts", "Pokemon TCG Terastal Grand Gathering Badge Set Ver. Chinese", "Porta Deck Red Charmander Pokemon",
                  "Pokemon Tcg Flareon ex 146 131 Español", "Pokemon Takara Tomy Paldea Pikachu"):
            self.assertEqual(uno(t)[0], "descartado", t)

    def test_nombre_abreviado_con_un_solo_candidato(self):
        for t, precio, nombre in (
                ("Pokemon TCG Deck Lycanroc V Ingles", 5900, "V Battle Deck [Lycanroc V]"),
                ("Pokemon TCG Mega Forces Tin Zeraora Ex 2026 Español", 12800, "Mega Forces Tin [Mega Zeraora ex]"),
                ("Pokemon TCG Collector Chest BTS 2024", 15000, "Back-to-School 2024 Collector Chest"),
                ("10-10438-106- POKEMON TCG DELTA R ETB ESPAÑOL", 27900, "Delta Reign Elite Trainer Box"),
                ("Pokemon TCG Mega Evolution 06 Delta Reign Elite Trainer Box", 25000, "Delta Reign Elite Trainer Box"),
                ("Pokemon TCG Spring Mega Charizard Y Tin Español", 8900, "Mega Charizard Tin (Mega Charizard Y)"),
                ("Cartas Pokemon TCG – Paquetón Destined Rivals 60 Cards (Español)", 15900, "Destined Rivals Booster Bundle"),
                ("Cartas Pokemon TCG Delta Reign - Seel 30 Cards Set Español", 7900, "Delta Reign 3 Pack Blister [Seel]"),
                ("Pokemon TCG World Championships Deck 2024 Regidrago Vstar Ingles", 8900, "2024 World Championship Deck: Evan Pavelski (Regidrago VSTAR)")):
            self.assertEqual(uno(t, precio=precio)[0], "tp" + self.id(nombre), t)
        for t in ("Mantine Cards Set Pokemon TCG", "Pokemon TCG Mimikyu Lata Exclusivo Ingles", "Pokemon TCG Ascended Heroes Mega Emboar EX Español",
                  "Pokemon TCG Unova Mini Tin (1 unidad)", "Pokemon TCG Mega Forces Tin Español 2026 C/u"):  # hay varios, o muy poco para saberlo
            self.assertEqual(uno(t, precio=9000)[0], "suelto", t)

    def test_case_a_precio_de_una_unidad(self):
        self.assertEqual(uno("Pokemon TCG Delta Reign Elite Trainer Box Case (x10 unidades)", precio=195000)[0], "tp" + self.id("Delta Reign Elite Trainer Box Case"))
        for t in ("Pokemon TCG Mega Moonlit Tin Case (6 Tins)", "Pokemon TCG Prismatic Evolutions Mini Tin Display"):
            for stock in ("si", "no"):
                self.assertEqual(uno(t, precio=10000, stock=stock)[0], "suelto", t)
        p = resolver(oferta("Pokemon TCG Display Journey Together Booster Bundle Inglés", precio=72000))[0][0]
        self.assertEqual((p["tipo"], p["envase"]), ("bundle", "display"))

    def test_agotada_con_precio_viejo(self):
        self.assertTrue(uno(CAJA, precio=30000, stock="no")[0].startswith("tp"))
        self.assertEqual(uno(CAJA, precio=30000, stock="si")[0], "suelto" if 300 / 3.486 / MAESTRO.precio(*self.de("Pitch Black Booster Box"))[0] < .2 else uno(CAJA)[0])
        self.assertEqual(uno(CAJA, precio=2500, stock="no")[0], "suelto")  # ni agotada puede ser otra unidad

    def de(self, nombre):
        return next((g, p[0]) for g, x in MAESTRO.grupos.items() for p in x["p"] if p[1] == nombre)

    def test_serie_no_es_coleccion(self):
        for t in ("TIN Mega Charizard EX XY – ESPAÑOL – Pokémon TCG", "Sobre Pokémon TCG Escarlata y Púrpura en Español"):
            self.assertIsNone(resolver(oferta(t))[0][0]["set"], t)

    def test_idioma_de_la_variante_y_contradicciones(self):
        self.assertEqual(uno("Pokemon TCG Pitch Black Elite Trainer Box Ingles y Español - Idioma: Español")[1], "es")
        productos, ofertas, _ = emparejar.resolver([oferta("Pokémon TCG: Sobre Individual 30th Celebration ESPAÑOL", "retroshop:4298:0", precio=3000)], MAESTRO, CONFIG)
        self.assertTrue(productos[0]["suelto"])
        self.assertIsNone(ofertas[0]["idioma"])

    def test_japones(self):
        cat = {f"tp{p[0]}": g["cat"] for g in MAESTRO.grupos.values() for p in g["p"]}
        caja = lambda n: "tp" + self.id(n + " Booster Box")
        for t, precio, nombre in (
                ("TCG MEGA Storm Emerald Box Japones", 62900, "Storm Emeralda"), ("Storm Emerald (M6) Booster Box Japonés - Pokémon TCG - Mega Rayquaza ex", 69900, "Storm Emeralda"),
                ("Pokémon TCG - Caja Sellada Japonesa M4 Ninja Spinner (Giro Ninja) - 30 Sobres", 49900, "Ninja Spinner"), ("TCG Pokemon Box Mega Dream Ex – Idioma Japonés", 25000, "Mega Dream ex"),
                ("Pokemon TCG – Supercharged Breaker – Booster Box Japones", 44900, "Super Electric Breaker"), ("Pokemon Card Night Wanderer Booster Japanese Shrink", 42900, "Night Wanderer"),
                ("Pokemon TCG Mask of Change sv6 Twilight Masquerade Booster Box En Japones", 29900, "Transformation Mask"), ("POKEMON TCG ack Ancient Roar Box JAPONES", 21900, "Ancient Roar")):
            self.assertEqual(uno(t, precio=precio), (caja(nombre), "ja"), t)
        self.assertEqual(uno("Pokemon TCG deck Build Box Obsidian Flame Japones", precio=19900)[0], "tp" + self.id("Ruler of the Black Flame Deck Build Box"))
        for t in ("Pokemon TCG Japones Card File Set", "Pokemon TCG Starter Deck 100 Japanese", "Pokemon TCG Storm Emerald Deck Build Box Japones", "Pokemon TCG White Flare Card File Box Japones",
                  "Pokemon TCG Storm Emerald Booster Box Case Japones", "Pokemon TCG Ninja Spinner Box 6 unidades Japones", "Pokemon TCG Mask of Change sv6 Twilight Masquerade En Japones",
                  "Pokemon TCG Pitch Black Booster Box JP Ingles", "Pokemon TCG World Championship 2025 JP Raging Bolt Ingles", "Pokemon TCG Storm Emerald Booster Box", "Pokemon TCG Storm Emerald Booster Box Korean"):
            self.assertEqual(uno(t, precio=50000)[0], "suelto", t)
        # el mismo nombre en las dos categorías: cada idioma con su ficha
        for t, c in (("Pokemon TCG Black Bolt Booster Pack Japones", 85), ("Pokemon TCG Black Bolt Booster Pack Ingles", 3), ("Pokemon TCG Black Bolt Booster Pack Español", 3)):
            self.assertEqual(cat.get(uno(t, precio=1900)[0]), c, t)

    def test_idioma_deducido(self):
        self.assertEqual(uno("Pokemon TCG Storm Emerald Booster Box", precio=60000, gtin=["4521329431932"]), (f"tp{self.id('Storm Emeralda Booster Box')}", "ja"))
        for t, i in (("TCG: DOMINIO DELTA - CAJA DE ENTRENADOR", "es"), ("Pokemon TCG Dominio Delta Elite Trainer Box Ingles", "en"), ("Pokemon TCG: Brecha Paradójica (Paradox Rift)", None),
                     ("Caja de Entrenador Élite Pokémon TCG: Celebración 30.º Aniversario", None), ("Pokemon TCG Delta Reign Elite Trainer Box", None), ("Pokemon TCG Escarlata y Púrpura Elite Trainer Box", None),
                     ("Pokemon TCG Mega Forces Tin – Español / Ingles - Idioma: Ingles", "en"), ("Pokemon TCG Mega Forces Tin – Español / Ingles - Idioma: Español", "es")):
            self.assertEqual(uno(t, precio=20000)[1], i, t)
        self.assertEqual(uno("Pokemon TCG Dominio Delta Elite Trainer Box", idioma="en", precio=20000)[1], "en")  # manda lo que declare la tienda

    def test_datos_del_producto(self):
        p = resolver(oferta("Pokemon TCG Deck Lycanroc V Ingles", precio=5900))[0][0]
        self.assertEqual((p["es"], p["tipo"]), ("Mazo de Combate V: Lycanroc V", "mazo"))
        self.assertRegex(p["salida"], r"\A20\d\d-\d\d-\d\d\Z")
        self.assertEqual(resolver(oferta("Pokemon TCG Pitch Black Booster Pack Inglés", precio=2000))[0][0]["sobres"], 1)

    def test_tipo_deducido(self):
        for t, tipo in (("Pokemon TCG Ascended Heroes Mega Feraligatr EX Español", "coleccion"), ("Pokemon TCG White Flare Gothitelle 3 PACK", "blister"),
                        ("Cartas Pokemon TCG – Arcanine Cards Set (Español)", "coleccion"), ("Pokemon TCG World Championship 2025 Gardevoir", "mazo"), ("Pokemon TCG Delta Reign Ingles", "otro")):
            self.assertEqual(resolver(oferta(t))[0][0]["tipo"], tipo, t)

    def test_freno_de_precio(self):
        self.assertTrue(uno(CAJA, precio=70000)[0].startswith("tp"))
        self.assertEqual(uno(CAJA, precio=2500)[0], "suelto")
        self.assertEqual(resolver(oferta("Pokemon TCG Chaos Rising Booster Bundle Ingles", precio=3000))[1][0]["cert"], "media")  # une, pero avisa de lo barato
        self.assertEqual(uno("Pokemon TCG Pitch Black Booster Pack Inglés", precio=70000)[0], "suelto")

    def test_conserva_lo_que_trae_la_oferta(self):
        o = resolver(oferta(CAJA, precio=70000, vendedor="Otro", tercero=True, tarjeta=65000))[1][0]
        self.assertEqual((o["vendedor"], o["tercero"], o["tarjeta"], o["t"], o["cert"]), ("Otro", True, 65000, "t", "alta"))
        self.assertFalse({"gtin", "img", "categorias", "tienda"} & set(o))

    def test_cada_oferta_apunta_a_un_producto_que_existe(self):
        productos, ofertas, _ = resolver(*[oferta(c["titulo"], f"t:{i}:1") for i, c in enumerate(casos())])
        ids = [p["id"] for p in productos]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual({o["p"] for o in ofertas}, set(ids))
        tipos = {t["id"] for t in json.loads((CONFIG / "tipos.json").read_text("utf-8"))["tipos"]}
        self.assertLessEqual({p["tipo"] for p in productos}, tipos)
        self.assertFalse([p for p in productos if "tcgplayer" in str(p.get("img"))])  # sus fotos no se pueden usar


class Sueltos(unittest.TestCase):
    def test_id_estable_y_valido_como_archivo(self):
        for i in ("t:1:1", "tienda:../../etc/passwd:1", "t:ñandú / 50%:x", "t:" + "a" * 500 + ":1"):
            self.assertRegex(emparejar.id_suelto(i), r"\Au-[a-z0-9-]{1,120}\Z")
        self.assertEqual(len({emparejar.id_suelto(i) for i in ("t:a/b:1", "t:a-b:1", "t:a:b", "t:a:1")}), 4)

    def test_el_id_no_depende_del_titulo_ni_del_precio(self):
        a, b = (resolver(oferta(t, precio=v))[1][0]["p"] for t, v in (("Pokemon TCG Poke Ball Tin 2024", 6900), ("OFERTA Pokemon TCG Poke Ball Tin 2024 (Inglés)", 5900)))
        self.assertEqual(a, b)
        self.assertTrue(a.startswith("u-"))

    def test_mismo_suelto_en_varias_tiendas(self):
        def p(*cs):
            productos, ofertas, _ = resolver(*cs)
            return productos, [o["p"] for o in ofertas]
        a, b = oferta("Pokemon TCG Deck Rock Steady Ingles", "x:1:1", precio=6900), oferta("POKEMON TCG DECK ROCK STEADY INGLÉS", "y:9:1", precio=7900)
        juntos, ids = p(a, b)
        self.assertEqual((len(juntos), len(set(ids))), (1, 1))
        self.assertRegex(ids[0], r"\Au-t-[a-z0-9-]{1,120}\Z")
        self.assertEqual(p(b)[1], ids[:1])  # sigue igual aunque una tienda deje de venderlo
        self.assertEqual(p(b, a)[0][0]["nombre"], juntos[0]["nombre"])  # y sin depender del orden
        self.assertNotEqual(p(oferta("Pokemon TCG Deck Rock Steady Español", "z:1:1"))[1], ids[:1])
        for t in ("Pokemon TCG Lumiose City Mini Tin", "Pokemon TCG Poke Ball Tin 2024", "Pokemon TCG Mega Forces Tin Surtido", "Pokemon TCG Deck Greninja/Kangaskhan",
                  "Pokemon TCG Phantasmal Flames 3 Pack Blister", "Pokemon TCG Mega Greninja ex Premium Box 6 unidades"):
            self.assertEqual(len(set(p(oferta(t, "x:1:1"), oferta(t, "y:1:1"))[1])), 2, t)  # no dicen cuál o cuántos

    def test_uniones_fijadas_a_mano(self):
        c = Path(tempfile.mkdtemp(prefix="prueba-emparejar-"))
        self.addCleanup(shutil.rmtree, c)
        for f in CONFIG.glob("*.json"):
            shutil.copy(f, c)
        j = json.loads((c / "emparejar.json").read_text("utf-8"))
        j["fijos"] = {"t:1:1": "tp692947", "t:2:1": None, "t:3:1": "descartar"}
        (c / "emparejar.json").write_text(json.dumps(j), "utf-8")
        _, o, _ = resolver(oferta("Pokemon TCG cajita", "t:1:1"), *(oferta(CAJA, f"t:{n}:1") for n in (2, 3, 4)), config=c)
        p = {x["id"]: x["p"] for x in o}
        self.assertEqual(p["t:1:1"], "tp692947")
        self.assertTrue(p["t:2:1"].startswith("u-"))
        self.assertNotIn("t:3:1", p)
        self.assertTrue(p["t:4:1"].startswith("tp"))


class Desconfianza(unittest.TestCase):
    def test_titulos_hostiles_no_cuelgan(self):
        malos = ["pokemon " * 5000, "(" * 20000, "1/" * 20000, "booster " * 20000, "charizard y " * 9000, " " * 50000 + "x", "\u0301" * 20000, "a-" * 20000 + "!",
                 "36 sobres x " * 5000, "", "\x00\u202e<script>alert(1)</script> pokemon tcg booster box"]
        resolver(oferta(CAJA))
        t = time.perf_counter()
        resolver(*[oferta(m, f"t:{i}:1") for i, m in enumerate(malos)])
        self.assertLess(time.perf_counter() - t, 5)

    def test_nombre_acotado(self):
        self.assertTrue(all(len(x["nombre"]) <= 200 for x in resolver(oferta("Pokemon TCG booster box " + "x" * 5000))[0]))


class Configuracion(unittest.TestCase):
    def lee(self, n):
        return json.loads((CONFIG / n).read_text("utf-8"))

    def test_lugares(self):
        d = self.lee("pe/lugares.json")["departamentos"]
        self.assertEqual([x["id"] for x in d], [f"{n:02}" for n in range(1, 26)])
        self.assertEqual(len({p["id"] for x in d for p in x["provincias"] if p["id"][:2] == x["id"]}), 196)

    def test_reglas(self):
        r, prov = self.lee("pe/reglas.json"), {p["id"] for x in self.lee("pe/lugares.json")["departamentos"] for p in x["provincias"]}
        self.assertEqual(set(r["estimado"]["porTipo"]), {t["id"] for t in self.lee("tipos.json")["tipos"]} | {"otro"})
        self.assertTrue(all(0 < a <= b for a, b in r["estimado"]["porTipo"].values()))
        self.assertEqual(len(r["estimado"]["porDepartamento"]), 25)
        for i, e in {**r["envios"], "estimado": r["estimado"], "impuestos": r["impuestos"]}.items():
            with self.subTest(i):
                self.assertRegex(e["fuente"], r"\Ahttps://")
                self.assertRegex(e["revisado"], r"\A\d{4}-\d\d-\d\d\Z")
        for i, e in r["envios"].items():
            with self.subTest(i):
                self.assertIn(e["origen"], ("tienda", "estimado"))
                zonas = [z for x in e["reglas"] for z in x["zona"]]
                self.assertEqual(len(zonas), len(set(zonas)))  # de dos reglas para la misma zona, la app solo vería una
                self.assertTrue(all(z == "*" or re.fullmatch(r"\d{4}|\d{6}", z) and z[:4] in prov for z in zonas + e["recojo"]))
                self.assertTrue(all(type(x["precio"]) is int and x["precio"] > 0 for x in e["reglas"]))


if __name__ == "__main__":
    unittest.main()
