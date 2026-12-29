"""Catálogo de opciones que puede resolver salidas_materiales.v1."""
from django.http import JsonResponse
from .bi_salidas import SalidasBI, authorized_districts, error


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


def catalogo(zonas):
    vistas = [
        dict(id="periodo", nombre="Periodo completo", tabla="resumen_periodo",
             medidas=[m["id"] for m in MEDIDAS], vistas=["kpi", "tabla"]),
        dict(id="fecha", nombre="Día del vale", tabla="salidas_diarias",
             medidas=["partidas"], campo="lineas", etiqueta="fecha",
             vistas=["tendencia", "barras", "tabla"]),
        dict(id="distrito", nombre="Distrito", tabla="salidas_distrito",
             medidas=["partidas"], campo="lineas", etiqueta="nombre", clave="distrito_id",
             vistas=["barras", "tabla"]),
        dict(id="material", nombre="Material · 10 con mayor frecuencia", tabla="ranking_materiales",
             medidas=["partidas"], campo="lineas", etiqueta="nombre", clave="material_id",
             limite=10, vistas=["barras", "tabla"]),
    ]
    datos = dict(id="salidas_materiales", nombre="Salidas de materiales",
                 contrato="salidas_materiales.v1", medidas=MEDIDAS, dimensiones=vistas,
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
        return JsonResponse(catalogo(authorized_districts(request.user)))
