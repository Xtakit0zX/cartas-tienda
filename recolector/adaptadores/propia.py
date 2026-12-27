"""Tiendas con programa propio, una función corta por `formato`. Solo leen lo que su web pública muestra sin sesión."""
import json
import re
from html import unescape
from urllib.parse import quote

from ..modelo import centimos, oferta
from ..red import ErrorRed, NoExiste

IDIOMAS = {"ingles": "en", "inglés": "en", "español": "es", "espanol": "es", "japonés": "ja", "japones": "ja", "na": None, "": None}


def leer(tienda, red):
    return list({o["id"]: o for o in FORMATOS[tienda["formato"]](tienda, red)}.values())


def _idioma(v):
    return IDIOMAS.get(str(v or "").strip().lower(), "otro")


def _uno(patron, texto):
    m = re.search(patron, texto, re.S)
    return unescape(re.sub(r"<[^>]*>", "", m[1])).strip() if m else None


def _soles(v):
    m = re.search(r"S/\.?\s*([\d,]+(?:\.\d+)?)", v or "")
    return centimos(m[1].replace(",", ""), "PEN") if m else None


def beyond(tienda, red):
    base, n, ultima = tienda["url"].rstrip("/"), 1, 1
    while n <= min(ultima, tienda.get("maxPaginas", 20)):
        d = red.json(f"{base}{tienda['consulta'].replace('{n}', str(n))}")["productos"]
        ultima = d["last_page"]
        for p in d["data"]:
            fotos, i = p.get("link_image") or [None], p["id_producto"]
            slug = re.sub(r"[^a-z0-9]+", "-", str(p["descripcion"]).lower()).strip("-")
            # pese a sus nombres, precio_venta es lo que se cobra y precio_promocion el precio anterior
            yield oferta(tienda, i, 0, p["descripcion"], f"{base}/product/details/{i}/{slug or 'producto'}", centimos(p["precio_venta"], "PEN"),
                         antes=centimos(p.get("precio_promocion"), "PEN"), idioma=_idioma(p.get("idioma")), gtin=[p.get("cod_empresa")],
                         stock="no" if not p.get("stock") else "preventa" if p.get("has_Presale") else "si",
                         img=f"{base}/{fotos[-1]}" if fotos[-1] else None, categorias=[p.get("linea"), p.get("tipo"), p.get("coleccion")])
        n += 1
    if ultima >= n:
        red.avisa("quedaron páginas sin leer", incompleta=True)


def rocket(tienda, red):
    base = tienda["url"].rstrip("/")
    for n in range(1, tienda.get("maxPaginas", 10) + 1):
        filtro = json.dumps({"scope": "shop", "includeSoldOut": True, "page": n}, separators=(",", ":"))
        d = red.json(f"{base}/api/local-admin/public-catalog?filter={quote(filtro)}")
        for p in d["products"]:
            foto = next((m["id"] for m in p.get("media") or []), None)
            for v in p.get("variants") or []:
                detalle = " ".join(str(x) for x in (v.get("options") or {}).values())
                yield oferta(tienda, p["id"], v["id"], f"{p['title']} {detalle}".strip(), f"{base}/product/{quote(p['handle'])}",
                             centimos(v.get("price_minor"), v.get("currency"), 2), moneda=v.get("currency"), stock="si" if v.get("available") else "no",
                             img=f"{base}/api/local-admin/media/{foto}" if foto else None, categorias=["Pokémon", p.get("product_type")])
        if n * d["pageSize"] >= d["total"]:
            return
    red.avisa("quedaron páginas sin leer", incompleta=True)


