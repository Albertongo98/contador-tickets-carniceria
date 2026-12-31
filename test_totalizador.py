"""python test_totalizador.py — instalar TotalizadorSAT desde el Contador, en una carpeta temporal."""
import hashlib
import os
import tempfile

import totalizador as T

with tempfile.TemporaryDirectory() as d:
    T.CARPETA, T.PROGRAMA, T.VERSION = d, os.path.join(d, "TotalizadorSAT.exe"), os.path.join(d, "version.json")

    def baja(datos):
        def f(ruta, destino, progreso):
            with open(destino, "wb") as a:
                a.write(datos)
        return f

    def v(code, datos):
        return {"ruta": "x", "versionCode": code, "versionName": str(code), "sha256": hashlib.sha256(datos).hexdigest()}

    accesos = []
    assert T.instalada() is None
    T.instalar(v(30, b"uno"), baja(b"uno"), acceso=lambda: accesos.append(1))
    assert T.instalada()["versionCode"] == 30 and accesos == [1]
    try:
        T.instalar(v(31, b"dos"), baja(b"do"), acceso=lambda: None)
        raise SystemExit("aceptó un archivo incompleto")
    except ValueError:
        pass
    assert open(T.PROGRAMA, "rb").read() == b"uno" and T.instalada()["versionCode"] == 30, "la anterior sigue sirviendo"
    with open(T.PROGRAMA, "rb"):  # abierto: Windows no deja reemplazarlo
        try:
            T.instalar(v(31, b"dos"), baja(b"dos"), acceso=lambda: None)
            raise SystemExit("reemplazó un programa abierto")
        except ValueError as e:
            assert "abierto" in str(e)
    assert sorted(os.listdir(d)) == ["TotalizadorSAT.exe", "version.json"], "sin restos"
print("totalizador: ok")
