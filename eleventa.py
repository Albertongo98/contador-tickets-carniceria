"""Lector de eleventa (Firebird). SOLO LECTURA, incremental por ID (CLAUDE.md regla 1 y 4)."""
import os
import re
import time
from datetime import datetime

import fdb

ARTICULOS = """
SELECT a.ID, a.TICKET_ID, TRIM(a.PRODUCTO_CODIGO), a.PRODUCTO_NOMBRE, a.CANTIDAD, a.TOTAL_ARTICULO,
       a.AGREGADO_EN, a.FUE_DEVUELTO, t.FOLIO, t.CAJA_ID, t.CAJERO_ID,
       COALESCE(t.PAGADO_EN, t.VENDIDO_EN), t.FORMA_PAGO, t.ESTA_CANCELADO
FROM VENTATICKETS_ARTICULOS a JOIN VENTATICKETS t ON t.ID = a.TICKET_ID
WHERE a.ID > ? ORDER BY a.ID"""
CAMPOS = ("id", "ticket_id", "codigo", "nombre", "cantidad", "importe", "agregado", "devuelto",
          "folio", "caja", "cajero", "cobrado", "forma_pago", "cancelado")


def conectar(dsn, fb_lib=None, usuario="SYSDBA", clave="masterkey"):
    """fb_lib: fbembed.dll (pruebas) o fbclient (producción). La transacción es de solo lectura."""
    if fb_lib:
        os.environ.setdefault("FIREBIRD", os.path.dirname(fb_lib))
    con = fdb.connect(dsn=dsn, user=usuario, password=clave, charset="WIN1252", fb_library_name=fb_lib)
    # En la transacción, no en la conexión: `con.default_tpb` solo vale para las nuevas y dejaba esta con permiso de escribir.
    con.main_transaction.default_tpb = fdb.ISOLATION_LEVEL_READ_COMMITED_RO
    return con


def articulos(con, desde_id):
    """Renglones vendidos con ID > desde_id, con datos de su ticket. El llamador guarda el último ID visto."""
    cur = con.cursor()
    cur.execute(ARTICULOS, (desde_id,))
    for r in cur:
        d = dict(zip(CAMPOS, r))
        d["importe"] = round(d["importe"] or 0, 2)  # eleventa guarda float
        d["devuelto"] = d["devuelto"] == "t"
        d["cancelado"] = d["cancelado"] == "t"
        yield d


# Las de otros proveedores salen de otra bolsa.
RECARGAS = """
SELECT MAX(ID), SUM(CASE WHEN ID > ? AND FUE_EXITOSA = 'T' AND NOT (PROVEEDOR STARTING WITH 'Taecel' OR PROVEEDOR STARTING WITH 'Siprel')
                         THEN MONTO END) FROM VENTA_RECARGA"""


def recargas(con, desde_id=None):
    """(último ID, lo que salió de la bolsa de La Red+ / Cedix después de `desde_id`). Tabla chica: ~5 mil al año."""
    cur = con.cursor()
    cur.execute(RECARGAS, (desde_id if desde_id is not None else 2 ** 31 - 1,))
    ultimo, monto = cur.fetchone()
    return ultimo or 0, round(float(monto or 0), 2)


def primer_id_desde(con, fecha):
    """Último ID anterior a `fecha` (para usar como desde_id). AGREGADO_EN no tiene índice, pero crece con el ID:
    búsqueda binaria con ~50 lecturas por llave primaria, segura en horario de venta (barrer la tabla tarda 10 s).
    ponytail: si algún renglón quedó con hora desordenada, el error es de unos cuantos renglones; se cubre con margen."""
    cur = con.cursor()

    def siguiente(id_):  # (ID, AGREGADO_EN) del primer renglón con ID >= id_, o None. Hora vacía (2010) = antigua.
        cur.execute("SELECT FIRST 1 ID, AGREGADO_EN FROM VENTATICKETS_ARTICULOS WHERE ID >= ? ORDER BY ID", (id_,))
        r = cur.fetchone()
        return r and (r[0], r[1] or datetime.min)

    alto = 1
    while (r := siguiente(alto)) and r[1] < fecha:
        alto *= 2
    bajo = 0  # invariante: todo renglón con ID <= bajo es anterior a `fecha`
    while bajo + 1 < alto:
        medio = (bajo + alto) // 2
        r = siguiente(medio)
        if r and r[1] < fecha:
            bajo = r[0]
        else:
            alto = medio
    return bajo


