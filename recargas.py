"""Saldo de la bolsa de recargas (portal del proveedor de tiempo aire), para avisar antes de quedarse sin saldo.

El portal pide captcha al entrar: una persona entra UNA vez en la ventana «Recargas» del Contador (la sesión queda en
el perfil de WebView2, %APPDATA%\\ContadorTickets\\webview) y el Contador lee la tabla «Lista de Saldos» cada
CADA segundos con esa sesión. Si el portal regresa a Login.aspx, la sesión caducó: hay que volver a entrar.
Aquí no hay usuario, contraseña ni CLABE (repo público): eso lo tiene la persona y PalmApp.
"""
import re

PORTAL = "https://soporte.cedixvirtual.mx/soporte25multi"
SALDOS = f"{PORTAL}/Balance_Client_Direct.aspx"
CADA = 10 * 60  # ponytail: 10 min para que la sesión no caduque por inactividad; subirlo si el portal la aguanta más
UMBRAL = 500.0  # aviso a la dueña por debajo de esto (config.json: "umbral_recargas")
_FILA = re.compile(r"^\s*Recarga\s+\$\s*([\d,]+(?:\.\d+)?)\s*$", re.M | re.I)  # «Recarga	$3,012.50» (no «Otros Productos»)


def saldo_de(texto):
    """Texto visible de Balance_Client_Direct.aspx → saldo de la bolsa Recarga (float), o None si no viene la tabla."""
    m = _FILA.search(texto or "")
    return round(float(m.group(1).replace(",", "")), 2) if m else None


def caducada(url):
    return "login.aspx" in (url or "").lower()


if __name__ == "__main__":
    pagina = "Lista de Saldos:\n\nBolsa\tSaldo\nRecarga\t$3,012.50\nOtros Productos\t$24.50\n\nRegresar"
    assert saldo_de(pagina) == 3012.50
    assert saldo_de("Recarga\t$ 480\n") == 480.0
    assert saldo_de("Otros Productos\t$24.50") is None and saldo_de(None) is None
    assert caducada(f"{PORTAL}/Login.aspx?ReturnUrl=%2f") and not caducada(SALDOS)
    print("ok")
