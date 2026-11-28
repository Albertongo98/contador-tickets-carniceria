"""Saldo de la bolsa de recargas (portal del proveedor de tiempo aire), para avisar antes de quedarse sin saldo.

El portal pide captcha al entrar: una persona entra UNA vez en la ventana «Recargas» del Contador (WebView2) y el
Contador toma las cookies de esa sesión y descarga la página de saldos con urllib cada CADA segundos. No se recarga la
ventana: con la redirección del portal, pywebview se queda esperando su evento «loaded» (2.6). Si el portal regresa a
Login.aspx, la sesión caducó: hay que volver a entrar.
Aquí no hay usuario, contraseña ni CLABE (repo público): eso lo tiene la persona y PalmApp.
"""
import re
import urllib.request

PORTAL = "https://soporte.cedixvirtual.mx/soporte25multi"
SALDOS = f"{PORTAL}/Balance_Client_Direct.aspx"
CADA = 10 * 60  # ponytail: 10 min para que la sesión no caduque por inactividad; subirlo si el portal la aguanta más
UMBRAL = 500.0  # aviso a la dueña por debajo de esto (config.json: "umbral_recargas")
_FILA = re.compile(r"^\s*Recarga\s+\$\s*([\d,]+(?:\.\d+)?)\s*$", re.M | re.I)  # «Recarga	$3,012.50» (no «Otros Productos»)


def saldo_de(texto):
    """Página de saldos (HTML o texto visible) → saldo de la bolsa Recarga (float), o None si no viene la tabla."""
    texto = re.sub(r"<[^>]+>", "\n", texto or "").replace("&nbsp;", " ")
    m = _FILA.search(texto)
    return round(float(m.group(1).replace(",", "")), 2) if m else None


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
    print("ok")
