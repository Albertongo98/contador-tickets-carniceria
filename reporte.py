"""Venta del día por departamento, eleventa → PalmApp (`ventasTienda/{yyyy-MM-dd}`; contrato: PalmaBridge CONEXIONES §13).

Se manda al cerrar todos los turnos del día (la PC sigue prendida mientras eleventa respalda); si se apagó antes, al abrir.
Solo la lee la dueña. eleventa: solo lectura. Prueba: python reporte.py
"""
import json
import os
from datetime import datetime, timedelta

DIAS = 8  # hoy y una semana: lo que no se alcanzó a mandar y el mismo día de la semana pasada, para comparar


def por_enviar(turnos, enviados, hoy):
    """Días completos (sin turnos abiertos, o ya pasados aunque alguien olvidara cerrar) que cambiaron desde el último envío."""
    return {d: ts for d, ts in turnos.items() if (d < hoy or all(t["cerrado"] for t in ts)) and enviados.get(d) != ts}


def departamentos(con, archivo, abierta):
    """{código: departamento de antes}; se calcula una sola vez, nunca con la tienda vendiendo. None = todavía no se puede."""
    import eleventa
    if os.path.exists(archivo):
        with open(archivo, encoding="utf-8") as f:
            return json.load(f)
    if abierta:
        return None
    deptos = eleventa.departamentos_antes(con)
    with open(archivo + ".tmp", "w", encoding="utf-8") as f:
        json.dump(deptos, f, ensure_ascii=False)
    os.replace(archivo + ".tmp", archivo)  # si se apaga la PC a medias no queda un archivo incompleto
    return deptos


def publicar(con, enviados, guardar, ahora, ahora_ms, archivo):
    import eleventa
    turnos = eleventa.turnos(con, datetime.combine(ahora.date() - timedelta(days=DIAS - 1), datetime.min.time()))
    faltan = por_enviar(turnos, enviados, ahora.date())
    if not faltan:
        return
    deptos = departamentos(con, archivo, any(not t["cerrado"] for t in turnos.get(ahora.date(), [])))
    if deptos is None:
        return
    for v in eleventa.ventas_por_dia(con, faltan, deptos):
        guardar(f"ventasTienda/{v['fecha']}", {**v, "enviadoEn": ahora_ms})
        dia = datetime.strptime(v["fecha"], "%Y-%m-%d").date()
        enviados[dia] = faltan[dia]


if __name__ == "__main__":
    from datetime import date
    ayer, hoy = date(2026, 12, 29), date(2026, 12, 30)
    a, c = {"id": 1, "cerrado": False}, {"id": 2, "cerrado": True}
    assert por_enviar({ayer: [c], hoy: [a, c]}, {}, hoy) == {ayer: [c]}, "hoy espera a que cierren todas las cajas"
    assert por_enviar({ayer: [a], hoy: [c]}, {}, hoy) == {ayer: [a], hoy: [c]}, "un turno olvidado no detiene el reporte de ayer"
    assert por_enviar({hoy: [c]}, {hoy: [c]}, hoy) == {}, "no se repite"
    assert por_enviar({hoy: [c, {**c, "id": 3}]}, {hoy: [c]}, hoy), "si abren otro turno y lo cierran, se corrige"
    print("ok")
