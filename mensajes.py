"""Mensajes de PalmApp en la PC de la caja (chat/{id}; contrato en PalmaBridge CONEXIONES.md).

La caja es el contacto «Caja»: no pide PIN, nunca escribe a nombre de otra persona y cada mensaje lleva quién está en turno.
Para enterarse no relee el chat: pregunta por `alertasChat`, una señal sin texto que crea la función chatNuevo, así que una
vuelta sin novedades casi no cuesta lecturas.
"""
import threading
import time
import uuid

YO, TODOS = "Caja", "Todos"
CADA = 10                      # segundos entre vueltas
VIGENTE = 24 * 3600 * 1000     # lo de más de un día ya no se avisa
TURNO_MAX = 16 * 3600 * 1000   # igual que PalmApp: un turno sin salida cuenta máximo 16 h


def sin_leer(m, ahora):
    return m["de"] != YO and YO not in m.get("leidoPor", []) and ahora - m["creadoEn"] < VIGENTE


def en_turno(asistencias, ahora):
    """Cajeras con turno abierto, la que entró más tarde primero."""
    abiertas = [a for a in asistencias if a.get("rol") == "CAJERA" and a.get("salida") is None and ahora - a["entrada"] < TURNO_MAX]
    return [a["persona"] for a in sorted(abiertas, key=lambda a: -a["entrada"])]


class Mensajes:
    def __init__(self, palmapp, reloj=lambda: int(time.time() * 1000)):
        self._p, self._reloj = palmapp, reloj
        self._todos = None      # id -> mensaje; None = todavía no se lee el historial
        self._visto_hasta = 0   # avisadoEn (reloj del servidor) de la última señal
        self._directos = {}     # directos de PalmApp sin leer para quien está en turno: id -> {de, para, creadoEn}
        self._ocultos = set()   # avisos de directos que ya cerraron en esta PC
        self._turno, self._turno_leido = [], 0
        self._pendiente = None  # (para, texto, id) sin confirmar: reintentar no lo manda dos veces
        self._candado = threading.Lock()

    # --- Lectura ---
    def vuelta(self):
        """Lo nuevo desde la vez pasada. La llama un hilo cada CADA segundos."""
        with self._candado:
            if self._todos is None:
                propios = self._p.consultar("chat", [("participantes", "ARRAY_CONTAINS", YO)])
                generales = self._p.consultar("chat", [("para", "IS_NULL", None)])
                self._todos = {m["id"]: m for m in propios + generales}
            desde = self._visto_hasta or self._reloj() - VIGENTE
            for a in self._p.consultar("alertasChat", [("avisadoEn", "GREATER_THAN", desde)]):
                self._visto_hasta = max(self._visto_hasta, a["avisadoEn"])
                if a["para"] in (None, YO):
                    if a["id"] not in self._todos and (m := self._p.leer(f"chat/{a['id']}")):
                        self._todos[a["id"]] = m
                elif not a.get("visto"):
                    self._directos[a["id"]] = a
            if self._directos:
                self._leer_turno()
            for i, a in list(self._directos.items()):  # ¿ya lo leyó en la tablet o en su celular?
                if self._reloj() - a["creadoEn"] > VIGENTE or a["para"] not in self._turno or i in self._ocultos:
                    if self._reloj() - a["creadoEn"] > VIGENTE or i in self._ocultos:
                        del self._directos[i]
                    continue
                d = self._p.leer(f"alertasChat/{i}")
                if not d or d.get("visto"):
                    del self._directos[i]

    def _leer_turno(self):
        ahora = self._reloj()
        if ahora - self._turno_leido > 60_000:
            self._turno = en_turno(self._p.consultar("asistencias", [("entrada", "GREATER_THAN", ahora - TURNO_MAX)]), ahora)
            self._turno_leido = ahora

    def personas(self):
        return sorted(p["id"] for p in self._p.consultar("personal", []) if p.get("activo") is not False)

    # --- Para la pantalla ---
    def resumen(self):
        """{n, id, texto} de lo que sigue sin leer (para el widget y la pestaña)."""
        ahora, todos = self._reloj(), list((self._todos or {}).values())
        nuevos = [(m["creadoEn"], m["id"], f"{m['de']}: {m['texto']}", m["de"] if m["para"] else TODOS) for m in todos if sin_leer(m, ahora)]
        nuevos += [(a["creadoEn"], i, f"{a['de']} le escribió a {a['para']}: léelo en la tablet", None)
                   for i, a in list(self._directos.items()) if a["para"] in self._turno and i not in self._ocultos]
        if not nuevos:
            return {"n": 0, "id": None, "texto": "", "con": None}
        _, i, texto, con = max(nuevos)
        return {"n": len(nuevos), "id": i, "texto": texto, "con": con}

    def conversaciones(self):
        """{con: {sin_leer, mensajes: [...]}}; TODOS = general. Del más viejo al más nuevo."""
        ahora, r = self._reloj(), {}
        for m in sorted((self._todos or {}).values(), key=lambda m: m["creadoEn"]):
            con = TODOS if not m["para"] else m["para"] if m["de"] == YO else m["de"]
            c = r.setdefault(con, {"sin_leer": 0, "mensajes": []})
            c["sin_leer"] += sin_leer(m, ahora)
            c["mensajes"].append({"id": m["id"], "de": m["de"], "turno": m.get("turno"), "texto": m["texto"], "creadoEn": m["creadoEn"],
                                  "visto": bool(m["para"]) and m["para"] in m.get("leidoPor", [])})
        return r

    # --- Escritura ---
    def enviar(self, para, texto):
        texto = texto.strip()[:2000]
        if not texto:
            raise ValueError("Escribe el mensaje.")
        with self._candado:
            try:
                self._leer_turno()
            except Exception:
                pass  # sin saber el turno, el mensaje se manda igual
            if not self._pendiente or self._pendiente[:2] != (para, texto):
                self._pendiente = (para, texto, uuid.uuid4().hex)
            i, general = self._pendiente[2], para == TODOS
            m = {"de": YO, "para": None if general else para, "participantes": [] if general else [YO, para], "texto": texto,
                 "creadoEn": self._reloj(), "leidoPor": [YO], "turno": self._turno[0] if self._turno else None}
            self._p.crear("chat", i, m)
            self._pendiente = None
            if self._todos is not None:
                self._todos[i] = {**m, "id": i}

    def leido(self, con):
        """Se abrió la conversación: deja de avisar aquí y quien lo mandó ve «visto»."""
        ahora = self._reloj()
        for m in list((self._todos or {}).values()):
            if sin_leer(m, ahora) and con == (m["de"] if m["para"] else TODOS):
                self._p.marcar_leido(m["id"], YO, directo=bool(m["para"]))
                m["leidoPor"] = m.get("leidoPor", []) + [YO]

    def ocultar(self, id_):
        self._ocultos.add(id_)
