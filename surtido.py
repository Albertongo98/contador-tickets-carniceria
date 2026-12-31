"""Para el pedido sugerido y el conteo por partes de PalmApp (contrato: PalmaBridge CONEXIONES §27). Solo lee eleventa.

Se calcula una vez al día, al prender la PC: cuánto se vende de cada producto, sus últimas entradas y qué conviene contar.
Prueba: python surtido.py
"""
from datetime import datetime, timedelta
from math import gcd

DIAS = 28            # semanas completas: los fines de semana pesan lo que deben
RECIENTES = 65_000   # renglones del historial: unos dos meses
JUNTAS = 4 * 60      # segundos: al recibir a un proveedor se registran varios productos seguidos


def increible(cantidad, por_dia):
    """Nadie surte 100 piezas para más de un mes, ni 20 para más de tres. En la tienda ponen 200, 500 o 2,000 para que la caja no se detenga."""
    return cantidad >= 100 and cantidad > por_dia * 30 or cantidad >= 20 and cantidad > por_dia * 90


VENDIDO = """
SELECT TRIM(a.PRODUCTO_CODIGO), SUM(a.CANTIDAD), SUM(a.TOTAL_ARTICULO)
FROM VENTATICKETS_ARTICULOS a JOIN VENTATICKETS t ON t.ID = a.TICKET_ID
WHERE a.ID > ? AND a.ID <= ? AND t.ESTA_CANCELADO = 'f' AND t.ESTA_ABIERTO = 'f' AND a.FUE_DEVUELTO = 'f' GROUP BY 1"""
ENTRADAS = """
SELECT h.PRODUCTO_ID, h.CUANDO_FUE, h.CANTIDAD, h.CANTIDAD_ANTERIOR, h.AJUSTE_ID FROM INVENTARIO_HISTORIAL h
WHERE h.ID > ? AND (h.RECIBO_INVENTARIO_ID IS NOT NULL OR h.AJUSTE_ID IS NOT NULL) AND h.ALMACEN_ID = 1 ORDER BY h.ID"""


def entradas(renglones, exagerado):
    """{id: {buenas: [(día, cantidad)], forzada: día o None}}. Forzada: un solo producto que estaba en cero y se le puso
    existencia, casi siempre para que la caja dejara cobrarlo. No dice cuánto llegó de verdad."""
    res = {}
    for n, (id_, cuando, cantidad, antes, ajuste) in enumerate(renglones):
        vecinos = renglones[max(n - 1, 0):n] + renglones[n + 1:n + 2]
        solo = not any(v[0] != id_ and abs((v[1] - cuando).total_seconds()) <= JUNTAS for v in vecinos)
        p = res.setdefault(id_, {"buenas": [], "forzada": None})
        if ajuste is not None:
            p["forzada"] = None  # la contaron
        elif solo and (antes or 0) <= 0:
            p["forzada"] = cuando.date()
        elif 0 < cantidad < exagerado:
            p["buenas"].append((cuando.date(), round(cantidad, 3)))
            p["forzada"] = None  # después llegó mercancía de verdad
    return res


def por_caja(cantidades):
    """12 si siempre entra de 12 en 12; None si no hay un múltiplo claro."""
    c = [int(x) for x in cantidades if x == int(x)]
    g = gcd(*c) if len(c) >= 3 and len(c) == len(cantidades) else 0
    return g if g >= 6 else None


def por_contar(productos, vendido, ents, hoy):
    """{id: {por, n}}: primero lo que más dinero mueve; lo sospechoso cuenta triple. Sin granel (se pesa), combos ni lo ya señalado aparte."""
    lista = []
    for p in productos:
        cantidad, dinero = vendido.get(p["codigo"], (0, 0))
        if p["existencia"] is None or p["granel"] or p["componentes"] or p["inventario"] is not None or cantidad < 2:
            continue
        f = ents.get(p["id"], {}).get("forzada")
        por = ("FORZADA" if f and (hoy - f).days <= 30 else
               "MUCHA" if increible(p["existencia"], cantidad / DIAS) else "VENDIDO")
        lista.append((dinero * (1 if por == "VENDIDO" else 3), p["id"], por))
    return {id_: {"por": por, "n": n} for n, (_, id_, por) in enumerate(sorted(lista, reverse=True))}


