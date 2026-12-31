"""python test_cambios.py — escribe en la COPIA DE TRABAJO de eleventa (nunca en la de la tienda) y revisa que quede como lo deja eleventa.
Cada prueba regresa lo que movió. Necesita C:\\Users\\yo_al\\eleventa-pruebas."""
import os
import struct
import time
from datetime import datetime, timedelta

import cambios as C
import eleventa

P = r"C:\Users\yo_al\eleventa-pruebas"
abrir = lambda: eleventa.conectar(P + r"\db\PDVDATA_W.FDB", P + r"\fb25\fbembed.dll")
f32 = lambda x: struct.unpack("f", struct.pack("f", x))[0]
con = abrir()
con.default_tpb = __import__("fdb").ISOLATION_LEVEL_READ_COMMITED  # solo para lo que esta prueba prepara
AHORA = datetime.now()
EN = int(AHORA.timestamp() * 1000)


def q(sql, *v):
    con.rollback()
    cur = con.cursor(); cur.execute(sql, v); r = cur.fetchall(); con.rollback()
    return r


def fila(codigo):
    con.rollback(); cur = con.cursor()
    cur.execute("SELECT * FROM PRODUCTOS WHERE CODIGO = ? AND ELIMINADO_EN IS NULL", (codigo,))
    r = dict(zip([d[0] for d in cur.description], cur.fetchone())); con.rollback()
    return r


def no(motivo, **c):
    antes = fila(c["codigo"]) if c["codigo"] != "nada" else None
    try:
        C.aplicar(con, {"en": EN, **c}, AHORA)
    except C.NoSePuede as e:
        assert motivo in str(e), e
    else:
        raise AssertionError(f"debió rechazarse: {c}")
    assert antes is None or fila(c["codigo"]) == antes, "un rechazo no toca nada"


# Lo que dejó en la copia de trabajo una corrida anterior (B termina en estos folios)
t = con.trans(); cur = t.cursor()
cur.execute("DELETE FROM INVENTARIO_HISTORIAL WHERE ID > 3318700"); cur.execute("DELETE FROM INVENTARIO_AJUSTES WHERE ID > 19430"); t.commit()

try:
    con.cursor().execute("UPDATE PRODUCTOS SET CHECADO_EN = CHECADO_EN WHERE ID = 400"); raise SystemExit("la conexión normal debe ser de solo lectura")
except __import__("fdb").DatabaseError as e:
    assert "read-only" in str(e); con.rollback()
C.revisar_version(con)
real, C.VERSION_DB = C.VERSION_DB, {217}
try:
    C.revisar_version(con); raise AssertionError("otra versión de eleventa debe detenerlo")
except RuntimeError:
    C.VERSION_DB = real

# Precio y costo: sin impuesto, con IVA y con IEPS. Solo cambian esas columnas, con el valor exacto que guardaría eleventa.
for imp, k in ((None, 1), (",3,", 1.08), (",4,", 1.08)):
    cod = q("SELECT FIRST 1 TRIM(CODIGO) FROM PRODUCTOS WHERE ELIMINADO_EN IS NULL AND ES_KIT = 'f' AND USA_INVENTARIO = 't' AND PCOSTO > 10 AND PFINAL > PCOSTO * 1.2 "
            "AND COALESCE(IMPUESTOS, '') = ? AND CHECADO_EN > '2026-11-01' ORDER BY ID DESC", imp or "")[0][0]
    a = fila(cod)
    precio, costo = round(a["PFINAL"], 2), round(a["PCOSTO"], 2)
    pide = {"codigo": cod, "en": EN, "precio": precio + 1, "antesPrecio": precio, "costo": costo + 0.5, "antesCosto": costo}
    C.aplicar(con, pide, AHORA)
    d = fila(cod)
    assert d == {**a, "PFINAL": f32(precio + 1), "PVENTA": f32(round((precio + 1) / k, 4)), "PVENTA_ANTERIOR": a["PVENTA"],
                 "PCOSTO": f32(costo + 0.5), "PCOSTO_ANTERIOR": a["PCOSTO"], "CHECADO_EN": AHORA.date()}, (a, d)
    C.aplicar(con, pide, AHORA)
    assert fila(cod) == d, "repetir el mismo pedido no hace nada"
    no("ya había cambiado", codigo=cod, precio=precio + 5, antesPrecio=precio)
    C.aplicar(con, {"codigo": cod, "en": EN, "costo": costo, "antesCosto": costo + 0.5}, AHORA)
    e = fila(cod)
    assert e == {**d, "PCOSTO": f32(costo), "PCOSTO_ANTERIOR": d["PCOSTO"]}, "solo el costo: el precio y su anterior no se tocan"
    C.aplicar(con, {"codigo": cod, "en": EN, "precio": precio, "antesPrecio": precio + 1}, AHORA)  # deshacer
    d = fila(cod)
    assert abs(d["PVENTA"] - a["PVENTA"]) < 0.006 and d["PFINAL"] == a["PFINAL"]
    no("no se confirmó", codigo=cod, precio=round(costo * k * 0.9, 2), antesPrecio=precio)
    no("no se confirmó", codigo=cod, precio=precio * 10, antesPrecio=precio)
