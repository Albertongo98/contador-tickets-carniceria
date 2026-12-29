"""Catálogo de eleventa → PalmApp (`productos/{lote}` y `productosCosto/{lote}`; contrato: PalmaBridge CONEXIONES §12).

Los productos van en lotes por ID (no uno por documento: serían ~6,200 escrituras) y solo se sube el lote que cambió.
El detalle (costo, ganancia…) va aparte porque solo lo leen la gerente y la dueña. Prueba: python catalogo.py
"""
CADA = 10 * 60  # segundos
PUBLICO = ("codigo", "nombre", "precio", "existencia", "granel")
DETALLE = ("codigo", "costo", "costoAnterior", "ganancia", "precioAnterior", "mayoreo", "minimo", "impuesto")
LOTE = 500      # IDs por documento (~60 KB; el límite de Firestore es 1 MB)


def lotes(productos):
    """{ruta del documento: campos} de todo el catálogo."""
    # ponytail: si algún día se borraran TODOS los productos del último lote, ese documento quedaría viejo.
    docs = {}
    for n in range(max(p["id"] for p in productos) // LOTE + 1):
        docs[f"productos/{n:03d}"], docs[f"productosCosto/{n:03d}"] = {"items": []}, {"items": []}
    for p in productos:
        n = p["id"] // LOTE
        docs[f"productos/{n:03d}"]["items"].append({k: p[k] for k in PUBLICO})
        docs[f"productosCosto/{n:03d}"]["items"].append({k: p[k] for k in DETALLE})
    return docs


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
    guardar = lambda ruta, campos: hechos.append(ruta)
    publicar([a, b], subidos, guardar, 1)
    assert hechos == ["productos/000", "productosCosto/000", "productos/001", "productosCosto/001", "productos/002",
                      "productosCosto/002", "productos/estado"]
    assert all(set(i) == set(PUBLICO) for r, c in subidos.items() if r.startswith("productos/") for i in c["items"]), "costo expuesto"
    hechos.clear(); publicar([a, {**b, "existencia": 11.0}], subidos, guardar, 2)
    assert hechos == ["productos/002", "productos/estado"], "solo sube el lote que cambió"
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
