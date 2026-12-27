"""Recolector de precios. Uso: python3 -m recolector [--tienda X] [--salida DIR] [--sin-red]

Códigos de salida: 0 bien; 1 error del programa o de la configuración (no se escribe nada);
2 no se pudo leer ninguna tienda (se anota en estado/ y no se publica nada nuevo).
"""
import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from . import emparejar, maestro, previo, referencia
from .adaptadores import ADAPTADORES, vtex
from .historial import DIAS_OCULTA, DIAS_RETIRO, anota, anota_dia
from .modelo import a_dia, de_dia, dominios, hoy_en, limpio, revisar_tiendas, validar
from .publicar import escribe, historiales, oferta_publica, publica, sin_repetir, tienda_publica
from .red import ErrorRed, Red, RedGrabada

RAIZ = Path(__file__).resolve().parent.parent
MUESTRAS = RAIZ / "pruebas" / "muestras"
PLAZO = 900          # segundos por tienda, si la configuración no dice otra cosa
CAIDA = 0.4          # leer menos de esta parte de lo habitual se considera fallo
SIN_LECTURA = ("enlace", "manual", "red")
DIAS_ACEPTA = 3      # …salvo que se repita en tantos días distintos: entonces la tienda sí se achicó


def lee(archivo, si_falta=None):
    try:
        return json.loads(archivo.read_text("utf-8"))
    except FileNotFoundError:
        if si_falta is None:
            raise
        return si_falta


def lee_tienda(t, hace_red):
    """Lee una tienda sin que nada de lo que pase aquí afecte a las demás."""
    r = {"crudas": [], "leidas": 0, "malas": {}, "error": None, "avisos": [], "completa": True, "segundos": 0.0, "peticiones": 0}
    inicio = time.monotonic()
    red = None
    try:
        red = hace_red(t)
        buenas = {}
        for o in ADAPTADORES[t["adaptador"]](t, red):
            v, motivo = validar(o, t)
            if v:
                buenas.setdefault(v["id"], v)
            else:
                r["malas"][motivo] = r["malas"].get(motivo, 0) + 1
        r["crudas"], r["leidas"] = list(buenas.values()), len(buenas)
    except ErrorRed as e:
        r["error"] = limpio(str(e), 120)
    except Exception as e:  # un formato inesperado de una tienda no debe tumbar la corrida
        r["error"] = f"formato inesperado ({type(e).__name__})"
    if red is not None:
        r.update(avisos=[limpio(a, 160) for a in red.avisos], completa=red.completa, peticiones=red.peticiones)
    r["segundos"] = time.monotonic() - inicio
    return r


def confirma(par, hace_red):
    t, ofertas = par
    red = hace_red(t)
    try:
        return vtex.confirma(ofertas, t, red), [limpio(a, 160) for a in dict.fromkeys(red.avisos)]
    except Exception as e:  # como al leer: una tienda no debe tumbar la corrida
        return {}, [f"no se pudo confirmar el stock ({type(e).__name__})"]


def juzga(r, antes, hoy):
    """¿Sirve la lectura? Devuelve (salud nueva, True/False)."""
    n, motivo, s = r["leidas"], r["error"], {k: v for k, v in antes.items() if k not in ("error", "avisos")}
    if not motivo and not n:
        motivo = "no devolvió ningún producto"
    if not motivo and antes.get("n") and n < antes["n"] * CAIDA:
        baja = antes.get("baja") or []
        baja = baja if str(hoy) in baja else baja + [str(hoy)]
        if len(baja) < DIAS_ACEPTA:
            motivo, s["baja"] = f"solo {n} productos; lo normal son {antes['n']}", baja
    if motivo:
        s.update(estado="caida", error=motivo, fallos=antes.get("fallos", 0) + 1)
        return s, False
    s.pop("baja", None)
    s.update(estado="bien", visto=str(hoy), n=n, fallos=0)
    if r["avisos"]:
        s["avisos"] = r["avisos"]
    return s, True


