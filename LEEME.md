# Índice de precios de cartas selladas

Lee una o dos veces al día los precios públicos de productos sellados de cartas Pokémon en tiendas que
atienden en Perú, guarda un precio por día y publica el resultado como archivos JSON en GitHub Pages.

**Solo publica datos comparativos, siempre con enlace a la tienda.** No vende nada, no cobra, no lleva
publicidad ni enlaces de afiliado, y no guarda datos de personas. El precio que vale es el que muestre la tienda.

Está hecho con Python 3 y su biblioteca estándar: no hay que instalar nada.

## Qué hace en cada corrida

1. Lee cada tienda por separado. Si una falla, las demás siguen.
2. Reconoce qué producto es cada oferta. Si no está seguro, la deja suelta en vez de unirla mal.
3. Anota el precio del día. Un día sin lectura queda como hueco: nunca se inventa un precio.
4. Publica `publico/` en Pages y guarda la memoria en `estado/`.

Una lectura se descarta, y se conserva lo anterior con su fecha, si la tienda da error, si no devuelve
productos o si trae menos del 40 % de lo habitual. Si esa bajada se repite tres días distintos, se acepta: la
tienda de verdad tiene menos cosas. Sin lectura, una oferta se oculta a los 21 días. Si la tienda se leyó bien
y el producto ya no está, figura como agotado y se retira a los 30 días.

## Trato a las tiendas

En `estado/` está la memoria: no la borres, porque ahí vive el historial. `estado/maestro.json` es la lista de
productos conocidos y también se sube al repositorio.

Se identifica como `card-index/0.1`, hace como máximo una petición por segundo a cada sitio, respeta
`robots.txt` y la pausa que pida, y no intenta saltarse bloqueos ni comprobaciones. Si una tienda no permite la
lectura, se publica solo su enlace. **¿Es tu tienda y prefieres no aparecer?** Abre una incidencia en este
repositorio y se retira.

## Añadir una tienda

Agrega un renglón en `config/pe/tiendas.json`:

```json
{"id": "mitienda", "nombre": "Mi Tienda", "adaptador": "woo", "url": "https://mitienda.pe", "secciones": ["26"],
 "ambito": "nacional", "pais": "pe", "lugar": "1501", "moneda": "PEN", "envio": null, "busca": "https://mitienda.pe/?s={q}"}
```

| `adaptador` | Para | Necesita |
|---|---|---|
| `shopify` | Tiendas Shopify | `secciones` (nombre de la colección), opcional |
| `woo` | WooCommerce | `secciones` (número de categoría) o `busquedas` |
| `vtex` | VTEX | `busquedas` o `secciones` |
| `jsonld` | Webs que describen sus productos con schema.org | `listas` o `mapas`, y `filtro` |
| `magento` | Magento | `listas`, o `mapas` y `filtro` |
| `nextdata` | Falabella, Tottus, Ripley | `formato` y `listas` |
| `propia` | Programas propios | `formato` (una función en `adaptadores/propia.py`) |
| `enlace` | No se puede o no se debe leer | `busca`, opcional |
| `red` | Vende solo por redes | `ciudad` y `perfiles` |
| `manual` | Precios revisados a mano | entradas en `ofertas-manuales.json` |

Otros ajustes: `pausaMs`, `maxPaginas`, `maxFichas`, `plazoSeg`, `sinAntes` (su precio anterior no es de fiar),
`stockFiable: false`, `simula` (VTEX: confirma stock y entrega en el simulador del carrito, si robots.txt lo permite),
`aPedido: true` (importa cuando se le compra: lo disponible sale como preventa),
`vendeComo` (nombres con que la tienda vende dentro de las cadenas, para no contarla dos veces), `repaso`, `omite` (productos que no se publican), `idsViejos` (ofertas con un id que ya no se usa: salen del catálogo, no del historial),
`categorias` (para tiendas que solo venden Pokémon y no lo dicen en el título), `sinImpuesto: 0.18` (publica el precio sin IGV), `propios` (nombres con que vende la propia
tienda; el resto son terceros), `grupo` (cadenas que se revenden entre sí) y `activa: false` (apagarla).
`lugar` es el ubigeo. `envio` es la clave de su tarifa en `config/pe/reglas.json`, o `null`. Cuidado al cambiar un `id`: su historial empieza de cero.

Pruébala sin tocar los datos reales y mira el resumen del final:

```sh
python3 -m recolector --tienda mitienda --salida /tmp/prueba
```

Otras órdenes: `python3 -m recolector` (corrida normal), `python3 -m recolector --sin-red` (con respuestas
inventadas, sin internet) y `python3 -m unittest` (pruebas).

Las ofertas revisadas a mano llevan `id`, `tienda`, `titulo`, `url`, `precio`, `publicado` (fecha) y, si quieres,
`caduca`, `idioma`, `stock`, `canal` y `chat`. Caducan solas a los 14 días y no entran en el historial.

## Ponerlo en marcha

1. Sube esta carpeta a un repositorio público, en la rama principal.
2. En **Settings → Pages**, elige **GitHub Actions** como origen.
3. En **Actions**, abre «Precios del día» y pulsa **Run workflow**.

Después corre solo, a las 4:17 y a las 16:17 de Lima. GitHub puede retrasarlo.

## Si se detiene

- **Actions muestra «This scheduled workflow is disabled»:** pulsa **Enable workflow**. GitHub apaga las tareas
  programadas de un repositorio público cuando pasa 60 días sin actividad. El guardado diario de datos es actividad
  normal del proyecto, y además cada corrida pide a GitHub que mantenga el flujo activo. La documentación no detalla
  qué cuenta como actividad, así que conviene mirar de vez en cuando.
- **Una corrida sale en rojo:** ábrela y lee el resumen. «No se leyó ninguna tienda» suele ser un corte de red: la
  siguiente lo arregla y lo publicado sigue igual.
- **Una tienda falla siempre:** en `estado/salud.json` está el motivo. Si cambió su web, corrige su renglón. Si
  bloquea la lectura, ponle `"adaptador": "enlace"`.
- **Un producto quedó mal unido:** corrígelo en `config/emparejar.json`. `estado/dudas.json` explica cada caso dudoso.

La aplicación sigue mostrando los últimos datos, con su fecha, aunque esto se detenga.

## Agradecimientos

- [TCGCSV](https://tcgcsv.com): la lista de productos con la que se reconoce cada oferta.
- [TCGdex](https://tcgdex.dev): los nombres de las expansiones en español.

Pokémon es marca de sus dueños. Este proyecto no tiene relación con ellos ni con las tiendas.

## Precios de antes

- `estado/ref/`: precio de mercado en Estados Unidos (USD) de cada producto, en inglés y en japonés. `base.json.xz` es la
  carga inicial, desde febrero de 2024 y con un hueco entre septiembre de 2024 y diciembre de 2025; después hay un archivo por día. Se publica en `v1/ref/`.
- `historico/pe.jsonl`: precios que tiendas peruanas mostraban antes, sacados de copias públicas (Internet Archive y Common
  Crawl). Se publican aparte, como `previo`, con su fecha, tienda y fuente. Si el archivo no existe, no pasa nada.

Son solo datos encontrados: los días sin dato quedan vacíos.

## Límites

GitHub Pages admite 1 GB por sitio y 100 GB de tráfico al mes, y no permite usarlo para un negocio en línea.
Por eso esto debe seguir siendo un índice sin ventas.
