"""Magento sin schema.org: se leen las tarjetas de las `listas` o, si no hay, las fichas del mapa del sitio."""
import re
from html import unescape

from ..modelo import centimos, oferta
from ..red import ErrorRed, NoExiste
from .jsonld import de_fichas, de_mapas

TARJETA = re.compile(r'<li[^>]*class="[^"]*\bproduct-item\b[^"]*"[^>]*>(.*?)(?=<li[^>]*class="[^"]*\bproduct-item\b|</ol>|\Z)', re.S)


def leer(tienda, red):
    if not tienda.get("listas"):
        return de_fichas(de_mapas(tienda, red), tienda, red, ficha)
    sale, leidas = {}, 0
    for u in tienda["listas"]:
        try:
            pagina = red.texto(u)
        except NoExiste:
            red.avisa("una de las listas ya no existe", incompleta=True)
            continue
        leidas += 1
        for t in TARJETA.findall(pagina):
            o = tarjeta(t, tienda)
            sale.setdefault(o["id"], o)
        if re.search(r'class="[^"]*\bpages-item-next\b', pagina):
            red.avisa("hay más páginas que no se leen", incompleta=True)
    if not leidas:
        raise ErrorRed("ninguna lista existe")
    return list(sale.values())


def _uno(patron, texto):
    m = re.search(patron, texto, re.S)
    return unescape(m[1].strip()) if m else None


def _precio(clase, texto, moneda):
    for e in re.findall(r"<[^>]*\bdata-price-type=\"" + clase + r"\"[^>]*>", texto):
        return centimos(_uno(r'data-price-amount="([^"]*)"', e), moneda)


def _gtin(foto):
    """Algunas tiendas nombran la foto con el código de barras."""
    m = re.search(r"/(\d{12,13})(?=[_.-])[^/]*$", foto or "")
    return [m[1]] if m else []


def tarjeta(t, tienda):
    a = _uno(r'(<a[^>]*\bproduct-item-link\b[^>]*>)', t) or ""
    foto, moneda = _uno(r'<img[^>]*\bdata-src="([^"]+)"', t) or _uno(r'<img[^>]*\bsrc="([^"]+)"', t), tienda.get("moneda", "PEN")
    return oferta(tienda, _uno(r'data-product-id="(\d+)"', t) or "", 0, _uno(r"\bproduct-item-link\b[^>]*>(.*?)</a>", t),
                  _uno(r'href="([^"]+)"', a), _precio("finalPrice", t, moneda), antes=_precio("oldPrice", t, moneda),
                  stock="si" if re.search(r'class="[^"]*\btocart\b', t) else "no", img=foto, gtin=_gtin(foto), categorias=tienda.get("categorias", []))


def ficha(pagina, url, tienda):
    """Metadatos og:/product: de una ficha."""
    metas = {}
    for m in re.findall(r"<meta\b[^>]*>", pagina):
        k, v = _uno(r'\b(?:property|name)="([^"]*)"', m), _uno(r'\bcontent="([^"]*)"', m)
        if k and v:
            metas[k] = v  # la última gana: la primera og:title suele ser la del sitio
    moneda = metas.get("product:price:currency", tienda.get("moneda", "PEN"))
    precio = centimos(metas.get("product:price:amount"), moneda)
    if not precio:
        return []
    hay = "product-addtocart-button" in pagina
    foto = metas.get("og:image")
    ref = _uno(r'data-product-id="(\d+)"', pagina) or re.sub(r"\.html$", "", url.rstrip("/").rsplit("/", 1)[-1])
    return [oferta(tienda, ref, 0, metas.get("og:title"), url, precio, antes=_precio("oldPrice", pagina, moneda), moneda=moneda,
                   stock="si" if hay else "no" if re.search(r'agotado|class="product-without-stock"', pagina, re.I) else None, img=foto, gtin=_gtin(foto),
                   categorias=tienda.get("categorias", []))]
