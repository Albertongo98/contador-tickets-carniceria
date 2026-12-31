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
           "depto",        # el de La Palma (no el fiscal de eleventa); solo si tiene
           "semana",       # solo si se vendió esta semana y le falta el costo real o el departamento
           "contar",       # solo si conviene contarlo (surtido.py): {por, n}
           "parado",       # solo si tiene existencia y no se vende ni se surte (quietos.parados): {venta, entro}
           "quieto")       # solo si lleva un año sin nada (quietos.py): {venta, cambio}
SI_HAY = ("componentes", "inventario", "depto", "semana", "contar", "parado", "quieto")
PRECIO = ("codigo", "nombre", "precio", "granel")
SURTIDO = ("codigo", "porDia", "caja", "entradas")  # §27, aparte: dice cuánto se vende y solo lo lee quien puede ver las ventas
LOTE = 500      # IDs por documento (~60 KB; el límite de Firestore es 1 MB)


def lotes(productos):
    """{ruta del documento: campos} de todo el catálogo."""
    # ponytail: si algún día se borraran TODOS los productos del último lote, ese documento quedaría viejo.
    docs = {}
    familias = {"productos": PUBLICO, "productosCosto": DETALLE, "precios": PRECIO, "surtido": SURTIDO}
    for n in range(max(p["id"] for p in productos) // LOTE + 1):
        docs.update({f"{f}/{n:03d}": {"items": []} for f in familias})
    for p in productos:
        n = p["id"] // LOTE
        for f, campos in familias.items():
            if f == "surtido" and not p.get("porDia"):
                continue
            docs[f"{f}/{n:03d}"]["items"].append({k: p[k] for k in campos if k not in SI_HAY or p[k] is not None})
    return docs


def inventario_nuevo(productos, avisados):
    """(mal, nuevos): los códigos con existencia imposible y los que no se han avisado."""
    mal = {p["codigo"]: p["nombre"] for p in productos if p["inventario"] is not None}
    return mal, [n for c, n in mal.items() if c not in avisados]


def sin_costo_real(productos, servicios=()):
    """Se venden y no tienen costo, o cuestan más de lo que dejan. Los combos no: su costo sale de los ingredientes."""
    return [p for p in productos if p["quieto"] is None and p["codigo"] not in servicios and not p["componentes"] and (not p["costo"] or p["ganancia"] <= 0) and p["precio"] > 0]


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
    guardar("precios/estado", {"revisadoEn": ahora_ms})  # la tablet de la carnicería: ¿los precios de las etiquetas están al día?


if __name__ == "__main__":
    resto = dict.fromkeys(DETALLE)
    a = {**resto, "id": 3, "codigo": "1056", "nombre": "Deshebrada", "precio": 189.0, "costo": 120.0, "granel": True, "existencia": None}
    b = {**resto, "id": 1200, "codigo": "750", "nombre": "Coca", "precio": 47.0, "costo": 38.5, "granel": False, "existencia": 12.0}
    hechos, subidos = [], {}
    normal = {**b, "ganancia": 8.5}
    assert sin_costo_real([normal, {**normal, "costo": None, "ganancia": None}, {**normal, "ganancia": -1.0}, {**normal, "costo": None, "quieto": {}}])[0]["costo"] is None
    assert len(sin_costo_real([normal, {**normal, "costo": None, "ganancia": None}, {**normal, "ganancia": -1.0}, {**normal, "costo": None, "quieto": {}}])) == 2
    combo = [{"codigo": "1056", "cantidad": 2.0}]
    assert lotes([a, {**a, "componentes": combo}])["productosCosto/000"]["items"][1]["componentes"] == combo
    raro = {**b, "existencia": 57501020.0, "inventario": {"antes": 2.0, "entro": 57501012.0, "cuando": "2026-12-21T11:42"}}
    assert "inventario" in lotes([raro])["productosCosto/002"]["items"][0] and "inventario" not in lotes([b])["productosCosto/002"]["items"][0]
    assert inventario_nuevo([a, raro], []) == ({"750": "Coca"}, ["Coca"]) and inventario_nuevo([a, raro], ["750"])[1] == []
    assert "componentes" not in lotes([a])["productosCosto/000"]["items"][0]
    guardar = lambda ruta, campos: hechos.append(ruta)
    publicar([a, b], subidos, guardar, 1)
    assert hechos == [f"{f}/{n:03d}" for n in range(3) for f in ("productos", "productosCosto", "precios", "surtido")] + ["productos/estado", "precios/estado"]
    assert all(set(i) == set(PRECIO) for r, c in subidos.items() if r.startswith("precios/") for i in c["items"]), "costo expuesto"
    assert all(set(i) == set(PUBLICO) for r, c in subidos.items() if r.startswith("productos/") for i in c["items"]), "costo expuesto"
    hechos.clear(); publicar([a, {**b, "existencia": 11.0}], subidos, guardar, 2)
    assert hechos == ["productos/002", "productos/estado", "precios/estado"], "solo sube el lote que cambió (la existencia no toca precios)"
    hechos.clear(); publicar([{**a, "precio": 195.0}, {**b, "existencia": 11.0}], subidos, guardar, 2)
    assert hechos == ["productos/000", "precios/000", "productos/estado", "precios/estado"], "un precio nuevo llega a la tablet"
    vende = lotes([{**a, "porDia": 2.5, "caja": None, "entradas": []}, b])
    assert vende["surtido/000"] == {"items": [{"codigo": "1056", "porDia": 2.5, "caja": None, "entradas": []}]} and vende["surtido/002"] == {"items": []}
    assert "porDia" not in vende["productosCosto/000"]["items"][0], "cuánto se vende no va con el costo"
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
