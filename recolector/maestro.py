"""Lista de referencia de productos sellados: tcgcsv.com (TCGplayer) y nombres en español de TCGdex.

Se guarda en `estado/maestro.json`, un grupo por renglón para que cada cambio sea pequeño. Solo se
vuelve a bajar un grupo cuando cambia su `modifiedOn`; si algo falla, se usa la copia.
"""
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from . import texto

BASE = "https://tcgcsv.com"
TCGDEX = "https://api.tcgdex.net/v2"
CATEGORIAS = (3, 85)  # Pokémon en inglés y en japonés
GRUPOS_POR_CORRIDA = 40  # lo que falte se completa en las siguientes; los más nuevos primero
FALLOS_SEGUIDOS = 3
DIAS_NOMBRES = 7

_CANTIDAD = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "eleven": 11, "twelve": 12}
_SOBRES = re.compile(r"(?<![\w-])(\d{1,2}|" + "|".join(_CANTIDAD) + r")((?: [^\s.;•]{1,24}){0,9}) booster packs?\b", re.I)
_PREFIJO = re.compile(r"[A-Za-z0-9-]{1,8}(?:: | - )")
_Y = frozenset(("and",))
# TCGplayer deja sin número algunas cartas sueltas («Haunter», del Quick Starter Gift Set): sin una de estas palabras no es un producto sellado
_ENVASE = re.compile(r"\b(?:box(?:es)?|packs?|collections?|kits?|chests?|sets?|calendar|tins?|cases?|displays?|bundles?|decks?|boosters?|blisters?|toolkit|"
                     r"stadium|academy|ball|album|binder|portfolio|briefcase|file|showcase|battle|classic|cartons?)\b", re.I)
_NO_ES_SET = ("promo", "miscellaneous", "exclusives", "trainer kit", "training kit", "energies", "mcdonald", "burger king",
              "trick or trade", "battle academy", "my first battle", "world championship", "jumbo", "sample", "trainer gallery",
              "shiny vault", "galarian gallery", "classic collection", "deck", "starter set", "special set", "special card",
              "trainer box", "special box", "golden box", "first partner", "placement", "prize pack", "pop series", "best of",
              "kids wb", "starter", "energy")


def sobres_de(ficha):
    """Cuántos sobres trae según la ficha de TCGplayer; None si no lo dice o se contradice."""
    t = re.sub(r"<[^>]{0,200}>|[\r\n]+", " • ", str(ficha or "")[:6000])
    t = re.sub(r"[ \t\xa0]+", " ", t)
    if re.search(r"\badditional\b[^•]{0,60}booster packs?\b", t, re.I):
        return None  # mezcla sobres de varias colecciones: el total no está claro
    n = set()
    for m in _SOBRES.finditer(t):
        if re.search(r"\d", re.sub(r"\b151\b|30th", "", m[2])) or re.search(r"\b(?:each|contains?|of|cards?|art)\b", m[2], re.I):
            continue
        n.add(int(m[1]) if m[1].isdigit() else _CANTIDAD[m[1].lower()])
    return n.pop() if len(n) == 1 and 0 < min(n) <= 60 else None


def _sellado(p):
    datos = {e.get("name"): e.get("value") for e in p.get("extendedData") or []}
    if "Number" in datos or "Rarity" in datos or str(p.get("name", "")).startswith("Code Card"):
        return None
    upc = [g for x in str(datos.get("UPC") or "").split(",") if (g := texto.gtin14(x))]
    nombre = re.sub(r"\s+", " ", str(p["name"])).strip()[:160]
    if not _ENVASE.search(nombre):
        return None
    una = not re.search(r"\b(?:case|display|carton|set of)\b", nombre, re.I)
    sale = str((p.get("presaleInfo") or {}).get("releasedOn") or "")[:10]
    return [int(p["productId"]), nombre, upc, sobres_de(datos.get("CardText")) if una else None, sale if re.fullmatch(r"\d{4}-\d\d-\d\d", sale) else None]