PRODUCTOS = """
SELECT p.ID, TRIM(p.CODIGO), TRIM(p.DESCRIPCION), p.PFINAL, p.PVENTA, p.PCOSTO, p.PCOSTO_ANTERIOR, p.PVENTA_ANTERIOR,
       p.PMAYOREOFINAL, p.DINVMINIMO, p.IMPUESTOS, p.TVENTA, p.USA_INVENTARIO, b.CANTIDAD_ACTUAL
FROM PRODUCTOS p LEFT JOIN INVENTARIO_BALANCES b ON b.PRODUCTO_ID = p.ID AND b.ALMACEN_ID = 1
WHERE p.ELIMINADO_EN IS NULL ORDER BY p.ID"""


EXAGERADO = 5000  # nadie tiene 5,000 piezas de algo: al recibir mercancía se escaneó el código en la casilla de la cantidad


def inventario_mal(con, id_):
    """La entrada que descompuso la existencia: {antes, entro, cuando} o {} si no está en el historial."""
    cur = con.cursor()
    cur.execute("SELECT FIRST 1 CANTIDAD_ANTERIOR, CANTIDAD, CUANDO_FUE FROM INVENTARIO_HISTORIAL "
                "WHERE PRODUCTO_ID = ? AND ALMACEN_ID = 1 AND CANTIDAD >= ? ORDER BY ID DESC", (id_, EXAGERADO))
    r = cur.fetchone()
    return {"antes": round(r[0] or 0, 3), "entro": round(r[1], 3), "cuando": r[2].isoformat(timespec="minutes")} if r else {}


def _positivo(v, decimales=2):
    v = round(v or 0, decimales)
    return v if v > 0 else None


def productos(con):
    """Catálogo vigente (~6,200 filas, 0.2 s). Precio = PFINAL, lo que cobra la caja (PVENTA va sin impuesto). La
    existencia sale de INVENTARIO_BALANCES (PRODUCTOS.DINVENTARIO está vacío o viejo); None si no lleva inventario.
    Ganancia = PVENTA (sin impuesto) - costo, como la calcula eleventa en cada venta; None si no tiene costo."""
    cur = con.cursor()
    cur.execute("SELECT ID, TRIM(NOMBRE), PORCENTAJE FROM IMPUESTOS")
    impuestos = {str(i): f"{nombre} {pct:g}%" for i, nombre, pct in cur}
    # De qué se compone cada combo o paquete. eleventa NO recalcula el costo del combo cuando sube un ingrediente.
    cur.execute("SELECT c.PRODUCTO_PADRE_ID, TRIM(h.CODIGO), c.CANTIDAD FROM PRODUCTO_COMPONENTES c "
                "JOIN PRODUCTOS h ON h.ID = c.PRODUCTO_HIJO_ID ORDER BY 1, 2")
    partes = {}
    for padre, cod, cantidad in cur:
        partes.setdefault(padre, []).append({"codigo": cod, "cantidad": round(cantidad or 0, 3)})
    cur.execute(PRODUCTOS)
    res = []
    for i, cod, nom, pf, pv, co, co_ant, pv_ant, may, minimo, imp, tv, inv, ex in cur:
        costo = _positivo(co)
        imp = [x for x in (imp or "").split(",") if x.strip()]
        res.append({
            "id": i, "codigo": cod, "nombre": nom or "", "precio": round(pf or 0, 2), "granel": tv == "D",
            "existencia": round(ex or 0, 3) if inv == "t" else None,
            "costo": costo, "costoAnterior": _positivo(co_ant),
            "ganancia": round((pv or 0) - co, 2) if costo else None,
            # Con impuesto no se manda: eleventa lo guardó unas veces con impuesto y otras sin él.
            "precioAnterior": None if imp else _positivo(pv_ant),
            "mayoreo": _positivo(may), "minimo": _positivo(minimo, 3),
            "impuesto": ", ".join(impuestos.get(x, f"impuesto {x}") for x in imp),
            "componentes": partes.get(i), "inventario": None})
    for p in res:
        if (p["existencia"] or 0) >= EXAGERADO:
            p["inventario"] = inventario_mal(con, p["id"])
    return res


