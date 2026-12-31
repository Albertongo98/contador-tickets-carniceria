"""Productos sin movimiento y números libres para códigos de 4 dígitos (PalmApp → Tienda → Productos). Solo lee eleventa.

Se calcula una vez al día, al prender la PC. Prueba: python quietos.py
"""
import re
import time
from datetime import date, datetime, timedelta

PRIMERO = 1001   # Aguacate, el primer código manual
SEGUIDOS = 100   # el conteo termina donde ya no se ha usado ninguno de los siguientes 100 (3541 y 4144 se teclearon mal)
ESPECIALES = {"R", "REC", "PS", "2"}  # recargas, pago de servicios y comisión de tarjeta: borrarlos descompone la caja
ELIMINADO = re.compile(r"(\d{4})-\w{6,}")  # al eliminar un producto, eleventa le agrega letras al código


def codigos(productos):
    """{siguiente, libres, fuera} de [(código, nombre, fecha en que se eliminó o None)]."""
    vivos, antes = set(), {}
    for cod, nombre, eliminado in productos:
        if eliminado is None:
            if re.fullmatch(r"\d{4}", cod):
                vivos.add(int(cod))
        elif (m := ELIMINADO.fullmatch(cod)) and str(eliminado) > antes.get(int(m[1]), ("", ""))[0]:
            antes[int(m[1])] = (str(eliminado)[:10], nombre)
    usados, n = vivos | set(antes), PRIMERO
    while any(n + i in usados for i in range(SEGUIDOS)):
        n = max(n + i for i in range(SEGUIDOS) if n + i in usados) + 1
    return {"siguiente": str(n), "fuera": [str(v) for v in sorted(vivos) if v > n],
            "libres": [{"codigo": str(v), "era": antes.get(v, ("", ""))[1], "eliminado": antes.get(v, ("", ""))[0]}
                       for v in range(PRIMERO, n) if v not in vivos]}


def quieto(venta, movimiento, precio, creado, limite):
    """{venta, cambio} si nada pasó desde `limite` (fechas o None); None si sí. `creado`: a más tardar cuándo se dio de alta."""
    if not (venta or movimiento or precio):
        return {"venta": None, "cambio": None} if creado and creado < limite else None  # recién creado: no se sabe
    if max(f for f in (venta, movimiento, precio) if f) >= limite:
        return None
    cambio = max((f for f in (movimiento, precio) if f), default=None)
    return {"venta": venta and venta.isoformat(), "cambio": cambio and cambio.isoformat()}


def _dia(v):
    return v.date() if isinstance(v, datetime) else v


def revisar(con, hoy, pausa=0.05):
    """({id: quieto}, códigos). Primero descarta lo vendido en el año, en tramos con pausa; lo demás se busca uno por uno."""
    import eleventa
    limite, cur = hoy - timedelta(days=365), con.cursor()
    vendidos, desde = set(), eleventa.primer_id_desde(con, datetime.combine(limite, datetime.min.time()))
    while True:
        cur.execute("SELECT DISTINCT PRODUCTO_CODIGO FROM VENTATICKETS_ARTICULOS WHERE ID > ? AND ID <= ?", (desde, desde + 20_000))
        tramo = {r[0].strip() for r in cur if r[0]}
        if not tramo:
            break
        vendidos |= tramo
        desde += 20_000
        time.sleep(pausa)
    # Lo que va dentro de un combo se vende con el código del combo.
    cur.execute("SELECT DISTINCT c.PRODUCTO_HIJO_ID FROM PRODUCTO_COMPONENTES c JOIN PRODUCTOS p ON p.ID = c.PRODUCTO_PADRE_ID "
                "WHERE p.ELIMINADO_EN IS NULL")
    partes = {r[0] for r in cur}
    cur.execute("SELECT ID, TRIM(CODIGO), TRIM(DESCRIPCION), CHECADO_EN, ELIMINADO_EN FROM PRODUCTOS")
    todos, res = cur.fetchall(), {}
    for n, (id_, cod, _, precio, eliminado) in enumerate(todos):
        if eliminado is not None or cod in vendidos or cod in ESPECIALES or id_ in partes or (precio and _dia(precio) >= limite):
            continue
        cur.execute("SELECT MAX(CUANDO_FUE) FROM INVENTARIO_HISTORIAL WHERE PRODUCTO_ID = ?", (id_,))
        movimiento = _dia(cur.fetchone()[0])
        if movimiento and movimiento >= limite:
            continue
        cur.execute("SELECT MAX(t.VENDIDO_EN) FROM VENTATICKETS t WHERE t.ID = "
                    "(SELECT MAX(a.TICKET_ID) FROM VENTATICKETS_ARTICULOS a WHERE a.PRODUCTO_CODIGO = ?)", (cod,))
        venta, creado = _dia(cur.fetchone()[0]), None
        if not (venta or movimiento or precio):  # eleventa no guarda la fecha de alta: la da el siguiente producto que tuvo movimiento
            cur.execute("SELECT FIRST 1 CUANDO_FUE FROM INVENTARIO_HISTORIAL WHERE PRODUCTO_ID > ? ORDER BY PRODUCTO_ID, CUANDO_FUE", (id_,))
            r = cur.fetchone()
            creado = r and _dia(r[0])
        if q := quieto(venta, movimiento, _dia(precio), creado, limite):
            res[id_] = q
        if n % 100 == 0:
            time.sleep(pausa)
    return res, codigos([(c, d or "", e) for _, c, d, _, e in todos])


if __name__ == "__main__":
    ps = [(str(n), "x", None) for n in range(1001, 1300) if n not in (1102, 1200)] + [("4144", "mal", None), ("9V", "Pila", None),
          ("1102-abcXYZqwe", "Viejo", datetime(2020, 1, 1)), ("1102-ZZZabcqwe", "Winny", datetime(2024, 4, 27)), ("1300-ABCdefghi", "Último", datetime(2026, 1, 1))]
    c = codigos(ps)
    assert c["siguiente"] == "1301", "no repite el último eliminado ni sigue a los que se salieron"
    assert c["fuera"] == ["4144"]
    assert c["libres"] == [{"codigo": "1102", "era": "Winny", "eliminado": "2024-04-27"}, {"codigo": "1200", "era": "", "eliminado": ""},
                           {"codigo": "1300", "era": "Último", "eliminado": "2026-01-01"}]
    L, viejo, nuevo = date(2025, 12, 31), date(2022, 6, 4), date(2026, 5, 1)
    assert quieto(viejo, None, None, None, L) == {"venta": "2022-06-04", "cambio": None}
    assert quieto(viejo, None, nuevo, None, L) is None, "le cambiaron el precio este año"
    assert quieto(None, None, None, viejo, L) == {"venta": None, "cambio": None} and quieto(None, None, None, nuevo, L) is None
    print("ok")
