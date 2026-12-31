"""Cambios pedidos en PalmApp (`cambiosEleventa/{id}`; contrato: PalmaBridge CONEXIONES §25) → eleventa.

LO ÚNICO de La Palma que escribe en eleventa: precio, costo y existencia de un producto que ya existe, uno por transacción y
dejando exactamente lo que deja eleventa al hacerlo a mano (estudio en PalmaBridge SDD §4.6). Apagado de fábrica: se prende en
Configuración, solo en la Caja Principal. Prueba (escribe en la copia de trabajo, nunca en la tienda): python test_cambios.py
"""
import math
import time
from datetime import datetime, timedelta

CADA = 15                    # segundos entre vueltas
VERSION_DB, VERSION_DATOS = {216}, {29}  # eleventa 5.10.3.21, la estudiada. Con otra no se escribe: repetir antes el estudio
IMPUESTO = {"": 1.0, ",3,": 1.08, ",4,": 1.08}  # PRODUCTOS.IMPUESTOS: sin impuesto, IVA 8 % e IEPS 8 %
MAXIMO = 100_000             # pesos o piezas: más que eso es un error de dedo o un código escaneado
VIGENTE = 7 * 24 * 3600      # un pedido más viejo que esto ya no se aplica
RECIENTES = 150_000          # renglones del historial donde se busca (más de dos meses)
USUARIO, CAJA, ALMACEN = 7, 1, 1  # «Admin» y Caja Principal; quién lo pidió queda en PalmApp


class NoSePuede(Exception):
    """Se rechaza el pedido, con el motivo para la pantalla. Cualquier otra falla se reintenta en la siguiente vuelta."""


def _numero(v, que, cero=False):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 or v > MAXIMO or (v == 0 and not cero):
        raise NoSePuede(f"{que} no es válido.")
    return float(v)


def _igual(a, b):
    return abs((a or 0) - (b or 0)) < 0.005


def _dinero(v):
    return f"${v or 0:,.2f}"


def revisar_version(con):
    cur = con.cursor()
    cur.execute("SELECT VERSION_DB FROM SCHEMA_INFO")
    db = {r[0] for r in cur}
    cur.execute("SELECT VERSION_MIGRACION_DATOS FROM SCHEMA_DATA_INFO")
    if db != VERSION_DB or {r[0] for r in cur} != VERSION_DATOS:
        raise RuntimeError("eleventa se actualizó: hay que revisar antes de volver a cambiar productos")


def aplicar(con, c, ahora):
    """Aplica un pedido en una transacción y lo confirma. Devuelve {antesExistencia, quedo} si movió la existencia; si no, {}.
    `ahora`: datetime local sin zona, como guarda eleventa."""
    import fdb
    from fdb import ibase as i
    # La conexión es de solo lectura; esta transacción es la única que escribe. Sin espera: si la caja está usando ese renglón no se le estorba; se reintenta en la siguiente vuelta.
    t = con.trans(fdb.fbcore.bs([i.isc_tpb_version3, i.isc_tpb_write, i.isc_tpb_nowait, i.isc_tpb_read_committed, i.isc_tpb_rec_version]))
    try:
        pedido = datetime.fromtimestamp(c["en"] / 1000, ahora.astimezone().tzinfo).replace(tzinfo=None)
        if ahora - pedido > timedelta(seconds=VIGENTE):
            raise NoSePuede("Pasó más de una semana sin aplicarse. Pídelo otra vez.")
        cur = t.cursor()
        cur.execute("SELECT ID, TRIM(CODIGO), TRIM(DESCRIPCION), PFINAL, PVENTA, PCOSTO, IMPUESTOS, USA_INVENTARIO, ES_KIT, TVENTA "
                    "FROM PRODUCTOS WHERE CODIGO = ? AND ELIMINADO_EN IS NULL", (str(c["codigo"]),))
        p = cur.fetchone()
        if not p or p[1] != c["codigo"]:
            raise NoSePuede("Ese producto ya no existe en eleventa.")
        res = {}
        if c.get("precio") is not None or c.get("costo") is not None:
            _precio(cur, p, c, ahora)
        if c.get("existencia") is not None:
            res = _existencia(cur, p, c, min(pedido, ahora), ahora)
        t.commit()
        return res
    except BaseException:
        t.rollback()
        raise
    finally:
        t.close()


