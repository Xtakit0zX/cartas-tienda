"""Decide a qué producto de referencia corresponde cada oferta. Ante la duda, no une.

Una oferta se une solo si su título, ya normalizado, tiene exactamente las mismas palabras que un único
producto del maestro (colección, clase, envase, personaje, exclusividad) y el precio es verosímil.
Lo demás queda como producto suelto `u-…`. Si el título basta para reconocerlo, su id sale de la lectura
del título, y las tiendas que lo escriben igual comparten producto; si no, sale del id de la oferta y no
cambia aunque la tienda edite el título. Ninguno de los dos depende de qué otras ofertas haya ese día.
"""
import hashlib
import json
import re
from pathlib import Path

from . import texto
from .maestro import nombre_set

MAX_SUELTAS, MAX_DESCARTADAS = 3000, 1000  # tope de lo que se anota, no de lo que se publica
_NUMERO_DE_CARTA = re.compile(r"(?<![\d/])(?:[a-z]{1,4})?\d{1,3}\s?/\s?(?:[a-z]{1,4})?(\d{2,3})(?![\d/])")
_VARIANTE = re.compile(r"\A(.{3,200}?) - (elige|elegir|escoge|idioma)\b([^:]{0,40}):{1,2} *(.{2,200})\Z", re.I | re.S)
_UNO_U_OTRO = re.compile(r"[^\W\d_]{3,20}(?: ex)?\s?/\s?(?:[^\W\d_]{3,20} ?){1,2}", re.I)
_CARTAS = re.compile(r"\b(\d0) cards\b")
_ALTERNATIVA = re.compile(r"[^\W\d_]{2}\s?/\s?[^\W\d_]{2}|\d\s?un(?:id\w*)?\b", re.I)  # «Greninja/Sylveon», «8 unidades»: no se sabe qué o cuánto se vende
_CON_NOMBRE = re.compile(r"([^\W\d_]{4,20}) (?:ex|v|vmax|vstar|gx)\b", re.I)
_UN_POKEMON = r"(?:Mega )?[^\W\d_][\w\u2019'-]{2,15}(?: [XY])? (?:ex|EX|V|VMAX|VSTAR)"  # una palabra y su mecánica: se escribe igual en español
_VARIOS = rf"({_UN_POKEMON}(?: & {_UN_POKEMON})?)"
_PLANTILLAS = [(re.compile(a.replace("#", _VARIOS)), b) for a, b in (
    (r"# Box", "Caja especial: {}"), (r"# Premium Collection", "Colección Premium: {}"), (r"# Special Collection(?: Box)?", "Colección Especial: {}"),
    (r"# Ultra[- ]Premium Collection", "Colección Ultra Premium: {}"), (r"# Super[- ]Premium Collection", "Colección Super Premium: {}"),
    (r"# Premium Figure Collection", "Colección Premium con figura: {}"), (r"# Special Illustration Collection", "Colección Ilustración Especial: {}"),
    (r"V Battle Deck \[#\]", "Mazo de Combate V: {}"), (r"ex Battle Deck \[#\]", "Mazo de Combate ex: {}"), (r"Mega Battle Deck \(#\)", "Mazo de Combate Mega: {}"),
    (r"League Battle Deck \[#\]", "Mazo Combate de Liga: {}"), (r"Deluxe Battle Deck \[#\]", "Mazo de Combate Deluxe: {}"))]
_OTRA_CAJA = {"build", "file", "deck", "starter", "special", "deluxe", "half", "gym", "premium", "case", "display"}
_CONTENEDOR = {"@pc", "@display", "@case", "@set", "@coleccion", "@pokeball", "@sleeved"}


def id_suelto(oferta_id):
    """Id estable y válido como nombre de archivo para una oferta sin agrupar."""
    tienda, producto = (str(oferta_id).split(":") + [""])[:2]
    marca = hashlib.sha256(str(oferta_id).encode()).hexdigest()[:10]
    return "-".join(x for x in ("u", texto.slug(tienda, 40), texto.slug(producto, 32), marca) if x)


def id_por_titulo(L, tipo, idioma):
    """Id de un suelto cuyo título lo identifica: el mismo en cualquier tienda, sin depender de cuáles lo vendan hoy."""
    lectura = json.dumps([sorted(L.claves), L.sobres, tipo, idioma], ensure_ascii=False)
    nombre = texto.slug(" ".join(sorted(x.lstrip("#@") for x in L.claves)), 48)
    return "-".join(x for x in ("u", "t", nombre, hashlib.sha256(lectura.encode()).hexdigest()[:12]) if x)


