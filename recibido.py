"""Mercancía dada de alta en eleventa (F4) → PalmApp (`recibido/{día}`; contrato: PalmaBridge CONEXIONES §28). Solo lee eleventa.

PalmApp la compara con lo que se pagó a cada proveedor y con su factura. Desde aquí salen los avisos a la gerente: qué entró y
cuánto quedó, y qué se pagó sin darlo de alta. Prueba: python recibido.py
"""
import re
import unicodedata
from collections import Counter
from datetime import datetime, timedelta

DIAS = 8
JUNTAS = 6           # minutos sin capturar nada: terminó con ese proveedor
ESPERA = 10          # minutos después del último producto, para avisar de una vez con todo
SIN_ALTA = 60        # minutos después de pagarle a un proveedor sin que nadie capture lo suyo
NADIE = "-"          # PalmApp: «nadie, se compra en tienda»

RECIBIDO = """
SELECT h.CUANDO_FUE, TRIM(p.CODIGO), TRIM(p.DESCRIPCION), h.CANTIDAD, h.CANTIDAD_ANTERIOR, h.COSTO_UNITARIO, TRIM(u.NOMBRE_COMPLETO)
FROM INVENTARIO_HISTORIAL h JOIN PRODUCTOS p ON p.ID = h.PRODUCTO_ID LEFT JOIN USUARIOS u ON u.ID = h.USUARIO_ID
WHERE h.ID > ? AND h.RECIBO_INVENTARIO_ID IS NOT NULL AND h.CUANDO_FUE >= ? ORDER BY h.ID"""


def leer(con, desde):
    """{día: [{codigo, nombre, hora, cantidad, antes, costo, cajero}]} desde `desde` (date), en el orden en que se capturó."""
    cur = con.cursor()
    cur.execute("SELECT GEN_ID(GEN_INVENTARIO_HISTORIAL_ID, 0) FROM RDB$DATABASE")  # MAX(ID) lee toda la tabla
    # Renglones por día contando ventas, de sobra para días muy fuertes.
    dias = (datetime.now().date() - desde).days + 1
    cur.execute(RECIBIDO, ((cur.fetchone()[0] or 0) - 2500 * max(dias, 2), datetime.combine(desde, datetime.min.time())))
    res = {}
    for cuando, cod, nombre, cantidad, antes, costo, cajero in cur:
        res.setdefault(cuando.date(), []).append({"codigo": cod, "nombre": nombre or "", "hora": f"{cuando:%H:%M}", "cantidad": round(cantidad or 0, 3),
                                                  "antes": round(antes or 0, 3), "costo": round(float(costo or 0), 2), "cajero": cajero or ""})
    return res


def publicar(con, subidos, guardar, hoy, ahora_ms):
    """La primera vuelta manda 8 días; después hoy y ayer, si cambiaron. Devuelve lo de hoy."""
    dias = leer(con, hoy - timedelta(days=1 if subidos else DIAS - 1))
    for dia, items in dias.items():
        if subidos.get(dia) != items:
            guardar(f"recibido/{dia}", {"fecha": str(dia), "items": items, "enviadoEn": ahora_ms})
            subidos[dia] = items
    for d in [d for d in subidos if d <= hoy - timedelta(days=DIAS)]:
        del subidos[d]
    return dias.get(hoy, [])


def _palabras(s):
    return re.findall(r"[a-z0-9]+", unicodedata.normalize("NFD", s or "").encode("ascii", "ignore").decode().lower())


def proveedor_de(codigo, depto, dichos, proveedores):
    """El id de quien lo trae, o None. Misma regla que PalmApp (`proveedorDe`): lo dicho del producto, del departamento, o el nombre."""
    dicho = dichos.get("proveedores", {}).get(codigo) or dichos.get("proveedorDepto", {}).get(depto)
    if dicho:
        return None if dicho == NADIE else dicho
    d = _palabras(depto)
    ps = [p for p in proveedores if p.get("tipo", "MERCANCIA") == "MERCANCIA"] if d else []
    return next((p["id"] for p in ps if _palabras(p["nombre"]) == d), None) or (
        lambda x: x[0] if len(x) == 1 else None)([p["id"] for p in ps if set(d) <= set(_palabras(p["nombre"]))])


def _minutos(hora):
    return int(hora[:2]) * 60 + int(hora[3:])