def _precio(cur, p, c, ahora):
    id_, _, _, pfinal, pventa, pcosto, imp, *_ = p
    k = IMPUESTO.get((imp or "").strip())
    if k is None or not pfinal or abs((pventa or 0) - pfinal / k) > 0.011:
        raise NoSePuede("Lleva un impuesto o precio especial: cámbialo en la caja.")
    cambia = {}
    for campo, actual, que in (("precio", pfinal, "El precio"), ("costo", pcosto, "El costo")):
        if c.get(campo) is None:
            continue
        nuevo = round(_numero(c[campo], que), 2)
        if _igual(nuevo, actual):
            continue  # ya está: lo cambiaron igual en la caja, o ya se aplicó y no se alcanzó a avisar
        if not _igual(actual, c.get("antes" + campo.capitalize())):
            raise NoSePuede(f"{que} ya había cambiado en la caja: ahora es {_dinero(actual)}. No se tocó.")
        cambia[campo] = nuevo
    if not cambia:
        return
    if not cambia.get("costo", pcosto) and c.get("servicio") is not True:
        raise NoSePuede("Falta el costo real. Ponlo junto con el precio.")
    precio, costo = cambia.get("precio", pfinal), cambia.get("costo", pcosto or 0)
    grande = any(a and not 0.5 <= n / a <= 1.5 for n, a in ((precio, pfinal), (costo, pcosto)))
    if (grande or precio / k < costo) and c.get("confirmado") is not True:
        raise NoSePuede("El cambio es muy grande o se vendería perdiendo, y no se confirmó.")
    sets, vals = ["CHECADO_EN = ?"], [ahora.date()]
    if "costo" in cambia:
        sets += ["PCOSTO_ANTERIOR = PCOSTO", "PCOSTO = ?"]
        vals += [costo]
    if "precio" in cambia:
        sets += ["PVENTA_ANTERIOR = PVENTA", "PVENTA = ?", "PFINAL = ?"]
        vals += [round(precio / k, 4), precio]
    cur.execute(f"UPDATE PRODUCTOS SET {', '.join(sets)} WHERE ID = ?", (*vals, id_))
    cur.execute("SELECT PFINAL, PCOSTO, PVENTA FROM PRODUCTOS WHERE ID = ?", (id_,))
    f, co, v = cur.fetchone()
    if not (_igual(f, precio) and _igual(co, costo) and abs(v - f / k) < 0.011):
        raise RuntimeError("eleventa no guardó lo que se pidió")


