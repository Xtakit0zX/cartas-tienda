"""Formas comunes: monedas, limpieza de textos ajenos y validación de cada oferta leída.

Todo lo que llega de una tienda es texto no confiable: aquí se le quita el HTML, se recorta y se
comprueba antes de que otra parte del programa lo use.
"""
import html
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import quote, urljoin, urlsplit
from zoneinfo import ZoneInfo

# decimales de cada moneda conocida; una moneda que no esté aquí se rechaza
MONEDAS = {"PEN": 2, "USD": 2, "EUR": 2, "GBP": 2, "CAD": 2, "AUD": 2, "MXN": 2, "BRL": 2,
           "HKD": 2, "SGD": 2, "CNY": 2, "TWD": 2, "PLN": 2, "CHF": 2, "ARS": 2, "COP": 2, "BOB": 2,
           "JPY": 0, "CLP": 0, "KRW": 0}
STOCKS = ("si", "no", "preventa", None)
CANALES = ("instagram", "facebook", "whatsapp", "tiktok", "telegram")
IDIOMAS = ("es", "en", "ja", "otro", None)
MAX_TITULO, MAX_URL, MAX_CATEGORIA, MAX_CATEGORIAS = 200, 700, 80, 15
MAX_PRECIO = 100_000_000_00
EPOCA = date(1970, 1, 1)
ID_SEGURO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z")
ID_OFERTA = re.compile(r"[a-z0-9][a-z0-9-]{0,39}:[A-Za-z0-9._-]{1,80}:[A-Za-z0-9._-]{1,80}\Z")
_CATEGORIAS_FUERA = {"Cc", "Cf", "Cs", "Co", "Cn"}


def hoy_en(zona="America/Lima", ahora=None):
    return (ahora or datetime.now(timezone.utc)).astimezone(ZoneInfo(zona)).date()


def a_dia(fecha):
    """date o 'AAAA-MM-DD' -> días desde 1970."""
    return ((date.fromisoformat(fecha) if isinstance(fecha, str) else fecha) - EPOCA).days


def de_dia(n):
    return (EPOCA + timedelta(days=n)).isoformat()


def limpio(texto, largo=MAX_TITULO):
    """Texto plano en una línea: sin etiquetas, sin caracteres invisibles y con tope de largo."""
    if not isinstance(texto, (str, int, float)):
        return ""
    t = str(texto)[:largo * 20]
    for _ in range(2):  # algunas tiendas escapan dos veces
        t = html.unescape(t)
    t = re.sub(r"(?is)<(script|style)\b.*?(</\1\s*>|\Z)", " ", t)
    t = re.sub(r"<[/!?a-zA-Z][^>]*(>|\Z)", " ", t)
    t = "".join(" " if c in "\r\n\t" else c for c in t
                if c in "\r\n\t" or unicodedata.category(c) not in _CATEGORIAS_FUERA)
    t = re.sub(r"\s+", " ", t).strip()
    return t if len(t) <= largo else t[:largo - 1].rstrip() + "…"


def centimos(valor, moneda, menores=None):
    """Importe -> entero en la unidad mínima. `menores` = decimales que ya vienen incluidos en el entero."""
    if moneda not in MONEDAS or valor is None or isinstance(valor, bool):
        return None
    try:
        d = Decimal(str(valor).strip())
        if not d.is_finite():
            return None
        d = d.scaleb(MONEDAS[moneda] - (menores or 0))
        n = int(d.to_integral_value(rounding="ROUND_HALF_UP"))
    except (InvalidOperation, ValueError, OverflowError):
        return None
    return n if 0 < n <= MAX_PRECIO else None


def anfitrion(url):
    try:
        h = (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


def dominios(tienda):
    perfiles = [p["url"] for p in tienda.get("perfiles", [])] if tienda.get("adaptador") == "red" else []
    return {anfitrion(u) for u in [tienda["url"], *("https://" + d for d in tienda.get("dominios", [])), *perfiles]}


def es_del_dominio(host, permitidos):
    return bool(host) and any(host == d or host.endswith("." + d) for d in permitidos)


def enlace(url, base=None, permitidos=None):
    """Dirección https absoluta y segura, o None."""
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        u = urljoin(base or "", html.unescape(url.strip()))
        p = urlsplit(u)
        if p.scheme != "https" or not p.hostname or p.username or p.password or p.port not in (None, 443):
            return None
    except ValueError:
        return None
    u = quote(u, safe="%/:=&?~#+!$,;'@()*[]")
    if len(u) > MAX_URL or (permitidos is not None and not es_del_dominio(anfitrion(u), permitidos)):
        return None
    return u


def gtin_limpio(valores):
    if isinstance(valores, (str, int)):
        valores = [valores]
    salen = []
    for v in valores or []:
        s = re.sub(r"[\s-]", "", str(v or ""))
        # los que empiezan por 2 (en 13 cifras) son códigos internos de cada tienda, no de fábrica
        if re.fullmatch(r"\d{8}|\d{12,14}", s) and int(s) and s not in salen and not (len(s) > 8 and re.match("0?2", s.zfill(13)[-13:])):
            salen.append(s)
    return salen[:5]


def clave(x):
    """Trozo de identificador: solo letras, números, punto, guion y guion bajo."""
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(x)).strip("-")[:80] or "0"


