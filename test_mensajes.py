"""python test_mensajes.py — la caja se entera de lo suyo, no repite envíos y suelta el aviso cuando ya se leyó."""
from mensajes import TODOS, Mensajes

T = 100 * 3600 * 1000
chat = {"a": {"id": "a", "de": "Dueña", "para": "Caja", "texto": "hola", "creadoEn": T - 5, "leidoPor": ["Dueña"]}}
alertas = {}
creados, falla = [], [False]


class P:
    def consultar(self, col, filtros):
        if col == "chat":
            return [dict(m) for m in chat.values() if (m["para"] is None) == (filtros[0][0] == "para")]
        if col == "asistencias":
            return [{"persona": "Rosa", "rol": "CAJERA", "entrada": T - 1000, "salida": None},
                    {"persona": "Lupe", "rol": "CAJERA", "entrada": T - 9000, "salida": T - 2000},
                    {"persona": "Pepe", "rol": "CARNICERO", "entrada": T - 10, "salida": None}]
        return [dict(a) for a in alertas.values() if a["avisadoEn"] > filtros[0][2]]

    def leer(self, ruta):
        col, i = ruta.split("/")
        return dict({"chat": chat, "alertasChat": alertas}[col][i])

    def crear(self, col, i, m):
        creados.append(i)
        if falla[0]:
            raise OSError("sin internet")

    def marcar_leido(self, i, persona, directo):
        chat[i]["leidoPor"].append(persona)


m = Mensajes(P(), reloj=lambda: T)
m.vuelta()
assert m.resumen()["texto"] == "Dueña: hola" and m.resumen()["con"] == "Dueña"
m.leido("Dueña")
assert m.resumen()["n"] == 0 and "Caja" in chat["a"]["leidoPor"]

# Un directo para quien está en turno se avisa sin su texto; a quien no está en turno, no. Al leerlo en la tablet se quita.
alertas["d"] = {"id": "d", "de": "Dueña", "para": "Rosa", "creadoEn": T, "avisadoEn": T, "visto": False}
alertas["e"] = {"id": "e", "de": "Dueña", "para": "Lupe", "creadoEn": T, "avisadoEn": T, "visto": False}
m.vuelta()
assert m.resumen()["n"] == 1 and m.resumen()["texto"].startswith("Dueña le escribió a Rosa")
alertas["d"]["visto"] = True
m.vuelta()
assert m.resumen()["n"] == 0

# Se perdió la respuesta: reintentar usa el mismo id (no llega dos veces). Lleva quién está en turno.
falla[0] = True
try:
    m.enviar(TODOS, "aviso"); assert False
except OSError:
    pass
falla[0] = False
m.enviar(TODOS, "aviso"); m.enviar(TODOS, "aviso")
assert creados[0] == creados[1] != creados[2]
assert m.conversaciones()[TODOS]["mensajes"][0]["turno"] == "Rosa"
print("ok")
