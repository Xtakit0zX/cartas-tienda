"""WooCommerce: API pública de la tienda, /wp-json/wc/store/v1/products."""
import re
from urllib.parse import urlencode

from ..modelo import centimos, oferta
from ..red import ErrorRed, NoExiste

POR_PAGINA = 100


def leer(tienda, red):
    raiz = tienda["url"].rstrip("/") + tienda.get("api", "/wp-json/wc/store/v1/products")
    filtros = [{"category": s} for s in tienda.get("secciones") or []] + [{"search": b} for b in tienda.get("busquedas") or []]
    vistos, sale = set(), []
    for f in filtros or [{}]:
        for p in _paginas(raiz, f, tienda, red):
            if p.get("id") in vistos:
                continue
            vistos.add(p.get("id"))
            if p.get("type") == "variable" and p.get("variations"):
                sale += _variantes(raiz, p, tienda, red)
            else:
                sale.append(_oferta(p, p.get("id"), 0, p.get("name"), p, tienda))
    return sale


def _paginas(raiz, filtro, tienda, red):
    tope = tienda.get("maxPaginas", 20)
    for n in range(1, tope + 1):
        lista = red.json(f"{raiz}?{urlencode({**filtro, 'per_page': POR_PAGINA, 'page': n})}")
        if not isinstance(lista, list):
            raise ErrorRed("respuesta sin productos")
        yield from (p for p in lista if isinstance(p, dict))
        if len(lista) < POR_PAGINA:
            return
    red.avisa(f"se llegó al tope de {tope} páginas", incompleta=True)


def _variantes(raiz, p, tienda, red):
    try:
        lista = red.json(f"{raiz}?{urlencode({'type': 'variation', 'parent': p['id'], 'per_page': POR_PAGINA})}")
    except NoExiste:
        lista = []
    lista = [v for v in lista if isinstance(v, dict)] if isinstance(lista, list) else []
    if not lista:  # sin detalle de variantes no se sabe qué precio es de cuál
        red.avisa("hay productos con variantes que no se pudieron leer", incompleta=True)
    for v in lista:
        detalle = v.get("variation") or ", ".join(str(a.get("value", "")) for a in v.get("attributes") or [] if isinstance(a, dict))
        yield _oferta(p, p["id"], v.get("id"), f"{p.get('name')} - {detalle}" if detalle else p.get("name"), v, tienda)


def _oferta(p, producto, variante, titulo, v, tienda):
    c = v.get("prices") or {}
    moneda, menores = c.get("currency_code") or tienda.get("moneda", "PEN"), c.get("currency_minor_unit", 2)
    # is_on_backorder: se puede pagar ya, pero llega después; algunas tiendas solo lo dicen en el texto
    texto = str((v.get("stock_availability") or {}).get("text") or "")
    luego = v.get("is_on_backorder") or re.search(r"pre-?order|preventa|reserva", texto, re.I)
    stock = {True: "preventa" if luego else "si", False: "no"}.get(v.get("is_in_stock"))
    fotos = [i.get("src") for i in (v.get("images") or p.get("images") or []) if isinstance(i, dict)]
    return oferta(tienda, producto, variante, titulo, v.get("permalink") or p.get("permalink"),
                  centimos(c.get("price"), moneda, menores), antes=centimos(c.get("regular_price"), moneda, menores),
                  moneda=moneda, stock=stock, gtin=[v.get("global_unique_id") or (v.get("sku") if re.fullmatch(r"\d{12,13}", str(v.get("sku"))) else None)], img=(fotos or [None])[0],
                  categorias=[x.get("name") for k in ("categories", "tags", "brands") for x in p.get(k) or [] if isinstance(x, dict)])
