"""Cualquier tienda que describa sus productos con schema.org.

Las direcciones salen de `listas` (páginas de categoría; admite {n} como número de página) o del mapa
del sitio (`mapas`, o lo que diga robots.txt). `filtro` es una expresión regular que elige las de producto.
Si las propias listas ya traen productos con precio, no se visita cada ficha.
"""
import json
import re
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin

from ..modelo import centimos, clave, enlace, oferta
from ..red import ErrorRed, NoExiste, SinPlazo

STOCK = {"instock": "si", "limitedavailability": "si", "onlineonly": "si", "instoreonly": "si", "outofstock": "no",
         "soldout": "no", "discontinued": "no", "preorder": "preventa", "presale": "preventa", "backorder": "preventa"}


class _Pagina(HTMLParser):
    def __init__(self, texto):
        super().__init__(convert_charrefs=True)
        self.bloques, self.enlaces, self.guarda = [], [], None
        self.feed(texto)
        self.close()

    def handle_starttag(self, etiqueta, atributos):
        a = dict(atributos)
        if etiqueta == "script" and (a.get("type") or "").strip().lower() == "application/ld+json":
            self.guarda = []
        elif etiqueta == "a" and a.get("href"):
            self.enlaces.append(a["href"])

    def handle_data(self, datos):
        if self.guarda is not None:
            self.guarda.append(datos)

    def handle_endtag(self, etiqueta):
        if etiqueta == "script" and self.guarda is not None:
            self.bloques.append("".join(self.guarda))
            self.guarda = None


def leer(tienda, red):
    listas = tienda.get("listas") or []
    sale, direcciones = (_de_listas(listas, tienda, red) if listas else ([], de_mapas(tienda, red)))
    if not sale:
        sale = de_fichas(direcciones, tienda, red)
    # referencia repetida en dos fichas distintas: no identifica, se usa la dirección
    fichas = {}
    for o in sale:
        fichas.setdefault(o["id"], set()).add(o["url"])
    for o in sale:
        if len(fichas[o["id"]]) > 1 or tienda.get("idDeUrl"):
            o["id"] = f"{tienda['id']}:{clave(re.sub(r'^https://[^/]+/|[?#].*', '', o['url']))[-80:].lstrip('.-_')}:0"
    return list({o["id"]: o for o in sale}.values())


def _elige(tienda):
    filtro = re.compile(tienda["filtro"], re.I) if tienda.get("filtro") else None
    return lambda u: bool(u) and (filtro is None or bool(filtro.search(u)))


def _de_listas(listas, tienda, red):
    elige, sale, fichas = _elige(tienda), [], {}
    for modelo in listas:
        antes = None
        tope = tienda.get("maxPaginas", 20) if "{n}" in modelo else 1
        for n in range(1, tope + 1):
            u = modelo.replace("{n}", str(n))
            try:
                pagina = _Pagina(red.texto(u))
            except NoExiste:
                if n == 1:
                    raise
                break
            propias = {d: 1 for d in (urldefrag(urljoin(u, h))[0] for h in pagina.enlaces) if elige(d)}
            if not propias or list(propias) == antes:  # página repetida o vacía: se acabó
                break
            antes = list(propias)
            fichas.update(propias)
            sale += [o for p in productos(pagina.bloques) for o in ofertas(p, None, tienda)]
        else:
            if tope > 1:
                red.avisa(f"se llegó al tope de {tope} páginas", incompleta=True)
    return sale, list(fichas)


def de_mapas(tienda, red):
    elige, sale = _elige(tienda), {}
    cola, vistos = list(tienda.get("mapas") or red.mapas(tienda["url"]) or [tienda["url"].rstrip("/") + "/sitemap.xml"]), set()
    solo = re.compile(tienda["filtroMapas"], re.I) if tienda.get("filtroMapas") else None
    while cola and len(vistos) < 40:
        u = cola.pop(0)
        if u in vistos:
            continue
        vistos.add(u)
        t = red.texto(u)
        hallados = [unescape(x.strip()) for x in re.findall(r"<loc>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</loc>", t, re.S)]
        if "<sitemapindex" in t[:2000]:
            cola += [h for h in hallados if solo is None or solo.search(h)]
        else:
            sale.update({h: 1 for h in hallados if elige(h)})
    if cola:
        red.avisa("quedaron mapas del sitio sin leer", incompleta=True)
    return list(sale)


def ficha(pagina, url, tienda):
    return [o for p in productos(_Pagina(pagina).bloques)[:1] for o in ofertas(p, url, tienda)]


