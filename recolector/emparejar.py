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
_ALTERNATIVA = re.compile(r"[^\W\d_]{2}\s?/\s?[^\W\d_]{2}|\d\s?un(?:id\w*)?\b", re.I)  # «Greninja/Sylveon», «8 unidades»: no se sabe qué o cuánto se vende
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
        self.fijos, self.freno = e["fijos"], e["freno"]
        self.ambiguos, self.nunca_unir = self.tipos["ambiguos"], set(self.tipos["nuncaUnir"])
        self.indice, self.gtin, self.fichas, self.codigos, self.abr = {}, {}, {}, {}, {}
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
                ficha = dict(id=p[0], nombre=p[1], gtin=p[2], sobres=p[3], grupo=i, cat=g["cat"], L=L, set=comun)
                self.fichas[p[0]] = ficha
                self.indice.setdefault((g["cat"], L.claves), []).append(ficha)
                for x in re.findall(r"\[([^\[\]]{1,80})\]", p[1]):
                    self.personajes |= self._propias(self.lector.lee(x).resto)
                for x in p[2]:
                    self.gtin.setdefault(x, []).append(ficha)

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
        producto = bool(L.tipos - _CONTENEDOR or "box" in L.resto)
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
        if L.idiomas:
            return min(L.idiomas) if len(L.idiomas) == 1 else None
        if o.get("idioma"):
            return o["idioma"]
        de = {i for c in o.get("categorias") or [] for i in self.lector.lee(c).idiomas}
        return de.pop() if len(de) == 1 else None

    def _claves(self, L, cat):
        """Completa la colección con su código (`SV08`) y quita la abreviatura; None si se contradicen."""
        sets = set(L.sets)
        for c in L.codigos:
            de = self.codigos.get((cat, c), set())
            if len(de) != 1 or sets and not de <= sets:
                return None, None
            sets |= de
        fuera = {a for s in sets for a in self.abr.get((cat, s), ())}
        return frozenset((L.claves - fuera) | sets), frozenset(sets)

    def _sobres(self, f):
        if f["sobres"]:
            return f["sobres"]
        for r in self.tipos["sobres"]:
            if r.get("categoria", f["cat"]) == f["cat"] and set(r["claves"]) <= f["L"].claves \
                    and not f["L"].tipos & {"@case", "@display", "@set"}:
                return r["n"]
        return None

    def _precio_raro(self, o, f, idioma, debil=False):
        tasa = self.freno["porDolar"].get(o.get("moneda"))
        usd, _ = self.m.precio(f["grupo"], f["id"])
        if not usd or o.get("precio") is None:
            return None  # no se puede comprobar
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
        if "charizard" in L.claves and w & {"x", "y"} and not L.claves & {"x", "y"}:
            return False  # esa «y» puede ser el nombre: Mega Charizard Y
        if tipo in ("lata", "blister", "sobre") and not propias & self.personajes:
            return False  # «Mini Tin Lumiose City»: hay varias y no dice cuál
        cat = 85 if idioma == "ja" else 3
        return sum(f["cat"] == cat and L.claves < f["L"].claves and not f["L"].tipos & {"@case", "@display", "@set"}
                   for f in self.fichas.values()) < 2

    def busca(self, o, L, idioma):
        """(ficha, certeza, None) o (None, None, motivo, candidatos)."""
        nada = lambda motivo, c=(): (None, None, motivo, list(c))
        if L.claves & self.nunca_unir:
            return nada("clase que nunca se une sola")
        if idioma == "otro":
            return nada("idioma sin referencia")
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
        por_gtin = False
        if not c and duenos and sets:
            # el código de barras completa un detalle ausente (el personaje), nunca corrige lo que dice el título
            c = [f for f in duenos if claves <= f["L"].claves | sets and f["L"].tipos == L.tipos and sets == {f["set"]}]
            por_gtin = True
        c, debil = list({f["id"]: f for f in c}.values()), False
        if not c and cat == 3 and sets and not set(texto.palabras(o["titulo"])) & set(self.tipos["surtido"]):
            c, debil = self._con_menos(L, claves, sets), True
        if not c:
            if cat == 3 and idioma is None and self.indice.get((85, claves)):
                return nada("parece japonés, pero no lo dice", self.indice[85, claves])
            return nada("sin igual exacto" if sets else "sin colección reconocida")
        if len(c) > 1:
            return nada("varios posibles", c)
        f = c[0]
        if sets and sets <= self.lector.series and not L.codigos and not L.base and f not in duenos and not debil and not self._solo_en_la_base(f, L):
            # «Escarlata y Púrpura» a secas puede ser la primera colección o la serie entera
            return nada("solo dice la serie", c)
        hermanos = [h for a in self.ambiguos for h in self.indice.get((cat, f["L"].claves | {a}), []) if a not in f["L"].claves]
        if hermanos and not por_gtin:
            return nada("hay otra versión con más detalle", [f, *hermanos])
        if not sets and not any(len(p) > 3 and p not in self.tipos["calificativos"] for p in L.resto):
            return nada("título demasiado general", c)
        if duenos and f not in duenos:
            return nada("el código de barras es de otro producto", [f, *duenos])
        # las cajas japonesas traen 10, 15, 20 o 30 según la colección, y la referencia no lo dice
        caja_ja = cat == 85 and "@caja" in L.tipos and self._sobres(f) is None and L.sobres in (10, 15, 20, 30)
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
        usd, dia = self.m.precio(f["grupo"], f["id"])
        # la fecha del grupo es la de la colección: solo vale para lo que sale ese mismo día
        dia_uno = t["id"] in ("sobre", "caja", "etb") and L.sets == {f["set"]}
        p = {"id": f"tp{f['id']}", "tp": f["id"], "nombre": f["nombre"], "es": self._en_espanol(f, ses), "tipo": t["id"],
             "set": sid, "setEs": ses, "salida": g["dia"] if dia_uno else None, "sobres": f["sobres"]}
        envase = next((e for e in ("case", "display", "set") if "@" + e in L.tipos), None)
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
        _, sets = self._claves(L, cat)
        if sets and len(sets) == 1 and cat == 3:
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
        L = e.lector.lee(o["titulo"])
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
