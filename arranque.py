"""Abrir eleventa al encender la PC (opcional: interruptor en Configuración). Prueba: python arranque.py

«No se encuentra la caja principal» sale cuando eleventa abre antes que su base de datos: aquí primero se espera a que la
base responda. Si no responde o eleventa no abre, se reinicia la PC UNA vez, con aviso para cancelar; si vuelve a fallar ya
no se reinicia (sería un ciclo sin fin): se avisa.
El permiso de administrador se da una sola vez, al activarlo: crea una tarea de Windows que abre solo ese programa.
"""
import base64
import ctypes
import os
import subprocess
import time
from ctypes import wintypes

import apagado as A

PROGRAMA = os.path.join(A.ELEVENTA, "Abarrotes.exe")
TAREA = "La Palma - Abrir eleventa"
BASE = 180       # segundos para que responda la base (Windows recién prendido es lento)
PERMISO = 40     # si la tarea no lo abrió, se abre como siempre (pidiendo permiso)
ABRIR = 180      # para que aparezca, contando que alguien acepte el permiso
ESTABLE = 30     # abierto este rato sin cerrarse = ya quedó
ATORADO = 180    # solo un mensaje en pantalla todo este tiempo = no abrió
CADA_REINICIO = 2 * 3600
AVISO = 60
MENSAJES = ("#32770", "TMessageForm")  # ventanas de mensaje de Windows y de Delphi (eleventa)
user32 = ctypes.windll.user32


def decidir(t, base, desde_orden, desde_abierto, desde_mensaje, reinicio_hace):
    """t: segundos desde que se empezó. Los `desde_*` son segundos, o None si no ha pasado.
    Devuelve ESPERA, ABRIR, LISTO, REINICIAR o FALLO (ya se reinició y sigue igual)."""
    if desde_abierto is not None:
        if desde_mensaje is None:
            return "LISTO" if desde_abierto >= ESTABLE else "ESPERA"
        mal = desde_mensaje >= ATORADO
    elif desde_orden is None:
        if base:
            return "ABRIR"
        mal = t >= BASE
    else:
        mal = desde_orden >= ABRIR
    if not mal:
        return "ESPERA"
    return "FALLO" if reinicio_hace is not None and reinicio_hace < CADA_REINICIO else "REINICIAR"


def ventanas():
    """[(clase, título)] de las ventanas visibles de eleventa."""
    pids, res = set(A.procesos(os.path.basename(PROGRAMA))), []

    def una(h, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(h), ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(wintypes.HWND(h)):
            clase, titulo = ctypes.create_unicode_buffer(128), ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(wintypes.HWND(h), clase, 128)
            user32.GetWindowTextW(wintypes.HWND(h), titulo, 256)
            res.append((clase.value, titulo.value))
        return True
    user32.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(una), 0)
    return res


def solo_mensaje(vs):
    """Un mensaje y ninguna otra ventana: eleventa no pasó de ahí. (TApplication es la ventana escondida de Delphi.)"""
    vs = [v for v in vs if v[0] != "TApplication"]
    return bool(vs) and all(c in MENSAJES for c, _ in vs)


def abrir():
    """Con la tarea: sin pregunta de administrador."""
    return subprocess.run([os.path.expandvars(r"%SystemRoot%\System32\schtasks.exe"), "/run", "/tn", TAREA], capture_output=True,
                          creationflags=A.SIN_VENTANA, timeout=30).returncode == 0


def abrir_pidiendo_permiso():
    os.startfile(PROGRAMA, cwd=A.ELEVENTA)


def hay_tarea():
    return subprocess.run([os.path.expandvars(r"%SystemRoot%\System32\schtasks.exe"), "/query", "/tn", TAREA], capture_output=True,
                          creationflags=A.SIN_VENTANA, timeout=30).returncode == 0


def script_tarea(usuario):
    q = lambda s: "'" + s.replace("'", "''") + "'"
    return (f"$a=New-ScheduledTaskAction -Execute {q(PROGRAMA)} -WorkingDirectory {q(A.ELEVENTA)};"
            f"$p=New-ScheduledTaskPrincipal -UserId {q(usuario)} -LogonType Interactive -RunLevel Highest;"
            # Sin esto Windows no la corre con el no-break, la cierra a los 3 días y la deja lenta (prioridad 7).
            "$s=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew "
            "-ExecutionTimeLimit ([TimeSpan]::Zero) -Priority 5;"
            f"Register-ScheduledTask -TaskName {q(TAREA)} -Action $a -Principal $p -Settings $s -Force | Out-Null")


def crear_tarea():
    """Pide permiso de administrador (una vez). True si quedó."""
    if hay_tarea():
        return True
    usuario = f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}"
    orden = base64.b64encode(script_tarea(usuario).encode("utf-16le")).decode()
    ps = os.path.expandvars(r"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe")
    if ctypes.windll.shell32.ShellExecuteW(None, "runas", ps, f"-NoProfile -EncodedCommand {orden}", None, 0) <= 32:
        return False  # dijeron que no
    for _ in range(30):
        time.sleep(1)
        if hay_tarea():
            return True
    return False


def reiniciar():
    return A._shutdown("/r", "/t", str(AVISO), "/c", "eleventa no pudo abrir. Esta computadora se reiniciará en 1 minuto. "
                       "Para cancelar, toca «No reiniciar» en el Contador de Tickets.") == 0


if __name__ == "__main__":
    d = decidir
    assert d(5, False, None, None, None, None) == "ESPERA", "la base todavía no arranca"
    assert d(5, True, None, None, None, None) == "ABRIR"
    assert d(181, False, None, None, None, None) == "REINICIAR", "no se encuentra la caja principal"
    assert d(181, False, None, None, None, 300) == "FALLO", "ya se reinició: nunca en ciclo"
    assert d(181, False, None, None, None, 86400) == "REINICIAR", "el reinicio de ayer no cuenta"
    assert d(60, True, 50, None, None, None) == "ESPERA", "alguien está aceptando el permiso"
    assert d(300, True, 181, None, None, None) == "REINICIAR", "no abrió"
    assert d(60, True, 50, 10, None, None) == "ESPERA" and d(90, True, 80, 31, None, None) == "LISTO"
    assert d(90, True, 80, 60, 50, None) == "ESPERA", "un mensaje se puede contestar"
    assert d(400, True, 390, 380, 181, None) == "REINICIAR", "se quedó en el mensaje de error"
    assert solo_mensaje([("TMessageForm", "Error"), ("TApplication", "eleventa")]) and not solo_mensaje([])
    assert not solo_mensaje([("TMessageForm", "Aviso"), ("TfrmLogin", "Entrar")])
    print("ok")