def avisos(items, pagos, existencias, deptos, dichos, proveedores, ahora):
    """[(id, título, mensaje)] de hoy. `pagos`: renglones de la Lista de PalmApp; `existencias`: {codigo: (cuánto hay, si es creíble)}."""
    res, grupos, t = [], [], ahora.hour * 60 + ahora.minute
    for x in items:
        if not grupos or _minutos(x["hora"]) - _minutos(grupos[-1][-1]["hora"]) > JUNTAS:
            grupos.append([])
        grupos[-1].append(x)
    nombres = {p["id"]: p["nombre"] for p in proveedores}
    de = {x["codigo"]: proveedor_de(x["codigo"], deptos.get(x["codigo"], ""), dichos, proveedores) for x in items}
    for g in grupos:
        productos = {x["codigo"]: x["nombre"] for x in g}
        if len(productos) < 3 or t - _minutos(g[-1]["hora"]) < ESPERA:
            continue
        quien = Counter(de[c] for c in productos if de[c]).most_common(1)
        hay = [f"{n} {existencias[c][0]:g}" for c, n in productos.items() if c in existencias and existencias[c][1]]
        dudosos = sum(1 for c in productos if c in existencias and not existencias[c][1])
        mensaje = ("Ahora hay: " + ", ".join(hay[:4]) + (f" y {len(hay) - 4} más. " if len(hay) > 4 else ". ")) if hay else ""
        if dudosos:
            mensaje += f"{dudosos} con existencia que no es creíble: cuéntalos."
        res.append((f"recibo_{ahora:%Y-%m-%d}_{g[0]['hora'].replace(':', '')}",
                    f"Entró mercancía{': ' + nombres[quien[0][0]] if quien and quien[0][0] in nombres else ''} ({len(productos)} productos)", mensaje.strip()))
    con_productos = {proveedor_de(c, d, dichos, proveedores) for c, d in deptos.items() if c in existencias}
    for e in pagos:
        s = e.get("supplierId")
        try:
            monto = float(str(e.get("montoPagado") or 0).replace(",", "").replace("$", ""))
        except ValueError:
            continue
        minutos = (ahora.timestamp() * 1000 - (e.get("completadoEn") or 0)) / 60_000
        if monto > 1 and e.get("completadoEn") and minutos >= SIN_ALTA and s in con_productos and s in nombres and s not in de.values() and not credito(s, proveedores):
            res.append((f"sinalta_{e['id']}", f"Falta dar de alta: {nombres[s]}",
                        f"Se pagaron ${monto:,.2f} y nadie ha capturado su mercancía en eleventa (F4). Sin eso, el inventario queda mal."))
    return res


def credito(s, proveedores):
    """Pan y tortillas: se anotan cada día en su propia pantalla."""
    return any(p["id"] == s and p.get("credito") for p in proveedores)


if __name__ == "__main__":
    ps = [{"id": "coca", "nombre": "Coca-Cola"}, {"id": "danone", "nombre": "Danone y Ferrero"}, {"id": "maiz", "nombre": "Tortillas Maíz", "credito": {}},
          {"id": "harina", "nombre": "Tortillas Harina"}, {"id": "f", "nombre": "Fumigador", "tipo": "SERVICIO"}, {"id": "pan", "nombre": "Pan", "credito": {"cicloDias": 26}}]
    q = lambda d, c="1", x={}: proveedor_de(c, d, x, ps)
    assert q("Coca Cola") == "coca" and q("Danone") == "danone" and q("Tortillas") is None and q("Fumigador") is None and q("") is None
    assert q("Coca Cola", x={"proveedores": {"1": NADIE}}) is None and q("Pepsico", x={"proveedorDepto": {"Pepsico": "coca"}}) == "coca"
    x = lambda cod, hora: {"codigo": cod, "nombre": "P" + cod, "hora": hora}
    ahora = datetime(2026, 12, 30, 13, 0)
    deptos = {"1": "Danone", "2": "Danone", "3": "Danone", "4": "Coca Cola", "5": "Pan"}
    hay = {"1": (5.0, True), "2": (7.5, True), "3": (2000.0, False), "4": (9.0, True), "5": (1, True)}
    items = [x("1", "09:00"), x("2", "09:05"), x("3", "09:10"), x("1", "11:00"), x("1", "12:52"), x("2", "12:53"), x("3", "12:55")]
    pago = lambda s, monto, hace: {"id": "e_" + s, "supplierId": s, "montoPagado": monto, "completadoEn": int(ahora.timestamp() * 1000) - hace * 60_000}
    r = avisos(items, [pago("coca", "1,234.50", 90), pago("danone", "500", 90), pago("pan", "90", 90), pago("harina", "90", 90)], hay, deptos, {}, ps, ahora)
    assert [a[0] for a in r] == ["recibo_2026-12-30_0900", "sinalta_e_coca"], r  # lo de las 11 es uno solo; lo de las 12:52 apenas termina
    assert r[0][1] == "Entró mercancía: Danone y Ferrero (3 productos)" and r[0][2] == "Ahora hay: P1 5, P2 7.5. 1 con existencia que no es creíble: cuéntalos."
    assert "$1,234.50" in r[1][2]
    assert not avisos([], [pago("coca", "10", 30), pago("coca", "1", 90), pago("coca", "ped.", 90)], hay, deptos, {}, ps, ahora), "recién pagado, sin compra o sin monto"
    print("ok")