FISCALES = (1, 2, 52, 99, 100, 101)  # sin departamento, comunes, recargas y los 3 fiscales: no dicen el departamento de antes
CORTE_DEPTOS = datetime(2026, 6, 2)  # el 1-jun-2026 se borraron los departamentos de antes
DEPTOS_ANTES = """
SELECT TRIM(PRODUCTO_CODIGO), DEPARTAMENTO_ID, MAX(ID) FROM VENTATICKETS_ARTICULOS
WHERE ID > ? AND ID <= ? GROUP BY 1, 2"""


def nombre_depto(nombre):
    """«Coca Cola tasa 0% Eliminado 01/06/2026 09:08:07» → «Coca Cola»: la división por impuesto no le sirve a la dueña."""
    n = re.sub(r"\s*\(?Eliminado \d.*", "", (nombre or "").strip())
    n = re.sub(r"\s+(IEPS|IVA|tasa 0%)$", "", n, flags=re.I).strip()
    return n[:1].upper() + n[1:]


def departamentos_antes(con, pausa=0.2):
    """{código: departamento que tenía antes del 1-jun-2026}, según su última venta. Recorre dos años de ventas en
    tramos con pausa (~900 mil renglones): correrlo una sola vez, con la tienda cerrada, y guardar el resultado."""
    cur = con.cursor()
    cur.execute("SELECT ID, NOMBRE FROM DEPARTAMENTOS")
    nombres = {i: nombre_depto(n) for i, n in cur}
    ultimo, desde, fin = {}, primer_id_desde(con, datetime(2024, 6, 1)), primer_id_desde(con, CORTE_DEPTOS)
    while desde < fin:
        hasta = min(desde + 50_000, fin)
        cur.execute(DEPTOS_ANTES, (desde, hasta))
        for cod, dep, id_ in cur:
            if dep in nombres and dep not in FISCALES and id_ > ultimo.get(cod, (0,))[0]:
                ultimo[cod] = (id_, nombres[dep])
        desde = hasta
        time.sleep(pausa)
    return {cod: nombre for cod, (_, nombre) in ultimo.items()}


TURNOS = """
SELECT ID, INICIO_EN, TERMINO_EN, NUMERO_VENTAS, VENTAS_EFECTIVO, VENTAS_TARJETA, VENTAS_CREDITO,
       COALESCE(VENTAS_TRANSFERENCIA, 0) + COALESCE(VENTAS_CHEQUE, 0) + COALESCE(VENTAS_VALES, 0),
       COALESCE(DEVOLUCIONES_VENTAS_EFECTIVO, 0) + COALESCE(DEVOLUCIONES_VENTAS_TARJETA, 0)
       + COALESCE(DEVOLUCIONES_VENTAS_CREDITO, 0) + COALESCE(DEVOLUCIONES_VENTAS_VALES, 0)
       + COALESCE(DEVOLUCIONES_VENTAS_TRANS, 0) + COALESCE(DEVOLUCIONES_VENTAS_CHEQUE, 0)
FROM TURNOS WHERE ID > (SELECT MAX(ID) FROM TURNOS) - ? ORDER BY ID"""


CAJA_TURNOS = """
SELECT t.ID, c.NOMBRE, u.NOMBRE_COMPLETO, t.DINERO_INICIAL, t.VENTAS_EFECTIVO, t.VENTAS_TARJETA, t.ABONOS_EFECTIVO,
       t.ACUMULADO_ENTRADAS, t.ACUMULADO_SALIDAS, t.DEVOLUCIONES_VENTAS_EFECTIVO, t.DEVOLUCIONES_ABONOS_EFECTIVO,
       t.INICIO_EN, t.TERMINO_EN
FROM TURNOS t LEFT JOIN CAJAS c ON c.ID = t.ID_CAJA LEFT JOIN USUARIOS u ON u.ID = t.ID_CAJERO
WHERE t.ID >= ? ORDER BY t.ID"""
CAJA_MOVS = """
SELECT ID_TURNO, CUANDO_FUE, TIPO, TRIM(DESCRIPCION), MONTO FROM CORTE_MOVIMIENTOS
WHERE ID > (SELECT MAX(ID) FROM CORTE_MOVIMIENTOS) - ? AND BORRADO_EL IS NULL ORDER BY ID"""


