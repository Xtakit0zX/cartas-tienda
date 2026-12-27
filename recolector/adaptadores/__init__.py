"""Un adaptador es una función leer(tienda, red) -> [OfertaCruda]. Para añadir uno: módulo nuevo y una línea aquí."""
from . import enlace, jsonld, magento, manual, nextdata, propia, shopify, vtex, woo

ADAPTADORES = {"shopify": shopify.leer, "woo": woo.leer, "vtex": vtex.leer, "jsonld": jsonld.leer,
               "nextdata": nextdata.leer, "magento": magento.leer, "propia": propia.leer, "enlace": enlace.leer, "manual": manual.leer,
               "red": manual.leer}
