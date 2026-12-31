"""Venta del día por departamento, eleventa → PalmApp (`ventasTienda/{yyyy-MM-dd}`; contrato: PalmaBridge CONEXIONES §13).

Se manda al cerrar todos los turnos del día (la PC sigue prendida mientras eleventa respalda); si se apagó antes, al abrir.
Solo la lee la dueña. eleventa: solo lectura. Prueba: python reporte.py

Aparte, `ventasMes/{yyyy-MM}` (§15): lo mismo que el «Resumen de Ventas» de eleventa, por día y caja, cada 10 min si cambió.
"""
import json
import os
from datetime import date, datetime, timedelta

DIAS = 8  # hoy y una semana: lo que no se alcanzó a mandar y el mismo día de la semana pasada, para comparar


DIAS_VENDIDO = 21  # por producto: siempre caben dos semanas completas de lunes a domingo (resumen de los lunes)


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


def publicar(con, enviados, guardar, ahora, ahora_ms, archivo, propios=None):
    """`propios`: {código: departamento} que pusieron en PalmApp; manda sobre el de antes."""
    import eleventa
    turnos = eleventa.turnos(con, datetime.combine(ahora.date() - timedelta(days=DIAS - 1), datetime.min.time()))
    faltan = por_enviar(turnos, enviados, ahora.date())
    if not faltan:
        return
    deptos = departamentos(con, archivo, any(not t["cerrado"] for t in turnos.get(ahora.date(), [])))
    if deptos is None:
        return
    for v in eleventa.ventas_por_dia(con, faltan, {**deptos, **(propios or {})}):
        guardar(f"ventasTienda/{v['fecha']}", {**v, "enviadoEn": ahora_ms})
        dia = datetime.strptime(v["fecha"], "%Y-%m-%d").date()
        enviados[dia] = faltan[dia]


def publicar_vendido(con, subidos, guardar, ahora, ahora_ms, deptos, servicios=()):
    """`ventasProductos/{día}` (§26): cada producto vendido. La primera vuelta manda 21 días; después hoy y ayer, si cambiaron."""
    import eleventa
    desde = ahora.date() - timedelta(days=1 if subidos else DIAS_VENDIDO - 1)
    for dia, items in eleventa.vendido_por_dia(con, eleventa.turnos(con, datetime.combine(desde, datetime.min.time())), deptos, servicios).items():
        if items and subidos.get(dia) != items:
            guardar(f"ventasProductos/{dia}", {"fecha": str(dia), "items": items, "enviadoEn": ahora_ms})
            subidos[dia] = items
    for dia in [d for d in subidos if d <= ahora.date() - timedelta(days=DIAS_VENDIDO)]:
        del subidos[dia]


def publicar_meses(con, subidos, guardar, ahora, ahora_ms):
    """La primera vuelta manda desde enero del año pasado (~1 s, tablas chicas); después solo el mes en curso y el anterior."""
    import eleventa
    hoy = ahora.date()
    desde = (hoy.replace(day=1) - timedelta(days=1)).replace(day=1) if subidos else date(hoy.year - 1, 1, 1)
    for mes, dias in eleventa.ventas_por_mes(con, desde).items():
        if subidos.get(mes) != dias:
            guardar(f"ventasMes/{mes}", {"mes": mes, "dias": dias, "enviadoEn": ahora_ms})
            subidos[mes] = dias


if __name__ == "__main__":
    ayer, hoy = date(2026, 12, 29), date(2026, 12, 30)
    a, c = {"id": 1, "cerrado": False}, {"id": 2, "cerrado": True}
    assert por_enviar({ayer: [c], hoy: [a, c]}, {}, hoy) == {ayer: [c]}, "hoy espera a que cierren todas las cajas"
    assert por_enviar({ayer: [a], hoy: [c]}, {}, hoy) == {ayer: [a], hoy: [c]}, "un turno olvidado no detiene el reporte de ayer"
    assert por_enviar({hoy: [c]}, {hoy: [c]}, hoy) == {}, "no se repite"
    assert por_enviar({hoy: [c, {**c, "id": 3}]}, {hoy: [c]}, hoy), "si abren otro turno y lo cierran, se corrige"

    import sys
    import types
    pedidos, hechos, meses = [], [], {"2026-11": [1], "2026-12": [2]}
    sys.modules["eleventa"] = types.SimpleNamespace(ventas_por_mes=lambda con, desde: pedidos.append(desde) or dict(meses))
    subidos, guardar = {}, lambda ruta, campos: hechos.append(ruta)
    publicar_meses(None, subidos, guardar, datetime(2026, 12, 30, 15), 1)
    meses["2026-12"] = [3]
    publicar_meses(None, subidos, guardar, datetime(2026, 12, 30, 15, 10), 2)
    assert hechos == ["ventasMes/2026-11", "ventasMes/2026-12", "ventasMes/2026-12"], "solo el mes que cambió"
    assert pedidos == [date(2025, 1, 1), date(2026, 11, 1)]
    publicar_meses(None, subidos, guardar, datetime(2027, 1, 1, 9), 3)
    assert pedidos[-1] == date(2026, 12, 1), "en enero todavía revisa diciembre"

    vendido, hechos = {date(2026, 12, 30): [{"codigo": "1"}], date(2026, 12, 29): []}, []
    pedidos.clear()
    sys.modules["eleventa"] = types.SimpleNamespace(turnos=lambda con, d: pedidos.append(d.date()), vendido_por_dia=lambda *a: vendido)
    subidos = {}
    for _ in range(2):
        publicar_vendido(None, subidos, guardar, datetime(2026, 12, 30, 15), 1, {})
    assert hechos == ["ventasProductos/2026-12-30"] and pedidos == [date(2026, 12, 10), date(2026, 12, 29)], "solo si cambió; un día sin ventas no se manda"
    print("ok")
