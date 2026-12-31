"""El apagado de punta a punta sin eleventa y SIN tocar shutdown de verdad: python test_apagado.py"""
import sys
import types
from datetime import datetime

import apagado as A

ordenes = []
A._shutdown = lambda *a: ordenes.append(a[0]) or 0  # primero que nada: nunca apagar la PC de quien prueba
import app  # noqa: E402

DIA = datetime(2026, 12, 29).date()
T = {"id": 1, "cerrado": True, "fin": "2026-12-29T21:19:12", "tickets": 9}
turnos = {DIA: [T]}
sys.modules["eleventa"] = types.SimpleNamespace(turnos=lambda con, desde: dict(turnos))
app.V.conectar_eleventa = lambda cfg: types.SimpleNamespace(close=lambda: None)
app.V.guardar_config = lambda cfg: None
A.respaldando = lambda: False
A.respaldos = lambda c: archivos
archivos = [(datetime(2026, 12, 29, 21, 40), 2601), (datetime(2026, 12, 28, 21, 40), 2600)]


class Reloj(datetime):
    hora = datetime(2026, 12, 29, 21, 45)

    @classmethod
    def now(cls, tz=None):
        return cls.hora


app.datetime = Reloj
avisos = []
c = app.Contador.__new__(app.Contador)
c._cfg, c._ventas, c._no_apagar, c._apagado = {}, {}, None, {"texto": "", "a_las": None}
c._despertar_catalogo = app.threading.Event()
c._palmapp = types.SimpleNamespace(conectado=True, avisar_duena=lambda id_, *a: avisos.append(id_))
c.abrir = lambda vista: None

c._revisar_apagado(None)
assert ordenes == [] and not c._apagado["texto"], "sin activarlo nunca apaga"
c._cfg = {"apagar_pc": True}
c._revisar_apagado(None)
assert ordenes == [] and c._despertar_catalogo.is_set(), "faltan las ventas: las pide ya y espera"
c._ventas[DIA] = [T]
c._revisar_apagado(None); c._revisar_apagado(None)
assert ordenes == ["/s"] and c._apagado["a_las"] == "21:50", "se programa una sola vez"
turnos[DIA] = [T, {**T, "id": 2, "cerrado": False, "fin": None}]
c._revisar_apagado(None)
assert ordenes == ["/s", "/a"] and not c._apagado["a_las"], "abrieron un turno: se cancela solo"
turnos[DIA] = [T]
c._revisar_apagado(None)
assert c.no_apagar()["ok"]
c._revisar_apagado(None)
assert ordenes == ["/s", "/a", "/s", "/a"], "«No apagar hoy» se respeta"
c._no_apagar = None
del archivos[0]
Reloj.hora = datetime(2026, 12, 29, 22, 30)
avisado = c._revisar_apagado(None)
c._revisar_apagado(avisado)
assert avisos == ["respaldo_2026-12-29"] and len(ordenes) == 4, "sin respaldo avisa una vez y no apaga"
print("ok")