def oferta(tienda, producto, variante, titulo, url, precio, **k):
    """Arma una OfertaCruda; la validación va aparte, en `validar`."""
    o = {"id": f"{tienda['id']}:{clave(producto)}:{clave(variante)}", "tienda": tienda["id"], "titulo": titulo,
         "url": url, "precio": precio, "antes": None, "moneda": tienda.get("moneda", "PEN"), "stock": None,
         "gtin": [], "img": None, "categorias": [], "origen": "web", "idioma": tienda.get("idiomaDefecto"), "vendedor": None}
    o.update(k)
    return o


def validar(o, tienda):
    """Devuelve (oferta limpia, None) o (None, motivo)."""
    if not isinstance(o, dict) or not ID_OFERTA.match(str(o.get("id", ""))) or o.get("tienda") != tienda["id"]:
        return None, "identificador"
    if str(o["id"]).split(":")[1] in tienda.get("omite", ()):
        return None, "omitida en la configuración"
    de_red = o.get("origen") == "red"
    titulo = limpio(o.get("titulo"))
    if len(titulo) < 3:
        return None, "título"
    if any(x in titulo.lower() for x in tienda.get("_excluye", ())):
        return None, "posible falsificación"
    url = enlace(o.get("url"), tienda["url"], dominios(tienda))
    if not url:
        return None, "enlace"
    if o.get("moneda") not in MONEDAS:
        return None, "moneda"
    precio = o.get("precio")
    if not (de_red and precio is None):
        if not isinstance(precio, int) or isinstance(precio, bool) or not 0 < precio <= MAX_PRECIO:
            return None, "precio"
    antes = o.get("antes")
    if tienda.get("sinAntes") or not isinstance(antes, int) or isinstance(antes, bool) or precio is None or not precio < antes <= MAX_PRECIO:
        antes = None
    tarjeta = o.get("tarjeta")
    if not isinstance(tarjeta, int) or isinstance(tarjeta, bool) or precio is None or not 0 < tarjeta < precio:
        tarjeta = None
    stock = o.get("stock") if o.get("stock") in STOCKS else None
    if tienda.get("aPedido") and stock != "no":  # la trae cuando se la compran: se puede pagar, pero no la tiene
        stock = "preventa"
    v = dict(o, tarjeta=tarjeta, tercero=bool(o.get("tercero")), titulo=titulo, url=url, precio=precio, antes=antes,
             stock=stock,
             idioma=o.get("idioma") if o.get("idioma") in IDIOMAS else None,
             gtin=gtin_limpio(o.get("gtin")), img=enlace(o.get("img"), tienda["url"]),
             categorias=[c for c in (limpio(c, MAX_CATEGORIA) for c in [*tienda.get("categorias", []), *(o.get("categorias") or [])][:MAX_CATEGORIAS]) if c],
             vendedor=limpio(o.get("vendedor"), 80) or None, origen="red" if de_red else "web")
    return v, None


def revisar_tiendas(tiendas):
    """Errores de configuración, en palabras. Lista vacía = todo bien."""
    from .adaptadores import ADAPTADORES
    males, vistos = [], set()
    for t in tiendas:
        i = t.get("id", "?")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", str(i)):
            males.append(f"{i}: el id solo puede llevar minúsculas, números y guiones")
        if i in vistos:
            males.append(f"{i}: id repetido")
        vistos.add(i)
        if not t.get("nombre"):
            males.append(f"{i}: falta el nombre")
        if not enlace(t.get("url")):
            males.append(f"{i}: la dirección debe empezar por https://")
        if t.get("adaptador") not in ADAPTADORES:
            males.append(f"{i}: adaptador desconocido «{t.get('adaptador')}»")
        if t.get("moneda", "PEN") not in MONEDAS and not (t.get("moneda", 0) is None and t.get("adaptador") == "enlace"):
            males.append(f"{i}: moneda desconocida")
        if t.get("ambito", "nacional") not in ("regional", "nacional", "internacional"):
            males.append(f"{i}: ámbito desconocido")
        for p in t.get("perfiles", []):
            if p.get("canal") not in CANALES or not enlace(p.get("url")):
                males.append(f"{i}: perfil con canal o dirección que no sirve")
        if t.get("busca") and (not enlace(t["busca"].replace("{q}", "x")) or "{q}" not in t["busca"]):
            males.append(f"{i}: «busca» debe ser https y llevar {{q}}")
    return males
