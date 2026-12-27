"""Catálogo maestro: se actualiza poco a poco y nunca se pierde por un fallo de red."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from recolector import maestro

B, T = maestro.BASE, maestro.TCGDEX


def ficha(i, nombre, **datos):
    return {"productId": i, "name": nombre, "extendedData": [{"name": k, "value": v} for k, v in datos.items()]}


class RedFalsa:
    def __init__(self):
        self.pedidas, self.caidas, self.dia, self.valor = [], set(), "2026-12-26", 149.06
        self.grupos = {3: [self.g(10, "SV: Prismatic Evolutions", "2025-01-17")], 85: [self.g(20, "M2a: MEGA Dream ex", "2025-11-28")]}
        self.fichas = {10: [ficha(1, "Prismatic Evolutions Elite Trainer Box", UPC="196214105133", CardText="<li>9 Pokémon TCG: Prismatic Evolutions booster packs</li>"),
                            ficha(2, "Umbreon ex", Number="161/131", Rarity="Special Illustration Rare"), ficha(5, "Haunter"), ficha(6, "Code Card - Prismatic Evolutions Booster Pack")],
                       20: [ficha(3, "MEGA Dream ex Booster Box")]}

    @staticmethod
    def g(i, n, dia):
        return {"groupId": i, "name": n, "abbreviation": "", "publishedOn": dia + "T00:00:00", "modifiedOn": "2026-01-01T00:00:00"}

    def _pide(self, u):
        self.pedidas.append(u)
        if any(c in u for c in self.caidas):
            raise OSError("sin red")

    def bytes(self, u):
        self._pide(u)
        return (self.dia + "T20:05:26+0000").encode()

    def json(self, u):
        self._pide(u)
        if u.startswith(T):
            return [{"id": "sv08.5", "name": "Prismatic Evolutions" if "/en/" in u else "Evoluciones Prismáticas"}]
        p = u[len(B):].split("/")
        if p[-1] == "groups":
            return {"results": self.grupos[int(p[2])]}
        if p[-1] == "products":
            return {"results": self.fichas[int(p[3])]}
        return {"results": [{"productId": 1, "marketPrice": self.valor, "subTypeName": "Normal"}]}


class Maestro(unittest.TestCase):
    def setUp(self):
        self.estado = Path(tempfile.mkdtemp(prefix="prueba-maestro-"))
        self.addCleanup(shutil.rmtree, self.estado)
        self.red = RedFalsa()

    def carga(self, hoy="2026-12-27", **k):
        return maestro.cargar(self.red, self.estado, hoy=hoy, **k)

    def test_guarda_solo_lo_sellado(self):
        m = self.carga()
        self.assertEqual(m.grupos["10"]["p"], [[1, "Prismatic Evolutions Elite Trainer Box", ["00196214105133"], 9, None]])
        self.assertEqual(m.set_de("10"), ("sv08.5", "Evoluciones Prismáticas"))
        self.assertEqual(m.avisos_carga, [])

    def test_no_repite_descargas(self):
        self.carga()
        self.red.pedidas.clear()
        self.carga()
        self.assertEqual(len(self.red.pedidas), 3)  # la fecha y las dos listas de grupos

    def test_relee_el_grupo_que_cambia(self):
        self.carga()
        self.red.grupos[3][0]["modifiedOn"] = "2026-12-20T00:00:00"
        self.red.fichas[10].append(ficha(4, "Prismatic Evolutions Booster Bundle"))
        self.assertEqual(len(self.carga().grupos["10"]["p"]), 2)

    def test_sin_red_vale_la_copia(self):
        antes = self.carga().grupos
        self.red.caidas = {"http"}
        m = self.carga(hoy="2027-02-01")
        self.assertEqual(m.grupos, antes)
        self.assertTrue(m.avisos_carga)
        self.assertEqual(maestro.cargar(None, self.estado).grupos, antes)

    def test_si_falla_el_nombre_en_espanol_se_conserva(self):
        self.carga()
        self.red.caidas = {T}
        m = self.carga(hoy="2027-02-01")
        self.assertEqual(m.set_de("10")[1], "Evoluciones Prismáticas")
        self.assertIn("nombres en español: OSError", m.avisos_carga)

    def test_archivo_roto_no_detiene(self):
        (self.estado / "maestro.json").write_text("{roto", "utf-8")
        self.assertEqual(maestro.cargar(None, self.estado).grupos, {})
        self.assertEqual(len(self.carga().grupos), 2)

    def test_tope_de_grupos_por_corrida(self):
        self.assertEqual(list(self.carga(tope=1).grupos), ["20"])  # primero lo más nuevo
        self.assertEqual(len(self.carga(tope=1).grupos), 2)

    def test_precio_una_vez_al_dia_y_con_copia(self):
        m = self.carga()
        self.assertEqual(m.precio("10", 1), (149.06, "2026-12-26"))
        n = len(self.red.pedidas)
        m.precio("10", 1)
        m.guardar()
        self.carga().precio("10", 1)
        self.assertEqual(sum(u.endswith("/prices") for u in self.red.pedidas), 1)
        self.assertGreater(len(self.red.pedidas), n)
        self.red.dia, self.red.caidas = "2026-12-27", {"/prices"}
        self.assertEqual(self.carga().precio("10", 1), (149.06, "2026-12-26"))  # sigue diciendo de qué día es
        self.assertEqual(self.carga().precio("10", 999), (None, None))

    def test_guardar_no_deja_restos(self):
        self.carga().guardar()
        json.loads((self.estado / "maestro.json").read_text("utf-8"))
        self.assertEqual([f.name for f in self.estado.iterdir()], ["maestro.json"])


if __name__ == "__main__":
    unittest.main()