def nombre_set(nombre):
    """«SV08: Surging Sparks» -> «Surging Sparks»; None si el grupo no es una colección."""
    n = nombre
    for _ in range(2):  # «M2a: High Class Pack: …»
        n = _PREFIJO.sub("", n, count=1) if _PREFIJO.match(n) else n
    n = re.sub(r"\A(?:Scarlet & Violet|High Class Pack:?) (?=\S)(?!Base)", "", n)
    b = texto.llano(n)
    return None if any(x in b for x in _NO_ES_SET) else n


class Maestro:
    """grupos: {id: {cat, nombre, abr, dia, mod, p: [[producto, nombre, [gtin], sobres, salida], …]}}"""

    def __init__(self, datos, red=None, ruta=None):
        self.datos, self.red, self.ruta, self.avisos = datos, red, ruta, []
        self.grupos, self.sets, self.dia = datos["grupos"], datos["sets"], datos.get("dia")
        self.precios_ = datos.setdefault("precios", {})
        self.avisos_carga = []
        self._en = {tuple(texto.palabras(n[0], _Y)): (i, n[-1]) for i, n in self.sets.items()}
        self._leidos = set()

    def set_de(self, grupo):
        """(id de TCGdex, nombre en español, el latinoamericano si lo hay) o (None, None). TCGdex solo sigue el orden occidental."""
        g = self.grupos.get(str(grupo)) or {}
        n = nombre_set(g.get("nombre", "")) if g.get("cat") == 3 else None
        t = tuple(texto.palabras(n or "", _Y))
        alias = {("scarlet", "violet", "base", "set"): "sv01", ("sword", "shield", "base", "set"): "swsh1",
                 ("sm", "base", "set"): "sm1", ("xy", "base", "set"): "xy1"}
        if t in alias and alias[t] in self.sets:
            return alias[t], self.sets[alias[t]][-1]
        return self._en.get(t, (None, None))

    def nombres_sets(self):
        """{nombre escrito: nombre común}, con los grupos que son colecciones y sus nombres en español."""
        sale = {}
        for i, g in self.grupos.items():
            n = nombre_set(g["nombre"])
            if n and g["p"]:
                comun = " ".join(texto.palabras(n))
                sale[n] = comun
                for es in self.sets.get(self.set_de(i)[0], [])[1:]:
                    sale.setdefault(es, comun)
        return sale

    def precio(self, grupo, producto):
        """(dólares, día) del precio de mercado en TCGplayer; se baja una vez por día y solo si hace falta."""
        grupo = str(grupo)
        viejo = self.precios_.get(grupo)
        if self.red and grupo not in self._leidos and (not viejo or viejo["dia"] != self.dia) and len(self.avisos) < FALLOS_SEGUIDOS:
            self._leidos.add(grupo)
            g = self.grupos[grupo]
            try:
                r = self.red.json(f"{BASE}/tcgplayer/{g['cat']}/{grupo}/prices")["results"]
                ids = {str(p[0]) for p in g["p"]}
                v = {str(x["productId"]): round(float(x["marketPrice"]), 2) for x in r
                     if str(x.get("productId")) in ids and x.get("marketPrice")}
                self.precios_[grupo] = {"dia": self.dia, "usd": v}
            except Exception as e:  # la copia sigue valiendo
                self.avisos.append(f"precios de {grupo}: {type(e).__name__}")
        p = self.precios_.get(grupo) or {}
        usd = p.get("usd", {}).get(str(producto))
        return (usd, p["dia"]) if usd else (None, None)

    def guardar(self):
        """Escritura completa o ninguna."""
        if not self.ruta:
            return
        j = lambda x: json.dumps(x, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        def bloque(d):
            return "{\n" + ",\n".join(f"{j(k)}:{j(d[k])}" for k in sorted(d)) + "\n}"
        cabeza = {k: v for k, v in self.datos.items() if k not in ("grupos", "sets", "precios")}
        t = j(cabeza)[:-1] + "".join(f',\n"{k}":{bloque(self.datos[k])}' for k in ("sets", "grupos", "precios")) + "}\n"
        self.ruta.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.ruta.with_suffix(".tmp")
        tmp.write_text(t, "utf-8")
        os.replace(tmp, self.ruta)


def _vacio():
    return {"formato": 1, "dia": None, "nombres": None, "sets": {}, "grupos": {}, "precios": {}}


def _leer(ruta):
    try:
        d = json.loads(ruta.read_text("utf-8"))
        if d["formato"] == 1 and isinstance(d["grupos"], dict) and isinstance(d["sets"], dict):
            return d
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return _vacio()


def cargar(red, estado, hoy=None, tope=GRUPOS_POR_CORRIDA):
    """`red` puede ser None: entonces solo se usa la copia guardada."""
    ruta = Path(estado) / "maestro.json"
    d = _leer(ruta)
    m = Maestro(d, red, ruta)
    if red is None:
        return m
    avisos = m.avisos
    try:
        d["dia"] = red.bytes(f"{BASE}/last-updated.txt").decode("ascii")[:10]
        datetime.strptime(d["dia"], "%Y-%m-%d")
    except Exception as e:
        avisos.append(f"fecha de tcgcsv: {type(e).__name__}")
        d["dia"] = max([p["dia"] for p in d["precios"].values() if p.get("dia")], default=None)
    pendientes = []
    for cat in CATEGORIAS:
        try:
            r = red.json(f"{BASE}/tcgplayer/{cat}/groups")["results"]
            nuevos = [{"id": str(int(g["groupId"])), "cat": cat, "nombre": str(g["name"])[:120], "abr": str(g.get("abbreviation") or "")[:12],
                       "dia": str(g["publishedOn"])[:10], "mod": str(g["modifiedOn"])[:19]} for g in r]
        except Exception as e:
            avisos.append(f"grupos {cat}: {type(e).__name__}")
            continue
        for g in nuevos:
            v = d["grupos"].get(g["id"])
            if not v or v["mod"] != g["mod"]:
                pendientes.append(g)
    pendientes.sort(key=lambda g: g["dia"], reverse=True)
    seguidos = 0
    for g in pendientes[:tope]:
        i = g.pop("id")
        try:
            r = red.json(f"{BASE}/tcgplayer/{g['cat']}/{i}/products")["results"]
            if not isinstance(r, list):
                raise ValueError
            d["grupos"][i] = {**g, "p": sorted(filter(None, map(_sellado, r)))}
            seguidos = 0
        except Exception as e:
            avisos.append(f"grupo {i}: {type(e).__name__}")
            seguidos += 1
            if seguidos >= FALLOS_SEGUIDOS:
                break
    if len(pendientes) > tope:
        avisos.append(f"quedan {len(pendientes) - tope} grupos por leer")
    _nombres(red, d, avisos, hoy or datetime.now(timezone.utc).date().isoformat())
    m = Maestro(d, red, ruta)
    m.avisos_carga = list(avisos)
    m.guardar()
    return m


def _nombres(red, d, avisos, hoy):
    """Nombres en español, una vez por semana. Si TCGdex no deja leer, queda la copia."""
    try:
        if d["nombres"] and d["sets"] and (datetime.fromisoformat(hoy) - datetime.fromisoformat(d["nombres"])).days < DIAS_NOMBRES:
            return
        en, es, mx = ({s["id"]: s["name"].strip() for s in red.json(f"{TCGDEX}/{i}/sets")} for i in ("en", "es", "es-mx"))
        # desde 2025 hay cartas en español latinoamericano, con otros nombres: «Aventuras Compartidas», no «Juntos de Aventuras»
        # los de letra mayúscula (A1, B2, P-A) son del juego para el celular: no hay sobres de verdad
        sets = {i: [x[:80] for x in dict.fromkeys((n, es.get(i, mx.get(i)), mx.get(i, es.get(i))))] for i, n in en.items() if (i in es or i in mx) and not re.match(r"[A-Z]", i)}
        if len(sets) < len(d["sets"]) * .8:
            raise ValueError
        d["sets"], d["nombres"] = {**d["sets"], **sets}, hoy
    except Exception as e:
        avisos.append(f"nombres en español: {type(e).__name__}")
