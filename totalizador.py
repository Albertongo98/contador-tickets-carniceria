"""Instala TotalizadorSAT desde el Contador (Configuración). Prueba: python test_totalizador.py

Siempre en el mismo lugar: su tarea diaria de Windows guarda la ruta del programa. Sus datos (e.firma cifrada, facturas)
están en %LOCALAPPDATA%\\TotalizadorSAT y aquí no se tocan.
"""
import hashlib
import json
import os
import subprocess

CARPETA = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "TotalizadorSAT")
PROGRAMA = os.path.join(CARPETA, "TotalizadorSAT.exe")
VERSION = os.path.join(CARPETA, "version.json")


def instalada():
    """{versionCode, versionName} de lo instalado desde aquí, o None."""
    try:
        with open(VERSION, encoding="utf-8") as f:
            return json.load(f) if os.path.exists(PROGRAMA) else None
    except (OSError, ValueError):
        return None


def acceso_directo():
    orden = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\\TotalizadorSAT.lnk');"
             "$s.TargetPath=$env:TOTALIZADOR;$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", orden], env={**os.environ, "TOTALIZADOR": PROGRAMA},
                   creationflags=0x08000000, timeout=60)


def instalar(v, descargar, progreso=lambda f: None, acceso=acceso_directo):
    """Descarga a un archivo aparte, revisa que llegó completo y hasta entonces reemplaza el programa."""
    os.makedirs(CARPETA, exist_ok=True)
    nuevo = PROGRAMA + ".nuevo"
    try:
        descargar(v["ruta"], nuevo, progreso)
        with open(nuevo, "rb") as f:
            if hashlib.sha256(f.read()).hexdigest() != v["sha256"]:
                raise ValueError("el archivo llegó incompleto o dañado; intenta otra vez")
        try:
            os.replace(nuevo, PROGRAMA)
        except PermissionError:
            raise ValueError("TotalizadorSAT está abierto: ciérralo e intenta otra vez") from None
    finally:
        if os.path.exists(nuevo):
            os.remove(nuevo)
    with open(VERSION, "w", encoding="utf-8") as f:
        json.dump({k: v[k] for k in ("versionCode", "versionName")}, f)
    acceso()
