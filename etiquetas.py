"""Etiquetas ya impresas cuyo precio cambió en eleventa → tarea para la caja y para la carnicería (contrato: PalmaBridge CONEXIONES §30).

CarniceriaApp anota cada etiqueta que imprime en `etiquetas/{codigo}`. Aquí se compara con el precio de hoy; cada cambio se avisa una
sola vez (`avisado`) y volver a imprimirla lo reinicia. Prueba: python etiquetas.py
"""
import hashlib
from datetime import datetime, timedelta

DE = "eleventa"              # `asignadaPor`: así se reconocen y PalmApp no le avisa a nadie al terminarlas
GRUPOS = ("Caja", "Carnicería")
POR_TAREA = 10               # productos por tarea: una lista más larga no se lee
DIAS = 7                     # lo que nadie hizo pasa al día siguiente, hasta una semana


def _igual(a, b):
    return a is not None and b is not None and abs(a - b) < 0.005


def comparar(etiquetas, precios):
    """(cambiaron, volvieron): las que hay que avisar [{id, nombre, antes, ahora}] y los id de las que regresaron al precio impreso."""
    cambiaron, volvieron = [], []
    for e in etiquetas:
        ahora = precios.get(e.get("codigo"))
        if not ahora or e.get("precio") is None:  # ya no existe, sin precio o borrada a medias
            continue
        if _igual(ahora, e["precio"]):
            if e.get("avisado") is not None:
                volvieron.append(e["id"])
        elif not _igual(ahora, e.get("avisado")):
            cambiaron.append({"id": e["id"], "nombre": e.get("nombre") or e["codigo"], "antes": e["precio"], "ahora": ahora})
    return sorted(cambiaron, key=lambda c: c["nombre"]), volvieron


def tareas(cambiaron, hoy, ms):
    """{id: tarea}. El id sale del contenido: si la respuesta se pierde y se repite, no queda dos veces."""
    r = {}
    for i in range(0, len(cambiaron), POR_TAREA):
        parte = cambiaron[i:i + POR_TAREA]
        # Sin el precio nuevo: si vuelve a cambiar, esta tarea quedaría diciendo uno que ya no es. Al imprimir sale el de hoy.
        texto = "Cambió el precio. Si están puestas, cambia las etiquetas de: " + "; ".join(f"{c['nombre']} (la vieja dice ${c['antes']:,.2f})" for c in parte)
        for n, grupo in enumerate(GRUPOS):
            id_ = "etiquetas_" + hashlib.sha1(f"{hoy}{n}{texto}".encode()).hexdigest()[:16]
            r[id_] = {"texto": texto, "para": grupo, "asignadaPor": DE, "creadaEn": ms, "prioridad": "NORMAL", "dias": [], "hechas": {}, "fecha": None}
    return r


def pendientes(todas, hoy, zona):
    """Las que nadie hizo en su día."""
    dia = lambda t: t.get("fecha") or str(datetime.fromtimestamp(t["creadaEn"] / 1000, zona).date())
    return [t["id"] for t in todas if t.get("asignadaPor") == DE and not t.get("hechas") and dia(t) < str(hoy)]


def revisar(pa, precios, ahora, ms):
    hoy = ahora.date()
    desde = ms - int(timedelta(days=DIAS).total_seconds() * 1000)
    for id_ in pendientes(pa.consultar("tareas", [("creadaEn", "GREATER_THAN", desde)]), hoy, ahora.tzinfo):
        pa.campos(f"tareas/{id_}", {"fecha": str(hoy)})
    cambiaron, volvieron = comparar(pa.consultar("etiquetas", []), precios)
    for id_, t in tareas(cambiaron, hoy, ms).items():
        pa.crear("tareas", id_, t)
    for c in cambiaron:  # después de crear: si algo falla antes, se reintenta
        pa.campos(f"etiquetas/{c['id']}", {"avisado": c["ahora"]})
    for id_ in volvieron:
        pa.campos(f"etiquetas/{id_}", {"avisado": None})


if __name__ == "__main__":
    from datetime import timezone
    e = lambda c, p, **k: {"id": c, "codigo": c, "nombre": f"Producto {c}", "precio": p, **k}
    ahora = {"1": 55.0, "2": 10.0, "3": 20.0, "4": 0.0, "6": 8.0, "7": 9.0}
    c, v = comparar([e("1", 54.0), e("2", 10.0), e("3", 18.0, avisado=20.0), e("4", 5.0), e("5", 5.0), e("6", 7.0, avisado=7.5), e("7", 9.0, avisado=9.5), {"id": "8", "avisado": 1.0}], ahora)
    assert [x["id"] for x in c] == ["1", "6"] and v == ["7"], "una vez por cambio; otro cambio vuelve a avisar"
    t = tareas(c, "2026-12-31", 5)
    assert len(t) == 2 and {x["para"] for x in t.values()} == set(GRUPOS) and "Producto 1 (la vieja dice $54.00)" in list(t.values())[0]["texto"]
    assert t.keys() == tareas(c, "2026-12-31", 9).keys() and len(tareas(c * 6, "2026-12-31", 5)) == 4
    ms = int(datetime(2026, 12, 30, 20, tzinfo=timezone.utc).timestamp() * 1000)
    b = {"asignadaPor": DE, "creadaEn": ms, "hechas": {}}
    hoy = datetime(2026, 12, 31).date()
    assert pendientes([{**b, "id": "a"}, {**b, "id": "b", "hechas": {"2026-12-30": {}}}, {**b, "id": "c", "asignadaPor": "Ana"}, {**b, "id": "d", "fecha": "2026-12-31"}], hoy, timezone.utc) == ["a"]
    hecho = []

    class PA:
        def consultar(self, col, f): return [e("1", 54.0)] if col == "etiquetas" else [{**b, "id": "a"}]
        def campos(self, ruta, x): hecho.append((ruta, x))
        def crear(self, col, id_, x): hecho.append((col, x["para"]))
    revisar(PA(), ahora, datetime(2026, 12, 31, 9, tzinfo=timezone.utc), ms + 1)
    assert hecho == [("tareas/a", {"fecha": "2026-12-31"}), ("tareas", "Caja"), ("tareas", "Carnicería"), ("etiquetas/1", {"avisado": 55.0})]
    print("ok")
