"""Convierte el estado en los archivos públicos /v1/. Todo se escribe aparte y se cambia de golpe al final."""
import json
import os
import re
import shutil
import unicodedata
from pathlib import Path

from .historial import mejor, publicos
from .modelo import ID_SEGURO, de_dia, enlace, limpio

FORMATO = 1
EXTRAS_RED = ("canal", "vendedor", "publicado", "caduca", "chat")
PORTADA = """<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Índice de precios</title><style>body{font:16px/1.5 system-ui;max-width:38em;margin:3em auto;padding:0 1em}</style>
<h1>Índice de precios</h1><p>Comparación de precios de productos sellados de cartas, con enlace a cada tienda.
Aquí no se vende nada. Los precios pueden cambiar: vale el que muestre la tienda.</p>
<p><a href="v1/indice.json">v1/indice.json</a></p></html>
"""


def escribe(archivo, dato, renglones=False):
    """JSON de forma segura (archivo temporal y cambio). `renglones`: una entrada por línea, para que git guarde poco."""
    archivo.parent.mkdir(parents=True, exist_ok=True)
    if renglones:
        partes = []
        for k, v in dato.items():
            if isinstance(v, dict) and v:
                filas = ",\n".join(f"{_j(a)}:{_j(b)}" for a, b in sorted(v.items()))
                partes.append(f"{_j(k)}:{{\n{filas}\n}}")
            else:
                partes.append(f"{_j(k)}:{_j(v)}")
        texto = "{" + ",\n".join(partes) + "}\n"
    else:
        texto = _j(dato)
    temporal = archivo.with_name(archivo.name + ".nuevo")
    temporal.write_text(texto, "utf-8")
    os.replace(temporal, archivo)


