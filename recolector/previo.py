"""Precios peruanos de antes de que existiera este índice, sacados de copias públicas de las propias tiendas.

`historico/<país>.jsonl`, un renglón por oferta vista en una copia: tienda, titulo, url, idioma, precio (céntimos), dia,
fuente, copia, categorias y, si se sabe, stock. Son puntos sueltos y reales: no se unen, no se rellenan huecos y van aparte del historial.
"""
import json
import re
from datetime import date
from urllib.parse import urlsplit

from . import emparejar
from .modelo import a_dia, limpio, oferta, validar
from .publicar import _llano


def _dia(v):
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    try:
        return a_dia(date.fromisoformat(str(v)[:10]))
    except ValueError:
        return None


def lee(archivo, tiendas, moneda, hoy):
    """([(oferta cruda, día, fuente)], renglones que no sirven)."""
    if not archivo.exists():
        return [], 0
    de, sale, malas = {t["id"]: t for t in tiendas}, [], 0
    excluye = next((t["_excluye"] for t in tiendas if t.get("_excluye")), [])
    for n, renglon in enumerate(archivo.read_text("utf-8").splitlines()):
        if not renglon.strip():
            continue
        try:
            x = json.loads(renglon)
            i, u, dia = str(x["tienda"]), urlsplit(str(x["url"])), _dia(x["dia"])
            t = de.get(i) or {"id": i, "nombre": i, "url": f"https://{u.hostname}", "_excluye": excluye}
            bien = re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", i) and dia is not None and dia <= hoy and x.get("moneda", moneda) == moneda and x.get("stock") != "no"
            o = oferta(t, f"previo{n}", 0, x["titulo"], re.sub(r"\Ahttp:", "https:", str(x["url"])), x["precio"], moneda=moneda, stock=x.get("stock"),
                       idioma=x.get("idioma"), categorias=x.get("categorias") if isinstance(x.get("categorias"), list) else [])
            o = validar(o, dict(t, aPedido=False))[0] if bien else None
        except (ValueError, KeyError, TypeError, AttributeError):
            o = None
        if o:
            sale.append((o, dia, limpio(x.get("fuente"), 40) or "copia"))
        else:
            malas += 1
    return sale, malas


def puntos(archivo, tiendas, ofertas, maestro, config, moneda, hoy):
    """({producto: {idioma o "null": [[día, céntimos, tienda, fuente], …]}}, resumen). `ofertas`: las que se publican hoy."""
    filas, malas = lee(archivo, tiendas, moneda, hoy)
    if not filas and not malas:
        return {}, None
    hay = {o["p"] for o in ofertas}
    # el emparejador deja suelto lo que no reconoce; si es la misma página con el mismo título, es la misma oferta
    pagina = lambda o: (o.get("t") or o["tienda"], o["url"].split("#")[0].rstrip("/"), _llano(o["titulo"]))
    misma = {pagina(o): o["p"] for o in ofertas}
    resueltas = {x["id"]: x for x in emparejar.resolver([o for o, _, _ in filas], maestro, config)[1]}
    menor, usadas = {}, 0
    for o, dia, fuente in filas:
        x = resueltas.get(o["id"])
        if not x:
            continue
        p = x["p"] if x["p"] in hay else misma.get(pagina(o))
        if not p:
            continue
        usadas += 1
        k, punto = (p, x.get("idioma") or "null", dia), [dia, o["precio"], o["tienda"], fuente]
        if k not in menor or punto[1:] < menor[k][1:]:
            menor[k] = punto
    sale = {}
    for (p, idioma, _), punto in sorted(menor.items()):
        sale.setdefault(p, {}).setdefault(idioma, []).append(punto)
    return sale, f"precios archivados: {len(filas) + malas} renglones, {usadas} de productos que se publican, {len(sale)} productos, {malas} descartados"


def une(hist, previo, desde):
    """Añade `previo` a cada historial, solo con días anteriores al primero del producto."""
    for p, idiomas in previo.items():
        h = hist.get(p) or {"formato": 1, "desde": desde, "mejor": {}, "ofertas": {}}
        tope = a_dia(date.fromisoformat(h["desde"]))
        antes = {k: v for k, v in ((k, [x for x in v if x[0] < tope]) for k, v in idiomas.items()) if v}
        if antes:
            hist[p] = {**h, "previo": antes}
    return hist