def junta(guardadas, r, t, hoy):
    """Mezcla una lectura buena con lo que ya se sabía de esa tienda."""
    leidas = {o["id"]: dict(o, visto=str(hoy)) for o in r["crudas"]}
    for i, o in guardadas.items():
        if o["tienda"] == t["id"] and i not in leidas:
            # si la lectura fue completa y no está, la tienda la quitó; si no, simplemente no se vio
            leidas[i] = dict(o, stock="no", antes=None, fuera=True) if r["completa"] else o
    return leidas


def vigente(o, hoy):
    dias = a_dia(hoy) - a_dia(o["visto"])
    return dias <= (DIAS_RETIRO if o.get("fuera") else DIAS_OCULTA)


def corre_pais(pais, datos, config, estado, solo, hace_red, red_maestro, hoy, dice):
    carpeta = config / pais
    ajustes = lee(carpeta / "tiendas.json")
    excluye = [x.lower() for x in ajustes.get("excluye", [])]
    todas = [dict(t, _config=str(carpeta), _hoy=hoy, _excluye=excluye) for t in ajustes["tiendas"] if t.get("activa", True)]
    if males := revisar_tiendas(todas):
        raise SystemExit("Configuración con errores:\n  " + "\n  ".join(males))
    reglas, lugares = lee(carpeta / "reglas.json"), lee(carpeta / "lugares.json")
    salud = lee(estado / "salud.json", {}).get(pais, {})
    tiendas_salud = {t["id"]: salud.get("tiendas", {}).get(t["id"], {}) for t in todas}
    guardadas = lee(estado / pais / "ofertas.json", {"ofertas": {}})["ofertas"]
    historia = lee(estado / pais / "historial.json", {"formato": 1, "lecturas": {}, "ofertas": {}})

    porleer = [t for t in todas if t["adaptador"] not in SIN_LECTURA and (solo is None or t["id"] in solo)]
    if falta := set(solo or ()) - {t["id"] for t in todas}:
        raise SystemExit(f"No hay ninguna tienda activa con el id «{', '.join(sorted(falta))}»")
    with ThreadPoolExecutor(max_workers=16) as grupo:
        lecturas = list(grupo.map(lambda t: lee_tienda(t, hace_red), porleer))

    # lo que ya no se lee sale del catálogo, pero su historial se conserva en historial.json
    propias = {t["id"]: t.get("idsViejos") for t in todas if t["adaptador"] != "enlace"}
    ofertas = {i: o for i, o in guardadas.items() if o["tienda"] in propias
               and not (propias[o["tienda"]] and re.search(propias[o["tienda"]], i))}
    buenas, filas = {}, []
    for t, r in zip(porleer, lecturas):
        s, bien = juzga(r, tiendas_salud[t["id"]], hoy)
        tiendas_salud[t["id"]] = s
        if bien:
            buenas[t["id"]] = r
            ofertas = {i: o for i, o in ofertas.items() if o["tienda"] != t["id"]} | junta(ofertas, r, t, hoy)
        filas.append((t, r, s, bien))
    salud = dict(salud, tiendas=tiendas_salud)
    if porleer and not buenas:
        resumen(filas, {}, dice)
        return {"id": pais, "salud": salud, "publica": None}

    manuales = [o for t in todas if t["adaptador"] in ("manual", "red") for o in lee_tienda(t, lambda t: Red(hosts=set()))["crudas"]]
    ofertas = {i: o for i, o in ofertas.items() if vigente(o, hoy)}
    internas = ("visto", "fuera")
    crudas = [{k: v for k, v in o.items() if k not in internas} for o in [*ofertas.values(), *manuales]]
    m = maestro.cargar(red_maestro, estado)
    productos, resueltas, dudas = emparejar.resolver(crudas, m, config)

    por_id = {**{o["id"]: o for o in manuales}, **ofertas}
    finales, cuantas = [], {}
    for x in resueltas:
        o = por_id[x["id"]]
        finales.append({**o, "p": x["p"], "t": o["tienda"], "idioma": None if o.get("idiomaDudoso") else x.get("idioma"),
                        "cert": x.get("cert", "media"), "visto": o.get("visto") or o.get("publicado") or str(hoy)})
        cuantas[o["tienda"]] = cuantas.get(o["tienda"], 0) + 1
    finales.sort(key=lambda o: o["id"])
    usados = {o["p"] for o in finales}
    productos = sorted((p for p in productos if p["id"] in usados), key=lambda p: p["id"])

    por_confirmar = [(t, [o for o in finales if o["t"] == t["id"] and o["visto"] == str(hoy) and o.get("sim") and o["stock"] != "no"])
                     for t in todas if t.get("simula") and t["id"] in buenas]
    with ThreadPoolExecutor(max_workers=8) as grupo:
        for (t, suyas), (nuevas, avisos) in zip(por_confirmar, grupo.map(lambda x: confirma(x, hace_red), por_confirmar)):
            for o in suyas:
                for destino in (o, ofertas[o["id"]]):
                    destino.update(nuevas.get(o["id"], {}))
            tiendas_salud[t["id"]].setdefault("avisos", []).extend(avisos)
            si, no = (sum(x["stock"] == s for x in nuevas.values()) for s in ("si", "no"))
            dice(f"{t['id']}: {len(nuevas)} de {len(suyas)} confirmadas en el carrito: {si} con stock, {no} sin stock, "
                 f"{sum(x['entrega'] == 'recojo' for x in nuevas.values())} solo con recojo")

    # historial: solo de tiendas bien leídas hoy, y solo de lo que se vio hoy
    dia = a_dia(hoy)
    for i, r in buenas.items():
        if r["completa"]:
            anota_dia(historia["lecturas"].setdefault(i, []), dia)
    for o in finales:
        if o["id"] not in ofertas:
            continue
        h = historia["ofertas"].setdefault(o["id"], {"tramos": []}) if o["t"] in buenas and o["visto"] == str(hoy) \
            else historia["ofertas"].get(o["id"])
        if h is None:
            continue
        if h["tramos"] and h.get("moneda") != o["moneda"]:
            h["tramos"] = []  # la tienda cambió de moneda: los importes viejos no son comparables
        h.update(p=o["p"], t=o["t"], idioma=o["idioma"], moneda=o["moneda"], tercero=o["tercero"])
        if o["t"] in buenas and o["visto"] == str(hoy):
            anota(h["tramos"], dia, o["precio"], o["stock"] != "no")

    marca = f"{hoy:%Y%m%d}"
    previa, _, n = salud.get("version", "").partition("-")
    version = f"{marca}-{int(n) + 1 if previa == marca else 1}"
    desde = min((h["tramos"][0][0] for h in historia["ofertas"].values() if h["tramos"]), default=dia)
    salud["version"] = version
    resumen(filas, cuantas, dice)
    visibles = sin_repetir(finales, todas)
    usados = {o["p"] for o in visibles}
    productos = [p for p in productos if p["id"] in usados]
    dice(f"{pais}: {len(productos)} productos, {len(visibles)} ofertas ({len(finales) - len(visibles)} repetidas entre tiendas), {len(dudas)} dudas, versión {version}")
    hist = historiales(visibles, historia, todas, datos["moneda"], dia)
    antiguos, nota = previo.puntos(config.parent / "historico" / f"{pais}.jsonl", todas, visibles, m, config, datos["moneda"], dia)
    if nota:
        dice(nota)
    return {"id": pais, "salud": salud, "historia": historia, "dudas": dudas, "maestro": m,
            "ofertas": {o["id"]: ofertas[o["id"]] for o in finales if o["id"] in ofertas},
            "publica": {**datos, "id": pais, "desde": de_dia(desde), "version": version, "reglas": reglas, "lugares": lugares,
                        "tiendas": [tienda_publica(t, tiendas_salud, reglas.get("envios", {}), hoy) for t in todas],
                        "productos": productos, "ofertas": [oferta_publica(o) for o in visibles],
                        "hist": previo.une(hist, antiguos, de_dia(desde))}}