def _j(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def tienda_publica(t, salud, envios, hoy):
    enlazada, manual, red = (t["adaptador"] == x for x in ("enlace", "manual", "red"))
    s = salud.get(t["id"], {})
    sale = {"id": t["id"], "nombre": limpio(t["nombre"], 60), "url": t["url"], "ambito": t.get("ambito", "nacional"),
            "pais": t.get("pais", "pe"), "lugar": t.get("lugar"), "moneda": t.get("moneda", "PEN"),
            "modo": "enlace" if enlazada else "red" if red else "web",
            "canal": t.get("canal", "web"), "envio": t.get("envio") if t.get("envio") in envios else None,
            "estado": "enlace" if enlazada else "bien" if manual or red else s.get("estado", "caida"),
            "visto": str(hoy) if enlazada or manual or red else s.get("visto"), "busca": t.get("busca")}
    if t.get("ciudad"):
        sale["ciudad"] = limpio(t["ciudad"], 80)
    if t.get("perfiles") or red:
        sale["perfiles"] = [{"canal": p["canal"], "url": p["url"]} for p in t.get("perfiles", [])]
    return sale


def oferta_publica(o):
    p = {k: o.get(k) for k in ("id", "p", "t", "titulo", "url", "precio", "antes", "moneda", "idioma", "stock", "origen", "cert", "visto")}
    if o["origen"] == "red":
        p.update({k: o.get(k) for k in EXTRAS_RED}, cert="baja")
    else:
        p.update({k: o[k] for k in ("vendedor", "tercero", "tarjeta", "entrega") if o.get(k)})
    return p


def sin_repetir(ofertas, tiendas):
    """Del mismo artículo y vendedor queda la oferta más barata, en una tienda o entre cadenas de un mismo `grupo`.

    A igual precio gana la del propio vendedor y después el orden de la configuración.
    """
    orden, de = {t["id"]: n for n, t in enumerate(tiendas)}, {t["id"]: t for t in tiendas}
    alias = {_llano(n): t["id"] for t in tiendas for n in t.get("vendeComo", [])}
    sale, vistos = [], {}
    for o in sorted(ofertas, key=lambda o: (o["stock"] == "no", o["precio"] or 0, bool(o.get("tercero")), orden[o["t"]], o["id"])):
        if o["origen"] == "red":
            sale.append(o)
            continue
        grupo, quien = de[o["t"]].get("grupo"), _llano(o.get("vendedor") or de[o["t"]]["nombre"])
        # dentro de una tienda: mismo producto, vendedor, idioma y título con dos referencias
        propias = [(o["t"], x, quien, _llano(o["titulo"]), o["idioma"]) for x in (o["p"], o["id"].split(":")[1])]
        if any(x in vistos for x in propias):
            continue
        vistos.update(dict.fromkeys(propias, o["t"]))
        # una tienda que además vende dentro de las cadenas no cuenta como otro vendedor
        if (quien in alias) if o.get("tercero") else (o["t"] in alias.values()):
            quien = grupo = "=" + (alias[quien] if o.get("tercero") else o["t"])
        if not grupo:
            sale.append(o)
            continue
        # entre tiendas distintas: mismo producto ya reconocido, mismo título, mismo código de barras o misma referencia
        senas = {(grupo, quien, "t", _llano(o["titulo"]), o["idioma"]), (grupo, quien, "r", o["id"].split(":", 1)[1])}
        senas |= {(grupo, quien, "g", g, o["idioma"]) for g in o.get("gtin") or []}
        if not o["p"].startswith("u-"):
            senas.add((grupo, quien, "p", o["p"], o["idioma"]))
        if any(vistos.get(s, o["t"]) != o["t"] for s in senas):
            continue
        vistos.update({s: o["t"] for s in senas})
        sale.append(o)
    return sorted(sale, key=lambda o: o["id"])


def _llano(x):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKD", str(x)).encode("ascii", "ignore").decode().lower())


def historiales(ofertas, historia, tiendas, moneda, hoy):
    """{producto: {ofertas, mejor}}. Solo tiendas del país y en su moneda: no se mezclan importes distintos."""
    cuentan = {t["id"] for t in tiendas if t.get("ambito", "nacional") != "internacional"}
    vivas = {o["id"]: o for o in ofertas}
    grupos = {}
    for i, h in historia["ofertas"].items():
        if h["t"] in cuentan and h["moneda"] == moneda and h["tramos"]:
            g = grupos.setdefault(h["p"], {"ofertas": {}, "idiomas": {}, "desde": h["tramos"][0][0]})
            g["desde"] = min(g["desde"], h["tramos"][0][0])
            g["idiomas"].setdefault(h["idioma"] or "null", []).append(dict(h, id=i))
            if i in vivas:
                g["ofertas"][i] = publicos(h["tramos"])
    sale = {}
    for p in {o["p"] for o in ofertas}:
        g = grupos.get(p)
        if g:
            mejores, terceros = {}, []
            for k, v in sorted(g["idiomas"].items()):
                # se prefiere lo que vende la propia tienda; si solo hay de terceros, se dice
                propias = [h for h in v if not h.get("tercero")]
                if not any(h["id"] in vivas for h in propias):
                    propias = v
                    if any(h.get("tercero") for h in v):
                        terceros.append(k)
                mejores[k] = mejor(propias, historia["lecturas"], hoy)
            sale[p] = {"formato": FORMATO, "desde": de_dia(g["desde"]), "mejor": {k: v for k, v in mejores.items() if v},
                       "ofertas": g["ofertas"]}
            if terceros := [k for k in terceros if mejores[k]]:
                sale[p]["terceros"] = terceros
    return sale


def revisa(productos, ofertas, tiendas):
    """Última comprobación antes de publicar: nunca sale algo que la app no pueda leer."""
    ids, propias = [p["id"] for p in productos], {t["id"] for t in tiendas}
    if len(ids) != len(set(ids)) or len(ofertas) != len({o["id"] for o in ofertas}):
        raise ValueError("hay identificadores repetidos")
    if any(not ID_SEGURO.match(i) or ".." in i for i in ids):
        raise ValueError("hay un identificador de producto que no sirve como nombre de archivo")
    hay = set(ids)
    for o in ofertas:
        if o["p"] not in hay or o["t"] not in propias or not enlace(o["url"]):
            raise ValueError(f"oferta incoherente: {o['id']}")


def publica(destino, paises, generado, ref=None):
    """`paises`: [{id, nombre, moneda, zona, desde, version, tiendas, productos, ofertas, hist, reglas, lugares}]."""
    destino = Path(destino)
    nuevo = destino.with_name(destino.name + ".nuevo")
    shutil.rmtree(nuevo, ignore_errors=True)
    for p in paises:
        revisa(p["productos"], p["ofertas"], p["tiendas"])
        raiz = nuevo / "v1" / p["id"]
        escribe(raiz / "catalogo.json", {"formato": FORMATO, "pais": p["id"], "version": p["version"], "generado": generado,
                                         "tiendas": p["tiendas"], "productos": p["productos"], "ofertas": p["ofertas"]})
        for k, h in p["hist"].items():
            escribe(raiz / "hist" / f"{k}.json", h)
        escribe(raiz / "reglas.json", p["reglas"])
        escribe(raiz / "lugares.json", p["lugares"])
    for k, r in (ref or {}).items():
        escribe(nuevo / "v1" / "ref" / f"{k}.json", r)
    escribe(nuevo / "v1" / "indice.json", {"formato": FORMATO, "generado": generado, "paises": [
        {k: p[k] for k in ("id", "nombre", "moneda", "zona", "desde", "version")} for p in paises]})
    (nuevo / "index.html").write_text(PORTADA, "utf-8")
    if destino.exists():
        if any(destino.iterdir()) and not (destino / "v1").is_dir():
            raise ValueError(f"{destino} tiene otras cosas: no se toca")
        shutil.rmtree(destino)
    os.replace(nuevo, destino)
