"""Contador de Tickets · Carnicería — programa de la caja (interfaz web en ventana nativa, pywebview + WebView2).

Ventanas:
  · widget  — tarjeta flotante, siempre encima: la cajera le da un clic, escanea el control (HHmmss-folio) y el
              programa le regresa el foco a eleventa solo. Muestra cuántos tickets van en camino.
  · completa — vista "Escáner" (sin datos) y vista "Tablero" (por revisar en cámaras, lista del día, fuentes).
Cada minuto (y con cada escaneo) cruza la tablet (PalmApp) con lo cobrado en eleventa; lo que hay que revisar le
llega a la dueña en PalmApp. La interfaz está en ui/index.html; aquí solo vive la lógica y la API para la página.
Uso: app.py [--completa]   (por omisión abre el widget)
"""
import ctypes
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import winreg
import winsound
from ctypes import wintypes
from datetime import datetime, timedelta

import webview

import apagado as A
import arranque as E
import cambios as C
import catalogo as K
import mensajes as M
import quietos as Q
import surtido as S
import recibido
import recargas as R
import reporte
import totalizador as T
import verificar as V
from registro import Registro

VERSION, VERSION_CODE = "2.16", 36  # al publicar: subirlos y usar tools/publicar_version.py de PalmApp (app "contador")
CADA = 60  # segundos entre revisiones automáticas
CADA_VERSION = 6 * 3600  # buscar actualizaciones al abrir y cada 6 h
CONTROL = re.compile(r"^(\d{6})\D(\d{1,5})$")  # HHmmss-folio (el lector puede mandar ' en vez de -)
UI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "index.html")
V_UI = f"&v={VERSION_CODE}"  # sin esto WebView2 sigue mostrando días la página de la versión anterior (caché; pasó con la 2.8)
TAMANOS = {"chico": (300, 94), "mediano": (380, 119), "grande": (480, 150)}  # recuadro flotante (Configuración)
TAM_COMPLETA = (1000, 680)  # la primera vez; después se abre como la dejaron (ventana.json)
OPACIDAD_REPOSO = 0.82  # widget en reposo (config: "transparencia_widget"); al pasar el mouse o con foco: opaco

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
NOMBRE_RUN = "ContadorTicketsLaPalma"
user32 = ctypes.windll.user32
user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
user32.MonitorFromPoint.restype = wintypes.HMONITOR
dwmapi = ctypes.windll.dwmapi


def script_actualizar(pid, nuevo, prog, tmp):
    """.bat que espera a que este proceso se cierre, copia la versión nueva encima del programa (sin borrar nada más),
    lo vuelve a abrir y se limpia."""
    # Rutas completas (otro find/timeout en el PATH, p. ej. el de Git, rompe la espera) y ping como pausa: timeout.exe
    # falla sin consola, y el .bat corre sin ventana.
    s32 = r"%SystemRoot%\System32"
    return (f'@echo off\r\n:espera\r\n{s32}\\tasklist.exe /FI "PID eq {pid}" | {s32}\\find.exe "{pid}" >nul && '
            f'({s32}\\PING.EXE -n 2 127.0.0.1 >nul & goto espera)\r\n'
            f'robocopy "{nuevo}" "{prog}" /E /R:5 /W:1 /NFL /NDL /NJH /NJS >nul\r\n'
            f'start "" "{os.path.join(prog, "SistemaTickets.exe")}"\r\n'
            f'rmdir /s /q "{tmp}"\r\ndel "%~f0"\r\n')


def autoinicio_activo():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as k:
            winreg.QueryValueEx(k, NOMBRE_RUN)
        return True
    except OSError:
        return False


def poner_autoinicio(activo):
    """Abrir el widget al iniciar sesión en Windows (registro "Run" del usuario: no pide administrador)."""
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as k:
        if activo:
            winreg.SetValueEx(k, NOMBRE_RUN, 0, winreg.REG_SZ, f'"{sys.executable}" --inicio')
        else:
            try:
                winreg.DeleteValue(k, NOMBRE_RUN)
            except FileNotFoundError:
                pass


def _primer_arranque():
    """Instalado (.exe): la primera vez se registra para abrir con Windows. Después manda el interruptor de Configuración."""
    if not getattr(sys, "frozen", False):
        return  # en desarrollo no se registra el python de pruebas
    if autoinicio_activo():
        poner_autoinicio(True)  # antes de la 2.10 se registraba sin --inicio
    marca = os.path.join(V.carpeta(), "autoinicio.hecho")
    if not os.path.exists(marca):
        try:
            poner_autoinicio(True)
            open(marca, "w").close()
        except OSError:
            pass


