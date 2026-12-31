"""El apagado y el arranque de punta a punta sin eleventa y SIN tocar shutdown de verdad: python test_apagado.py"""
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

# --- Arranque: abrir eleventa al prender ---
import tempfile  # noqa: E402

reloj, abiertos, llamadas, falla_base = [0.0], [], [], [True]
app.time = types.SimpleNamespace(monotonic=lambda: reloj[0], time=__import__("time").time, sleep=lambda s: reloj.__setitem__(0, reloj[0] + s))


def base(cfg):
    if falla_base[0] and reloj[0] < falla_base[0]:
        raise OSError("no se encuentra la caja principal")
    return types.SimpleNamespace(close=lambda: None)


def tarea_abre():
    llamadas.append(("abrir", reloj[0])); abiertos.append(7)
    return True


app.V.conectar_eleventa, A.procesos = base, lambda *n: abiertos
app.E.ventanas, app.E.abrir = lambda: [("TfrmLogin", "eleventa")], tarea_abre
app.E.abrir_pidiendo_permiso = lambda: llamadas.append(("permiso", reloj[0]))
c.abrir, c._saliendo, marca = (lambda v: None), False, tempfile.mktemp()
ordenes.clear(); avisos.clear()


def prende(segundos_sin_base):
    reloj[0], falla_base[0] = 0.0, segundos_sin_base
    abiertos.clear(); llamadas.clear()
    c._arrancar(marca)


prende(60)
assert [x[0] for x in llamadas] == ["abrir"] and llamadas[0][1] >= 60 and not ordenes, "espera la base y luego abre, una vez"
prende(9999)
assert ordenes == ["/r"] and not llamadas and c._arranque["reinicia"], "sin base: reinicia sin abrir eleventa"
prende(9999)
assert ordenes == ["/r"] and avisos and not c._arranque["reinicia"], "ya reinició una vez: avisa, no entra en ciclo"
app.os.remove(marca); ordenes.clear()
app.E.abrir = lambda: llamadas.append(("abrir", reloj[0])) or True  # la tarea corre pero eleventa no aparece
prende(0)
assert [x[0] for x in llamadas] == ["abrir", "permiso"] and ordenes == ["/r"], "prueba como siempre antes de reiniciar"
app.os.remove(marca); app.os.remove(marca + ".fallo")
assert app._caber((280, 150, 1380, 900), (0, 0, 1280, 984)) == (180, 150, 1100, 750), "la ✕ quedaba fuera de la pantalla"
assert app._caber((-50, -9, 2000, 1500), (0, 0, 1280, 984)) == (0, 0, 1280, 984)
print("ok")
