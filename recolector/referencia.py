"""Precio de mercado en Estados Unidos (USD) de cada producto sellado del maestro, día por día.

Fuente: TCGplayer, leído por TCGCSV. Solo hay puntos de días que existen en su archivo: nada se rellena ni se estima.
- `estado/ref/base.json.xz`: carga inicial. Un punto por semana del 2024-02-08 al 2024-09-05, un hueco hasta el
  2025-12-25, uno cada 4 días hasta el 2026-11-25 y diario después (este último mes, con redondeo menor de 0,03 %).
- `estado/ref/AAAA-MM-DD.json`: un archivo por cada día nuevo.
Sus normas piden no usar los archivos históricos para el día a día: aquí se piden solo los precios por grupo, una vez
por cada actualización suya.
"""
import json
import lzma
import re
from datetime import date

from .maestro import BASE
from .modelo import a_dia

FALLOS_SEGUIDOS = 3
IDIOMA = {3: "en", 85: "ja"}


def precios(resultados, ids):
    """{producto: centavos}. Si hay varias versiones, la «Normal», que es la de los productos sellados."""
    sale = {}
    for x in resultados:
        i, v = x.get("productId"), x.get("marketPrice")
        if i in ids and isinstance(v, (int, float)) and v > 0 and (i not in sale or x.get("subTypeName") == "Normal"):
            sale[i] = round(v * 100)
    return sale


def guarda_base(estado, por_dia):
    """`por_dia`: {"AAAA-MM-DD": {producto: centavos}}. Se guardan diferencias: ocupa mucho menos."""
    dias, p = sorted(por_dia), {}
    for i in sorted({i for v in por_dia.values() for i in v}):
        antes, fila = 0, []
        for d in dias:
            v = por_dia[d].get(i)
            fila.append(None if v is None else v - antes)
            antes = antes if v is None else v
        p[str(i)] = fila
    f = estado / "ref" / "base.json.xz"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(lzma.compress(json.dumps({"formato": 1, "dias": dias, "p": p}, separators=(",", ":")).encode(), preset=9 | lzma.PRESET_EXTREME))
    return f


def _base(estado):
    f = estado / "ref" / "base.json.xz"
    return json.loads(lzma.decompress(f.read_bytes())) if f.exists() else {"dias": [], "p": {}}


def _sueltos(estado):
    return sorted(f for f in (estado / "ref").glob("20*.json") if re.fullmatch(r"\d{4}-\d\d-\d\d", f.stem))


def tramos(estado):
    """{producto: [[primer día, último día, centavos], …]}; un día sin dato es un hueco."""
    b, sale = _base(estado), {}
    puntos = {i: {} for i in b["p"]}
    dias = [a_dia(date.fromisoformat(d)) for d in b["dias"]]
    for i, fila in b["p"].items():
        v = 0
        for d, x in zip(dias, fila):
            if x is not None:
                v += x
                puntos[i][d] = v
    for f in _sueltos(estado):
        d = a_dia(date.fromisoformat(f.stem))
        for i, v in json.loads(f.read_text("utf-8"))["usd"].items():
            puntos.setdefault(i, {})[d] = v
    for i, x in puntos.items():
        t = []
        for d in sorted(x):
            if t and t[-1][1] == d - 1 and t[-1][2] == x[d]:
                t[-1][1] = d
            else:
                t.append([d, d, x[d]])
        if t:
            sale[i] = t
    return sale


def actualiza(estado, maestro, red, dice=print):
    """Agrega el día que publica TCGCSV, si es nuevo. Lo que falle queda en `faltan` y se pide en la siguiente corrida."""
    dia = maestro.dia
    if not dia or any(a.startswith("fecha de tcgcsv") for a in maestro.avisos_carga):
        return
    if dia in _base(estado)["dias"]:
        return
    f = estado / "ref" / f"{dia}.json"
    d = json.loads(f.read_text("utf-8")) if f.exists() else {"faltan": sorted(g for g, x in maestro.grupos.items() if x["p"]), "usd": {}}
    if not d["faltan"]:
        return
    if not f.exists() and _sueltos(estado) and _sueltos(estado)[-1].stem > dia:
        return  # la fuente dio una fecha más vieja: no se reescribe el pasado
    faltan, seguidos = [], 0
    for g in d["faltan"]:
        x = maestro.grupos.get(g)
        if not x:
            continue
        ya = maestro.precios_.get(g) or {}
        if ya.get("dia") == dia:  # el emparejador ya lo pidió hoy
            d["usd"].update({i: round(v * 100) for i, v in ya["usd"].items()})
            continue
        if seguidos >= FALLOS_SEGUIDOS:
            faltan.append(g)
            continue
        try:
            r = red.json(f"{BASE}/tcgplayer/{x['cat']}/{g}/prices")["results"]
            d["usd"].update({str(i): v for i, v in precios(r, {p[0] for p in x["p"]}).items()})
            seguidos = 0
        except Exception:  # una fuente ajena no debe tumbar la corrida
            faltan.append(g)
            seguidos += 1
    if d["usd"]:
        d["faltan"] = faltan
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(d, separators=(",", ":"), sort_keys=True) + "\n", "utf-8")
    dice(f"referencia en USD: {len(d['usd'])} productos del {dia}" + (f"; faltan {len(faltan)} grupos" if faltan else ""))


def publicas(estado, maestro):
    """{"tp<ID>": contenido de v1/ref/tp<ID>.json}."""
    idioma = {str(p[0]): IDIOMA[g["cat"]] for g in maestro.grupos.values() for p in g["p"]}
    return {f"tp{i}": {"formato": 1, "idioma": idioma[i], "moneda": "USD", "fuente": "TCGplayer (TCGCSV)", "tramos": t}
            for i, t in tramos(estado).items() if i in idioma}