def _es_nuestra(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value == os.getpid()


class Contador:
    """La lógica (sin ventanas). Sus métodos públicos son la API que llama la página (window.pywebview.api)."""

    def __init__(self):
        try:
            self._cfg = V.config()
            self._error_cfg = ""
        except Exception as e:
            self._cfg, self._error_cfg = {}, f"No se pudo leer config.json ({e})"
        self._registro = Registro(os.path.join(V.carpeta(), "contador.db"))
        self._palmapp = None
        if self._cfg.get("api_key"):
            from palmapp import PalmApp
            self._palmapp = PalmApp(self._cfg["api_key"], os.path.join(V.carpeta(), "palmapp_sesion.json"))
        self._filas, self._fuentes, self._folios_tablet, self._actualizado = [], {}, None, None
        self._ultimo = {"n": 0, "texto": "", "tipo": "listo"}
        self._despertar = threading.Event()
        self._ajena = None  # última ventana de otro programa con el foco (eleventa)
        self._widget = self._completa = None
        self._saliendo = False
        self._nueva, self._actualizando = None, None  # versión publicada más nueva; texto del avance al actualizar
        self._totalizador = {"texto": "", "nueva": None, "ocupado": False}  # nueva: versión publicada más nueva que la instalada
        threading.Thread(target=self._ciclo, daemon=True).start()
        threading.Thread(target=self._vigilar_foco, daemon=True).start()
        threading.Thread(target=self._vigilar_version, daemon=True).start()
        self._cedix, self._cedix_visible, self._cedix_listo = None, False, threading.Event()
        self._cookie_cedix = ""
        self._despertar_recargas = threading.Event()
        self._recargas = {"texto": "Recargas: consultando…", "mal": False}  # chip del Tablero
        self._recargas_bajo = False  # ya se avisó esta bajada (vuelve a avisar si sube y baja otra vez, o al reiniciar)
        threading.Thread(target=self._vigilar_recargas, daemon=True).start()
        self._mensajes = M.Mensajes(self._palmapp) if self._palmapp else None
        self._personas = []
        threading.Thread(target=self._vigilar_mensajes, daemon=True).start()
        self._catalogo = {"texto": "Productos: consultando…", "mal": False}  # chip del Tablero
        self._ventas = {}  # días de venta ya enviados a PalmApp
        self._vendido, self._propios = {}, {}  # productos por día ya enviados; lo que pusieron en PalmApp (departamentos y servicios sin costo)
        self._despertar_catalogo = threading.Event()
        self._costos_avisados = None
        self._etiquetas = None  # (día, precios) de la última comparación con las etiquetas impresas
        self._parados = (None, {})  # día, {id: sin venderse ni surtirse}
        self._quietos = (None, {}, None)  # día, {id: quieto}, códigos libres
        self._recibido, self._dichos, self._avisados = {}, {}, set()  # altas de mercancía por día; quién trae qué, según PalmApp; avisos ya mandados
        self._surtido = (None, {})  # día, {id: cuánto se vende, entradas y si conviene contarlo}
        threading.Thread(target=self._vigilar_catalogo, daemon=True).start()
        self._cambios = {"texto": "", "mal": False}  # chip del Tablero
        threading.Thread(target=self._vigilar_cambios, daemon=True).start()
        self._apagado = {"texto": "", "a_las": None}  # a_las: hora programada, mientras se puede cancelar
        self._no_apagar = None  # día de venta en que alguien tocó «No apagar hoy»
        threading.Thread(target=self._vigilar_apagado, daemon=True).start()
        self._arranque = {"texto": "", "reinicia": False}
        if "--inicio" in sys.argv and self._cfg.get("abrir_eleventa"):  # solo al prender; no si reabren el Contador a mediodía
            threading.Thread(target=self._abrir_eleventa, daemon=True).start()

    # --- Actualizaciones (Storage + config/versiones de PalmApp) -----------------------------------------------
    def _vigilar_version(self):
        import time
        while True:
            self.buscar_actualizacion()
            time.sleep(CADA_VERSION)

    def buscar_actualizacion(self):
        if not (self._palmapp and self._palmapp.conectado):
            return {"ok": False, "mensaje": "Primero conecta esta caja con PalmApp (Tablero)."}
        try:
            v = self._palmapp.version_publicada("contador")
            t = self._palmapp.version_publicada("totalizadorsat")
            self._totalizador["nueva"] = t["versionName"] if t and T.instalada() and t["versionCode"] > T.instalada()["versionCode"] else None
        except Exception as e:
            return {"ok": False, "mensaje": f"No se pudo revisar: {e}"}
        self._nueva = v if v and v.get("versionCode", 0) > VERSION_CODE else None
        if self._nueva:
            return {"ok": True, "mensaje": f"Hay versión nueva: {self._nueva['versionName']}", "nueva": self._nueva}
        return {"ok": True, "mensaje": f"Ya tienes la versión más nueva ({VERSION})."}

    def actualizar(self):
        """Descarga el zip, revisa que llegó completo (sha256), se cierra y un .bat copia la versión nueva encima del
        programa y lo vuelve a abrir. Los datos (%APPDATA%\\ContadorTickets) no se tocan."""
        if not getattr(sys, "frozen", False):
            return {"ok": False, "mensaje": "Solo se actualiza el programa instalado (SistemaTickets.exe)."}
        if not self._nueva or self._actualizando:
            return {"ok": False, "mensaje": "No hay actualización pendiente."}
        threading.Thread(target=self._actualizar, args=(self._nueva,), daemon=True).start()
        return {"ok": True, "mensaje": "Descargando…"}

    def _actualizar(self, v):
        import hashlib, shutil, time, zipfile
        tmp = None
        try:
            tmp = tempfile.mkdtemp(prefix="ContadorTickets_")
            zip_ = os.path.join(tmp, "nuevo.zip")
            self._palmapp.descargar(v["ruta"], zip_, lambda f: setattr(self, "_actualizando", f"Descargando {f:.0%}"))
            with open(zip_, "rb") as f:
                if v.get("sha256") and hashlib.sha256(f.read()).hexdigest() != v["sha256"]:
                    raise ValueError("el archivo llegó incompleto o dañado")
            self._actualizando = "Instalando…"
            zipfile.ZipFile(zip_).extractall(os.path.join(tmp, "nuevo"))
            nuevo = next(r for r, _, fs in os.walk(os.path.join(tmp, "nuevo")) if "SistemaTickets.exe" in fs)
            prog, pid = V.programa(), os.getpid()
            bat = os.path.join(tempfile.gettempdir(), f"actualizar_contador_{pid}.bat")
            with open(bat, "w", encoding="mbcs") as f:
                f.write(script_actualizar(pid, nuevo, prog, tmp))
            subprocess.Popen(["cmd", "/c", bat], creationflags=0x08000000 | 0x00000200)  # sin ventana, grupo aparte
            time.sleep(0.5)
            self.salir()
        except Exception as e:
            self._actualizando = None
            self._ultimo = {"n": self._ultimo["n"] + 1, "tipo": "error", "texto": f"No se pudo actualizar: {e}"}
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)

    # --- TotalizadorSAT (totalizador.py): se instala desde Configuración ---------------------------------------------
    def totalizador(self):
        """Botón de Configuración: instala, actualiza o abre TotalizadorSAT, lo que toque."""
        if self._totalizador["ocupado"]:
            return
        if T.instalada() and not self._totalizador["nueva"]:
            os.startfile(T.PROGRAMA)
            return
        self._totalizador.update(ocupado=True, texto="Descargando…")
        threading.Thread(target=self._instalar_totalizador, daemon=True).start()

    def _instalar_totalizador(self):
        try:
            if not (self._palmapp and self._palmapp.conectado):
                raise ValueError("primero conecta esta caja con PalmApp (Tablero)")
            v = self._palmapp.version_publicada("totalizadorsat")
            if not v:
                raise ValueError("todavía no está publicado")
            T.instalar(v, self._palmapp.descargar, lambda f: self._totalizador.update(texto=f"Descargando {f:.0%}"))
            self._totalizador.update(nueva=None, texto="Listo: quedó en el escritorio.")
            os.startfile(T.PROGRAMA)
        except Exception as e:
            self._totalizador["texto"] = f"No se pudo instalar: {e}"
        self._totalizador["ocupado"] = False

    # --- Revisión en segundo plano ------------------------------------------------------------------------------
    def _ciclo(self):
        while True:
            self._revisar()
            self._despertar.wait(CADA)
            self._despertar.clear()

    def _revisar(self):
        dia = V.ahora_juarez().date()
        try:
            filas, fuentes, tablet = V.cargar(self._cfg, self._palmapp, self._registro.escaneados(dia),
                                              self._registro.revisados(dia), dia)
        except Exception as e:  # nunca tumbar el Contador
            self._fuentes = {"tablet": f"error: {e}"}
            return
        self._filas, self._fuentes = filas, fuentes
        self._folios_tablet = None if tablet is None else {t["folio"] for t in tablet}
        self._actualizado = V.ahora_juarez().strftime("%H:%M")
        # Solo con eleventa leído: sin él, todo lo no escaneado parecería faltante (avisos falsos a la dueña).
        if fuentes.get("eleventa") is not True or not self._palmapp:
            return
        ya = self._registro.avisados(dia)
        limite = (V.ahora_juarez() - V.AVISO_DUENA).strftime("%H:%M:%S")  # impreso antes de esto (mismo día, HH:MM:SS)
        for a in filas:
            # A la dueña hasta AVISO_DUENA: entre GRACIA y eso, solo el Tablero (casi siempre se cobra en ese rato).
            if a["estado"] in V.ALARMAS and a["folio"] not in ya and a["hora"] and a["hora"] <= limite:
                try:
                    self._palmapp.avisar_duena(
                        f"carniceria_{dia}_{a['folio']:03d}", f"⚠ Carnicería: ticket {a['estado'].lower()}",
                        f"Folio {a['folio']:03d} · ${a['total']:.2f} · impreso {a['hora']} · "
                        f"cámaras {a['camaras']} · {a['productos']}")
                    self._registro.avisado(dia, a["folio"])
                except Exception:
                    pass  # se reintenta en la siguiente revisión

    # --- Saldo de la bolsa de recargas (recargas.py) ---------------------------------------------------------------
    def _vigilar_recargas(self):
        # Este hilo arranca antes que las ventanas (2.5 se saltaba la primera vuelta y esperaba 10 min): esperar a que
        # exista la del portal y termine su primera carga.
        while self._cedix is None and not self._saliendo:
            time.sleep(1)
        self._cedix_listo.wait(60)
        while not self._saliendo:
            # Con la ventana abierta alguien está entrando al portal: se lee al cerrarla.
            if not self._cedix_visible:
                try:
                    self._revisar_recargas()
                except Exception as e:  # nunca tumbar el Contador; si ya se leyó el saldo, que se siga viendo
                    t = self._recargas["texto"].split(" · ")[0]
                    self._recargas = {"texto": (t + " · " if t.startswith("Recargas $") else "Recargas ✗ ") + str(e)[:60], "mal": True}
            self._despertar_recargas.wait(R.CADA)
            self._despertar_recargas.clear()

    def _revisar_recargas(self):
        # La ventana solo sirve para entrar (captcha); se lee con urllib usando sus cookies (ver recargas.py).
        try:
            self._cookie_cedix = R.cabecera(self._cedix.get_cookies()) or self._cookie_cedix
        except Exception:
            pass  # pywebview no respondió: se usan las cookies de la vez anterior
        archivo = os.path.join(V.carpeta(), "recargas.json")
        lectura = R._leer(archivo)
        ultimo = vendido = None  # antes de leer el portal: una venta en medio se resta de más, nunca de menos
        try:
            import eleventa
            con = V.conectar_eleventa(self._cfg)
            try:
                ultimo, vendido = eleventa.recargas(con, lectura and lectura["id"])
            finally:
                con.close()
        except Exception:
            pass  # sin eleventa solo se puede leer el portal
        caduco, saldo = R.leer(self._cookie_cedix)
        ahora = V.ahora_juarez()
        ms, dia = int(time.time() * 1000), ahora.date()  # ahora_juarez no trae zona: el ms sale del reloj real
        umbral = float(self._cfg.get("umbral_recargas", R.UMBRAL))
        calculado = R.calcular(lectura, vendido, ms) if caduco and vendido is not None else None
        if caduco and calculado is None:
            self._recargas = {"texto": "Recargas ✗ entra al portal (toca aquí)", "mal": True}
            if not self._enviar_recargas():
                return
            self._palmapp.guardar_recargas({"ok": False, "error": "sesión caducada", "revisadoEn": ms, "umbral": umbral})
            self._palmapp.avisar_duena(f"recargas_sesion_{dia}", "📱 Recargas: no se pudo leer el saldo",
                                       "Caducó la sesión del portal de recargas. En la PC de la caja: Contador → Tablero → "
                                       "«Recargas ✗» y entra con el usuario de la tienda.", tag="iphone")
            return
        if caduco:
            saldo = calculado
        elif saldo is None:
            raise ValueError("no se encontró el saldo en la página")
        elif ultimo is not None:
            R.anotar(archivo, saldo, ultimo, ms, vendido if lectura else None)
        self._recargas = {"texto": f"Recargas {'≈ ' if caduco else ''}${saldo:,.2f}", "mal": saldo < umbral}
        if not self._enviar_recargas():
            return
        self._palmapp.guardar_recargas({"saldo": saldo, "ok": True, "error": "", "revisadoEn": ms, "umbral": umbral, "calculado": caduco,
                                        "consultadoEn": lectura["en"] if caduco else ms})
        if saldo >= umbral:
            self._recargas_bajo = False
        elif not self._recargas_bajo:
            self._palmapp.avisar_duena(f"recargas_{dia}_{ahora:%H%M}", "📱 Recargas: queda poco saldo",
                                       f"Quedan ${saldo:,.2f} en la bolsa de recargas (aviso a menos de ${umbral:,.0f}). "
                                       "Transfiere a la CLABE de recargas: PalmApp → Dinero → Recargas."
                                       + (" Después, en la caja, hay que entrar una vez al portal para ver el saldo nuevo." if caduco else ""), tag="iphone")
            self._recargas_bajo = True

    # --- Mensajes de PalmApp (mensajes.py) ---------------------------------------------------------------------------
    def _vigilar_mensajes(self):
        ultimo, veces, sonado, personas = None, 0, 0, 0
        while not self._saliendo:
            try:
                if self._mensajes and self._palmapp.conectado:
                    if time.time() - personas > 3600:
                        self._personas, personas = self._mensajes.personas(), time.time()
                    self._mensajes.vuelta()
                    r = self._mensajes.resumen()
                    if r["id"] != ultimo:
                        ultimo, veces, sonado = r["id"], 0, 0
                    # Suena al llegar y cada minuto, cinco veces, mientras nadie lo lea.
                    if r["n"] and veces < 5 and time.time() - sonado > 60:
                        veces, sonado = veces + 1, time.time()
                        winsound.PlaySound("SystemExclamation", winsound.SND_ALIAS | winsound.SND_ASYNC)
            except Exception:
                pass  # sin internet: se reintenta en la siguiente vuelta; nunca tumbar el Contador
            time.sleep(M.CADA)

    def mensajes(self):
        return {"personas": self._personas, "conversaciones": self._mensajes.conversaciones() if self._mensajes else {}}

    def enviar_mensaje(self, para, texto):
        try:
            if not (self._mensajes and self._palmapp.conectado):
                raise ValueError("Primero conecta esta caja con PalmApp (Tablero).")
            self._mensajes.enviar(para, texto or "")
            return {"ok": True, "mensaje": "Enviado"}
        except Exception as e:
            return {"ok": False, "mensaje": f"No se envió: {e}"}

    def leer_mensajes(self, con):
        try:
            self._mensajes.leido(con)
        except Exception:
            pass  # sin internet: sigue como no leído y se reintenta

    def ocultar_mensaje(self, id_):
        self._mensajes.ocultar(id_)

    # --- Catálogo de eleventa para PalmApp (catalogo.py) -----------------------------------------------------------
    def _vigilar_catalogo(self):
        meses = {}    # resumen de ventas por mes ya enviado
        subidos = {}  # lo ya publicado; al reiniciar se sube todo otra vez (~50 documentos)
        while not self._saliendo:
            try:
                self._publicar_catalogo(subidos, self._ventas, meses)
            except Exception as e:  # nunca tumbar el Contador: se reintenta en la siguiente vuelta
                self._catalogo = {"texto": f"Productos ✗ {str(e)[:60]}", "mal": True}
            self._despertar_catalogo.wait(K.CADA)
            self._despertar_catalogo.clear()

    def _publicar_catalogo(self, subidos, ventas, meses):
        if not (self._palmapp and self._palmapp.conectado and self._cfg.get("eleventa")):
            self._catalogo = {"texto": "Productos · sin PalmApp", "mal": True}
            return
        import eleventa
        con = V.conectar_eleventa(self._cfg)
        try:
            productos, error = eleventa.productos(con), ""
            hoy = V.ahora_juarez().date()
            if self._quietos[0] != hoy:  # una vez al día, al prender
                try:
                    self._quietos = (hoy, *Q.revisar(con, hoy))
                except Exception as e:  # se queda lo de ayer y se reintenta en la siguiente vuelta
                    error = f" · Sin movimiento ✗ {str(e)[:60]}"
            if self._parados[0] != hoy:
                try:
                    archivo_p = os.path.join(V.carpeta(), "parados.json")
                    try:
                        with open(archivo_p, encoding="utf-8") as f:
                            antes = {int(k): v for k, v in json.load(f).items()}
                    except (OSError, ValueError):
                        antes = {}
                    self._parados = (hoy, Q.parados(con, productos, hoy, antes))
                    with open(archivo_p, "w", encoding="utf-8") as f:
                        json.dump(self._parados[1], f)
                except Exception as e:
                    error += f" · Parado ✗ {str(e)[:60]}"
            try:
                propios = self._palmapp.leer("deptosProductos/lista") or {}
                self._dichos = {k: propios.get(k, {}) for k in ("proveedores", "proveedorDepto")}
                propios = {k: propios.get(k, {}) for k in ("productos", "servicios")}
                if propios != self._propios:  # cambió alguno: se vuelve a mandar la semana con el departamento bueno
                    self._propios = propios
                    ventas.clear(); self._vendido.clear()
            except Exception as e:  # sin esto se sigue con los que ya había
                error += f" · Departamentos ✗ {str(e)[:60]}"
            if self._surtido[0] != hoy:
                try:
                    self._surtido = (hoy, S.calcular(con, productos, hoy))
                except Exception as e:
                    error += f" · Surtido ✗ {str(e)[:60]}"
            archivo = os.path.join(V.carpeta(), "departamentos.json")
            deptos = {}
            if os.path.exists(archivo):
                with open(archivo, encoding="utf-8") as f:
                    deptos = json.load(f)
            deptos.update(self._propios.get("productos", {}))
            servicios = set(self._propios.get("servicios", {}))
            guardar, ahora, ms = self._palmapp.guardador(), V.ahora_juarez(), int(time.time() * 1000)
            try:
                if deptos:  # PC nueva: la primera vuelta apenas los calcula («Ventas», abajo)
                    reporte.publicar_vendido(con, self._vendido, guardar, ahora, ms, deptos, servicios)
            except Exception as e:
                error += f" · Vendido ✗ {str(e)[:60]}"
            for p in productos:
                p["quieto"], p["depto"], p["semana"] = self._quietos[1].get(p["id"]), deptos.get(p["codigo"]), None
                p["parado"] = self._parados[1].get(p["id"])
                p.update(self._surtido[1].get(p["id"]) or {"porDia": None, "contar": None})
            vendidos = {x["codigo"] for d, items in self._vendido.items() if d > hoy - timedelta(days=8) for x in items}
            faltan = [p for p in K.sin_costo_real(productos, servicios) if p["codigo"] in vendidos]
            for p in faltan + [p for p in productos if p["codigo"] in vendidos and not p["depto"]]:
                p["semana"] = True
            K.publicar(productos, subidos, guardar, ms)
            if self._quietos[2] and subidos.get("productosCosto/codigos") != self._quietos[2]:
                guardar("productosCosto/codigos", self._quietos[2])
                subidos["productosCosto/codigos"] = self._quietos[2]
            self._catalogo = {"texto": f"Productos {len(productos):,} · {ahora:%H:%M}{error}", "mal": bool(error)}
            for nombre, enviar in (  # aparte cada uno: si uno falla, lo demás ya quedó al día
                    ("Ventas", lambda: reporte.publicar(con, ventas, guardar, ahora, ms, archivo, self._propios.get("productos"))),
                    ("Etiquetas", lambda: self._revisar_etiquetas(productos, ahora, ms)),
                    ("Costos", lambda: self._avisar_costos(faltan, hoy)),
                    ("Recibido", lambda: self._publicar_recibido(con, productos, deptos, guardar, ahora, ms)),
                    ("Semana", lambda: self._avisar_semana(ahora)),
                    ("Resumen", lambda: reporte.publicar_meses(con, meses, guardar, ahora, ms)),
                    ("Inventario", lambda: self._avisar_inventario(productos, ms))):
                try:
                    enviar()
                except Exception as e:
                    self._catalogo = {"texto": self._catalogo["texto"] + f" · {nombre} ✗ {str(e)[:60]}", "mal": True}
        finally:
            con.close()

    # --- Cambios de productos pedidos en PalmApp (cambios.py) -------------------------------------------------------
    def _vigilar_cambios(self):
        while not self._saliendo:
            if not self._cfg.get("cambiar_productos"):
                self._cambios = {"texto": "", "mal": False}
            elif self._palmapp and self._palmapp.conectado:
                try:
                    si, no = C.vuelta(self._palmapp, lambda: V.conectar_eleventa(self._cfg), datetime.now)
                    if si or no:
                        self._cambios = {"texto": f"Cambios: {si} hechos" + (f", {no} no se pudieron" if no else "") + f" · {datetime.now():%H:%M}", "mal": bool(no)}
                        self._despertar_catalogo.set()  # PalmApp ve el precio nuevo de una vez
                    elif self._cambios["mal"] or not self._cambios["texto"]:
                        self._cambios = {"texto": "Cambios desde PalmApp: al día", "mal": False}
                except Exception as e:  # nunca tumbar el Contador: lo pendiente se reintenta
                    self._cambios = {"texto": f"Cambios ✗ {str(e)[:60]}", "mal": True}
            time.sleep(C.CADA)

    def cambiar_productos(self, activo):
        """Interruptor de Configuración. Solo en la Caja Principal: con dos computadoras prendidas se aplicaría dos veces."""
        if activo and not A.respaldos(A.carpetas(self._cfg.get("respaldos"))):
            return {"ok": False, "mensaje": "En esta computadora no hay respaldos de eleventa. Actívalo solo en la Caja Principal."}
        cfg = {**self._cfg, "cambiar_productos": bool(activo)}
        try:
            V.guardar_config(cfg)
        except OSError as e:
            return {"ok": False, "mensaje": f"No se pudo guardar: {e}"}
        self._cfg = cfg
        return {"ok": True, "mensaje": "Lo que pidan en PalmApp se cambia en eleventa" if activo else "PalmApp ya no cambia productos en eleventa"}

    # --- Abrir eleventa al prender la PC (arranque.py) --------------------------------------------------------------
    def _abrir_eleventa(self):
        try:
            self._arrancar(os.path.join(V.carpeta(), "reinicio.txt"))
        except Exception as e:  # nunca tumbar el Contador
            self._arranque = {"texto": f"eleventa: ábrelo a mano ({str(e)[:50]})", "reinicia": False}

    def _arrancar(self, marca):
        inicio, orden, abierto, mensaje, permiso, vistas = time.monotonic(), None, None, None, False, []
        hace = lambda t: None if t is None else time.monotonic() - t
        while not self._saliendo:
            base = False
            if orden is None and abierto is None:
                self._arranque = {"texto": "eleventa: esperando su base de datos", "reinicia": False}
                try:
                    V.conectar_eleventa(self._cfg).close()
                    base = True
                except Exception:
                    pass
            if A.procesos(os.path.basename(E.PROGRAMA)):
                abierto = abierto or time.monotonic()
                vistas = E.ventanas()
                mensaje = (mensaje or time.monotonic()) if E.solo_mensaje(vistas) else None
            else:
                abierto = mensaje = None
            previo = time.time() - os.path.getmtime(marca) if os.path.exists(marca) else None
            que = E.decidir(hace(inicio), base, hace(orden), hace(abierto), hace(mensaje), previo)
            if que == "LISTO":
                self._arranque = {"texto": "", "reinicia": False}
                return
            if que == "ABRIR":
                orden = time.monotonic()
                self._arranque = {"texto": "Abriendo eleventa…", "reinicia": False}
                permiso = not E.abrir()
                if permiso:
                    E.abrir_pidiendo_permiso()
            elif orden is not None and abierto is None and not permiso and hace(orden) > E.PERMISO:
                permiso = True
                E.abrir_pidiendo_permiso()
            elif que in ("REINICIAR", "FALLO"):
                with open(marca if que == "REINICIAR" else marca + ".fallo", "w", encoding="utf-8") as f:
                    f.write(f"{V.ahora_juarez()} base={'sí' if orden is not None or abierto is not None else 'no'} ventanas={vistas}")  # para saber qué pasó
                if que == "REINICIAR" and E.reiniciar():
                    self._arranque = {"texto": "eleventa no abrió", "reinicia": True}
                else:
                    self._arranque = {"texto": "eleventa ✗ no abrió ni reiniciando: avisa a Beto", "reinicia": False}
                    if self._palmapp and self._palmapp.conectado:
                        self._palmapp.avisar_duena(f"eleventa_{V.ahora_juarez().date()}", "eleventa no abre en la caja",
                                                   "La computadora ya se reinició una vez y sigue sin abrir. Hay que revisarla.", "x")
                self.abrir("tablero")
                return
            time.sleep(3)

    def abrir_eleventa(self, activo):
        """Interruptor de Configuración. Al activarlo Windows pide permiso de administrador una sola vez."""
        if activo and not os.path.isfile(E.PROGRAMA):
            return {"ok": False, "mensaje": "En esta computadora no está instalado eleventa."}
        if activo and not E.crear_tarea():
            return {"ok": False, "mensaje": "Faltó aceptar el permiso de administrador. Inténtalo otra vez."}
        cfg = {**self._cfg, "abrir_eleventa": bool(activo)}
        try:
            V.guardar_config(cfg)
            if activo and getattr(sys, "frozen", False):
                poner_autoinicio(True)  # sin el Contador al iniciar, no hay quien lo abra
        except OSError as e:
            return {"ok": False, "mensaje": f"No se pudo guardar: {e}"}
        self._cfg = cfg
        return {"ok": True, "mensaje": "eleventa se abrirá al prender la computadora" if activo else "eleventa ya no se abrirá sola"}

    def no_reiniciar(self):
        if not A.cancelar():
            return {"ok": False, "mensaje": "No se pudo cancelar: toca Inicio, escribe «shutdown -a» y da Enter."}
        self._arranque = {"texto": "eleventa: ábrelo a mano", "reinicia": False}
        return {"ok": True, "mensaje": "Cancelado: abre eleventa a mano"}

    # --- Apagar la PC al terminar el día (apagado.py) --------------------------------------------------------------
    def _vigilar_apagado(self):
        avisado = None
        while not self._saliendo:
            try:
                avisado = self._revisar_apagado(avisado)
            except Exception as e:  # sin poder comprobar no se apaga
                if self._apagado["a_las"]:
                    A.cancelar()
                self._apagado = {"texto": f"Apagado ✗ {str(e)[:60]}", "a_las": None}
            time.sleep(30)

    def _revisar_apagado(self, avisado):
        ahora = datetime.now()  # el reloj de la PC, como eleventa
        if not self._cfg.get("apagar_pc"):
            self._apagado = {"texto": "", "a_las": None}
            return avisado
        turnos, dia, archivos, corriendo = [], None, [], False
        if ahora.hour >= A.DESDE or ahora.hour < A.HASTA:  # de día ni se consulta
            import eleventa
            con = V.conectar_eleventa(self._cfg)
            try:
                # El día de venta empezó hoy; pasada la medianoche, ayer.
                dias = eleventa.turnos(con, datetime.combine((ahora - timedelta(hours=A.HASTA)).date(), datetime.min.time()))
            finally:
                con.close()
            if dias:
                dia = min(dias)
                turnos = [t for ts in dias.values() for t in ts]
            archivos, corriendo = A.respaldos(A.carpetas(self._cfg.get("respaldos"))), A.respaldando()
        enviado = bool(dia) and self._ventas.get(dia) == dias[dia]
        estado, texto = A.decidir(ahora, turnos, enviado, archivos, corriendo)
        if turnos and all(t["cerrado"] for t in turnos) and not enviado:
            self._despertar_catalogo.set()  # que no espere los 10 minutos
        a_las = self._apagado["a_las"]
        if estado == "LISTO" and self._no_apagar == dia:
            texto = "Apagado: hoy no (cancelado)"
        elif estado == "LISTO" and not a_las:
            if not A.programar():
                raise OSError("Windows no dejó programarlo")
            a_las = f"{ahora + timedelta(seconds=A.AVISO):%H:%M}"
            self._apagado = {"texto": f"Se apaga a las {a_las}", "a_las": a_las}
            self.abrir("tablero")
            return avisado
        elif estado == "LISTO":
            return avisado
        elif a_las:  # abrieron un turno o empezó otro respaldo durante la cuenta regresiva
            A.cancelar()
        self._apagado = {"texto": texto, "a_las": None}
        if estado == "SIN_RESPALDO" and avisado != dia and self._palmapp and self._palmapp.conectado:
            self._palmapp.avisar_duena(f"respaldo_{dia}", "No se hizo el respaldo de eleventa",
                                       "Ya cerraron las cajas y no hay respaldo completo de hoy. La computadora se queda prendida: hay que revisarla.",
                                       "x")
            return dia
        return avisado

    def apagar_pc(self, activo):
        """Interruptor de Configuración. Solo en la PC que tiene los respaldos de eleventa (la Caja Principal)."""
        if activo and not A.respaldos(A.carpetas(self._cfg.get("respaldos"))):
            return {"ok": False, "mensaje": "En esta computadora no hay respaldos de eleventa. Actívalo solo en la Caja Principal."}
        cfg = {**self._cfg, "apagar_pc": bool(activo)}
        try:
            V.guardar_config(cfg)
        except OSError as e:
            return {"ok": False, "mensaje": f"No se pudo guardar: {e}"}
        self._cfg = cfg
        if not activo and self._apagado["a_las"]:
            A.cancelar()
        return {"ok": True, "mensaje": "Se apagará sola al terminar el respaldo" if activo else "Ya no se apagará sola"}

    def no_apagar(self):
        if not A.cancelar():
            return {"ok": False, "mensaje": "No se pudo cancelar: toca Inicio, escribe «shutdown -a» y da Enter."}
        self._no_apagar = (datetime.now() - timedelta(hours=A.HASTA)).date()
        self._apagado = {"texto": "Apagado: hoy no (cancelado)", "a_las": None}
        return {"ok": True, "mensaje": "Cancelado: hoy no se apaga sola"}

    def _publicar_recibido(self, con, productos, deptos, guardar, ahora, ms):
        """Lo dado de alta con F4 y, a la gerente, qué entró, qué se pagó sin capturar y, los lunes, que toca verificar un departamento."""
        items = recibido.publicar(con, self._recibido, guardar, ahora.date(), ms)
        hay = {p["codigo"]: (p["existencia"], (p["contar"] or {}).get("por", "VENDIDO") == "VENDIDO" and p["inventario"] is None)
               for p in productos if p["existencia"] is not None}
        pagos = self._palmapp.consultar("entries", [("fecha", "EQUAL", str(ahora.date()))])
        nuevos = [a for a in recibido.avisos(items, pagos, hay, deptos, self._dichos, self._palmapp.consultar("suppliers", []), ahora) if a[0] not in self._avisados]
        lunes = f"conteo_{ahora.date()}"
        if ahora.weekday() == 0 and lunes not in self._avisados:
            nuevos.append((lunes, "Inventario: toca verificar un departamento", "Está en Tienda → Contar inventario → Por departamento. La app dice cuál sigue."))
        if not nuevos:
            return
        para = [p["id"] for p in self._palmapp.consultar("personal", [("rol", "EQUAL", "GERENTE")]) if p.get("activo") is not False]
        for id_, titulo, mensaje in nuevos if para else []:
            self._palmapp.avisar_duena(id_, titulo, mensaje, "package", para)
            self._avisados.add(id_)

    def _revisar_etiquetas(self, productos, ahora, ms):
        """Solo si cambió algún precio o empezó otro día: cada vuelta leería todas las etiquetas."""
        import etiquetas
        actual = (ahora.date(), {p["codigo"]: p["precio"] for p in productos})
        if actual != self._etiquetas:
            etiquetas.revisar(self._palmapp, actual[1], ahora, ms)
            self._etiquetas = actual

    def _avisar_semana(self, ahora):
        """Lunes (o martes o miércoles, si la PC no se prendió antes): el resumen de la semana ya se puede ver. Sin montos: sale en la pantalla bloqueada."""
        id_ = f"semana_{ahora.date() - timedelta(days=ahora.weekday())}"
        if ahora.weekday() > 2 or id_ in self._avisados:
            return
        para = [p["id"] for p in self._palmapp.consultar("personal", [("rol", "EQUAL", "DUENA")]) if p.get("activo") is not False]
        if para:
            self._palmapp.avisar_duena(id_, "Resumen de la semana", "Cómo te fue, qué subió, qué bajó y qué viene. Toca para verlo.", "bar_chart", para)
            self._avisados.add(id_)

    def _avisar_costos(self, faltan, hoy):
        """Una vez al día, mientras falten: la gerente pone el costo real de lo que se vendió esta semana sin costo o perdiendo."""
        if not faltan or self._costos_avisados == hoy:
            return
        para = [p["id"] for p in self._palmapp.consultar("personal", [("rol", "EQUAL", "GERENTE")]) if p.get("activo") is not False]
        if para:
            self._palmapp.avisar_duena(f"costos_{hoy}", f"Faltan costos reales ({len(faltan)})",
                                       "Se vendieron esta semana sin costo o perdiendo. Están en Tienda → Productos → Costos por poner.", "label", para)
        self._costos_avisados = hoy

    def _avisar_inventario(self, productos, ms):
        """Existencias imposibles (código escaneado como cantidad): avisa a la gerente una vez por producto. Si lo corrige y
        vuelve a pasar, avisa otra vez. La lista completa la ve en PalmApp → Tienda → Productos."""
        archivo = os.path.join(V.carpeta(), "inventario.json")
        try:
            with open(archivo, encoding="utf-8") as f:
                avisados = json.load(f)
        except (OSError, ValueError):
            avisados = []
        mal, nuevos = K.inventario_nuevo(productos, avisados)
        if nuevos:
            para = [p["id"] for p in self._palmapp.consultar("personal", [("rol", "EQUAL", "GERENTE")]) if p.get("activo") is not False]
            if not para:
                return  # se reintenta en la siguiente vuelta
            lista = ", ".join(nuevos[:3]) + (f" y {len(nuevos) - 3} más" if len(nuevos) > 3 else "")
            self._palmapp.avisar_duena(f"inventario_{ms}", "Inventario por corregir en eleventa",
                                       f"{lista}. Al recibirlo se escaneó el código como cantidad. Ve la lista en Tienda → Productos.",
                                       "package", para)
        if sorted(mal) != sorted(avisados):
            with open(archivo, "w", encoding="utf-8") as f:
                json.dump(sorted(mal), f)

    def _enviar_recargas(self):
        """El saldo se ve en el Tablero aunque falte PalmApp; a PalmApp (y los avisos) solo si esta caja está conectada."""
        if self._palmapp and self._palmapp.conectado:
            return True
        self._recargas["texto"] += " · sin PalmApp"
        return False

    def _preparar_cedix(self):
        """El captcha lo resuelve siempre una persona. Lo demás se le ahorra: WebView2 ofrece recordar usuario y contraseña
        (los cifra Windows en esta PC; el Contador nunca los ve) y la ventana se cierra sola al entrar."""
        vista = self._cedix.native.webview

        def lista(sender, args):
            if args.IsSuccess:
                sender.CoreWebView2.Settings.IsPasswordAutosaveEnabled = True
                sender.CoreWebView2.NavigationCompleted += lambda s, a: self._cedix_entro(s.Source) if a.IsSuccess else None
        vista.CoreWebView2InitializationCompleted += lista

    def _cedix_entro(self, url):
        if not self._cedix_visible or not url.startswith(R.PORTAL) or R.caducada(url):
            return
        self._cedix_visible = False  # ya se puede leer
        self._despertar_recargas.set()
        # Unos segundos para contestar «¿Guardar contraseña?»; si la volvieron a abrir, no se cierra.
        threading.Timer(20, lambda: self._cedix_visible or self._saliendo or self._cedix.hide()).start()

    def entrar_recargas(self):
        """Chip «Recargas ✗» del Tablero: abre el portal para entrar a mano (captcha). Al cerrarla se lee el saldo."""
        self._cedix_visible = True
        self._cedix.show()  # sin load_url: ya está en el portal (Login o adentro) y recargarla atora a pywebview
        self._cedix.restore()

    def _cerrar_recargas(self):
        if self._saliendo:
            return True
        self._cedix_visible = False
        threading.Timer(0, self._cedix.hide).start()
        self._despertar_recargas.set()
        return False

    # --- Foco: regresar a eleventa después de escanear en el widget ----------------------------------------------
    def _vigilar_foco(self):
        import time
        n = 0
        while True:
            h = user32.GetForegroundWindow()
            if h and not _es_nuestra(h):
                self._ajena = h
            n += 1
            if n % 4 == 0 and self._cfg.get("siempre_visible", True):
                self._al_frente(True)  # cada segundo: eleventa (u otro) puede ponerse también «siempre encima»
            time.sleep(0.25)

    def _al_frente(self, si):
        """Widget arriba de todo (HWND_TOPMOST) o normal (HWND_NOTOPMOST), sin quitarle el foco a eleventa."""
        try:
            hwnd = ctypes.c_void_p(self._widget.native.Handle.ToInt64())
            if user32.IsWindowVisible(hwnd):
                user32.SetWindowPos(hwnd, ctypes.c_void_p(-1 if si else -2), 0, 0, 0, 0,
                                    0x0001 | 0x0002 | 0x0010)  # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
        except Exception:
            pass

    def _regresar_foco(self):
        h = self._ajena
        if h and user32.IsWindow(h) and self._cfg.get("regresar_foco", True):
            if user32.IsIconic(h):
                user32.ShowWindow(h, 9)  # SW_RESTORE: si la minimizaron por costumbre
            user32.SetForegroundWindow(h)

    # --- API para la página ---------------------------------------------------------------------------------------
    def estado(self):
        f = self._filas
        c = {e: sum(x["estado"] == e for x in f) for e in
             (V.OK, V.COBRADO_SIN_CONTROL, V.ANULADO_TABLET, V.EN_CAMINO, V.FALTANTE, V.SIN_COBRO, V.REVISADO)}
        hay = self._folios_tablet is not None
        return {
            "filas": f, "conteo": c, "hay_tablet": hay, "actualizado": self._actualizado,
            "impresos": len(self._folios_tablet) - c[V.ANULADO_TABLET] if hay else None,
            "en_camino": c[V.EN_CAMINO] if hay else None,
            "pendientes": c[V.EN_CAMINO] + c[V.FALTANTE] if hay else None,  # impresos que aún no se escanean ni cobran
            "vamos_en": max(self._folios_tablet or [x["folio"] for x in f] or [0]) or None,  # último folio del día
            "por_revisar": c[V.FALTANTE] + c[V.SIN_COBRO],
            "fuentes": {k: (v if v is True or v is None else str(v)) for k, v in self._fuentes.items()},
            "ultimo": self._ultimo, "error_config": self._error_cfg,
            "conectado": bool(self._palmapp and self._palmapp.conectado), "hay_palmapp": bool(self._palmapp),
            "resoluciones": V.RESOLUCIONES,
            "ahora": V.ahora_juarez().strftime("%Y-%m-%dT%H:%M:%S"),
            "autoinicio": autoinicio_activo() if getattr(sys, "frozen", False) else None,  # None: no aplica (desarrollo)
            "siempre_visible": self._cfg.get("siempre_visible", True),
            "version": VERSION, "nueva": self._nueva and {k: self._nueva.get(k) for k in ("versionName", "notas")},
            "totalizador": {**self._totalizador, "instalada": (T.instalada() or {}).get("versionName")},
            "actualizando": self._actualizando, "recargas": self._recargas,
            "catalogo": self._catalogo, "cambios": self._cambios, "cambiar_productos": bool(self._cfg.get("cambiar_productos")), "apagado": self._apagado, "arranque": self._arranque, "abrir_eleventa": bool(self._cfg.get("abrir_eleventa")), "apagar_pc": bool(self._cfg.get("apagar_pc")), "tam_widget": self._tam_widget(),
            "mensajes": self._mensajes.resumen() if self._mensajes else {"n": 0},
        }

    def escanear(self, codigo, desde_widget=False):
        codigo = (codigo or "").strip()
        m = CONTROL.match(codigo)
        if not m:
            r = {"tipo": "error", "texto": f"Código no reconocido: {codigo}"}
        else:
            folio, ahora = int(m.group(2)), V.ahora_juarez()
            if not self._registro.escanear(ahora.date(), folio, ahora, codigo):
                r = {"tipo": "repetido", "texto": f"Folio {folio:03d} ya estaba escaneado"}
            elif self._folios_tablet is not None and folio not in self._folios_tablet:
                r = {"tipo": "aviso", "texto": f"✓ Folio {folio:03d} · aún no aparece en la tablet"}
            else:
                r = {"tipo": "ok", "texto": f"✓ Folio {folio:03d} registrado"}
            self._despertar.set()
        self._ultimo = {"n": self._ultimo["n"] + 1, **r}
        if desde_widget and r["tipo"] != "error":
            threading.Timer(0.6, self._regresar_foco).start()  # deja ver el ✓ un instante
        return self._ultimo

    def siempre_visible(self, activo):
        """Widget encima de eleventa para escanear sin minimizarla. Se guarda en config.json de esta caja."""
        cfg = {**self._cfg, "siempre_visible": bool(activo)}
        try:
            V.guardar_config(cfg)
        except OSError as e:
            return {"ok": False, "mensaje": f"No se pudo guardar: {e}"}
        self._cfg = cfg
        self._al_frente(bool(activo))
        return {"ok": True, "mensaje": "El widget queda siempre visible" if activo else "El widget ya no queda encima"}

    def _tam_widget(self):
        t = self._cfg.get("tam_widget")
        return t if t in TAMANOS else "chico"

    def _acomodar_widget(self):
        """Le da su tamaño exacto y, si con eso se sale de la pantalla, lo mete."""
        try:
            self._widget.resize(*TAMANOS[self._tam_widget()])
            h, r = ctypes.c_void_p(self._widget.native.Handle.ToInt64()), wintypes.RECT()
            user32.GetWindowRect(h, ctypes.byref(r))
            x0, y0, ancho, alto = (user32.GetSystemMetrics(n) for n in (76, 77, 78, 79))  # todas las pantallas juntas
            x = max(x0, min(r.left, x0 + ancho - (r.right - r.left)))
            y = max(y0, min(r.top, y0 + alto - (r.bottom - r.top)))
            if (x, y) != (r.left, r.top):
                user32.SetWindowPos(h, None, x, y, 0, 0, 0x0001 | 0x0004 | 0x0010)  # NOSIZE | NOZORDER | NOACTIVATE
        except Exception:
            pass

    def tam_widget(self, tam):
        """Tamaño del recuadro flotante: todo su contenido crece o se achica con él. Se guarda en config.json."""
        if tam not in TAMANOS:
            return {"ok": False, "mensaje": "Tamaño no válido"}
        cfg = {**self._cfg, "tam_widget": tam}
        try:
            V.guardar_config(cfg)
        except OSError as e:
            return {"ok": False, "mensaje": f"No se pudo guardar: {e}"}
        self._cfg = cfg
        self._acomodar_widget()
        return {"ok": True, "mensaje": f"Recuadro {tam}"}

    def autoinicio(self, activo):
        try:
            poner_autoinicio(bool(activo))
            return {"ok": True, "mensaje": "Se abrirá al iniciar Windows" if activo else "Ya no se abrirá al iniciar Windows"}
        except OSError as e:
            return {"ok": False, "mensaje": f"No se pudo cambiar: {e}"}

    def sincronizar(self):
        """Botón «Sincronizar tablet»: reconecta con PalmApp y vuelve a leer ya, sin cerrar el programa."""
        if self._palmapp:
            self._palmapp.reconectar()
        self._despertar.set()
        return {"ok": True}

    def revisado(self, folio, resolucion):
        if resolucion not in V.RESOLUCIONES:
            return {"ok": False, "mensaje": "Estado no válido"}
        self._registro.revisar(V.ahora_juarez(), int(folio), resolucion)
        self._despertar.set()
        return {"ok": True}

    def conectar(self, nombre, pin):
        try:
            self._palmapp.conectar(nombre, pin)
            self._despertar.set()
            return {"ok": True, "mensaje": "Listo: esta caja ya lee los tickets de la tablet."}
        except Exception as e:
            return {"ok": False, "mensaje": f"No se pudo conectar: {e}"}

    def config_eleventa(self):
        """Para la pantalla Configuración: {servidor, ruta} de lo que hay en config.json."""
        servidor, _, ruta = self._cfg.get("eleventa", "").partition(":")
        return {"servidor": servidor, "ruta": ruta}

    def guardar_eleventa(self, servidor, ruta):
        """Guarda dónde está la base de eleventa y prueba la conexión (se guarda aunque falle: el servidor puede estar
        apagado ahorita)."""
        try:
            dsn = V.dsn_eleventa(servidor or "", ruta or "")
        except ValueError as e:
            return {"ok": False, "mensaje": str(e)}
        cfg = {**self._cfg, "eleventa": dsn}
        try:
            V.guardar_config(cfg)
        except OSError as e:
            return {"ok": False, "mensaje": f"No se pudo guardar config.json: {e}"}
        self._cfg = cfg
        V._desde_id.clear()  # otra base: otros IDs
        self._despertar.set()
        try:
            V.conectar_eleventa(cfg).close()
            return {"ok": True, "mensaje": "Guardado. Conexión con eleventa ✓"}
        except Exception as e:
            return {"ok": False, "mensaje": f"Guardado, pero no conecta con eleventa: {e}"}

    # --- Ventanas -----------------------------------------------------------------------------------------------
    def opacidad(self, opaco):
        """Widget translúcido en reposo y opaco al usarlo (WS_EX_LAYERED: con WebView2 la transparencia por CSS no
        funciona, la de toda la ventana sí)."""
        try:
            hwnd = self._widget.native.Handle.ToInt64()
            ex = user32.GetWindowLongW(hwnd, -20)
            if not ex & 0x80000:
                user32.SetWindowLongW(hwnd, -20, ex | 0x80000)
            alfa = 1.0 if opaco else float(self._cfg.get("transparencia_widget", OPACIDAD_REPOSO))
            user32.SetLayeredWindowAttributes(hwnd, 0, int(255 * max(0.3, min(alfa, 1.0))), 2)
        except Exception:
            pass

    def abrir(self, vista="tablero", con=None):
        """Del widget a la ventana completa."""
        self._completa.evaluate_js(f"mostrarVista({json.dumps(vista)}, {json.dumps(con)})")
        self._completa.show()
        self._completa.restore()
        _meter_en_pantalla(self._completa)
        self._widget.hide()

    def al_widget(self):
        self._widget.show()
        self._completa.hide()

    def salir(self):
        self._saliendo = True
        for w in (self._completa, self._widget, self._cedix):
            w.destroy()


