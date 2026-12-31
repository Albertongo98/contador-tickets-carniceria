"""Lectura de los tickets de la tablet (Firestore `ticketsCarniceria/{yyyy-MM-dd}`, proyecto de PalmApp).

Solo librería estándar (REST). La PC de la caja se aprueba una vez con el nombre y PIN de administración o de la
dueña (función `entrar` con caja: true) y luego se quita la persona (`salir`): queda con permiso de SOLO leer los
tickets de carnicería. La sesión (refresh token) se guarda en `palmapp_sesion.json`, junto al programa.
"""
import json
import os
import threading
import urllib.error
import urllib.parse
import urllib.request

PROYECTO = "lapalma-proveedores"
FUNCIONES = f"https://us-central1-{PROYECTO}.cloudfunctions.net"
FIRESTORE = f"https://firestore.googleapis.com/v1/projects/{PROYECTO}/databases/(default)/documents"
TIEMPO = 8  # segundos; sin internet el Contador sigue como antes


class ErrorPalmApp(Exception):
    def __init__(self, msg, codigo=None):
        super().__init__(msg)
        self.codigo = codigo  # código HTTP (401 = sesión vencida, 404 = no existe); None = sin conexión


def _post(url, datos, token=None, form=False):
    cuerpo = urllib.parse.urlencode(datos).encode() if form else json.dumps(datos).encode()
    req = urllib.request.Request(url, cuerpo, {
        "Content-Type": "application/x-www-form-urlencoded" if form else "application/json",
        **({"Authorization": f"Bearer {token}"} if token else {})})
    return _abrir(req)


def _abrir(req):
    try:
        with urllib.request.urlopen(req, timeout=TIEMPO) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            err = json.load(e).get("error", {})
            msg = err.get("message", "") if isinstance(err, dict) else str(err)
        except Exception:
            msg = ""
        raise ErrorPalmApp(msg or f"HTTP {e.code}", e.code) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ErrorPalmApp(f"Sin conexión con PalmApp ({e})") from None


