"""Convierte un título en un conjunto de palabras comparables.

La misma función lee los nombres del maestro y los títulos de las tiendas; dos productos son el mismo
cuando el conjunto que sale de ambos es idéntico. Los títulos son texto ajeno: se recortan y las
expresiones regulares no tienen repeticiones anidadas, así que el tiempo es siempre proporcional al largo.

En un conjunto, `@etb` es una clase de producto o envase, `#surging sparks` una colección y
cualquier otra palabra, un detalle que también tiene que coincidir.
"""
import re
import unicodedata

LARGO = 240
_PALABRA = re.compile(r"[^\W_]+(?:(?<=\d)\.\d+)?")
_PEGADO = re.compile(r"(?:x|n)?(\d{1,3})(?:x|u|un|und|uds|ct|pk|pack|packs|sobre|sobres)?\Z")
_CHARIZARD_Y = re.compile(r"\b(charizard|mewtwo) y(?= ex\b| tin\b| lata\b| \d\d cards\b| ?[^\w\s]|\Z)")  # no es la «y» de «esto y aquello»
_CODIGO = re.compile(r"(svp|swshp|swsh|sv|sm|me|xy|bw|m|s)(\d{1,2})(\.\d|[a-z])?\Z")


_NUMERADA = re.compile(r"\b(mega evolution|scarlet ?(?:&|and|y)? ?violet) (?:0(\d)(?:\.5)?\b|(1)(?= - ))")  # «Mega Evolution 06 Delta Reign»


_PROVEEDOR = re.compile(r"\b\d\d-\d{5}-\d{3}\b")  # «10-10438-106»: código interno
_PAQUETON = re.compile(r"\bpaqueton ([^\d]{3,60}?) 60 cards\b")  # 6 sobres de 10 cartas


def llano(s):
    """Minúsculas, sin tildes ni apóstrofos."""
    s = unicodedata.normalize("NFKD", str(s or "")[:LARGO]).lower()
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = _PROVEEDOR.sub(" ", s)
    if "booster" not in s:
        s = _PAQUETON.sub(r"\1 booster bundle", s)
    s = _NUMERADA.sub(lambda m: m[1] + (" base set" if "1" in (m[2], m[3]) and "." not in m[0] else ""), s)
    return _CHARIZARD_Y.sub(r"\1 yy", re.sub(r"['’`´]", "", s).strip())


def palabras(s, vacias=frozenset()):
    return [p for p in _PALABRA.findall(llano(s)) if p not in vacias]


def codigo(p):
    """`SV08` y `sv8` -> `sv8`; None si no es un código de colección."""
    m = _CODIGO.match(p)
    return f"{m[1]}{int(m[2])}{m[3] or ''}" if m else None


def slug(s, largo=60):
    return re.sub(r"[^a-z0-9]+", "-", llano(s)).strip("-")[:largo].strip("-")


def gtin14(v):
    """Código de barras a 14 cifras si su dígito de control es correcto; si no, None."""
    d = re.sub(r"[\s-]", "", str(v or "")[:24])
    if not re.fullmatch(r"\d{8}|\d{12,14}", d) or not int(d):
        return None
    d = d.zfill(14)
    if d.startswith("02") or d.startswith("000000"):  # 20-29: códigos internos de cada tienda; EAN-8: no los hay aquí
        return None
    suma = sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(d[:13]))
    return d if (10 - suma % 10) % 10 == int(d[13]) else None


class Lectura:
    """Lo que se entendió de un título."""
    __slots__ = ("claves", "sets", "tipos", "resto", "codigos", "sobres", "idiomas", "base")

    def __init__(self, claves, codigos, sobres, idiomas, base=False):
        self.claves = frozenset(claves)
        self.sets = frozenset(c for c in claves if c[0] == "#")
        self.tipos = frozenset(c for c in claves if c[0] == "@")
        self.resto = self.claves - self.sets - self.tipos
        self.codigos, self.sobres, self.idiomas = frozenset(codigos), sobres, frozenset(idiomas)
        self.base = base  # dice «base set», así que no habla de la serie entera