def cortes(con, desde_id, ultimos=1000):
    """{ID del turno: su «Dinero en caja» como en la pantalla Corte de eleventa, con cada entrada y salida}. Al cerrar, eleventa
    anota lo que faltó o sobró como un movimiento más: aquí va en `diferencia` y no entre los movimientos, y `esperado` es sin él."""
    cur = con.cursor()
    cur.execute(CAJA_MOVS, (ultimos,))
    movs = {}
    for turno, cuando, tipo, texto, monto in cur:
        movs.setdefault(turno, []).append((f"{cuando:%H:%M}", tipo, texto or "", round(float(monto or 0), 2)))
    cur.execute(CAJA_TURNOS, (desde_id,))
    res = {}
    for id_, caja, cajero, *m, ini, fin in cur:
        fondo, efectivo, tarjeta, abonos, entradas, salidas, dev, dev_ab = (round(float(x or 0), 2) for x in m)
        suyos = movs.get(id_, [])
        cierre = [x for x in suyos if re.match(r"Efectivo (faltante|sobrante) al cerrar", x[2])]
        dif = round(sum(-x[3] if x[1] == "Salida" else x[3] for x in cierre), 2) + 0.0
        if not (fondo or efectivo or tarjeta or suyos):
            continue  # turno que se abrió y cerró vacío
        contado = round(fondo + efectivo + abonos + entradas - salidas - dev - dev_ab, 2)
        res[id_] = {"caja": (caja or "").strip(), "cajero": (cajero or "").strip(), "abrio": f"{ini:%H:%M}", "cerro": f"{fin:%H:%M}" if fin else "",
                    "fondo": fondo, "efectivo": efectivo, "tarjeta": tarjeta, "abonos": abonos, "devoluciones": round(dev + dev_ab, 2),
                    "esperado": round(contado - dif, 2), "diferencia": dif,
                    "movimientos": [dict(zip(("hora", "tipo", "texto", "monto"), x)) for x in suyos if x not in cierre]}
    return res


def turnos(con, desde, ultimos=100):
    """{día en que abrió: [turno]} a partir de `desde` (datetime). Solo mira los `ultimos` turnos (2 o 3 por día)."""
    cur = con.cursor()
    cur.execute(TURNOS, (ultimos,))
    dias = {}
    for id_, ini, fin, n, *montos in cur:
        if ini and ini >= desde:
            montos = [round(float(m or 0), 2) for m in montos]
            dias.setdefault(ini.date(), []).append(
                {"id": id_, "cerrado": fin is not None, "fin": fin and fin.isoformat(), "tickets": n or 0,
                 **dict(zip(("efectivo", "tarjeta", "credito", "otros", "devoluciones"), montos))})
    return dias


VENTAS = """
SELECT t.TURNO_ID, TRIM(a.PRODUCTO_CODIGO), a.DEPARTAMENTO_ID, SUM(a.TOTAL_ARTICULO)
FROM VENTATICKETS_ARTICULOS a JOIN VENTATICKETS t ON t.ID = a.TICKET_ID
WHERE a.ID > ? AND t.ESTA_CANCELADO = 'f' AND t.ESTA_ABIERTO = 'f' GROUP BY 1, 2, 3"""


