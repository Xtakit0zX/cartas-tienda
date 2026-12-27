"""Emparejador simulado: cada oferta es su propio producto. Aísla estas pruebas de las reglas de emparejado."""
import json
import tempfile
from datetime import date
from pathlib import Path
from unittest import mock

from recolector import __main__ as programa
from recolector.modelo import oferta, validar
from recolector.red import ErrorRed, Red


def resolver(crudas, maestro, config):
    productos = [{"id": "u-" + c["id"].replace(":", "-"), "nombre": c["titulo"], "tipo": "otro", "suelto": True} for c in crudas]
    return productos, [{"id": c["id"], "p": p["id"], "idioma": c["idioma"], "cert": "media"} for c, p in zip(crudas, productos)], []


class Mundo:
    """Un país con tiendas de mentira cuya respuesta se cambia entre corridas."""

    def __init__(self, tiendas):
        self.base = Path(tempfile.mkdtemp(prefix="prueba-recolector-"))
        self.config, self.estado, self.vende, self.incompletas = self.base / "config", self.base / "estado", {}, set()
        (self.config / "pe").mkdir(parents=True)
        self.estado.mkdir()
        self.tiendas = [{"nombre": i, "adaptador": "shopify", "url": f"https://{i}.example", **k} for i, k in tiendas.items() for k in [dict(k, id=i)]]
        self._pon("tiendas.json", {"tiendas": self.tiendas})
        self._pon("reglas.json", {"formato": 1, "envios": {}})
        self._pon("lugares.json", {"formato": 1, "departamentos": []})
        self._pon("ofertas-manuales.json", {"ofertas": []})

    def _pon(self, n, o):
        (self.config / "pe" / n).write_text(json.dumps(o), "utf-8")

    def leer(self, tienda, red):
        v = self.vende.get(tienda["id"], {})
        if isinstance(v, Exception):
            raise v
        if tienda["id"] in self.incompletas:
            red.avisa("a medias", incompleta=True)
        return [oferta(tienda, k, 1, f"Producto {k}", f"/p/{k}", x[0] if isinstance(x, tuple) else x,
                       stock=x[1] if isinstance(x, tuple) else "si") for k, x in v.items()]

    def corre(self, dia, solo=None):
        with mock.patch.dict(programa.ADAPTADORES, shopify=self.leer), \
                mock.patch.object(programa.emparejar, "resolver", resolver), \
                mock.patch.object(programa.maestro, "cargar", lambda red, estado: None):
            h = programa.corre_pais("pe", {"nombre": "Perú", "moneda": "PEN", "zona": "America/Lima"}, self.config, self.estado,
                                    solo, lambda t: Red(hosts=set()), None, date.fromisoformat(dia), lambda t: None)
        if h["publica"]:
            programa.escribe(self.estado / "pe" / "ofertas.json", {"formato": 1, "ofertas": h["ofertas"]}, renglones=True)
            programa.escribe(self.estado / "pe" / "historial.json", h["historia"], renglones=True)
        programa.escribe(self.estado / "salud.json", {"pe": h["salud"]})
        return h


__all__ = ["ErrorRed", "Mundo", "programa", "resolver", "validar"]