for malo in (0, -5, float("nan"), float("inf"), 7501055300594, "12", True):
    no("no es válido", codigo=cod, precio=malo, antesPrecio=precio, confirmado=True)
sin = q("SELECT FIRST 1 TRIM(CODIGO), PFINAL FROM PRODUCTOS WHERE COALESCE(PCOSTO, 0) = 0 AND PFINAL > 5 AND PVENTA = PFINAL AND COALESCE(IMPUESTOS, '') = '' AND ELIMINADO_EN IS NULL")[0]
no("Falta el costo", codigo=sin[0], precio=sin[1] + 1, antesPrecio=sin[1])
no("semana", codigo=cod, precio=precio + 1, antesPrecio=precio, en=EN - 8 * 86400_000)
no("ya no existe", codigo="nada", precio=1.0)
no("especial", codigo="PS", precio=2.0, antesPrecio=1.0)

# El mismo cambio que se hizo a mano entre las copias A y B: el resultado tiene que ser idéntico.
con.close()
cona = eleventa.conectar(P + r"\db\PDVDATA_A.FDB", P + r"\fb25\fbembed.dll"); cur = cona.cursor()
cur.execute("SELECT * FROM PRODUCTOS WHERE ID = 400"); col = [x[0] for x in cur.description]; A = dict(zip(col, cur.fetchone())); cona.close()
con = abrir()
con.default_tpb = __import__("fdb").ISOLATION_LEVEL_READ_COMMITED
B = {c: v for c, v in zip(col, q("SELECT * FROM PRODUCTOS WHERE ID = 400")[0])}
d2 = lambda f, c: round(f[c], 2)
if B["PCOSTO"] != A["PCOSTO"] and B["PFINAL"] != A["PFINAL"]:
    t = con.trans(); cur = t.cursor(); cur.execute(f"UPDATE PRODUCTOS SET {', '.join(c + ' = ?' for c in col[1:])} WHERE ID = 400", [A[c] for c in col[1:]]); t.commit()
    C.aplicar(con, {"codigo": A["CODIGO"].strip(), "en": EN, "precio": d2(B, "PFINAL"), "antesPrecio": d2(A, "PFINAL"), "costo": d2(B, "PCOSTO"), "antesCosto": d2(A, "PCOSTO")}, AHORA)
    D = fila(A["CODIGO"].strip())
    distinto = {c for c in col if D[c] != B[c]}
    assert distinto <= {"CHECADO_EN", "PORCENTAJE_GANANCIA"} and abs(D["PORCENTAJE_GANANCIA"] - B["PORCENTAJE_GANANCIA"]) < 0.01, distinto
    print("igual que a mano (precio y costo)")

# Existencia
cod, pid, hay, tv = q("SELECT FIRST 1 TRIM(p.CODIGO), p.ID, b.CANTIDAD_ACTUAL, p.TVENTA FROM PRODUCTOS p JOIN INVENTARIO_BALANCES b ON b.PRODUCTO_ID = p.ID AND b.ALMACEN_ID = 1 "
                      "WHERE p.ELIMINADO_EN IS NULL AND p.USA_INVENTARIO = 't' AND p.ES_KIT = 'f' AND p.TVENTA = 'U' AND b.CANTIDAD_ACTUAL BETWEEN 10 AND 50 AND p.PCOSTO > 5 ORDER BY p.ID DESC")[0]
balance = lambda: q("SELECT CANTIDAD_ACTUAL FROM INVENTARIO_BALANCES WHERE PRODUCTO_ID = ?", pid)[0][0]
ult = lambda t: q(f"SELECT GEN_ID(GEN_{t}_ID, 0) FROM RDB$DATABASE")[0][0]
ah, ha, prod = ult("INVENTARIO_AJUSTES"), ult("INVENTARIO_HISTORIAL"), fila(cod)
T = datetime.now() + timedelta(seconds=2)
t0 = time.time()
ms = lambda t: int(t.timestamp() * 1000)
r = C.aplicar(con, {"codigo": cod, "en": ms(T), "existencia": int(hay) + 3}, T + timedelta(seconds=2))
assert time.time() - t0 < 0.5, "no debe apartar el renglón mientras cobran"
assert r == {"antesExistencia": hay, "quedo": hay + 3} and balance() == hay + 3 and fila(cod) == prod, r
aj = q("SELECT ID, FOLIO, PRODUCTO_ID, CANTIDAD, COSTO_UNITARIO, DESCRIPCION, MOTIVO, CAJA_ID, USUARIO_ID, ALMACEN_ID FROM INVENTARIO_AJUSTES WHERE ID > ?", ah)
n = aj[0][0]
assert aj == [(n, n, pid, 3.0, prod["PCOSTO"], prod["DESCRIPCION"], f"Ajuste de inventario #{n}", 1, 7, 1)], aj
hi = q("SELECT PRODUCTO_ID, CANTIDAD_ANTERIOR, CANTIDAD, DESCRIPCION, COSTO_UNITARIO, AJUSTE_ID, RECIBO_INVENTARIO_ID, VENTA_ID, TRANSFERENCIA_ID, CAJA_ID, VENTA_POR_KIT, "
       "USUARIO_ID, ALMACEN_ID FROM INVENTARIO_HISTORIAL WHERE ID > ?", ha)