def ventas_por_dia(con, dias, deptos):
    """Venta de cada día de `dias` (de `turnos()`) por departamento. Se agrupa por TURNO, no por fecha: así cuadra con el
    corte de eleventa. `total` es el del corte; si los renglones suman otra cosa, la `diferencia` se dice, no se esconde."""
    if not dias:
        return []
    cur = con.cursor()
    cur.execute(VENTAS, (primer_id_desde(con, datetime.combine(min(dias), datetime.min.time())),))
    dia_de = {t["id"]: dia for dia, ts in dias.items() for t in ts}
    sumas = {dia: {} for dia in dias}
    for turno, cod, dep, importe in cur:
        if turno in dia_de:
            nombre = "Recargas" if dep == 52 else deptos.get(cod, "Sin departamento")
            s = sumas[dia_de[turno]]
            s[nombre] = s.get(nombre, 0) + float(importe or 0)
    res = []
    cajas = cortes(con, min(dia_de))
    for dia, ts in sorted(dias.items()):
        d = {k: round(sum(t[k] for t in ts), 2) for k in ("efectivo", "tarjeta", "credito", "otros", "devoluciones")}
        total = round(d["efectivo"] + d["tarjeta"] + d["credito"] + d["otros"] - d["devoluciones"], 2)
        res.append({"fecha": str(dia), "cerrado": all(t["cerrado"] for t in ts), "total": total,
                    "tickets": sum(t["tickets"] for t in ts), **d,
                    "diferencia": round(sum(sumas[dia].values()) - total, 2) + 0.0,
                    "turnos": [cajas[t["id"]] for t in ts if t["id"] in cajas],
                    "departamentos": [{"nombre": n, "total": round(v, 2)} for n, v in
                                      sorted(sumas[dia].items(), key=lambda x: -x[1]) if round(v, 2)]})
    return res


# GANANCIA es por unidad. Si es igual al precio, el producto no tenía costo al venderse: esa ganancia no es real.
VENDIDO = """
SELECT t.TURNO_ID, TRIM(a.PRODUCTO_CODIGO), a.DEPARTAMENTO_ID, EXTRACT(HOUR FROM a.AGREGADO_EN), MAX(a.PRODUCTO_NOMBRE), MAX(p.TVENTA),
       SUM(a.CANTIDAD), SUM(a.TOTAL_ARTICULO), SUM(CASE WHEN a.GANANCIA < a.PRECIO_USADO - 0.005 THEN a.CANTIDAD * a.GANANCIA END),
       SUM(CASE WHEN a.GANANCIA < a.PRECIO_USADO - 0.005 THEN 0 ELSE a.TOTAL_ARTICULO END)
FROM VENTATICKETS_ARTICULOS a JOIN VENTATICKETS t ON t.ID = a.TICKET_ID LEFT JOIN PRODUCTOS p ON p.CODIGO = a.PRODUCTO_CODIGO
WHERE a.ID > ? AND t.ESTA_CANCELADO = 'f' AND t.ESTA_ABIERTO = 'f' GROUP BY 1, 2, 3, 4"""


def vendido_por_dia(con, dias, deptos, servicios=()):
    """{día: [producto]} de `dias` (de `turnos()`): cuánto se vendió de cada uno, su ganancia y en qué horas. Por turno, como
    `ventas_por_dia`: los totales suman lo mismo. `sinCosto` = lo vendido sin costo capturado; ahí no se inventa ganancia (las recargas no llevan).
    `servicios`: códigos que de verdad no cuestan (impresiones, comisión de tarjeta): todo es ganancia."""
    if not dias:
        return {}
    cur = con.cursor()
    cur.execute(VENDIDO, (primer_id_desde(con, datetime.combine(min(dias), datetime.min.time())),))
    dia_de = {t["id"]: dia for dia, ts in dias.items() for t in ts}
    res = {dia: {} for dia in dias}
    for turno, cod, dep, hora, nombre, tventa, cantidad, total, ganancia, sin in cur:
        if turno not in dia_de:
            continue
        if cod in servicios:
            ganancia, sin = float(ganancia or 0) + float(sin or 0), 0
        p = res[dia_de[turno]].setdefault(cod, {
            "codigo": cod, "nombre": (nombre or "").strip(), "granel": tventa == "D", "depto": "Recargas" if dep == 52 else deptos.get(cod, "Sin departamento"),
            "cantidad": 0.0, "total": 0.0, "ganancia": 0.0, "sinCosto": 0.0, "horas": {}})
        for k, v in (("cantidad", cantidad), ("total", total), ("ganancia", ganancia), ("sinCosto", 0 if dep == 52 else sin)):
            p[k] += float(v or 0)
        h = str(hora or 0)
        p["horas"][h] = round(p["horas"].get(h, 0) + float(total or 0), 2)
    for ps in res.values():
        for p in ps.values():
            p.update(cantidad=round(p["cantidad"], 3), **{k: round(p[k], 2) for k in ("total", "ganancia", "sinCosto")})
    return {dia: sorted(ps.values(), key=lambda p: -p["total"]) for dia, ps in res.items()}