def _esquinas_redondas(ventana):
    """Windows 11: esquinas redondeadas también en la ventana sin bordes (DWMWA_WINDOW_CORNER_PREFERENCE = ROUND)."""
    try:
        hwnd = ventana.native.Handle.ToInt64()
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(ctypes.c_int(2)), 4)
    except Exception:
        pass


def _caber(ventana, area):
    """(x, y, ancho, alto) para que la ventana (izq, arriba, der, abajo) quepa en el área libre del monitor."""
    ancho, alto = min(ventana[2] - ventana[0], area[2] - area[0]), min(ventana[3] - ventana[1], area[3] - area[1])
    return (max(area[0], min(ventana[0], area[2] - ancho)), max(area[1], min(ventana[1], area[3] - alto)), ancho, alto)


def _meter_en_pantalla(ventana):
    """Si se sale del monitor (en la caja la ✕ quedaba fuera), la mete y, si es más grande, la achica."""
    try:
        h, v = wintypes.HWND(ventana.native.Handle.ToInt64()), wintypes.RECT()
        if user32.IsZoomed(h):
            return
        info = (ctypes.c_uint32 * 10)(40)  # MONITORINFO: tamaño, monitor (4), área sin la barra de tareas (4), banderas
        user32.MonitorFromWindow.restype = wintypes.HMONITOR
        user32.GetWindowRect(h, ctypes.byref(v))
        if not user32.GetMonitorInfoW(wintypes.HMONITOR(user32.MonitorFromWindow(h, 2)), ctypes.byref(info)):
            return
        antes = (v.left, v.top, v.right, v.bottom)
        x, y, ancho, alto = _caber(antes, [ctypes.c_int32(n).value for n in info[5:9]])
        if (x, y, x + ancho, y + alto) != antes:
            user32.SetWindowPos(h, None, x, y, ancho, alto, 0x0004 | 0x0010)  # NOZORDER | NOACTIVATE
    except Exception:
        pass