def resumen(filas, cuantas, dice):
    dice(f"{'tienda':22} {'estado':7} {'leídas':>7} {'sirven':>7} {'pet.':>5} {'seg.':>6}  notas")
    for t, r, s, bien in filas:
        notas = [s["error"]] if not bien else []
        notas += r["avisos"] + [f"{n} descartadas por {m}" for m, n in sorted(r["malas"].items())]
        dice(f"{t['id'][:22]:22} {'bien' if bien else 'FALLO':7} {r['leidas']:7} {cuantas.get(t['id'], 0):7} "
             f"{r['peticiones']:5} {r['segundos']:6.1f}  {'; '.join(notas)}")


def principal(argumentos=None):
    a = argparse.ArgumentParser(prog="recolector", description="Lee precios de tiendas y genera los archivos de /v1/.")
    a.add_argument("--tienda", metavar="X", help="lee solo esa tienda, o varias separadas por comas")
    a.add_argument("--salida", metavar="DIR", type=Path, help="carpeta de prueba: no toca estado/ ni publico/ del proyecto")
    a.add_argument("--sin-red", action="store_true", help="usa las respuestas grabadas de pruebas/muestras")
    a = a.parse_args(argumentos)
    dice = lambda texto: print(texto, flush=True)

    inicio, config, base = time.monotonic(), RAIZ / "config", a.salida
    if a.sin_red:
        base = base or Path(tempfile.mkdtemp(prefix="recolector-"))
        config = base / "config"
        shutil.rmtree(config, ignore_errors=True)
        shutil.copytree(RAIZ / "config", config)
        shutil.copytree(MUESTRAS / "config", config, dirs_exist_ok=True)
        shutil.copytree(MUESTRAS / "historico", base / "historico", dirs_exist_ok=True)
    base = base or RAIZ
    estado = base / "estado"
    if base != RAIZ and not estado.exists() and not a.sin_red and (RAIZ / "estado").exists():
        shutil.copytree(RAIZ / "estado", estado)
    estado.mkdir(parents=True, exist_ok=True)

    if a.sin_red:
        hace_red, red_maestro = (lambda t: RedGrabada(MUESTRAS, hosts=dominios(t))), RedGrabada(MUESTRAS)
    else:
        hace_red = lambda t: Red(hosts=dominios(t), plazo=t.get("plazoSeg", PLAZO), pausa=t.get("pausaMs", 1000) / 1000)
        red_maestro = Red(plazo=1800)

    ahora = datetime.now(timezone.utc)
    hechos = [corre_pais(i, d, config, estado, a.tienda.split(",") if a.tienda else None, hace_red, red_maestro, hoy_en(d["zona"], ahora), dice)
              for i, d in lee(config / "paises.json").items()]
    listo = all(h["publica"] for h in hechos)
    if listo:  # primero se publica: si algo no cuadra, el estado anterior queda intacto
        m = hechos[-1]["maestro"]
        if m and not a.tienda and not a.sin_red:
            referencia.actualiza(estado, m, red_maestro, dice)
        publica(base / "publico", [h["publica"] for h in hechos], f"{ahora:%Y-%m-%dT%H:%M:%SZ}", referencia.publicas(estado, m) if m else None)
        for h in hechos:
            escribe(estado / h["id"] / "ofertas.json", {"formato": 1, "ofertas": h["ofertas"]}, renglones=True)
            escribe(estado / h["id"] / "historial.json", h["historia"], renglones=True)
        escribe(estado / "dudas.json", {h["id"]: h["dudas"] for h in hechos})
    escribe(estado / "salud.json", {h["id"]: h["salud"] for h in hechos} | {"revisado": f"{ahora:%Y-%m-%dT%H:%M:%SZ}"})
    if destino := os.environ.get("GITHUB_OUTPUT"):
        with open(destino, "a", encoding="utf-8") as f:
            f.write(f"publicar={'si' if listo else 'no'}\n")
    dice(f"{'Publicado en ' + str(base / 'publico') if listo else 'No se leyó ninguna tienda: no se publica nada nuevo'} · {time.monotonic() - inicio:.0f} s")
    return 0 if listo else 2


if __name__ == "__main__":
    sys.exit(principal())