def _existencia(cur, p, c, pedido, ahora):
    """Lo contado vale para el momento en que se pidió: se corrige la diferencia contra lo que eleventa decía entonces, así lo que se
    vendió mientras tanto queda bien descontado."""
    id_, _, nombre, _, _, pcosto, _, usa, kit, tventa = p
    if usa != "t" or kit == "t":
        raise NoSePuede("Ese producto no lleva inventario en eleventa.")
    contado = round(_numero(c["existencia"], "La existencia", cero=True), 3)
    if tventa != "D" and contado != int(contado):
        raise NoSePuede("Se vende por pieza: la existencia no lleva decimales.")
    cur.execute("SELECT GEN_ID(GEN_INVENTARIO_HISTORIAL_ID, 0) FROM RDB$DATABASE")  # MAX(ID) lee toda la tabla (1.3 s)
    desde = (cur.fetchone()[0] or 0) - RECIENTES
    cur.execute("SELECT FIRST 1 COSTO_DESPUES FROM INVENTARIO_HISTORIAL WHERE PRODUCTO_ID = ? AND ALMACEN_ID = ? AND ID > ? ORDER BY ID DESC",
                (id_, ALMACEN, desde))
    r = cur.fetchone()
    promedio = r and r[0]
    # Aparta el renglón antes de leerlo: ninguna venta se mete en medio.
    cur.execute("UPDATE INVENTARIO_BALANCES SET CANTIDAD_ACTUAL = CANTIDAD_ACTUAL WHERE PRODUCTO_ID = ? AND ALMACEN_ID = ?", (id_, ALMACEN))
    cur.execute("SELECT CANTIDAD_ACTUAL FROM INVENTARIO_BALANCES WHERE PRODUCTO_ID = ? AND ALMACEN_ID = ?", (id_, ALMACEN))
    r = cur.fetchone()
    if not r:
        raise NoSePuede("Nunca ha tenido existencia en eleventa: la primera se pone en la caja.")
    hay = float(r[0] or 0)
    cur.execute("SELECT CANTIDAD_ANTERIOR, CANTIDAD, AJUSTE_ID FROM INVENTARIO_HISTORIAL WHERE PRODUCTO_ID = ? AND ALMACEN_ID = ? "
                "AND ID > ? AND CUANDO_FUE > ? ORDER BY ID", (id_, ALMACEN, desde, pedido))
    despues = cur.fetchall()
    habia = float(despues[0][0]) if despues else hay
    falta = round(contado - habia, 3)
    for _, cantidad, ajuste in despues:
        if ajuste is not None:
            if abs(cantidad - falta) < 0.01:
                return {"antesExistencia": round(habia, 3), "quedo": round(hay, 3)}  # ya se aplicó y no se alcanzó a avisar
            raise NoSePuede(f"Alguien ya lo ajustó en la caja: ahora dice {hay:g}. Cuenta otra vez.")
    quedo = round(hay + falta, 3)
    if falta and quedo < 0:
        raise NoSePuede("Quedaría en menos de cero. Cuenta otra vez.")
    if falta:
        costo = float(pcosto or 0)
        # Costo promedio como lo lleva eleventa (comprobado en 250 ajustes suyos).
        despues_de = (hay * promedio + falta * costo) / quedo if promedio is not None and quedo > 0 else costo
        cur.execute("SELECT GEN_ID(GEN_INVENTARIO_AJUSTES_ID, 1) FROM RDB$DATABASE")
        n = cur.fetchone()[0]
        texto = f"Ajuste de inventario #{n}"
        cuando = ahora.replace(microsecond=0)
        cur.execute("INSERT INTO INVENTARIO_AJUSTES (ID, FOLIO, CUANDO_FUE, PRODUCTO_ID, CANTIDAD, COSTO_UNITARIO, DESCRIPCION, MOTIVO, "
                    "CAJA_ID, USUARIO_ID, ALMACEN_ID) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (n, n, cuando, id_, falta, costo, nombre or "", texto, CAJA, USUARIO, ALMACEN))
        cur.execute("INSERT INTO INVENTARIO_HISTORIAL (PRODUCTO_ID, CUANDO_FUE, CANTIDAD_ANTERIOR, CANTIDAD, DESCRIPCION, COSTO_UNITARIO, "
                    "COSTO_DESPUES, AJUSTE_ID, CAJA_ID, VENTA_POR_KIT, USUARIO_ID, ALMACEN_ID) VALUES (?,?,?,?,?,?,?,?,?,'f',?,?)",
                    (id_, cuando, hay, falta, texto, costo, round(despues_de, 3), n, CAJA, USUARIO, ALMACEN))
        cur.execute("UPDATE INVENTARIO_BALANCES SET CANTIDAD_ACTUAL = ? WHERE PRODUCTO_ID = ? AND ALMACEN_ID = ?", (quedo, id_, ALMACEN))
    return {"antesExistencia": round(habia, 3), "quedo": quedo}


def vuelta(palmapp, conectar, reloj):
    """Aplica lo pendiente. Devuelve (aplicados, rechazados). Lo que falle por otra cosa se queda pendiente y se lanza al final."""
    pedidos = sorted(palmapp.consultar("cambiosEleventa", [("pendiente", "EQUAL", True)]), key=lambda c: c.get("en") or 0)
    if not pedidos:
        return 0, 0
    si = no = 0
    falla = None
    con = conectar()
    try:
        revisar_version(con)
        for c in pedidos:
            ruta, ms = f"cambiosEleventa/{c['id']}", lambda: int(time.time() * 1000)
            try:
                palmapp.campos(ruta, {"tomadoEn": ms()})  # desde aquí ya no se puede cancelar en PalmApp
                try:
                    fin = {"ok": True, "motivo": "", **aplicar(con, c, reloj())}
                except NoSePuede as e:
                    fin = {"ok": False, "motivo": str(e)}
                except Exception:
                    palmapp.campos(ruta, {"tomadoEn": None})
                    raise
                palmapp.campos(ruta, {**fin, "pendiente": False, "terminadoEn": ms()})
                si, no = si + fin["ok"], no + (not fin["ok"])
                if not fin["ok"] and c.get("por"):
                    palmapp.avisar_duena(f"cambio_{c['id']}", f"No se cambió: {c.get('nombre', c['codigo'])}", fin["motivo"], "label", [c["por"]])
            except Exception as e:  # uno que falla no detiene a los demás
                falla = e
    finally:
        con.close()
    if falla:
        raise falla
    return si, no