def _icono(ventana):
    """Logo de La Palma en la barra de título y en la barra de tareas (si no, sale el de Python en desarrollo)."""
    try:
        import clr  # noqa: F401  (pythonnet, ya viene con pywebview en Windows)
        from System import Action
        from System.Drawing import Icon
        forma = ventana.native
        forma.Invoke(Action(lambda: setattr(forma, "Icon", Icon(os.path.join(os.path.dirname(UI), "icono.ico")))))
    except Exception:
        pass


_VENTANA = {}


def _ventana_guardada():
    """Tamaño y lugar en que dejaron la ventana completa (ventana.json)."""
    v = dict(zip(("width", "height"), TAM_COMPLETA))
    try:
        with open(os.path.join(V.carpeta(), "ventana.json"), encoding="utf-8") as f:
            v.update({k: int(x) for k, x in json.load(f).items() if k in ("width", "height", "x", "y")})
    except Exception:
        pass
    if "x" in v and "y" in v and not user32.MonitorFromPoint(wintypes.POINT(v["x"] + 60, v["y"] + 20), 0):
        v.pop("x"), v.pop("y")  # estaba en una pantalla que ya no está: que Windows la centre
    return v


def _guardar_ventana(**cambios):
    if cambios.get("x", 0) <= -30000 or cambios.get("width", 999) < 300:
        return  # Windows manda -32000 al minimizar
    try:
        with open(os.path.join(V.carpeta(), "ventana.json"), "w", encoding="utf-8") as f:
            _VENTANA.update(cambios)
            json.dump(_VENTANA, f)
    except Exception:
        pass