def calcular(con, productos, hoy):
    """{id: {porDia, entradas, caja, contar}} de lo que se vendió en los últimos 28 días (hoy no: va a medias)."""
    # ponytail: promedio simple. Si se acabó varios días o es nuevo, se queda corto; Ana Luisa lo corrige en el pedido.
    import eleventa
    inicio = datetime.combine(hoy, datetime.min.time())
    cur = con.cursor()
    cur.execute(VENDIDO, (eleventa.primer_id_desde(con, inicio - timedelta(days=DIAS)), eleventa.primer_id_desde(con, inicio)))
    vendido = {cod: (float(c or 0), float(t or 0)) for cod, c, t in cur}
    for p in productos:  # lo que va dentro de un combo también se acaba
        combo = vendido.get(p["codigo"])
        for x in (p["componentes"] or []) if combo else []:
            c, t = vendido.get(x["codigo"], (0, 0))
            vendido[x["codigo"]] = (c + combo[0] * x["cantidad"], t)
    cur.execute("SELECT GEN_ID(GEN_INVENTARIO_HISTORIAL_ID, 0) FROM RDB$DATABASE")  # MAX(ID) lee toda la tabla
    cur.execute(ENTRADAS, ((cur.fetchone()[0] or 0) - RECIENTES,))
    ents = entradas(cur.fetchall(), eleventa.EXAGERADO)
    contar = por_contar(productos, vendido, ents, hoy)
    res = {}
    for p in productos:
        cantidad = vendido.get(p["codigo"], (0, 0))[0]
        if cantidad > 0 and not p["componentes"]:
            buenas = [x for x in ents.get(p["id"], {}).get("buenas", []) if not increible(x[1], cantidad / DIAS)][-6:]
            res[p["id"]] = {"porDia": round(cantidad / DIAS, 3), "caja": por_caja([c for _, c in buenas]), "contar": contar.get(p["id"]),
                            "entradas": [{"fecha": str(d), "cantidad": c} for d, c in buenas[-3:]]}
    return res


if __name__ == "__main__":
    h = lambda dia, hora, minuto=0: datetime(2026, 12, dia, hora, minuto)
    e = entradas([(1, h(1, 9), 24, 3, None), (2, h(1, 9, 1), 5, 0, None), (1, h(8, 9), 12, 2, None), (3, h(8, 9, 2), 1, 1, None), (4, h(9, 12), 15, 0, None),
                  (3, h(10, 9), 750105530, 4, None), (7, h(11, 9), 15, 0, None), (7, h(12, 9), -9, 14, 88)], 5000)
    assert e[2] == {"buenas": [(h(1, 0).date(), 5)], "forzada": None}, "en cero, pero llegó con el proveedor"
    assert e[4] == {"buenas": [], "forzada": h(9, 0).date()}, "sola y en cero: se la pusieron para cobrar"
    assert e[7]["forzada"] is None, "ya la contaron"
    assert increible(3000, 20) and increible(24, 0.2) and not increible(24, 0.5) and not increible(200, 18)
    assert [c for _, c in e[1]["buenas"]] == [24, 12] and [c for _, c in e[3]["buenas"]] == [1], "el código escaneado no es una entrada"
    assert por_caja([24, 12, 36]) == 12 and por_caja([5, 3, 4]) is None and por_caja([24, 24]) is None and por_caja([24, 12, 1.5]) is None
    p = {"granel": False, "componentes": None, "inventario": None, "existencia": 10}
    c = por_contar([{**p, "id": 1, "codigo": "a"}, {**p, "id": 2, "codigo": "b", "existencia": 500}, {**p, "id": 4, "codigo": "c"},
                    {**p, "id": 5, "codigo": "d", "granel": True}, {**p, "id": 6, "codigo": "e"}],
                   {"a": (28, 500), "b": (28, 200), "c": (28, 100), "d": (99, 999), "e": (1, 900)}, e, h(20, 0).date())
    assert c == {2: {"por": "MUCHA", "n": 0}, 1: {"por": "VENDIDO", "n": 1}, 4: {"por": "FORZADA", "n": 2}}, c
    print("ok")
