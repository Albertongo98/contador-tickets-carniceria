"""Catálogo de eleventa → PalmApp (`productos/{lote}` y `productosCosto/{lote}`; contrato: PalmaBridge CONEXIONES §12) y precios
para la tablet de la carnicería (`precios/{lote}`, §17: sin existencia, así solo cambia cuando cambia un precio).

Los productos van en lotes por ID (no uno por documento: serían ~6,200 escrituras) y solo se sube el lote que cambió.
El detalle (costo, ganancia…) va aparte porque solo lo leen la gerente y la dueña. Prueba: python catalogo.py
"""
CADA = 10 * 60  # segundos
PUBLICO = ("codigo", "nombre", "precio", "existencia", "granel")
DETALLE = ("codigo", "costo", "costoAnterior", "ganancia", "precioAnterior", "mayoreo", "minimo", "impuesto",
           "componentes",  # solo en combos y paquetes: [{codigo, cantidad}]
           "inventario",   # solo si la existencia es imposible: {antes, entro, cuando}
           "quieto")       # solo si lleva un año sin nada (quietos.py): {venta, cambio}
SI_HAY = ("componentes", "inventario", "quieto")
PRECIO = ("codigo", "nombre", "precio", "granel")
LOTE = 500      # IDs por documento (~60 KB; el límite de Firestore es 1 MB)


def lotes(productos):
    """{ruta del documento: campos} de todo el catálogo."""
    # ponytail: si algún día se borraran TODOS los productos del último lote, ese documento quedaría viejo.
    docs = {}
    familias = {"productos": PUBLICO, "productosCosto": DETALLE, "precios": PRECIO}
    for n in range(max(p["id"] for p in productos) // LOTE + 1):
        docs.update({f"{f}/{n:03d}": {"items": []} for f in familias})
    for p in productos:
        n = p["id"] // LOTE
        for f, campos in familias.items():
            docs[f"{f}/{n:03d}"]["items"].append({k: p[k] for k in campos if k not in SI_HAY or p[k] is not None})
    return docs


def inventario_nuevo(productos, avisados):
    """(mal, nuevos): los códigos con existencia imposible y los que no se han avisado."""
    mal = {p["codigo"]: p["nombre"] for p in productos if p["inventario"] is not None}
    return mal, [n for c, n in mal.items() if c not in avisados]


def publicar(productos, subidos, guardar, ahora_ms):
    """Sube lo que cambió respecto a `subidos` (se actualiza aquí) y al final `productos/estado` con la hora.
    Si algo falla a medias, lo que faltó se reintenta en la siguiente vuelta y la hora no avanza."""
    if not productos:
        raise ValueError("eleventa no devolvió productos")  # nunca dejar vacío el catálogo por una mala lectura
    for ruta, campos in lotes(productos).items():
        if subidos.get(ruta) != campos:
            guardar(ruta, campos)
            subidos[ruta] = campos
    guardar("productos/estado", {"revisadoEn": ahora_ms, "total": len(productos)})


if __name__ == "__main__":
    resto = dict.fromkeys(DETALLE)
    a = {**resto, "id": 3, "codigo": "1056", "nombre": "Deshebrada", "precio": 189.0, "costo": 120.0, "granel": True, "existencia": None}
    b = {**resto, "id": 1200, "codigo": "750", "nombre": "Coca", "precio": 47.0, "costo": 38.5, "granel": False, "existencia": 12.0}
    hechos, subidos = [], {}
    combo = [{"codigo": "1056", "cantidad": 2.0}]
    assert lotes([a, {**a, "componentes": combo}])["productosCosto/000"]["items"][1]["componentes"] == combo
    raro = {**b, "existencia": 57501020.0, "inventario": {"antes": 2.0, "entro": 57501012.0, "cuando": "2026-12-21T11:42"}}
    assert "inventario" in lotes([raro])["productosCosto/002"]["items"][0] and "inventario" not in lotes([b])["productosCosto/002"]["items"][0]
    assert inventario_nuevo([a, raro], []) == ({"750": "Coca"}, ["Coca"]) and inventario_nuevo([a, raro], ["750"])[1] == []
    assert "componentes" not in lotes([a])["productosCosto/000"]["items"][0]
    guardar = lambda ruta, campos: hechos.append(ruta)
    publicar([a, b], subidos, guardar, 1)
    assert hechos == [f"{f}/{n:03d}" for n in range(3) for f in ("productos", "productosCosto", "precios")] + ["productos/estado"]
    assert all(set(i) == set(PRECIO) for r, c in subidos.items() if r.startswith("precios/") for i in c["items"]), "costo expuesto"
    assert all(set(i) == set(PUBLICO) for r, c in subidos.items() if r.startswith("productos/") for i in c["items"]), "costo expuesto"
    hechos.clear(); publicar([a, {**b, "existencia": 11.0}], subidos, guardar, 2)
    assert hechos == ["productos/002", "productos/estado"], "solo sube el lote que cambió (la existencia no toca precios)"
    hechos.clear(); publicar([{**a, "precio": 195.0}, {**b, "existencia": 11.0}], subidos, guardar, 2)
    assert hechos == ["productos/000", "precios/000", "productos/estado"], "un precio nuevo llega a la tablet"
    hechos.clear(); publicar([a], subidos, guardar, 3)
    assert "productosCosto/002" not in hechos or subidos["productos/002"] == {"items": []}

    def falla(ruta, campos):
        raise OSError("sin internet")
    previo = dict(subidos)
    try:
        publicar([{**a, "precio": 199.0}], subidos, falla, 4); assert False
    except OSError:
        assert subidos == previo, "lo que no se subió se reintenta"
    try:
        publicar([], subidos, guardar, 5); assert False
    except ValueError:
        pass
    print("ok")
