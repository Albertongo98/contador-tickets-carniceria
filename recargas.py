"""Saldo de la bolsa de recargas (portal del proveedor de tiempo aire), para avisar antes de quedarse sin saldo.

El portal pide captcha al entrar: una persona entra UNA vez en la ventana «Recargas» del Contador (WebView2) y el
Contador toma las cookies de esa sesión y descarga la página de saldos con urllib cada CADA segundos. No se recarga la
ventana: con la redirección del portal, pywebview se queda esperando su evento «loaded» (2.6). Si el portal regresa a
Login.aspx, la sesión caducó. Mientras nadie entre, el saldo se CALCULA: el último leído menos las recargas que eleventa
vendió desde entonces. Lo único que no ve son los depósitos: después de transferir hay que entrar una vez.
Aquí no hay usuario, contraseña ni CLABE (repo público): eso lo tiene la persona y PalmApp.
"""
import json
import os
import re
import urllib.request

PORTAL = "https://soporte.cedixvirtual.mx/soporte25multi"
SALDOS = f"{PORTAL}/Balance_Client_Direct.aspx"
CADA = 10 * 60  # ponytail: 10 min para que la sesión no caduque por inactividad; subirlo si el portal la aguanta más
DIAS = 15  # con una lectura más vieja que esto ya no se calcula: hay que entrar al portal
UMBRAL = 500.0  # aviso a la dueña por debajo de esto (config.json: "umbral_recargas")
_FILA = re.compile(r"^\s*Recarga\s+\$\s*([\d,]+(?:\.\d+)?)\s*$", re.M | re.I)  # «Recarga	$3,012.50» (no «Otros Productos»)


def saldo_de(texto):
    """Página de saldos (HTML o texto visible) → saldo de la bolsa Recarga (float), o None si no viene la tabla."""
    texto = re.sub(r"<[^>]+>", "\n", texto or "").replace("&nbsp;", " ")
    m = _FILA.search(texto)
    return round(float(m.group(1).replace(",", "")), 2) if m else None


def anotar(archivo, saldo, ultimo, ms, vendido):
    """Guarda la lectura real, de donde parte el cálculo. `diferencia`: lo leído contra lo calculado (depósitos o comisión)."""
    antes = _leer(archivo)
    dif = round(saldo - (antes["saldo"] - vendido), 2) if antes and vendido is not None else None
    with open(archivo, "w", encoding="utf-8") as f:
        json.dump({"saldo": saldo, "id": ultimo, "en": ms, "diferencia": dif}, f)


def _leer(archivo):
    try:
        with open(archivo, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def calcular(lectura, vendido, ms):
    """Saldo calculado, o None si ya no es de fiar (lectura vieja, o se vendió más de lo que había: hubo un depósito)."""
    if not lectura or ms - lectura["en"] > DIAS * 86_400_000:
        return None
    saldo = round(lectura["saldo"] - vendido, 2)
    return saldo if saldo >= 0 else None


def caducada(url):
    return "login.aspx" in (url or "").lower()


def cabecera(cookies):
    """Cookies de pywebview (lista de http.cookies.SimpleCookie) → valor del encabezado Cookie."""
    return "; ".join(f"{k}={m.value}" for c in cookies for k, m in c.items())


def leer(cookie):
    """(caducó, saldo) con la sesión de la ventana. Lanza la excepción de urllib si no hay conexión."""
    req = urllib.request.Request(SALDOS, headers={"Cookie": cookie, "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
    with urllib.request.urlopen(req, timeout=30) as r:  # sigue la redirección a Login.aspx si caducó
        if caducada(r.geturl()):
            return True, None
        return False, saldo_de(r.read().decode("utf-8", "replace"))


if __name__ == "__main__":
    pagina = "Lista de Saldos:\n\nBolsa\tSaldo\nRecarga\t$3,012.50\nOtros Productos\t$24.50\n\nRegresar"
    assert saldo_de(pagina) == 3012.50
    html = ('<span>Recargas: 000000000000000000</span><table><tr><td>Bolsa</td><td>Saldo</td></tr>'
            '<tr><td>Recarga</td><td>$3,012.50</td></tr><tr><td>Otros Productos</td><td>$24.50</td></tr></table>')
    assert saldo_de(html) == 3012.50, "en HTML: la fila Recarga, no la CLABE del encabezado"
    assert saldo_de("<td>Recarga</td>\r\n<td align='right'>$&nbsp;480</td>") == 480.0
    assert saldo_de("Otros Productos\t$24.50") is None and saldo_de(None) is None
    assert caducada(f"{PORTAL}/Login.aspx?ReturnUrl=%2f") and not caducada(SALDOS)
    from http.cookies import SimpleCookie
    assert cabecera([SimpleCookie("TRMSId=abc"), SimpleCookie(".ASPXAUTH=xyz")]) == "TRMSId=abc; .ASPXAUTH=xyz"
    import tempfile
    a = tempfile.mktemp()
    anotar(a, 3000.0, 100, 1000, None)
    assert calcular(_leer(a), 850.0, 2000) == 2150.0
    assert calcular(_leer(a), 3100.0, 2000) is None, "se vendió más de lo que había: ya depositaron"
    assert calcular(_leer(a), 0.0, 16 * 86_400_000) is None and calcular(None, 0.0, 1) is None
    anotar(a, 4150.0, 130, 3000, 850.0)
    assert _leer(a) == {"saldo": 4150.0, "id": 130, "en": 3000, "diferencia": 2000.0}, "depositaron 2,000"
    os.remove(a)
    print("ok")
