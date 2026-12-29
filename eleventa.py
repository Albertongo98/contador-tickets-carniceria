"""Lector de eleventa (Firebird). SOLO LECTURA, incremental por ID (CLAUDE.md regla 1 y 4)."""
import os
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
    con.default_tpb = fdb.ISOLATION_LEVEL_READ_COMMITED_RO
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
            "impuesto": ", ".join(impuestos.get(x, f"impuesto {x}") for x in imp)})
    return res
