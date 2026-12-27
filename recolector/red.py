"""Descargas educadas: robots.txt, una petición por segundo como máximo, reintentos y límites.

No intenta esquivar bloqueos: ante un 401, un 403 o una página de comprobación, la lectura termina.
"""
import gzip
import json
import re
import threading
import time
import urllib.error
import urllib.request
import zlib
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from urllib.parse import quote, unquote, urljoin, urlsplit

from .modelo import anfitrion, es_del_dominio

AGENTE = "card-index/0.1"
PAUSA_MINIMA = 1.0
MAX_BYTES = 24 * 1024 * 1024


# Única excepción a robots.txt, porque el propio archivo de api.tcgdex.net la concede: «Please note that this is
# for Crawlers only. You can logically use robots to use the API». Solo vale para su API.
PARA_PROGRAMAS = "https://api.tcgdex.net/v2/"


class ErrorRed(Exception):
    """No se pudo leer una dirección."""


class Bloqueada(ErrorRed):
    """El sitio no permite la lectura (robots.txt, 401, 403, captcha)."""


class NoExiste(ErrorRed):
    """404 o 410."""


class SinPlazo(ErrorRed):
    """Se acabó el tiempo reservado para esta tienda."""


class _Espera(ErrorRed):
    def __init__(self, texto, segundos):
        super().__init__(texto)
        self.segundos = segundos


class Robots:
    """robots.txt según RFC 9309: gana la regla más larga; admite * y $."""

    def __init__(self, texto=""):
        self.reglas, self.espera, self.mapas = [], 0.0, []
        grupos, agentes, abierto = [], [], False
        for linea in texto[:512 * 1024].splitlines():
            k, sep, v = linea.split("#", 1)[0].partition(":")
            k, v = k.strip().lower(), v.strip()
            if not sep:
                continue
            if k == "sitemap":
                self.mapas.append(v)
            elif k == "user-agent":
                if not abierto:
                    agentes = []
                    grupos.append((agentes, []))
                abierto = True
                agentes.append(v.lower())
            elif grupos:
                abierto = False
                grupos[-1][1].append((k, v))
        propio = AGENTE.split("/")[0]
        elegidos = [r for a, r in grupos if any(x.split("/")[0] == propio for x in a)] \
            or [r for a, r in grupos if "*" in a]
        for k, v in (x for r in elegidos for x in r):
            if k in ("allow", "disallow") and v:
                self.reglas.append((len(v), k == "allow", self._patron(v)))
            elif k == "crawl-delay":
                try:
                    self.espera = max(self.espera, float(v))
                except ValueError:
                    pass

    @staticmethod
    def _patron(v):
        fin = v.endswith("$")
        cuerpo = ".*".join(re.escape(unquote(p)) for p in re.split(r"\*+", v[:-1] if fin else v))
        return re.compile(cuerpo + (r"\Z" if fin else ""), re.S)

    def permite(self, url):
        p = urlsplit(url)
        ruta = unquote((p.path or "/") + ("?" + p.query if p.query else ""))
        return max(((n, si) for n, si, r in self.reglas if r.match(ruta)), default=(0, True))[1]


