"""Apagar la PC de la caja al terminar el día (opcional: Configuración). Reemplaza al acceso directo `shutdown -s -t 1200`,
que apagaba a los 20 min hubiera terminado o no el respaldo.

Se apaga solo si, en este orden: es de noche, están cerrados TODOS los turnos (la Caja 1 usa la base de esta PC), las ventas ya
llegaron a PalmApp y el respaldo de eleventa de hoy quedó completo. Avisa 5 minutos antes y se puede cancelar; si alguien abre
un turno, se cancela solo. Ante la duda no apaga. Usa el reloj de la PC, que es el de eleventa. Prueba: python apagado.py
"""
import configparser
import os
import subprocess
from datetime import datetime, timedelta

ELEVENTA = r"C:\Program Files (x86)\AbarrotesMultiCaja"
DESDE, HASTA = 20, 4                    # horas: un cierre a mediodía no es el fin del día
QUIETO = timedelta(minutes=1)           # el archivo dejó de crecer
SIN_INTERNET = timedelta(minutes=30)    # tras el respaldo: si no hay internet se apaga; las ventas salen al abrir mañana
SIN_RESPALDO = timedelta(hours=1)       # tras el cierre: se avisa que no se hizo
AVISO = 5 * 60                          # segundos para cancelar
PROGRAMAS = ("respaldoautomatico.exe", "gbak.exe")  # mientras corran, el respaldo no ha terminado
SIN_VENTANA = 0x08000000


def carpetas(otra=None):
    """Dónde deja eleventa sus respaldos: la suya y la que diga su pdventa.ini (o la `otra` de config.json: "respaldos")."""
    ini = configparser.ConfigParser(strict=False, interpolation=None)
    try:
        ini.read(os.path.join(ELEVENTA, "pdventa.ini"), encoding="mbcs")
    except (OSError, configparser.Error):
        pass
    todas = [otra] if otra else [os.path.join(ELEVENTA, "respaldos"), ini.get("Respaldo", "Ruta", fallback="")]
    return [c for c in dict.fromkeys(todas) if c and os.path.isdir(c)]


def respaldos(carpetas):
    """[(modificado, bytes)] de los .fbk, del más nuevo al más viejo."""
    res = []
    for f in (f for c in carpetas for f in os.scandir(c)):
        if f.name.lower().endswith(".fbk"):
            s = os.stat(f.path)  # no f.stat(): Windows guarda ahí el tamaño de antes mientras el archivo sigue abierto
            res.append((datetime.fromtimestamp(s.st_mtime), s.st_size))
    return sorted(res, reverse=True)


def procesos(*nombres):
    """Números de proceso de los programas con esos nombres (sin importar mayúsculas)."""
    r = subprocess.run([os.path.expandvars(r"%SystemRoot%\System32\tasklist.exe"), "/FO", "CSV", "/NH"], capture_output=True,
                       creationflags=SIN_VENTANA, timeout=30)
    if r.returncode:
        raise OSError("no se pudo ver qué programas están abiertos")
    filas = [ln.split('","') for ln in r.stdout.decode("mbcs", "replace").splitlines()]
    return [int(f[1]) for f in filas if len(f) > 1 and f[0].strip('"').lower() in {n.lower() for n in nombres}]


def respaldando():
    return bool(procesos(*PROGRAMAS))


def decidir(ahora, turnos, enviado, archivos, corriendo):
    """(estado, texto). Estados: DIA, ESPERA, LISTO (ya se puede apagar) y SIN_RESPALDO (hay que avisar)."""
    if not (ahora.hour >= DESDE or ahora.hour < HASTA) or not turnos:
        return "DIA", "Apagado automático: al cerrar la tienda"
    abiertos = sum(not t["cerrado"] for t in turnos)
    if abiertos:
        return "ESPERA", f"Apagado: falta cerrar {abiertos} turno{'s' if abiertos > 1 else ''}"
    # Un turno vacío (alguien volvió a entrar después del respaldo, sin vender) no pide otro respaldo.
    cierre = max(datetime.fromisoformat(t["fin"]) for t in [t for t in turnos if t["tickets"]] or turnos)
    if corriendo:
        return "ESPERA", "Apagado: eleventa está respaldando"
    hoy = archivos[0] if archivos and archivos[0][0] >= cierre else None
    # Uno a medias (se fue la luz, disco lleno) pesa menos que los de antes, que crecen poco cada día.
    if not hoy or (len(archivos) > 1 and hoy[1] < 0.9 * archivos[1][1]):
        if ahora - cierre >= SIN_RESPALDO:
            return "SIN_RESPALDO", "Apagado ✗ no se hizo el respaldo de eleventa"
        return "ESPERA", "Apagado: esperando el respaldo de eleventa"
    if ahora - hoy[0] < QUIETO:
        return "ESPERA", "Apagado: terminando el respaldo"
    if not enviado and ahora - hoy[0] < SIN_INTERNET:
        return "ESPERA", "Apagado: mandando las ventas a PalmApp"
    return "LISTO", "Respaldo y ventas listos"


def _shutdown(*args):
    return subprocess.run([os.path.expandvars(r"%SystemRoot%\System32\shutdown.exe"), *args], capture_output=True,
                          creationflags=SIN_VENTANA, timeout=30).returncode


def programar():
    """True si quedó programado. 1190 = ya había uno (el acceso directo de antes): se respeta el que está."""
    return _shutdown("/s", "/t", str(AVISO), "/c", "El respaldo de eleventa terminó. Esta computadora se apagará en 5 minutos. "
                     "Para cancelar, abre el Contador de Tickets y toca «No apagar hoy».") in (0, 1190)


def cancelar():
    return _shutdown("/a") in (0, 1116)  # 1116 = no había nada programado


if __name__ == "__main__":
    h = lambda s: datetime.fromisoformat(f"2026-12-29T{s}")
    cerrado, abierto = {"cerrado": True, "fin": "2026-12-29T21:19:12", "tickets": 9}, {"cerrado": False, "fin": None, "tickets": 0}
    viejo, bueno = (datetime(2026, 12, 28, 21, 40), 2600), (h("21:40:00"), 2601)
    d = lambda ahora, turnos=(cerrado,), enviado=True, archivos=(bueno, viejo), corriendo=False: decidir(
        h(ahora), list(turnos), enviado, list(archivos), corriendo)[0]
    assert d("21:42:00") == "LISTO"
    assert d("14:00:00") == "DIA", "un cierre a mediodía no apaga"
    assert d("21:42:00", turnos=()) == "DIA"
    assert d("21:42:00", turnos=(cerrado, abierto)) == "ESPERA", "la otra caja sigue vendiendo"
    assert d("22:15:00", turnos=(cerrado, {**cerrado, "fin": "2026-12-29T22:11:32", "tickets": 0})) == "LISTO", "volvieron a entrar sin vender"
    assert d("21:42:00", corriendo=True) == "ESPERA"
    assert d("21:40:30") == "ESPERA", "el archivo acaba de cambiar"
    assert d("21:42:00", archivos=(viejo,)) == "ESPERA", "el de ayer no cuenta"
    assert d("22:30:00", archivos=(viejo,)) == "SIN_RESPALDO"
    assert d("22:30:00", archivos=((h("21:40:00"), 900), viejo)) == "SIN_RESPALDO", "respaldo a medias"
    assert d("21:42:00", enviado=False) == "ESPERA" and d("22:15:00", enviado=False) == "LISTO", "sin internet no se queda prendida"
    assert decidir(datetime(2026, 12, 30, 0, 30), [cerrado], True, [bueno, viejo], False)[0] == "LISTO", "pasada la medianoche"
    print("ok")
