"""Historial de precios por oferta. Un tramo es [primer día, último día, precio, disponible].

Reglas que evitan inventar historia:
- solo escribe quien leyó bien la tienda ese día; un día sin lectura es un hueco;
- un tramo se alarga solo con el día siguiente, el mismo precio y la misma disponibilidad;
- la segunda corrida del día corrige a la primera;
- el «mejor precio» de un día no existe si falta la tienda que podría tener el mínimo.
"""
DIAS_VIGENTE = 3    # sin lectura, más allá de esto una oferta deja de contar para el mejor precio
DIAS_OCULTA = 21    # sin lectura, se deja de mostrar
DIAS_RETIRO = 30    # desaparecida de la tienda, se retira


def anota(tramos, dia, precio, disponible=True):
    d = 1 if disponible else 0
    if tramos and tramos[-1][1] > dia:
        return tramos  # reloj hacia atrás: no se toca lo ya escrito
    if tramos and tramos[-1][1] == dia:
        if tramos[-1][2:] == [precio, d]:
            return tramos
        if tramos[-1][0] == dia:
            tramos.pop()
        else:
            tramos[-1][1] = dia - 1
    if tramos and tramos[-1][1] == dia - 1 and tramos[-1][2:] == [precio, d]:
        tramos[-1][1] = dia
    else:
        tramos.append([dia, dia, precio, d])
    return tramos


def anota_dia(rangos, dia):
    """Días con lectura completa de una tienda: [[primero, último], …]."""
    if rangos and rangos[-1][1] >= dia:
        return rangos
    if rangos and rangos[-1][1] == dia - 1:
        rangos[-1][1] = dia
    else:
        rangos.append([dia, dia])
    return rangos


def publicos(tramos):
    """Tramos sin la columna interna; une los que solo cambiaban de disponibilidad."""
    sale = []
    for a, b, precio, *_ in tramos:
        if sale and sale[-1][1] == a - 1 and sale[-1][2] == precio:
            sale[-1][1] = b
        else:
            sale.append([a, b, precio])
    return sale


def mejor(ofertas, lecturas, hoy):
    """[{t, tramos}] de un mismo producto e idioma -> tramos del precio más bajo disponible."""
    porque = []
    for o in ofertas:
        dias = {d: (precio, disp) for a, b, precio, disp in o["tramos"] for d in range(a, b + 1)}
        leidos = {d for a, b in lecturas.get(o["t"], []) for d in range(a, b + 1)}
        porque.append((dias, leidos))
    if not porque or not any(d for d, _ in porque):
        return []
    sale = []
    for d in range(min(min(x) for x, _ in porque if x), hoy + 1):
        sabidos, dudoso = [], []
        for dias, leidos in porque:
            if d in dias:
                if dias[d][1]:
                    sabidos.append(dias[d][0])
                continue
            # sin lectura: ¿seguiría en venta? Solo si nadie comprobó lo contrario desde la última vez
            for k in range(d - 1, d - DIAS_VIGENTE - 1, -1):
                if k + 1 in leidos:
                    break
                if k in dias:
                    if dias[k][1]:
                        dudoso.append(dias[k][0])
                    break
        if not sabidos or (dudoso and min(dudoso) <= min(sabidos)):
            continue
        anota(sale, d, min(sabidos))
    return publicos(sale)