class _SinSaltos(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_turnos, _candado = {}, threading.Lock()


class Red:
    """`hosts`: dominios a los que puede ir (None = cualquiera https). `plazo`: segundos en total."""

    def __init__(self, hosts=None, plazo=None, pausa=PAUSA_MINIMA, reintentos=2, max_bytes=MAX_BYTES):
        self.hosts, self.pausa, self.reintentos, self.max_bytes = hosts, max(PAUSA_MINIMA, pausa), reintentos, max_bytes
        self.fin = time.monotonic() + plazo if plazo else None
        self.robots, self.peticiones, self.avisos, self.completa, self.galletas = {}, 0, [], True, {}
        self._abre = urllib.request.build_opener(_SinSaltos()).open

    # --- lo que usan los adaptadores y el maestro ---
    def bytes(self, url, cabeceras=None, cuerpo=None):
        for _ in range(6):
            self._comprueba(url)
            r = Robots() if url.startswith(PARA_PROGRAMAS) else self._robots(url)
            if not r.permite(url):
                raise Bloqueada("robots.txt no lo permite")
            trozo, salto = self._intenta(url, cabeceras, r.espera, *([] if cuerpo is None else [cuerpo]))
            if not salto:
                return trozo
            if cuerpo is not None:
                raise ErrorRed("redirección inesperada")
            url = urljoin(url, salto)
        raise ErrorRed("demasiadas redirecciones")

    def texto(self, url, cabeceras=None):
        return self.bytes(url, cabeceras).decode("utf-8", "replace")

    def consulta(self, url, datos):
        """Pregunta con cuerpo JSON (POST). Solo para consultas que no crean ni cambian nada en la tienda."""
        return self.json(url, {"Content-Type": "application/json"}, json.dumps(datos, sort_keys=True).encode())

    def json(self, url, cabeceras=None, cuerpo=None):
        b = self.bytes(url, {"Accept": "application/json", **(cabeceras or {})}, cuerpo)
        try:
            return json.loads(b)
        except (ValueError, RecursionError):
            if b.lstrip()[:1] == b"<":
                raise Bloqueada("respondió una página en vez de datos") from None
            raise ErrorRed("respuesta que no es JSON") from None

    def avisa(self, texto, incompleta=False):
        """Anota algo que no impide usar la lectura; `incompleta` = pueden faltar productos."""
        if len(self.avisos) < 20:
            self.avisos.append(texto)
        if incompleta:
            self.completa = False

    def mapas(self, url):
        """Mapas del sitio que declara robots.txt."""
        return self._robots(url).mapas

    # --- interior ---
    def _comprueba(self, url):
        p = urlsplit(url)
        if p.scheme != "https" or p.username or p.port not in (None, 443):
            raise ErrorRed("dirección no permitida")
        if self.hosts is not None and not es_del_dominio(anfitrion(url), self.hosts):
            raise ErrorRed("la dirección sale del dominio de la tienda")

    def _robots(self, url):
        raiz = f"https://{urlsplit(url).netloc}"
        if raiz not in self.robots:
            destino, r = raiz + "/robots.txt", Robots()
            for _ in range(5):
                self._comprueba(destino)
                try:
                    cuerpo, salto = self._intenta(destino, None, 0)
                except NoExiste:
                    break
                if not salto:
                    texto = cuerpo.decode("utf-8", "replace")
                    r = Robots("" if texto.lstrip()[:1] == "<" else texto)
                    break
                destino = urljoin(destino, salto)
            self.robots[raiz] = r
        return self.robots[raiz]

    def _turno(self, host, espera):
        with _candado:
            t = _turnos.setdefault(host, [threading.Lock(), -1e9])
        with t[0]:
            falta = max(0.0, t[1] + max(self.pausa, min(espera, 30.0)) - time.monotonic())
            self._queda(falta)
            time.sleep(falta)
            t[1] = time.monotonic()

    def _queda(self, segundos=0.0):
        if self.fin is not None and time.monotonic() + segundos >= self.fin:
            raise SinPlazo("se agotó el tiempo de la tienda")

    def _intenta(self, url, cabeceras, espera, datos=None):
        error = None
        for vez in range(self.reintentos + 1):
            self._turno(anfitrion(url), espera)
            self.peticiones += 1
            pausa = None
            try:
                return self._una(url, cabeceras, datos)
            except (Bloqueada, NoExiste, SinPlazo):
                raise
            except _Espera as e:
                error, pausa = ErrorRed(str(e)), e.segundos
            except ErrorRed as e:
                error = e
            except (OSError, HTTPException, EOFError, zlib.error) as e:
                error = ErrorRed(f"sin respuesta ({type(getattr(e, 'reason', None) or e).__name__})")
            if vez < self.reintentos:
                pausa = min(60, pausa if pausa is not None else 3 * 3 ** vez)
                self._queda(pausa)
                time.sleep(pausa)
        raise error

    def _una(self, url, cabeceras, datos=None):
        """(contenido, None) o (b"", destino de la redirección)."""
        c = {"User-Agent": AGENTE, "Accept": "*/*", "Accept-Encoding": "gzip",
             "Accept-Language": "es-PE,es;q=0.9,en;q=0.5", **(cabeceras or {})}
        limite = 30.0 if self.fin is None else max(1.0, min(30.0, self.fin - time.monotonic()))
        peticion = urllib.request.Request(quote(url, safe="%/:=&?~#+!$,;'@()*[]"), data=datos, headers=c)
        try:
            with self._abre(peticion, timeout=limite) as r:
                for g in r.headers.get_all("Set-Cookie") or []:  # solo se miran; nunca se devuelven
                    k, _, v = g.split(";", 1)[0].partition("=")
                    self.galletas[k.strip()] = v.strip()
                partes, n = [], 0
                while trozo := r.read(65536):
                    n += len(trozo)
                    if n > self.max_bytes:
                        raise Bloqueada("respuesta demasiado grande")
                    self._queda()
                    partes.append(trozo)
        except urllib.error.HTTPError as e:
            with e:
                if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
                    return b"", e.headers["Location"]
                if e.code in (404, 410):
                    raise NoExiste(f"HTTP {e.code}") from None
                if e.code in (408, 425, 429) or e.code >= 500:
                    raise _Espera(f"HTTP {e.code}", _segundos(e.headers.get("Retry-After"))) from None
                raise Bloqueada(f"HTTP {e.code}") from None
        return self._descomprime(b"".join(partes)), None

    def _descomprime(self, b):
        if b[:2] != b"\x1f\x8b":
            return b
        d = zlib.decompressobj(31)
        sale = d.decompress(b, self.max_bytes + 1)
        if len(sale) > self.max_bytes:
            raise Bloqueada("respuesta demasiado grande")
        if not d.eof:
            raise ErrorRed("respuesta cortada")
        return sale


def _segundos(v):
    if not v:
        return None
    try:
        return max(0, int(v))
    except ValueError:
        try:
            return max(0, parsedate_to_datetime(v).timestamp() - time.time())
        except (TypeError, ValueError):
            return None


class RedGrabada(Red):
    """Responde con archivos guardados; nunca sale a internet. `indice.json`: {dirección: archivo o código HTTP}."""

    def __init__(self, carpeta, hosts=None):
        super().__init__(hosts=hosts)
        self.carpeta = carpeta
        self.indice = json.loads((carpeta / "indice.json").read_text("utf-8"))

    def _robots(self, url):
        return Robots()

    def _intenta(self, url, cabeceras, espera, datos=None):
        self.peticiones += 1
        a = self.indice.get(url if datos is None else f"{url} {datos.decode()}")
        if a is None:
            raise NoExiste("sin muestra grabada")
        if isinstance(a, int):
            raise (Bloqueada if a in (401, 403) else ErrorRed)(f"HTTP {a}")
        return self._descomprime((self.carpeta / a).read_bytes()), None