class PalmApp:
    def __init__(self, api_key, archivo_sesion):
        self.key, self.archivo = api_key, archivo_sesion
        self._token = None
        self._candado = threading.Lock()

    @property
    def conectado(self):
        return os.path.exists(self.archivo)

    def _refrescar(self, refresh):
        r = _post(f"https://securetoken.googleapis.com/v1/token?key={self.key}",
                  {"grant_type": "refresh_token", "refresh_token": refresh}, form=True)
        with open(self.archivo, "w", encoding="utf-8") as f:
            json.dump({"refresh_token": r["refresh_token"]}, f)
        self._token = r["id_token"]
        return self._token

    def _llamar(self, funcion, datos):
        r = _post(f"{FUNCIONES}/{funcion}", {"data": datos}, self._token)
        if "error" in r:
            raise ErrorPalmApp(r["error"].get("message", "Error"))
        return r.get("result")

    def conectar(self, nombre, pin, caja=True):
        """Aprueba esta PC (una sola vez): como 'caja' o, con caja=False (TotalizadorSAT), a nombre de quien entra.
        Lanza ErrorPalmApp con el mensaje para la pantalla."""
        r = _post(f"https://identitytoolkit.googleapis.com/v1/accounts:signUp?key={self.key}", {"returnSecureToken": True})
        self._token = r["idToken"]
        try:
            self._llamar("entrar", {"nombre": nombre.strip(), "pin": pin.strip(), **({"caja": True} if caja else {})})
            self._refrescar(r["refreshToken"])          # la sesión ya trae equipo + caja + persona
            if not caja:
                return
            self._llamar("salir", {})                   # se quita la persona: solo queda el permiso de la caja
            with open(self.archivo, encoding="utf-8") as f:
                self._refrescar(json.load(f)["refresh_token"])
        except Exception:
            if os.path.exists(self.archivo):
                os.remove(self.archivo)
            raise

    def tickets_del_dia(self, fecha, reintentar=True):
        """Lista de tickets del día (dicts tal como los sube CarniceriaApp). [] si aún no hay ninguno."""
        if not self._token:
            self._token_fresco()
        req = urllib.request.Request(f"{FIRESTORE}/ticketsCarniceria/{fecha}",
                                     headers={"Authorization": f"Bearer {self._token}"})
        try:
            doc = _abrir(req)
        except ErrorPalmApp as e:
            if e.codigo == 404:
                return []
            # El token vence cada hora y Firestore responde 401 con «Request had invalid authentication credentials»
            # (sin la palabra UNAUTHENTICATED): antes no se renovaba y la tablet quedaba ✗ hasta reiniciar el programa.
            self._token = None  # cualquier falla: la próxima vez se pide un token nuevo
            if reintentar and e.codigo in (401, 403):
                return self.tickets_del_dia(fecha, reintentar=False)
            raise
        return valor({"mapValue": doc}).get("tickets", [])


    def reconectar(self):
        """Botón «Sincronizar tablet»: olvida el token y pide uno nuevo en la siguiente lectura."""
        self._token = None

    def _token_fresco(self):
        with self._candado:  # varios hilos renuevan al abrir: sin esto uno puede leer el archivo a medio escribir
            with open(self.archivo, encoding="utf-8") as f:
                return self._refrescar(json.load(f)["refresh_token"])

    def version_publicada(self, app="contador"):
        """La última versión publicada (config/versiones.<app>, la escribe tools/publicar_version.py de PalmApp), o None."""
        req = urllib.request.Request(f"{FIRESTORE}/config/versiones",
                                     headers={"Authorization": f"Bearer {self._token_fresco()}"})
        return valor({"mapValue": _abrir(req)}).get(app)

    def descargar(self, ruta, destino, progreso=lambda f: None):
        """Descarga un archivo de Storage (actualizaciones/...): solo equipos aprobados (storage.rules)."""
        url = f"https://firebasestorage.googleapis.com/v0/b/{PROYECTO}.firebasestorage.app/o/" \
              f"{urllib.parse.quote(ruta, safe='')}?alt=media"
        req = urllib.request.Request(url, headers={"Authorization": f"Firebase {self._token_fresco()}"})
        with urllib.request.urlopen(req, timeout=60) as r, open(destino, "wb") as f:
            total, leido = int(r.headers.get("Content-Length") or 0), 0
            while bloque := r.read(256 * 1024):
                f.write(bloque); leido += len(bloque)
                if total: progreso(leido / total)

    def avisar_duena(self, id_aviso, titulo, mensaje, tag="carniceria", para=None):
        """Notificación urgente a la dueña, o sin urgencia (espera a su turno) solo a las personas de `para`, en PalmApp (colección `avisos`; la entrega la función avisoNuevo).
        Con id fijo: si ya existe no se repite (Firestore responde ALREADY_EXISTS)."""
        if not self._token:
            self._token_fresco()
        import time
        campos = {"titulo": titulo, "mensaje": mensaje, "tag": tag, "dispositivo": "contador-tickets",
                  "creadoEn": int(time.time() * 1000), "enviado": False, "para": para or [], "alDueno": not para,
                  "esMensaje": False, "via": "fcm", "urgente": not para, "entregadoA": []}
        try:
            _post(f"{FIRESTORE}/avisos?documentId={urllib.parse.quote(id_aviso)}",
                  {"fields": {k: a_firestore(v) for k, v in campos.items()}}, self._token)
        except ErrorPalmApp as e:
            if "already exists" not in str(e).lower():
                self._token = None  # sesión vencida u otra falla: token nuevo en el siguiente intento
                raise

    def guardar_recargas(self, campos):
        """Saldo de la bolsa de recargas → `recargas/estado` (lo escribe solo la caja; lo lee la dueña en PalmApp)."""
        self.campos("recargas/estado", campos)

    def campos(self, ruta, campos):
        """Cambia solo esos campos del documento (lo crea si no existe)."""
        mascara = "&".join(f"updateMask.fieldPaths={k}" for k in campos)  # sin máscara PATCH borraría los demás
        req = urllib.request.Request(f"{FIRESTORE}/{ruta}?{mascara}",
                                     json.dumps({"fields": {k: a_firestore(v) for k, v in campos.items()}}).encode(),
                                     {"Content-Type": "application/json",
                                      "Authorization": f"Bearer {self._token_fresco()}"}, method="PATCH")
        _abrir(req)

    # --- Mensajes (mensajes.py) ---
    def _pedir(self, url, cuerpo=None, reintentar=True):
        if not self._token:
            self._token_fresco()
        try:
            return _post(url, cuerpo, self._token) if cuerpo is not None else _abrir(
                urllib.request.Request(url, headers={"Authorization": f"Bearer {self._token}"}))
        except ErrorPalmApp as e:
            if reintentar and e.codigo in (401, 403):  # el token vence cada hora
                self._token = None
                return self._pedir(url, cuerpo, reintentar=False)
            raise

    def consultar(self, coleccion, filtros):
        """Documentos (con su `id`) que cumplen todos los filtros (campo, operador, valor)."""
        uno = lambda c, op, v: ({"unaryFilter": {"field": {"fieldPath": c}, "op": op}} if op == "IS_NULL" else
                                {"fieldFilter": {"field": {"fieldPath": c}, "op": op, "value": a_firestore(v)}})
        q = {"from": [{"collectionId": coleccion}]}
        if filtros:
            q["where"] = {"compositeFilter": {"op": "AND", "filters": [uno(*f) for f in filtros]}}
        r = self._pedir(f"{FIRESTORE}:runQuery", {"structuredQuery": q})
        return [_con_id(x["document"]) for x in r if "document" in x]

    def leer(self, ruta):
        try:
            return _con_id(self._pedir(f"{FIRESTORE}/{urllib.parse.quote(ruta)}"))
        except ErrorPalmApp as e:
            if e.codigo == 404:
                return None
            raise

    def crear(self, coleccion, id_, campos):
        """Con id propio: si la respuesta se perdió por el internet y se repite, no queda dos veces."""
        try:
            self._pedir(f"{FIRESTORE}/{coleccion}?documentId={id_}", {"fields": a_firestore(campos)["mapValue"]["fields"]})
        except ErrorPalmApp as e:
            if e.codigo != 409:
                raise

    def marcar_leido(self, id_, persona, directo):
        base = FIRESTORE.split("/v1/")[1]
        self._pedir(f"{FIRESTORE}:commit", {"writes": [{"transform": {"document": f"{base}/chat/{id_}", "fieldTransforms": [
            {"fieldPath": "leidoPor", "appendMissingElements": {"values": [a_firestore(persona)]}}]}}]})
        if directo:
            self._pedir(f"{FIRESTORE}:commit", {"writes": [{"update": {"name": f"{base}/alertasChat/{id_}",
                        "fields": {"visto": a_firestore(True)}}, "updateMask": {"fieldPaths": ["visto"]}, "currentDocument": {"exists": True}}]})

    def guardador(self):
        """guardar(ruta, campos) que reemplaza el documento completo, con un solo token para toda la tanda."""
        token = self._token_fresco()

        def guardar(ruta, campos):
            _abrir(urllib.request.Request(f"{FIRESTORE}/{ruta}",
                                          json.dumps({"fields": a_firestore(campos)["mapValue"]["fields"]}).encode(),
                                          {"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
                                          method="PATCH"))
        return guardar


def _con_id(doc):
    return {**valor({"mapValue": doc}), "id": doc["name"].rsplit("/", 1)[1]}


def a_firestore(v):
    """Python → valor tipado de la API REST de Firestore (avisos, recargas/estado y productos)."""
    if v is None:
        return {"nullValue": None}
    if isinstance(v, dict):
        return {"mapValue": {"fields": {k: a_firestore(x) for k, x in v.items()}}}
    if isinstance(v, bool):
        return {"booleanValue": v}
    if isinstance(v, int):
        return {"integerValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    if isinstance(v, list):
        return {"arrayValue": {"values": [a_firestore(x) for x in v]}}
    return {"stringValue": str(v)}


def valor(v):
    """Valor tipado de la API REST de Firestore → Python."""
    if "mapValue" in v:
        return {k: valor(x) for k, x in v["mapValue"].get("fields", {}).items()}
    if "arrayValue" in v:
        return [valor(x) for x in v["arrayValue"].get("values", [])]
    if "integerValue" in v:
        return int(v["integerValue"])
    if "doubleValue" in v:
        return float(v["doubleValue"])
    if "nullValue" in v:
        return None
    for k in ("stringValue", "booleanValue", "timestampValue"):
        if k in v:
            return v[k]
    return None