assert hi == [(pid, hay, 3.0, f"Ajuste de inventario #{n}", prod["PCOSTO"], n, None, None, None, 1, "f", 7, 1)], hi
r = C.aplicar(con, {"codigo": cod, "en": ms(T), "existencia": int(hay) + 3}, T + timedelta(seconds=20))
assert balance() == hay + 3 and ult("INVENTARIO_AJUSTES") == n, "el mismo pedido otra vez (se fue el internet al avisar) no ajusta doble"
no("ya lo ajustó", codigo=cod, existencia=2, en=ms(T))
# Contó 8 y antes de aplicarse se vendieron 2: deben quedar 6
T2 = T + timedelta(minutes=5)
con.rollback(); t = con.trans(); cur = t.cursor()
cur.execute("INSERT INTO INVENTARIO_HISTORIAL (PRODUCTO_ID, CUANDO_FUE, CANTIDAD_ANTERIOR, CANTIDAD, DESCRIPCION, COSTO_UNITARIO, COSTO_DESPUES, VENTA_ID, CAJA_ID, VENTA_POR_KIT, USUARIO_ID, ALMACEN_ID) "
            "VALUES (?,?,?,2,'Venta #0',0,0,1,1,'f',7,1)", (pid, T2 + timedelta(seconds=30), hay + 3))
cur.execute("UPDATE INVENTARIO_BALANCES SET CANTIDAD_ACTUAL = CANTIDAD_ACTUAL - 2 WHERE PRODUCTO_ID = ?", (pid,)); t.commit()
r = C.aplicar(con, {"codigo": cod, "en": ms(T2), "existencia": 8}, T2 + timedelta(minutes=1))
assert r == {"antesExistencia": hay + 3, "quedo": 6} and balance() == 6, r
no("decimales", codigo=cod, existencia=2.5)
no("no es válido", codigo=cod, existencia=7501055300594)
C.aplicar(con, {"codigo": cod, "en": ms(T2 + timedelta(minutes=9)), "existencia": int(hay)}, T2 + timedelta(minutes=10))
kit = q("SELECT FIRST 1 TRIM(CODIGO) FROM PRODUCTOS WHERE ES_KIT = 't' AND ELIMINADO_EN IS NULL")[0][0]
no("no lleva inventario", codigo=kit, existencia=3)

# La caja está usando ese producto: no espera ni escribe; se reintenta solo.
t2 = con.trans(__import__("fdb").ISOLATION_LEVEL_READ_COMMITED); c2 = t2.cursor()
c2.execute("UPDATE INVENTARIO_BALANCES SET CANTIDAD_ACTUAL = CANTIDAD_ACTUAL WHERE PRODUCTO_ID = ?", (pid,))
t0 = time.time()
try:
    C.aplicar(con, {"codigo": cod, "en": ms(T2 + timedelta(minutes=19)), "existencia": 1}, T2 + timedelta(minutes=20)); raise SystemExit("debió fallar")
except C.NoSePuede:
    raise
except Exception:
    assert time.time() - t0 < 2
t2.rollback(); con.rollback()
assert balance() == hay


# La vuelta completa con un PalmApp de mentiras
class Falso:
    def __init__(self, *docs): self.docs, self.avisos, self.sin_red = {d["id"]: d for d in docs}, [], False
    def consultar(self, col, filtros): return [dict(d) for d in self.docs.values() if d["pendiente"]]
    def campos(self, ruta, c):
        if self.sin_red and "pendiente" in c: raise OSError("sin internet")
        self.docs[ruta.split("/")[1]].update(c)
    def avisar_duena(self, *a): self.avisos.append(a)


con.close()
precio, costo = round(prod["PFINAL"], 2), round(prod["PCOSTO"], 2)
base = {"codigo": cod, "nombre": "X", "por": "Ana Luisa", "en": EN, "pendiente": True}
f = Falso({**base, "id": "a", "precio": precio + 1, "antesPrecio": precio}, {**base, "id": "b", "en": EN + 1, "precio": 1.0, "antesPrecio": 99.0})
f.sin_red = True
try:
    C.vuelta(f, abrir, datetime.now); raise SystemExit("debió fallar")
except OSError:
    pass
assert f.docs["a"]["pendiente"], "sin internet para avisar: sigue pendiente"
f.sin_red = False
assert C.vuelta(f, abrir, datetime.now) == (1, 1)
assert f.docs["a"]["ok"] and not f.docs["a"]["pendiente"] and f.docs["b"]["ok"] is False and f.avisos[0][4] == ["Ana Luisa"]
assert C.vuelta(f, lambda: 1 / 0, datetime.now) == (0, 0), "sin pedidos ni se conecta a eleventa"
con = abrir()
C.aplicar(con, {"codigo": cod, "en": EN, "precio": precio, "antesPrecio": precio + 1}, AHORA)
con.close()
print("ok")