def titulo_elegido(titulo):
    """«Mazo Tapu Koko/Iron Leaves - Elige tu mazo: Tapu Koko» -> «Mazo Tapu Koko»: manda la variante, no la lista de opciones."""
    m = _VARIANTE.match(titulo[:400])
    if not m:
        return titulo
    antes = re.sub(r"(?i)\b(?:ingl[eé]s|espa[nñ]ol)\b", " ", m[1]) if m[2].lower() == "idioma" else _UNO_U_OTRO.sub(" ", m[1])
    return f"{antes} {m[4]}"


def _lee(ruta):
    return json.loads(Path(ruta).read_text("utf-8"))


class _Frases:
    """Busca frases completas dentro de un texto ya partido en palabras."""

    def __init__(self, frases):
        self.t = {tuple(texto.palabras(f)) for f in frases}
        self.n = sorted({len(x) for x in self.t}, reverse=True)

    def busca(self, w):
        """[(posición, largo), …]"""
        return [(i, n) for i in range(len(w)) for n in self.n if tuple(w[i:i + n]) in self.t]


class Emparejador:
    def __init__(self, maestro, config):
        c = Path(config)
        self.m, self.tipos = maestro, _lee(c / "tipos.json")
        self.lector = texto.Lector(_lee(c / "sinonimos.json"), maestro.nombres_sets())
        f, e = _lee(c / "filtros.json"), _lee(c / "emparejar.json")
        self.f = {k: _Frases(f[k]) for k in ("pokemon", "otrosJuegos", "nunca", "sorteo", "singulares", "accesorios", "blandos", "album", "compuestos")}
        self.fijos, self.freno, self.sobres_de, self.por_direccion = e["fijos"], e["freno"], e["sobres"]["por"], e["idiomaEnDireccion"]
        self.selladas, self.idioma_de = {*e["selladas"]["tiendas"], *e["selladas"]["ofertas"]}, e["idiomas"]["por"]
        self.titulos, self.tipo_de = e["titulos"]["por"], e["tipos"]["por"]
        self.ambiguos, self.nunca_unir = self.tipos["ambiguos"], set(self.tipos["nuncaUnir"])
        self.indice, self.gtin, self.fichas, self.codigos, self.abr = {}, {}, {}, {}, {}
        self.en_japones = {f"#{a}": f"#{b}" for a, b in e["japones"]["por"].items()}
        self.sets_ja = set()
        self.nombres_es = _Frases(n for i, g in maestro.grupos.items() if g["cat"] == 3 and (n := self._nombre_es(i)))
        self.personajes = set()  # palabras que en la referencia van entre corchetes
        for i, g in maestro.grupos.items():
            n = nombre_set(g["nombre"])
            comunes = self.lector.lee(n).sets if n and g["p"] else frozenset()
            comun = min(comunes) if len(comunes) == 1 else None
            if comun:
                for x in (re.split(r"[: ]", g["nombre"])[0], g["abr"], maestro.set_de(i)[0] or ""):
                    if k := texto.codigo(texto.llano(x)):
                        self.codigos.setdefault((g["cat"], k), set()).add(comun)
                if len(g["abr"]) >= 3:
                    self.abr.setdefault((g["cat"], comun), set()).add(texto.llano(g["abr"]))
            for p in g["p"]:
                L = self.lector.lee(p[1])
                ficha = dict(id=p[0], nombre=p[1], gtin=p[2], sobres=self.sobres_de.get(f"tp{p[0]}", p[3]), sale=p[4] if len(p) > 4 else None, grupo=i, cat=g["cat"], L=L, set=comun)
                self.fichas[p[0]] = ficha
                if g["cat"] == 85:
                    self.sets_ja |= L.sets
                self.indice.setdefault((g["cat"], L.claves), []).append(ficha)
                self.personajes |= self._propias(self.lector.lee(" ".join(_CON_NOMBRE.findall(p[1]))).resto)
                for x in re.findall(r"[\[(]([^\[\]()]{1,80})[\])]", p[1]):
                    self.personajes |= self._propias(self.lector.lee(x).resto)
                for x in p[2]:
                    self.gtin.setdefault(x, []).append(ficha)

    def _nombre_es(self, grupo):
        """«Dominio Delta»: nombre propio de la edición en español. Ni series ni una sola palabra; el 30.º aniversario se escribe así también en las inglesas."""
        n = nombre_set(self.m.grupos[grupo]["nombre"])
        es = self.m.set_de(grupo)[1]
        if not n or not es or len(texto.palabras(es)) < 2 or texto.palabras(es) == texto.palabras(n):
            return None
        sets = self.lector.lee(n).sets
        return es if len(sets) == 1 and not sets & (self.lector.series | {"#30th celebration"}) else None

    # --- descarte ---
    def trae_sobres(self, L, w):
        """¿El título habla de un producto con sobres o cartas selladas?"""
        t = self.tipos
        if L.tipos - _CONTENEDOR or L.resto & set(t["delatan"]):
            return True
        if L.resto & set(t["delatanColeccion"]) and ("@coleccion" in L.tipos or L.sets) and "@pokeball" not in L.tipos:
            return True  # «Colección Erika», «Pokémon Day 2026 Collection»
        if "@coleccion" in L.tipos or "box" in L.resto:
            return bool(L.sets or set(w) & set(t["mecanicas"]) or set(w) & set(t["palabrasDeCartas"]))
        if (L.resto | set(w)) & set(t["delatanConCartas"]) and set(w) & {"tcg", "jcc"}:
            return True
        if L.sets and not L.sets <= self.lector.series and L.resto == {"pack"}:  # «30th Celebration Pack»
            return True
        if "pack" in L.resto and set(w) & {"tcg", "jcc"} and set(w) & {"cartas", "cards"}:
            return True
        if "binder" in L.resto and L.sets and set(w) & {"tcg", "jcc"} and set(w) & {"coleccionable", "premium"}:
            return True
        return bool((L.tipos or L.sets) and set(w) & set(t["palabrasDeCartas"]) - {"cartas", "cards"}) \
            or "@pokeball" in L.tipos and bool(set(w) & set(t["palabrasDeCartas"]))

    def descarte(self, o, L):
        """Motivo para no publicar la oferta, o None."""
        w = texto.palabras(o["titulo"])
        if self.f["otrosJuegos"].busca(w):
            return "otro juego"
        cats = [texto.palabras(c) for c in o.get("categorias") or []]
        conocido = any(texto.gtin14(g) in self.gtin for g in o.get("gtin") or [])
        if not (self.f["pokemon"].busca(w) or L.sets or conocido or any(self.f["pokemon"].busca(c) for c in cats)):
            return "no se sabe si es Pokémon"
        producto = bool(L.tipos - _CONTENEDOR or "box" in w)
        if self.f["nunca"].busca(w) or not producto and (self.f["sorteo"].busca(w) or self.f["singulares"].busca(w)):
            return "accesorio, carta suelta o servicio"
        for m in _NUMERO_DE_CARTA.finditer(texto.llano(o["titulo"])):
            if int(m[1]) >= 20:
                return "carta suelta"
        compuestos = self.f["compuestos"].busca(w)
        tapadas = {j for i, n in compuestos for j in range(i, i + n)}
        if any(n > 1 for _, n in compuestos):  # «Binder Collection Álbum temático»: el álbum ya está explicado
            tapadas |= {i for i, _ in self.f["album"].busca(w)}
        acc = [i for i, n in self.f["accesorios"].busca(w) if i not in tapadas]
        con_sobres = L.sobres is not None or bool(L.tipos & {"@sobre", "@sobres"})
        w_cartas = bool(set(w) & {"tcg", "jcc"})
        if o["tienda"] in self.selladas or o["id"] in self.selladas:
            return None
        if w_cartas and (L.sets or "@coleccion" in L.tipos or "box" in L.resto):  # «Cartas TCG con figura: Mewtwo 30 aniversario» es una colección, no un muñeco
            blandos = {i for i, _ in self.f["blandos"].busca(w)}
            acc = [i for i in acc if i not in blandos]
        principales = [i for i in range(len(w)) if w[i] not in self.lector.vacias]
        if acc and not con_sobres and (min(acc) in principales[:3] or not L.tipos - _CONTENEDOR):
            return "accesorio"
        if not self.trae_sobres(L, w):
            return "sin señal de traer sobres"
        return None

    # --- unión ---
    def idioma(self, o, L):
        """Manda el título; después lo que indique la tienda; después sus categorías."""
        if o["id"] in self.idioma_de:
            return self.idioma_de[o["id"]]
        if L.idiomas:
            return min(L.idiomas) if len(L.idiomas) == 1 else None
        if o.get("idioma"):
            return o["idioma"]
        if o["tienda"] in self.por_direccion and (m := re.findall(r"-(ing|en|esp|es)(?=[-/]|\Z)", str(o.get("url") or "").lower())):
            return "en" if m[-1] in ("ing", "en") else "es"  # la cadena recortó el título, no la dirección
        de = {i for c in o.get("categorias") or [] for i in self.lector.lee(c).idiomas}
        if len(de) == 1:
            return de.pop()
        pre = {str(g).lstrip("0")[:2] for g in o.get("gtin") or [] if texto.gtin14(g) and len(str(g).lstrip("0")) == 13}
        if pre and pre <= {"45", "49"}:  # prefijo de Japón en el código de barras
            return "ja"
        w = texto.palabras(o["titulo"])
        if not de and self.nombres_es.busca(w):
            nombres = {" ".join(w[i:i + n]) for i, n in self.nombres_es.busca(w)}
            resto = " ".join(w)
            for n in nombres:
                resto = resto.replace(n, " ")
            if not self.lector.lee(resto).sets - self.lector.series:  # «Brecha Paradójica (Paradox Rift)» no lo aclara
                return "es"
        return None

    def _claves(self, L, cat):
        """Completa la colección con su código (`SV08`) y quita la abreviatura; None si se contradicen."""
        sets = set(L.sets)
        if cat == 85:  # «Mask of Change sv6 Twilight Masquerade en japonés»: manda el nombre japonés
            sets = sets & self.sets_ja or {self.en_japones.get(s, s) for s in sets}
        for c in L.codigos:
            de = self.codigos.get((cat, c), set())
            if len(de) != 1 or sets and not de <= sets:
                return None, None
            sets |= de
        fuera = {a for s in sets for a in self.abr.get((cat, s), ())}
        return frozenset((L.claves - L.sets - fuera) | sets), frozenset(sets)

    def _sobres(self, f):
        if f["sobres"] or f["L"].sobres:
            return f["sobres"] or f["L"].sobres
        for r in self.tipos["sobres"]:
            if r.get("categoria", f["cat"]) == f["cat"] and set(r["claves"]) <= f["L"].claves \
                    and not f["L"].tipos & {"@case", "@display", "@set"}:
                return r["n"]
        return None

    def _precio_raro(self, o, f, idioma, debil=False):
        varias = bool(f["L"].tipos & {"@case", "@display"})  # «Case» a precio de una unidad
        debil = debil or varias
        tasa = self.freno["porDolar"].get(o.get("moneda"))
        usd, _ = self.m.precio(f["grupo"], f["id"])
        if not usd or o.get("precio") is None:
            return None  # no se puede comprobar
        if o.get("stock") == "no":  # precio viejo de algo agotado: solo se mira que no sea otra unidad
            return not (.35 if varias else .2 if debil else .1) <= o["precio"] / 100 / (tasa or 1) / usd <= 6 if o.get("moneda") == "PEN" else None
        if not tasa:
            return True
        razon = o["precio"] / (1 if o["moneda"] in ("JPY", "CLP", "KRW") else 100) / tasa / usd
        minimo = self.freno["minPorIdioma"].get(idioma, self.freno["minDebil" if debil else "min"])
        return not minimo <= razon <= self.freno["max"]

    def _propias(self, palabras):
        """Palabras que distinguen un producto (el personaje), no las que valen para cualquiera."""
        return {p for p in palabras if len(p) > 3 and p not in self.tipos["calificativos"]}

    def _con_menos(self, L, claves, sets):
        """Candidatos cuando el título dice una colección de más o calla el personaje."""
        if self._propias(L.resto):
            # «Chaos Rising – Mega Greninja ex Premium Collection»: la colección sobra si el resto ya es único
            if L.tipos & {"@sobre", "@sobres", "@caja", "@etb", "@bundle", "@blister", "@sleeved"}:
                return []
            c = [f for f in self.indice.get((3, claves - sets), []) if f["set"] is None or f["set"] in sets]
            otras = [f for f in self.fichas.values() if f["cat"] == 3 and f["L"].claves > claves - sets and f["L"].sets & sets]
            return [] if otras else c
        if {"@blister", "3p"} <= claves:
            # «Delta Reign 3 Pack Blister»: esa colección solo tiene uno
            return [f for f in self.fichas.values() if f["cat"] == 3 and f["set"] in sets and f["L"].claves > claves
                    and not f["L"].tipos & {"@case", "@display", "@set"}]
        return []

    @staticmethod
    def _de_ese_anio(f, anio):
        return bool(f["sale"]) and f["sale"][:4] in anio

    def _unico(self, titulo, L, claves):
        """El único producto del maestro que contiene todas las palabras del título: «Deck Lycanroc V» -> «V Battle Deck [Lycanroc V]»."""
        pide = claves - {"@set", "ex", "pack", "checklane"} - (set() if L.tipos - {"@set"} else {"box"})
        anio = {x for x in pide if re.fullmatch(r"20[12]\d", x)}
        if L.sets <= self.lector.series:
            pide -= L.sets  # puede ser la serie, y entonces la referencia no la nombra
        if "@lata" in L.tipos and not L.sets and len(pide - L.tipos) < 2:
            return []  # «Lata Mimikyu»
        clase, marcas = L.tipos - {"@set"}, {"@case", "@display", "@set", "@pc"}
        propias = self._propias(L.resto)
        if not propias & self.personajes or not clase and not L.sets and len(propias - {"mega"}) + len(L.resto & {"premium", "special", "mega"}) < 2:
            return []  # «Mantine Cards Set»: hay muy poco para saber cuál es
        sale, llano = [], texto.llano(titulo)
        for f in self.fichas.values():
            g = f["L"]
            if f["cat"] != 3:
                continue
            if "mega battle deck" in llano and "mega battle" not in f["nombre"].lower():
                continue  # es otra línea que «League Battle Deck»
            falta = pide - g.claves - {f["set"]}
            if falta == {"@coleccion"} and "box" in g.claves and not g.tipos:
                falta = set()  # «Cyclizar ex Colección»: «Cyclizar ex Box»
            if falta and not (falta == anio and self._de_ese_anio(f, anio)) or (g.tipos ^ clase) & marcas or clase and "@bundle" in g.tipos - clase:
                continue
            if g.claves & self.nunca_unir or not clase and (g.tipos & {"@sobre", "@caja", "@etb", "@bundle", "@sleeved", "@artset"} or {"mini", "@lata"} <= g.claves):
                continue  # el título lo habría dicho
            sale.append(f)
        if len(sale) > 1 and "@set" in L.tipos and not _CARTAS.search(texto.llano(titulo)):  # «Cards Set» a secas: caja; latas y blísteres se anuncian
            sale = [f for f in sale if not f["L"].tipos & {"@lata", "@blister"}]
        if len(sale) != 1 or not clase and "@lata" in sale[0]["L"].tipos or (sale[0]["L"].claves - claves) & {a for a in self.ambiguos if not a.isdigit()}:
            return []
        m = _CARTAS.search(texto.llano(titulo))
        n = sale[0]["sobres"]
        if m and n and not sale[0]["L"].tipos & {"@lata", "@mazo"} and int(m[1]) != 10 * n:
            return []
        return sale

    def _solo_en_la_base(self, f, L):
        """«Mega Evolution ETB Mega Lucario»: el personaje solo sale en la primera colección, no en el resto de la serie."""
        return bool(self._propias(L.resto)) and not any(
            g["cat"] == f["cat"] and g["L"].tipos == f["L"].tipos and g["id"] != f["id"] and self._propias(L.resto) <= g["L"].resto
            for g in self.fichas.values())

    def titulo_basta(self, o, L, idioma, motivo):
        """¿Dos ofertas con esta misma lectura son, con seguridad, el mismo producto?"""
        w, propias, tipo = set(texto.palabras(o["titulo"])), self._propias(L.resto), self.tipo(L, o["titulo"])["id"]
        if motivo not in ("sin igual exacto", "sin colección reconocida") or idioma == "otro" or L.codigos or not propias \
                or w & set(self.tipos["surtido"]) or tipo in ("otro", "pokeball") or _ALTERNATIVA.search(o["titulo"]):
            return False
        if "charizard" in L.claves and ({"x", "y"} <= w or w & {"x", "y"} and not L.claves & {"x", "y", "yy"}):
            return False  # esa «y» puede ser el nombre: Mega Charizard Y
        if tipo in ("lata", "blister", "sobre") and not propias & self.personajes:
            return False  # «Mini Tin Lumiose City»: hay varias y no dice cuál
        cat = 85 if idioma == "ja" else 3
        return sum(f["cat"] == cat and L.claves < f["L"].claves and not f["L"].tipos & {"@case", "@display", "@set"}
                   for f in self.fichas.values()) < 2

    def _caja_japonesa(self, L, sets):
        """La única caja de sobres de esa colección japonesa, si el título habla de una caja y no nombra otro producto."""
        if len(sets) != 1 or not L.tipos <= {"@caja", "@sobre", "@sobres"}:
            return []
        sobra = L.resto - {"mega", "box", "pack", "ex", "shrink"}
        de_ahi = [f for f in self.fichas.values() if f["cat"] == 85 and f["set"] in sets]
        if sobra & _OTRA_CAJA or sobra - self.personajes or any(sobra & f["L"].resto for f in de_ahi):
            return []
        if not ("@caja" in L.tipos or L.resto & {"box", "shrink"}):
            return []
        return self.indice.get((85, frozenset(sets | {"@caja"})), [])

    def busca(self, o, L, idioma):
        """(ficha, certeza, None) o (None, None, motivo, candidatos)."""
        titulo = titulo_elegido(o["titulo"])
        nada = lambda motivo, c=(): (None, None, motivo, list(c))
        if L.claves & self.nunca_unir:
            return nada("clase que nunca se une sola")
        if idioma == "otro":
            return nada("idioma sin referencia")
        if "ja" in L.idiomas and len(L.idiomas) > 1:
            return nada("mezcla japonés con otro idioma")
        cat = 85 if idioma == "ja" else 3
        claves, sets = self._claves(L, cat)
        if claves is None:
            return nada("código de colección que no cuadra")
        c = self.indice.get((cat, claves), [])
        if not c and sets:  # el nombre de referencia no menciona su colección
            c = [f for f in self.indice.get((cat, claves - sets), []) if sets == {f["set"]}]
        if not c and cat == 3 and sets == {"#mega evolution"}:  # «ETB Mega Evolution Lucario»: el «Mega» del nombre se dio por dicho
            c = self.indice.get((cat, claves | {"mega"}), [])
        if not c and cat == 85 and L.resto == {"mega"}:  # «MEGA Abyss Eye»: nombre de la serie japonesa
            c = self.indice.get((cat, claves - {"mega"}), [])
        gtin = {x for g in o.get("gtin") or [] if (x := texto.gtin14(g))}
        duenos = [f for x in gtin for f in self.gtin.get(x, []) if f["cat"] == cat]
        por_gtin = debil = False
        if not c and cat == 85 and sets and L.resto <= {"mega", "box", "pack"} and "box" in L.resto and not L.tipos:  # «Cyber Judge Box Japonés»
            c, debil = self.indice.get((cat, sets | {"@caja"}), []), True
        if not c and cat == 85 and sets:
            c, debil = self._caja_japonesa(L, sets), True
        if not c and cat == 3 and "mega" in L.resto and sets - self.lector.series and L.tipos:  # «Mega Delta Reign ETB»
            c = [f for f in self.indice.get((cat, claves - {"mega"}), []) if not self._propias(L.resto - {"mega"})]
        if not c and duenos and sets:
            # el código de barras completa un detalle ausente (el personaje), nunca corrige lo que dice el título
            c = [f for f in duenos if claves <= f["L"].claves | sets and f["L"].tipos == L.tipos and sets == {f["set"]}]
            por_gtin = True
        c = list({f["id"]: f for f in c}.values())
        if not c and cat == 3 and sets and not set(texto.palabras(titulo)) & set(self.tipos["surtido"]):
            c, debil = self._con_menos(L, claves, sets), True
        anio = {x for x in L.resto if re.fullmatch(r"20[12]\d", x)}
        if not c and cat == 3 and len(anio) == 1:  # «Charizard ex Special Collection 2025»
            c = [f for f in self.indice.get((cat, claves - anio), []) if self._de_ese_anio(f, anio)]
        if not c and cat == 3 and not set(texto.palabras(titulo)) & set(self.tipos["surtido"]):
            c, debil = self._unico(titulo, L, claves), True
        if len(c) > 1 and L.sobres:  # «Trick or Trade Bundle (50 ct)» y «(120 ct)»
            c = [f for f in c if f["L"].sobres == L.sobres] or c
        if not c:
            if cat == 3 and idioma is None and self.indice.get((85, claves)):
                return nada("parece japonés, pero no lo dice", self.indice[85, claves])
            return nada("sin igual exacto" if sets else "sin colección reconocida")
        if len(c) > 1:
            return nada("varios posibles", c)
        f = c[0]
        if re.search(r"\bSet \[|\[Set", f["nombre"]) and "set" not in texto.palabras(titulo):  # «Day & Night»: ¿los dos, o uno a elegir?
            return nada("no dice si es el juego completo", c)
        if sets and sets <= self.lector.series and not L.codigos and not L.base and f not in duenos and not debil and not self._solo_en_la_base(f, L) \
                and (L.tipos in ({"@sobre"}, {"@upc"}) or self._precio_raro(o, f, idioma, True) is not False):
            # «Escarlata y Púrpura» a secas puede ser la primera colección o la serie entera
            return nada("solo dice la serie", c)
        hermanos = [h for a in self.ambiguos for h in self.indice.get((cat, f["L"].claves | {a}), []) if a not in f["L"].claves]
        if hermanos and not por_gtin:
            # el mismo pack de 6 sobres con otro código para cadenas de EE. UU.
            if not ("@bundle" in f["L"].tipos and all(h["L"].claves - f["L"].claves == {"retail"} and h["sobres"] == f["sobres"] for h in hermanos)):
                return nada("hay otra versión con más detalle", [f, *hermanos])
        if not sets and not any(len(p) > 3 and p not in self.tipos["calificativos"] for p in L.resto):
            return nada("título demasiado general", c)
        if duenos and f not in duenos:
            return nada("el código de barras es de otro producto", [f, *duenos])
        # las cajas japonesas traen 10, 15, 20 o 30 según la colección, y la referencia no lo dice
        caja_ja = cat == 85 and "@caja" in f["L"].tipos and self._sobres(f) is None and L.sobres in (10, 15, 20, 30)
        if L.sobres is not None and not caja_ja and L.sobres != self._sobres(f):
            return nada("la cantidad de sobres no cuadra", c)
        raro = self._precio_raro(o, f, idioma, debil)
        if raro:
            return nada("precio fuera de lo verosímil", c)
        return f, "alta" if sets and raro is False and not debil and not self._precio_raro(o, f, idioma, True) else "media", None, []

    # --- salida ---
    def tipo(self, L, titulo=""):
        for t in self.tipos["tipos"]:
            if L.claves & set(t["claves"]):
                return t
        if L.sets and "ex" in texto.palabras(titulo) and self._propias(L.resto):  # «Ascended Heroes Mega Feraligatr ex»: ya se sabe que es sellado
            return next(t for t in self.tipos["tipos"] if t["id"] == "coleccion" and "@coleccion" in t["claves"])
        return self.tipos["tipos"][-1]

    def _en_espanol(self, f, set_es):
        """Nombre en español, solo si se sabe traducir todo."""
        L, cal = f["L"], self.tipos["calificativos"]
        nombre, grupo = f["nombre"], nombre_set(self.m.grupos[f["grupo"]]["nombre"]) or ""
        if f["cat"] == 85 and (m := re.fullmatch(r"(.{3,60}) Booster (Box|Pack)", nombre)):  # el nombre propio de la colección no se traduce
            return ("Caja de sobres japonesa: " if m[2] == "Box" else "Sobre japonés: ") + m[1]
        if set_es and nombre.startswith(grupo + " "):
            nombre = nombre[len(grupo) + 1:]
        for forma, es in _PLANTILLAS:
            if f["cat"] == 3 and (m := forma.fullmatch(nombre)) and not re.search(r"['\u2019]s\b", nombre):
                return es.format(m[1]) + (f" ({set_es})" if nombre != f["nombre"] else "")
        t = self.tipo(L)
        dentro = " ".join(re.findall(r"\[([^\[\]]{1,80})\]", f["nombre"]))
        detalle = self.lector.lee(dentro).claves
        sobra = L.claves - detalle - L.sets - set(t["claves"]) - {"@case", "@display"}
        if t["id"] == "otro" or not set_es or "@set" in L.tipos or any(x not in cal for x in sobra) or L.sets != {f["set"]}:
            return None
        n = " ".join([t["es"], *(cal[x] for x in cal if x in sobra and cal[x])])
        n = {True: "Case de " + n, False: n}["@case" in L.tipos]
        n = "Display de " + n if "@display" in L.tipos and "@case" not in L.tipos else n
        return f"{n}: {set_es}" + (f" ({dentro})" if dentro else "")

    def producto(self, f):
        g = self.m.grupos[f["grupo"]]
        sid, ses = self.m.set_de(f["grupo"])
        t, L = self.tipo(f["L"]), f["L"]
        if f"tp{f['id']}" in self.tipo_de:
            t = next(x for x in self.tipos["tipos"] if x["id"] == self.tipo_de[f"tp{f['id']}"] and x["id"] != "otro")
        usd, dia = self.m.precio(f["grupo"], f["id"])
        # la fecha del grupo es la de la colección: solo vale para lo que sale ese mismo día
        dia_uno = t["id"] in ("sobre", "caja", "etb") and L.sets == {f["set"]}
        p = {"id": f"tp{f['id']}", "tp": f["id"], "nombre": f["nombre"], "es": self._en_espanol(f, ses), "tipo": t["id"],
             "set": sid, "setEs": ses, "salida": f["sale"] or (g["dia"] if dia_uno else None), "sobres": f["sobres"]}
        if t["id"] == "sobre" and (L.tipos <= {"@sobre", "@sleeved"} or f"tp{f['id']}" in self.tipo_de) and f"tp{f['id']}" not in self.sobres_de:
            p["sobres"] = 1
        envase = next((e for e in ("case", "display", "set") if "@" + e in L.tipos and not (e == "case" and "pencil" in L.claves)), None)  # «Pencil Case» es una cartuchera
        if envase:
            p["envase"] = envase
        if f["gtin"]:
            p["gtin"] = f["gtin"]
        if usd:
            p["ref"] = {"usd": usd, "dia": dia}
        return p

    def suelto(self, o, L, cat, idioma=None, motivo=None):
        comun = self.titulo_basta(o, L, idioma, motivo)
        p = {"id": id_por_titulo(L, self.tipo(L, o["titulo"])["id"], idioma) if comun else id_suelto(o["id"]), "nombre": o["titulo"][:200], "es": None, "tipo": self.tipo(L, o["titulo"])["id"], "set": None, "setEs": None,
             "salida": None, "sobres": L.sobres if L.sobres and 0 < L.sobres <= 720 else None, "suelto": True}
        envase = next((e for e in ("case", "display") if "@" + e in L.tipos and not (e == "case" and "pencil" in L.claves)), None)
        if envase:
            p["envase"] = envase
        _, sets = self._claves(L, cat)
        if sets and len(sets) == 1 and cat == 3 and not (sets <= self.lector.series and not L.base and not L.codigos):  # «Escarlata y Púrpura» a secas es la serie
            for i, g in self.m.grupos.items():
                n = nombre_set(g["nombre"]) if g["cat"] == 3 and g["p"] else None
                if n and self.lector.lee(n).sets == sets:
                    p["set"], p["setEs"] = self.m.set_de(i)
                    break
        if o.get("img"):
            p["img"] = o["img"]
        return p


