"""Catálogo de opciones que puede resolver salidas_materiales.v1."""
from django.http import JsonResponse
from .bi_salidas import SalidasBI, authorized_districts, error, permite_importes


def medida(clave, etiqueta, unidad, definicion, formula, campo, operacion="conteo"):
    return dict(id=clave, nombre=etiqueta, unidad=unidad, definicion=definicion,
                formula=formula, campo=campo, operacion=operacion)


MEDIDAS = [
    medida("partidas", "Partidas de salida", "partidas",
           "Cada registro de producto en un vale cuenta una vez, independientemente de la cantidad.",
           "Contar registros incluidos", "total_lineas"),
    medida("promedio_diario", "Partidas por día", "partidas/día",
           "Promedio por día calendario, incluidos los días sin movimientos.",
           "Partidas de salida / días calendario", "total_lineas", "promedio_calendario"),
    medida("codigos", "Códigos distintos", "códigos",
           "Códigos de material no vacíos en el periodo y alcance elegidos.",
           "Contar códigos únicos tras quitar espacios exteriores", "codigos_material_distintos", "distintos"),
    medida("nombres", "Nombres distintos", "nombres",
           "Productos con el mismo nombre cuentan una vez. Se omiten nombres vacíos.",
           "Contar nombres únicos tras quitar espacios exteriores", "nombres_material_distintos", "distintos"),
]


CANTIDAD = medida("cantidad", "Cantidad registrada", "unidad seleccionada",
                  "Suma por día y unidad de las partidas incluidas, sin ajuste adicional por devoluciones. "
                  "Se excluyen las partidas sin unidad.",
                  "Sumar cantidad por fecha del vale y unidad", "valores", "suma_por_unidad")


def catalogo(zonas):
    vistas = [
        dict(id="periodo", nombre="Periodo completo", tabla="resumen_periodo",
             medidas=[m["id"] for m in MEDIDAS], vistas=["kpi", "tabla"]),
        dict(id="fecha", nombre="Día del vale", tabla="salidas_diarias",
             medidas=["partidas", "codigos", "nombres"], campo="lineas", etiqueta="fecha",
             vistas=["tendencia", "barras", "tabla"]),
        dict(id="distrito", nombre="Distrito", tabla="salidas_distrito",
             medidas=["partidas", "codigos", "nombres"], campo="lineas", etiqueta="nombre", clave="distrito_id",
             vistas=["barras", "tabla"]),
        dict(id="fecha_unidad", nombre="Día del vale por unidad", tabla="cantidades_diarias",
             medidas=["cantidad"], campo="valores", etiqueta="unidad",
             vistas=["tendencia", "barras", "tabla"]),
        dict(id="material", nombre="Material · 10 con mayor frecuencia", tabla="ranking_materiales",
             medidas=["partidas"], campo="lineas", etiqueta="nombre", clave="material_id",
             limite=10, vistas=["barras", "tabla"]),
    ]
    datos = dict(id="salidas_materiales", nombre="Salidas de materiales",
                 contrato="salidas_materiales.v1", medidas=MEDIDAS + [CANTIDAD], dimensiones=vistas,
                 criterio="Fecha del vale con folio y producto enlazado, sin servicios. "
                          "No se filtra por cancelación ni cierre del vale.",
                 filtros=dict(periodo=dict(desde="fecha_inicio", hasta="fecha_fin",
                                            max_dias=31, dias_cerrados=True, inclusivo=True,
                                            zona="America/Mexico_City"),
                              distrito=dict(opcional=True, opciones=[
                                  dict(id=k, nombre=v) for k, v in sorted(zonas.items(), key=lambda x: x[1])
                              ])))
    return dict(contrato="catalogo_bi.v1", modulos=[
        dict(id="almacen", nombre="Almacén", conjuntos=[datos])
    ])


class CatalogoBI(SalidasBI):
    """Misma autenticación, interruptor, métodos y política de caché de A03."""
    def get(self, request):
        if request.query_params:
            return error(400)
        zones = authorized_districts(request.user)
        data = catalogo(zones)
        if permite_importes(request.user, zones):
            ds = data["modulos"][0]["conjuntos"][0]
            ds["medidas"].append(medida("costo", "Costo conocido", "MXN",
                "Importe neto según SAVIA BI. Excluye cancelaciones y partidas sin valorar.",
                "Valoración histórica en MXN", "importe_conocido", "suma"))
            for key, label, views in [("costo_periodo", "Periodo", ["kpi", "tabla"]),
                                      ("costo_fecha", "Día del vale", ["barras", "tabla"])]:
                ds["dimensiones"].append(dict(id=key, nombre=label, tabla="costos",
                    medidas=["costo"], campo="importe_conocido", etiqueta="fecha", vistas=views))
        return JsonResponse(data)