# Los acumulados con los que eleventa dibuja su «Resumen de Ventas»: un renglón por día y caja, al día con cada venta.
PERIODO = """
SELECT o.ID, o.DIA, o.ID_CAJA, c.NOMBRE, o.NUMERO_VENTAS, o.ACUMULADO_VENTAS, o.ACUMULADO_GANANCIA,
       COALESCE(o.VENTAS_EFECTIVO, 0) - COALESCE(o.DEVOLUCIONES_VENTAS_EFECTIVO, 0),
       COALESCE(o.VENTAS_TARJETA, 0) - COALESCE(o.DEVOLUCIONES_VENTAS_TARJETA, 0),
       COALESCE(o.VENTAS_CREDITO, 0) - COALESCE(o.DEVOLUCIONES_VENTAS_CREDITO, 0)
FROM CORTE_OPERACIONES o LEFT JOIN CAJAS c ON c.ID = o.ID_CAJA WHERE o.DIA >= ? ORDER BY o.DIA, o.ID_CAJA"""
PERIODO_DEPTOS = """
SELECT d.ID_OPERACION, p.NOMBRE, d.ACUMULADO_VENTAS FROM CORTE_VENTAS_DEPTO_OPERACIONES d
LEFT JOIN DEPARTAMENTOS p ON p.ID = d.ID_DEPARTAMENTO WHERE d.ID_OPERACION >= ?"""
PERIODO_IMPUESTOS = """
SELECT i.ID_OPERACION, m.NOMBRE, m.PORCENTAJE, i.ACUMULADO_IMPUESTOS, i.ACUMULADO_VENTAS_GRAVADAS
FROM CORTE_IMP_COBRADOS_OPERACION i JOIN IMPUESTOS m ON m.ID = i.ID_IMPUESTO WHERE i.ID_OPERACION >= ?"""


def ventas_por_mes(con, desde):
    """{«2026-11»: [renglón por día y caja]} desde `desde` (date): los mismos números que el «Resumen de Ventas» de
    eleventa, con cada caja aparte (allá se ve una a la vez). `otros` = lo que no es efectivo, tarjeta ni crédito.
    Con 4 decimales a propósito: eleventa suma sin redondear y redondea al final; a centavos por día saldría distinto a su pantalla."""
    cur = con.cursor()
    cur.execute(PERIODO, (desde,))
    ops = {}
    for id_, dia, caja, nombre, n, *montos in cur:
        ventas, ganancia, efectivo, tarjeta, credito = (round(float(m or 0), 4) for m in montos)
        ops[id_] = {"fecha": f"{dia:%Y-%m-%d}", "caja": (nombre or f"Caja {caja}").strip(), "tickets": n or 0, "ventas": ventas,
                    "ganancia": ganancia, "efectivo": efectivo, "tarjeta": tarjeta, "credito": credito,
                    "otros": round(ventas - efectivo - tarjeta - credito, 2) + 0.0, "departamentos": {}, "impuestos": {}}
    if not ops:
        return {}
    cur.execute(PERIODO_DEPTOS, (min(ops),))
    for op, nombre, total in cur:
        if op in ops and round(float(total or 0), 2):
            n = re.sub(r"\s*\(?Eliminado \d.*", "", (nombre or "Sin departamento").strip()).strip("- ")
            d = ops[op]["departamentos"]
            d[n] = round(d.get(n, 0) + float(total), 4)
    cur.execute(PERIODO_IMPUESTOS, (min(ops),))
    for op, nombre, pct, cobrado, gravado in cur:
        if op in ops and (cobrado or gravado):
            i = ops[op]["impuestos"].setdefault(f"{nombre.strip()} {pct:g}%", {"cobrado": 0, "gravado": 0})
            i["cobrado"], i["gravado"] = round(i["cobrado"] + float(cobrado or 0), 4), round(i["gravado"] + float(gravado or 0), 4)
    meses = {}
    for o in ops.values():
        if o["ventas"] or o["tickets"]:
            meses.setdefault(o["fecha"][:7], []).append(o)
    return meses