def _posicion_guardada(tam):
    try:
        with open(os.path.join(V.carpeta(), "widget.json"), encoding="utf-8") as f:
            p = json.load(f)
        return p["x"], p["y"]
    except Exception:
        ancho, alto = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        return ancho - tam[0] - 24, alto - tam[1] - 72  # esquina inferior derecha


def _guardar_posicion(x, y):
    try:
        with open(os.path.join(V.carpeta(), "widget.json"), "w", encoding="utf-8") as f:
            json.dump({"x": x, "y": y}, f)
    except Exception:
        pass


def main(c=None, instancia="ContadorTicketsLaPalma"):
    # Una sola instancia (se abre al iniciar Windows y alguien podría abrirlo otra vez a mano).
    ctypes.windll.kernel32.CreateMutexW(None, False, instancia)
    if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        return
    _primer_arranque()
    # Identidad propia en la barra de tareas: se agrupa como "Contador de Tickets" con su logo, no como Python.
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LaPalma.ContadorTickets")
    c = c or Contador()
    completa = "--completa" in sys.argv
    tam = TAMANOS[c._tam_widget()]
    x, y = _posicion_guardada(tam)
    v = _ventana_guardada()
    _VENTANA.update(v)
    c._widget = webview.create_window(
        "Contador de Tickets", f"{UI}?modo=widget{V_UI}", js_api=c, width=tam[0], height=tam[1], x=x, y=y,
        frameless=True, easy_drag=True, on_top=True, resizable=False, min_size=(200, 60), background_color="#F5E2C0", hidden=completa)
    c._completa = webview.create_window(
        "Contador de Tickets · Carnicería", f"{UI}?modo=completa{V_UI}", js_api=c, **v,
        min_size=(420, 380), background_color="#F5E2C0", hidden=not completa)
    c._widget.events.shown += lambda: (_esquinas_redondas(c._widget), c.opacidad(False), _icono(c._widget), c._acomodar_widget())
    c._completa.events.shown += lambda: (_icono(c._completa), _meter_en_pantalla(c._completa))
    c._widget.events.moved += _guardar_posicion
    c._completa.events.resized += lambda w, h: _guardar_ventana(width=w, height=h)
    c._completa.events.moved += lambda x, y: _guardar_ventana(x=x, y=y)

    def cerrar_completa():  # cerrar la ventana grande regresa al widget; el programa sigue vigilando
        if c._saliendo:
            return True
        threading.Timer(0, c.al_widget).start()
        return False
    c._completa.events.closing += cerrar_completa
    # Con URL https: "about:blank" pywebview lo toma por archivo local y truena al juntarlo con la ruta de ui\ (2.4).
    c._cedix = webview.create_window(
        "Recargas · entra con el usuario de la tienda y luego cierra esta ventana", R.SALDOS, width=1000, height=720,
        hidden=True)
    c._cedix.events.before_show += c._preparar_cedix
    c._cedix.events.loaded += c._cedix_listo.set
    c._cedix.events.closing += c._cerrar_recargas
    c._cedix.events.shown += lambda: _icono(c._cedix)
    webview.start(private_mode=False, storage_path=os.path.join(V.carpeta(), "webview"))


if __name__ == "__main__":
    main()
