"""Ofertas revisadas a mano, de config/<país>/ofertas-manuales.json. Tienen fecha y caducan solas; no hacen historial."""
import json
import re
from datetime import date, timedelta
from pathlib import Path

from ..modelo import CANALES, centimos, hoy_en, oferta

DIAS = 14


def leer(tienda, red):
    archivo = Path(tienda["_config"]) / "ofertas-manuales.json"
    hoy, sale = tienda.get("_hoy") or hoy_en(), []
    for m in json.loads(archivo.read_text("utf-8")).get("ofertas", []):
        if m.get("tienda") != tienda["id"]:
            continue
        try:
            publicado = date.fromisoformat(m["publicado"])
            caduca = min(date.fromisoformat(m["caduca"]) if m.get("caduca") else publicado + timedelta(DIAS), publicado + timedelta(DIAS))
        except (KeyError, TypeError, ValueError):
            red.avisa("una oferta manual no tiene fecha válida")
            continue
        if not publicado <= hoy <= caduca:
            continue
        moneda, chat = m.get("moneda", "PEN"), str(m.get("chat") or "")
        canal = m.get("canal") if m.get("canal") in ("web", *CANALES) else tienda.get("canal", "web")
        sale.append(oferta(tienda, m.get("id"), 1, m.get("titulo"), m.get("url"), centimos(m.get("precio"), moneda), moneda=moneda,
                           stock=m.get("stock"), gtin=m.get("gtin") or [], img=m.get("img"), idioma=m.get("idioma"),
                           vendedor=m.get("vendedor") or tienda["nombre"], origen="web" if canal == "web" else "red",
                           canal=canal, publicado=str(publicado), caduca=str(caduca),
                           chat=chat if re.fullmatch(r"https://wa\.me/\d{8,15}", chat) else None))
    return sale