def levelup(tienda, red):
    base, vistos = tienda["url"].rstrip("/"), set()
    for n in range(1, tienda.get("maxPaginas", 15) + 1):
        tarjetas = re.findall(r'<li class="producto">(.*?)</li>', red.texto(f"{base}{tienda['consulta'].replace('{n}', str(n))}"), re.S)
        ids = {_uno(r'href="/?producto\?id=(\d+)"', t) for t in tarjetas}
        if not ids - vistos:
            if n == 1:
                raise ErrorRed("la lista no trae productos")
            return
        vistos |= ids
        for t in tarjetas:
            i, foto = _uno(r'href="/?producto\?id=(\d+)"', t), _uno(r'<img[^>]*\bsrc="([^"]+)"', t)
            precio = _uno(r'class="producto-precio">(.*?)<(?:s|/p)\b', t)
            yield oferta(tienda, i, 0, _uno(r'class="producto-nombre"[^>]*>(.*?)</h3>', t), f"{base}/producto?id={i}", _soles(precio),
                         antes=_soles(_uno(r'class="producto-antes">(.*?)</s>', t)), idioma=_idioma(_uno(r'class="producto-detalle">(.*?)</span>', t)),
                         stock="si" if "data-agregar=" in t else "no", img=foto, categorias=["Pokémon", _uno(r'class="producto-juego">(.*?)</span>', t)])
    red.avisa("quedaron páginas sin leer", incompleta=True)


BANDERAS = {"EN": "en", "SP": "es", "LA": "es", "ES": "es", "JP": "ja"}


def binder(tienda, red):
    """Mercado entre vendedores. La lista solo da el precio más bajo, sea del idioma que sea: se lee cada ficha.

    Sale una oferta por idioma, con el más barato y cuántos lo venden. No se guarda el nombre de nadie.
    """
    base, vistos, total = tienda["url"].rstrip("/"), {}, 0
    for n in range(1, tienda.get("maxPaginas", 20) + 1):
        pagina = red.texto(base + tienda["consulta"].replace("{n}", str(n)))
        total = int(_uno(r"(\d+)(?:<!-- -->)?\s*productos? disponibles?", pagina) or total)
        nuevas = {i: t for i, t in re.findall(r'<a\b[^>]*href="/pokemon/sealed/([a-z0-9-]{20,40})"[^>]*>(.*?)</a>', pagina, re.S) if i not in vistos}
        if not nuevas:
            break
        vistos.update(nuevas)
    if len(vistos) < total:
        red.avisa(f"se vieron {len(vistos)} de {total}", incompleta=True)
    for i, t in vistos.items():
        url = f"{base}/pokemon/sealed/{i}"
        try:
            ventas = _ventas(red.texto(url))
        except NoExiste:
            continue
        if not ventas:
            red.avisa("hay fichas sin vendedores legibles", incompleta=True)
        for idioma, precios in ventas.items():
            v = len(precios)
            yield oferta(tienda, i, idioma or "sin", _uno(r'<img[^>]*\balt="([^"]*)"', t), url, min(precios), stock="si", idioma=idioma,
                         tercero=True, vendedor="un vendedor particular o tienda" if v == 1 else f"el más barato de {v} vendedores",
                         img=_uno(r'<img[^>]*\bsrc="([^"]+)"', t), categorias=["Pokémon"])


def _ventas(pagina):
    """{idioma o None: [precio de cada vendedor]}. Cada venta sale dos veces (móvil y escritorio)."""
    tabla = re.sub(r"<script.*?</script>", "", pagina, flags=re.S).partition("Todos los vendedores")[2]
    filas = re.split(r'<a\b[^>]*href="/seller/', tabla)[1:]
    if len(filas) % 2:
        return {}
    ventas = {}
    for movil, escritorio in zip(filas[::2], filas[1::2]):
        dos = [(_soles(re.sub(r"<[^>]*>", " ", f)), _uno(r'\bclass="fi [^>]*aria-label="([^"]*)"', f)) for f in (movil, escritorio)]
        if dos[0] != dos[1] or not dos[0][0]:
            return {}
        ventas.setdefault(None if not dos[0][1] else BANDERAS.get(dos[0][1], "otro"), []).append(dos[0][0])
    return ventas


FORMATOS = {"beyond": beyond, "rocket": rocket, "levelup": levelup, "binder": binder}
