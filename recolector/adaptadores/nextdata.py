"""Cadenas con los productos en `__NEXT_DATA__`: Falabella y Tottus (formato «falabella») y Ripley (formato «ripley»).

`listas`: páginas de categoría o búsqueda, con {n} si se pagina. `propios`: nombres con que vende la propia tienda.
El precio con la tarjeta de la tienda va aparte, en `tarjeta`: nunca es el precio.
"""
import json
import re

from ..modelo import centimos, oferta
from ..red import Bloqueada, ErrorRed

DATOS = re.compile(r'<script[^>]*\bid="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def leer(tienda, red):
    lee, vistos, sale = FORMATOS[tienda.get("formato", "falabella")], set(), []
    propios = {p.lower() for p in tienda.get("propios", [tienda["nombre"]])}
    for modelo in tienda["listas"]:
        total, propias = None, set()
        tope = tienda.get("maxPaginas", 20) if "{n}" in modelo else 1
        for n in range(1, tope + 1):
            ofertas, total, por_pagina = lee(_datos(red.texto(modelo.replace("{n}", str(n)))), tienda, propios)
            for o in ofertas:  # los patrocinados salen también en su sitio normal
                propias.add(o["id"])
                if o["id"] not in vistos:
                    vistos.add(o["id"])
                    sale.append(o)
            if not ofertas or n * por_pagina >= total:
                break
        else:
            if tope > 1:
                red.avisa(f"se llegó al tope de {tope} páginas", incompleta=True)
        # el orden de la búsqueda cambia mientras se pagina: si faltan, no se da nada por agotado
        if tope > 1 and len(propias) < total * .98:
            red.avisa(f"se vieron {len(propias)} de {total}", incompleta=True)
    return sale


def _datos(pagina):
    m = DATOS.search(pagina)
    if not m:
        raise Bloqueada("la página no trae los datos de productos")
    try:
        return json.loads(m[1])["props"]["pageProps"]
    except (ValueError, KeyError, TypeError):
        raise ErrorRed("los datos de la página cambiaron de forma") from None


def _numero(v):
    return re.sub(r"[^\d.]", "", v) if isinstance(v, str) else v


def falabella(d, tienda, propios):
    sale = []
    for p in d["results"]:
        por_tipo = {x.get("type"): centimos(_numero((x.get("price") or [None])[0]), "PEN") for x in p.get("prices") or []}
        vendedor = p.get("sellerName")
        sale.append(oferta(tienda, p.get("productId"), p.get("skuId"), p.get("displayName"), p.get("url"),
                           por_tipo.get("eventPrice") or por_tipo.get("internetPrice") or por_tipo.get("normalPrice"),
                           antes=por_tipo.get("normalPrice"), tarjeta=por_tipo.get("cmrPrice"), img=(p.get("mediaUrls") or [None])[0],
                           vendedor=vendedor, tercero=str(vendedor).lower() not in propios, categorias=[p.get("brand") or ""]))
    pag = d["pagination"]
    return sale, pag["count"], pag["perPage"]


def ripley(d, tienda, propios):
    d, enlaces = d["findabilityProps"]["data"], {}
    for g in (d.get("structuredData") or {}).get("@graph") or []:
        for x in ((g.get("mainEntity") or {}).get("itemListElement") or []) if g.get("@type") == "CollectionPage" else []:
            u = (x.get("item") or {}).get("url")
            enlaces[str(u).rstrip("/").rsplit("/", 1)[-1].lower()] = u
    sale = []
    for p in d["products"]:
        propio = p.get("seller") == "RIPLEY"
        sku, padre = str(p.get("sku")), str(p.get("parentProductID"))
        url = enlaces.get(sku.lower()) or enlaces.get(padre.lower())
        moneda = p.get("currency") or "PEN"
        sale.append(oferta(tienda, padre, sku, p.get("name"), url, centimos(p.get("priceNumber"), moneda), moneda=moneda,
                           antes=centimos(p.get("masterPriceNumber"), moneda), tarjeta=centimos(p.get("ripleyPriceNumber"), moneda),
                           stock={True: "si", False: "no"}.get(p.get("inStock")), img=p.get("primaryImage"),
                           vendedor=tienda["nombre"] if propio else (p.get("shop") or {}).get("shopName") or "Otro vendedor",
                           tercero=not propio, categorias=[p.get("brand") or ""]))
    return sale, d["total"], d["limit"]


FORMATOS = {"falabella": falabella, "ripley": ripley}