def de_fichas(direcciones, tienda, red, lee=ficha):
    tope, sale, males, sin = tienda.get("maxFichas", 300), [], 0, 0
    if tienda.get("recientes"):  # el sitio agrega al final: primero lo nuevo
        direcciones = direcciones[::-1]
    if len(direcciones) > tope:
        red.avisa(f"hay {len(direcciones)} fichas y se leen {tope}", incompleta=True)
        direcciones = direcciones[:tope]
    for n, u in enumerate(direcciones):
        try:
            halladas = lee(red.texto(u), u, tienda)
            sale += halladas
            sin += not halladas
        except NoExiste:
            continue
        except SinPlazo:
            red.avisa(f"solo dio tiempo a {n} de {len(direcciones)} fichas", incompleta=True)
            break
        except ErrorRed:
            males += 1
            if males >= 5 and males > (n + 1) / 2:
                raise
    if males:
        red.avisa(f"{males} fichas no respondieron", incompleta=True)
    if sin:
        red.avisa(f"{sin} fichas sin precio legible")
    return sale


def productos(bloques):
    """Productos de primer nivel de los bloques ld+json; un ProductGroup se abre en sus variantes."""
    sale = []

    def baja(x, hondo=0):
        if hondo > 8:
            return
        if isinstance(x, list):
            for y in x:
                baja(y, hondo + 1)
        elif isinstance(x, dict):
            tipos = x.get("@type")
            tipos = [str(t).rsplit("/", 1)[-1] for t in (tipos if isinstance(tipos, list) else [tipos])]
            if "ProductGroup" in tipos and x.get("hasVariant"):
                for v in _lista(x["hasVariant"]):
                    if isinstance(v, dict):
                        sale.append({**{k: x[k] for k in ("name", "image", "url", "category", "brand") if k in x}, **v})
            elif "Product" in tipos or "ProductGroup" in tipos:
                sale.append(x)
            else:
                for k in ("@graph", "mainEntity", "itemListElement", "item"):
                    if k in x:
                        baja(x[k], hondo + 1)

    for b in bloques:
        try:
            baja(json.loads(b, strict=False))
        except (ValueError, RecursionError):
            continue
    return sale


def _lista(x):
    return x if isinstance(x, list) else [] if x is None else [x]


def ofertas(p, pagina, tienda):
    for n, o in enumerate(x for x in _lista(p.get("offers")) if isinstance(x, dict)):
        esp = next((e for e in _lista(o.get("priceSpecification")) if isinstance(e, dict)), {})
        moneda = str(o.get("priceCurrency") or esp.get("priceCurrency") or tienda.get("moneda", "PEN")).upper()
        moneda = "PEN" if moneda in ("S/", "S/.") else moneda
        valor = next((v for v in (o.get("price"), o.get("lowPrice"), esp.get("price")) if v not in (None, "")), None)
        if isinstance(valor, str):
            valor = valor.replace(",", "") if re.fullmatch(r"\d{1,3}(,\d{3})*(\.\d+)?", valor.strip()) else valor
        url = enlace(o.get("url") or p.get("url") or p.get("@id"), pagina or tienda["url"]) or pagina
        if not url:
            continue
        ref = p.get("sku") or p.get("productID") or p.get("mpn") or re.sub(r"[?#].*", "", url).rstrip("/").rsplit("/", 1)[-1]
        foto = next(iter(_lista(p.get("image"))), None)
        foto = foto.get("url") or foto.get("contentUrl") if isinstance(foto, dict) else foto
        marca = p.get("brand")
        vende = o.get("seller")
        vende = vende.get("name") if isinstance(vende, dict) and tienda.get("vendedores") else None
        disponible = re.sub(r"[^a-z]", "", str(o.get("availability") or "").rsplit("/", 1)[-1].lower())
        if valor is not None and tienda.get("sinImpuesto"):  # publica el precio sin impuesto; la ficha muestra el final
            try:
                valor = round(float(valor) * (1 + tienda["sinImpuesto"]), 2)
            except ValueError:
                continue
        yield oferta(tienda, ref, clave(o.get("sku")) if o.get("sku") else n, p.get("name"), url, centimos(valor, moneda), moneda=moneda,
                     stock=STOCK.get(disponible), img=foto, vendedor=vende,
                     gtin=[x[k] for x in (p, o) for k in ("gtin", "gtin8", "gtin12", "gtin13", "gtin14") if x.get(k)],
                     categorias=[c for c in [*_lista(p.get("category")), marca.get("name") if isinstance(marca, dict) else marca] if isinstance(c, str)])