def resolver(crudas, maestro, config):
    """(productos, ofertas, dudas). `dudas` explica cada oferta suelta o descartada."""
    e = Emparejador(maestro, config)
    productos, ofertas, dudas = {}, [], []
    quedan = {"suelta": MAX_SUELTAS, "descartada": MAX_DESCARTADAS}

    def duda(o, que, motivo, candidatos=()):
        if quedan[que] > 0:
            quedan[que] -= 1
            d = {"id": o["id"], "titulo": o["titulo"][:160], "queda": que, "motivo": motivo}
            if candidatos:
                d["candidatos"] = [{"id": f"tp{f['id']}", "nombre": f["nombre"]} for f in candidatos[:5]]
            dudas.append(d)

    for o in crudas:
        if o["id"] in e.titulos:
            o = {**o, "titulo": e.titulos[o["id"]]}
        L = e.lector.lee(titulo_elegido(o["titulo"]))
        idioma = e.idioma(o, L)
        fijo = e.fijos.get(o["id"], "")
        if fijo == "descartar":
            continue
        if fijo == "" and (motivo := e.descarte(o, L)):
            duda(o, "descartada", motivo)
            continue
        f, cert, motivo = None, "media", None
        if fijo:
            f, cert = e.fichas.get(int(re.sub(r"\D", "", str(fijo))[:12] or 0)), "alta"
            if not f:
                duda(o, "suelta", "la corrección manual apunta a un producto que no está en el maestro")
        elif fijo == "":
            f, c, motivo, posibles = e.busca(o, L, idioma)
            cert = c or "media"
            if not f:
                duda(o, "suelta", motivo, posibles)
        p = e.producto(f) if f else e.suelto(o, L, 85 if idioma == "ja" else 3, idioma, motivo)
        ya = productos.setdefault(p["id"], p)
        if ya is not p and ya.get("suelto"):  # el mismo suelto en otra tienda: nombre fijo, sin depender del orden de lectura
            ya["nombre"] = min(ya["nombre"], p["nombre"], key=lambda n: (len(n), n))
            if "img" in p:
                ya.setdefault("img", p["img"])
        sale = {k: v for k, v in o.items() if k not in ("gtin", "img", "categorias", "tienda")}
        if o.get("origen") == "red":
            cert = "baja"
        ofertas.append({**sale, "p": p["id"], "t": o["tienda"], "idioma": idioma, "cert": cert})
    if maestro.red:
        maestro.guardar()  # conserva los precios de referencia leídos hoy
    return list(productos.values()), ofertas, dudas