class Lector:
    """`sinonimos`: contenido de config/sinonimos.json. `sets`: {nombre escrito: nombre común de la colección}."""

    def __init__(self, sinonimos, sets=None):
        s = sinonimos
        self.vacias = frozenset(p for x in s["vacias"] for p in palabras(x))
        self.numeros = s["numeros"]
        self.series = frozenset("#" + x for x in s["series"])
        self.combina = [(frozenset(a), frozenset(b)) for a, b in s["combina"]]
        self.tabla, self.maximo = {}, 1
        for nombre, comun in {**(sets or {}), **s["sets"]}.items():
            self._pon(nombre, ["#" + comun])
        for frase, sale in s["frases"].items():
            self._pon(frase, sale.split())
        for idioma, formas in s["idiomas"].items():
            for f in formas:
                self._pon(f, ["~" + idioma])

    def _pon(self, frase, sale):
        t = tuple(palabras(frase, self.vacias))
        if t:
            self.tabla[t] = sale
            self.maximo = max(self.maximo, len(t))

    def _frases(self, t):
        i, sale = 0, []
        while i < len(t):
            for n in range(min(self.maximo, len(t) - i), 0, -1):
                hay = self.tabla.get(tuple(t[i:i + n]))
                if hay is not None:
                    sale += hay
                    i += n
                    break
            else:
                sale.append(t[i])
                i += 1
        return sale

    def lee(self, titulo):
        t, sale, codigos, idiomas, sobres = [], [], [], [], None
        for p in palabras(titulo, self.vacias):
            m = _PEGADO.match(p)
            if m and not p.isdigit():  # «x36», «36sobres», «3pack»
                t.append(str(int(m[1])))
                if p.endswith("ct"):
                    t.append("ct")
                if p.endswith(("sobre", "sobres", "pk", "pack", "packs")):
                    t.append("pack")
            else:
                t.append(self.numeros.get(p, p))
        t = self._frases(t)
        i, conteo = 0, []
        while i < len(t):
            p, sig = t[i], t[i + 1] if i + 1 < len(t) else ""
            if p[0] == "~":
                idiomas.append(p[1:])
            elif p.isdigit() and sig == "@sobre":  # «36 sobres»: cantidad, se compara aparte
                n = int(p)
                sobres = n if sobres in (None, n) else -1
                sale.append("+sobres")
                i += 1
            elif p.isdigit() and sig in ("ct", "pack"):  # «Booster Box 36 packs», «Bundle (6 ct.)»
                conteo.append((p, sig))
                i += 1
            elif p.isdigit() and sig == "%cartas":  # «10 cartas»: no distingue productos
                i += 1
            elif p[0] == "%":
                pass
            elif c := codigo(p):
                codigos.append(c)
            else:
                sale.append(p)
            i += 1
        c = set(sale)
        contados = "+sobres" in c
        c.discard("+sobres")
        if contados and not any(x[0] == "@" for x in c):
            c.add("@sobre" if sobres == 1 else "@sobres")
        if conteo == [("36", "ct")] and "@display" in c and not {x for x in c if x[0] == "@"} - {"@display"}:  # «Stellar Crown Display (36ct.)»
            c.add("@caja")
        if "@caja" in c and "36" in c and not conteo:  # «Booster Display 36»
            c.discard("36")
            conteo.append(("36", "ct"))
        for n, que in conteo:
            if c & {"@caja", "@bundle"}:
                sobres = int(n) if sobres in (None, int(n)) else -1
            elif not (que == "ct" and {"@display", "@lata"} <= c):
                c |= {n, que}
        if "@case" in c:  # «Case (x10 unidades)»: cuántas trae ya lo dice la clase
            c -= {"4", "6", "8", "10", "12", "18", "25"}
        for a, b in self.combina:
            if a <= c:
                c = c - a | b
        if len(sets := {x for x in c if x[0] == "#"}) > 1 and sets - self.series:
            c -= self.series  # «Escarlata y Púrpura: 151» es la colección 151
        return Lectura(c, codigos, sobres, idiomas, "base set" in llano(titulo))
