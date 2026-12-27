"""VTEX: /api/catalog_system/pub/products/search, de 50 en 50. Precios en unidades, trae código de barras."""
from urllib.parse import quote

from ..modelo import centimos, oferta
from ..red import Bloqueada, ErrorRed

PASO, TOPE = 50, 2500


def leer(tienda, red):
    raiz = tienda["url"].rstrip("/") + "/api/catalog_system/pub/products/search"
    consultas = [f"{raiz}/{quote(s)}?" for s in tienda.get("secciones") or []] \
        + [f"{raiz}?ft={quote(b)}&" for b in tienda.get("busquedas") or []]
    if not consultas:
        raise ErrorRed("falta «secciones» o «busquedas» en la configuración")
    vistos, sale = set(), []
    for c in consultas:
        paginas = min(tienda.get("maxPaginas", 20), TOPE // PASO)
        for n in range(paginas):
            lista = red.json(f"{c}_from={n * PASO}&_to={n * PASO + PASO - 1}")
            if not isinstance(lista, list):
                raise ErrorRed("respuesta sin productos")
            for p in lista:
                if isinstance(p, dict) and p.get("productId") not in vistos:
                    vistos.add(p.get("productId"))
                    sale += _ofertas(p, tienda)
            if len(lista) < PASO:
                break
        else:
            red.avisa(f"se llegó al tope de {paginas} páginas", incompleta=True)
    return sale


def _ofertas(p, tienda):
    moneda, items = tienda.get("moneda", "PEN"), [i for i in p.get("items") or [] if isinstance(i, dict)]
    url = f"{tienda['url'].rstrip('/')}/{p.get('linkText')}/p"
    categorias = [x for c in p.get("categories") or [] for x in str(c).split("/") if x]
    propios = {p.lower() for p in tienda.get("propios", [])}
    for i in items:
        vende = []
        for s in i.get("sellers") or []:
            o = s.get("commertialOffer") or {}
            precio, hay = centimos(o.get("Price"), moneda), bool(o.get("AvailableQuantity")) and o.get("IsAvailable") is not False
            if precio:  # sin stock VTEX suele responder precio 0
                vende.append((not hay, not s.get("sellerDefault"), precio, str(s.get("sellerId")), s, o))
        if not vende:
            continue
        # el que la propia página elige, si tiene stock; si no, el más barato
        agotado, _, precio, vendedor, s, o = min(vende, key=lambda x: x[:4])
        nombre = str(p.get("productName") or "")
        if len(items) > 1 and i.get("name") and i["name"] != nombre:
            nombre += f" - {i['name']}"
        propio = vendedor == "1" or str(s.get("sellerName")).lower() in propios
        # el vendedor va en el id: así no se mezclan en una misma serie precios de vendedores distintos
        yield oferta(tienda, p.get("productId"), i.get("itemId") if propio else f"{i.get('itemId')}-{vendedor}", nombre,
                     url + (f"?skuId={i.get('itemId')}" if len(items) > 1 else ""), precio, antes=centimos(o.get("ListPrice"), moneda), moneda=moneda,
                     # el catálogo se equivoca con el stock de terceros: sin confirmar en el carrito, no se afirma
                     stock=None if not tienda.get("stockFiable", True) else "no" if agotado else "si" if propio else None,
                     sim=[str(i.get("itemId")), vendedor],
                     gtin=[i.get("ean")], img=((i.get("images") or [{}])[0] or {}).get("imageUrl"),
                     categorias=list(dict.fromkeys(categorias + [str(p.get("brand") or "")])),
                     vendedor=tienda["nombre"] if propio else s.get("sellerName"), tercero=not propio)


def confirma(ofertas, tienda, red):
    """Pregunta al simulador de envío del carrito (no crea pedidos) por el stock y la entrega de cada oferta.

    Una petición por artículo: juntos, VTEX reparte el envío. Se prueba zona por zona hasta ver entrega a domicilio.
    Devuelve {id: {"stock", "entrega"}} de lo que se pudo preguntar. Si robots.txt no permite la ruta, no se pregunta nada.
    """
    regla, sale = tienda["simula"], {}
    url = f"{tienda['url'].rstrip('/')}/api/checkout/pub/orderForms/simulation?sc={regla.get('canal', 1)}"
    for o in ofertas:
        try:
            sale[o["id"]] = _simula(url, *o["sim"], regla["zonas"], red)
        except Bloqueada as e:
            red.avisa(f"no se pudo confirmar el stock: {e}")
            break
        except (ErrorRed, AttributeError, TypeError, KeyError):
            red.avisa("alguna simulación falló: ese stock queda sin confirmar")
    return sale


def _simula(url, articulo, vendedor, zonas, red):
    hay = recojo = otra_razon = False
    for z in zonas:
        d = red.consulta(url, {"items": [{"id": articulo, "quantity": 1, "seller": vendedor}], "country": "PER", "postalCode": z})
        estado = next((i.get("availability") for i in d.get("items") or []), "withoutStock")  # si no lo devuelve, no se puede comprar
        if estado == "withoutStock":
            continue
        if estado != "available":  # p. ej. «cannotBeDelivered»: en esa zona no, pero no prueba que esté agotado
            otra_razon = True
            continue
        hay = True
        canales = {s.get("deliveryChannel") for i in d.get("logisticsInfo") or [] for s in i.get("slas") or []}
        if "delivery" in canales:
            return {"stock": "si", "entrega": None}
        recojo = recojo or "pickup-in-point" in canales
    return {"stock": "si" if hay else None if otra_razon else "no", "entrega": "recojo" if recojo else None}
