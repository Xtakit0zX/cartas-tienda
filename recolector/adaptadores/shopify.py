"""Shopify: /products.json o /collections/<sección>/products.json, una oferta por variante."""
from ..modelo import centimos, oferta
from ..red import ErrorRed, NoExiste

POR_PAGINA = 250


def leer(tienda, red):
    base, vistos, sale = tienda["url"].rstrip("/"), set(), []
    secciones = tienda.get("secciones") or [None]
    leidas = 0
    for s in secciones:
        raiz = f"{base}/collections/{s}/products.json" if s else f"{base}/products.json"
        try:
            for producto in _paginas(raiz, tienda, red):
                if producto.get("id") not in vistos:
                    vistos.add(producto.get("id"))
                    sale += _ofertas(producto, s, tienda, base)
            leidas += 1
        except NoExiste:
            red.avisa(f"la sección «{s}» ya no existe", incompleta=True)
    if not leidas:
        raise ErrorRed("ninguna sección existe")
    return sale


def _paginas(raiz, tienda, red):
    tope = tienda.get("maxPaginas", 20)
    for n in range(1, tope + 1):
        d = red.json(f"{raiz}?limit={POR_PAGINA}&page={n}")
        # con precios por país, Shopify avisa en esta galleta en qué moneda respondió
        moneda = red.galletas.get("cart_currency")
        if moneda and moneda != tienda.get("moneda", "PEN"):
            raise ErrorRed(f"respondió en {moneda[:3]}, se esperaba {tienda.get('moneda', 'PEN')}")
        lista = d.get("products") if isinstance(d, dict) else None
        if not isinstance(lista, list):
            raise ErrorRed("respuesta sin productos")
        yield from (p for p in lista if isinstance(p, dict))
        if len(lista) < POR_PAGINA:
            return
    red.avisa(f"se llegó al tope de {tope} páginas", incompleta=True)


def _ofertas(p, seccion, tienda, base):
    moneda = tienda.get("moneda", "PEN")
    etiquetas = p.get("tags") or []
    if isinstance(etiquetas, str):
        etiquetas = etiquetas.split(",")
    fotos = [i.get("src") for i in p.get("images") or [] if isinstance(i, dict)]
    variantes = [v for v in p.get("variants") or [] if isinstance(v, dict)]
    preventa = any("preventa" in str(e).lower() or "pre-order" in str(e).lower() or "preorder" in str(e).lower() for e in etiquetas)
    for v in variantes:
        titulo, url = str(p.get("title") or ""), f"{base}/products/{p.get('handle')}"
        if v.get("title") and v["title"] != "Default Title":
            titulo += f" - {v['title']}"
        if len(variantes) > 1:
            url += f"?variant={v.get('id')}"
        hay = v.get("available")
        yield oferta(tienda, p.get("id"), v.get("id"), titulo, url, centimos(v.get("price"), moneda),
                     antes=centimos(v.get("compare_at_price"), moneda), moneda=moneda,
                     stock=None if hay is None else "no" if not hay else "preventa" if preventa else "si",
                     gtin=[v.get("barcode")], img=(v.get("featured_image") or {}).get("src") or (fotos or [None])[0],
                     categorias=[x for x in [p.get("product_type"), seccion, *etiquetas] if x])
