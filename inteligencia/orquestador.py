"""Catálogo cerrado. No se aceptan consultas, nombres de campo ni código libre."""
from collections import Counter
from unicodedata import normalize
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from itertools import islice
from time import perf_counter

from django.utils import timezone
from dashboard.models import Activo, Unidad
from .analisis import (CENTAVO, clasificar, cobertura, corte_costos, importe,
                       monedas, movimientos, ordenes, periodo, recurrencia)

HERRAMIENTAS = {
    "activos": ("Activos", ["costo", "lineas"], ["barras", "tabla"],
                "Compara activos y abre el detalle de materiales del periodo."),
    "materiales": ("Materiales", ["costo", "lineas", "vales", "solicitudes", "dias"],
                   ["barras", "tabla"], "Ordena los materiales por gasto o movimiento."),
    "pareto": ("Pareto 80 %", ["costo", "lineas"], ["pareto", "tabla"],
               "Identifica los materiales que concentran el 80 % del total."),
    "evolucion": ("Evolución", ["costo", "lineas"], ["tendencia", "barras", "tabla"],
                  "Compara periodos. El costo se muestra por mes y las líneas según el intervalo."),
    "cantidad": ("Cantidades netas", ["cantidad"], ["tabla", "barras"],
                 "Revisa cantidades por material y unidad, con devoluciones descontadas."),
    "recurrencia": ("Recurrencia", ["meses"], ["tabla", "barras"],
                    "Identifica cuántos meses tuvo salidas cada material."),
}


def catalogo(costos):
    return {k: dict(nombre=n, medidas=[x for x in m if costos or x != "costo"],
                    vistas=v, ayuda=a) for k, (n, m, v, a) in HERRAMIENTAS.items()}


def validar(obj, costos):
    if set(obj) != {"conversacion","herramienta","medida","vista","inicio","fin","activo"}:
        raise ValueError
    tool, key = obj["herramienta"], obj["medida"]
    ficha = catalogo(costos)[tool]
    if key == "costo" and not costos:
        raise PermissionError
    if key not in ficha["medidas"] or obj["vista"] not in ficha["vistas"]:
        raise ValueError
    activo = obj["activo"]
    if activo is not None and (tool != "activos" or type(activo) is not int
                               or not 0 <= activo < 2**63):
        raise ValueError
    a, b = (date.fromisoformat(obj[k]) for k in ("inicio", "fin"))
    if (a.isoformat(), b.isoformat()) != (obj["inicio"], obj["fin"]):
        raise ValueError
    try:
        aniversario = a.replace(year=a.year+1)
    except ValueError:
        aniversario = date(a.year+1, 3, 1)
    if not a <= b < aniversario or b >= timezone.localdate():
        raise ValueError
    return tool, key, a, b, activo


def tramos(a, b, costo):
    dias = (b-a).days+1
    while a <= b:
        if costo or dias > 31:
            fin = min(b, (a.replace(day=1)+timedelta(days=32)).replace(day=1)-timedelta(days=1))
        else:
            fin = min(b, a+timedelta(days=6 if dias > 7 else 0))
        yield a, fin
        a = fin+timedelta(days=1)


def es_servicio_generico(valor):
    # Aceptar separadores, espacios invisibles y diferencias de escritura.
    texto = normalize("NFKD", valor or "").upper()
    return "".join(c for c in texto if c.isalnum()) == "NOAPLICASERVICIOS"


def consultar(ids, tool, key, a, b, activo, tiempos, *, diario=False):
    costo = key == "costo"
    detalle = activo is not None
    fisico = detalle or tool == "cantidad"
    por_activo = tool == "activos" and not detalle
    unidades = dict(Unidad.objects.values_list("id", "nombre")) if fisico else {}
    meses_periodo = len(list(periodo(a,b))) if key == "meses" else None
    grupos, intervalos, faltantes = {}, {}, []
    avisos = Counter()
    total = Decimal(0)
    lineas = respaldo = 0
    def grupo(pk, nombre, codigo=None, unidad=None):
        if pk not in grupos:
            g = dict(nombre=nombre or "Sin nombre", codigo=codigo, lineas=0)
            if costo:
                g.update(costo=Decimal(0), faltan=0)
            if fisico:
                g.update(unidad=unidad, cantidad=Decimal(0) if unidad else None)
            if por_activo:
                g["activo"] = pk
            if key in ("vales","solicitudes","dias","meses"):
                g["distintos"] = set()
            grupos[pk] = g
        return grupos[pk]

    if tool == "evolucion":
        intervalos_bi = ((a + timedelta(days=i),) * 2 for i in range((b-a).days + 1))
        for desde, hasta in (intervalos_bi if diario else tramos(a,b,costo)):
            label = desde.strftime("%d/%m/%y")
            if hasta != desde:
                label += " – "+hasta.strftime("%d/%m/%y")
            g = grupo(desde,label)
            while desde <= hasta:
                intervalos[desde] = g
                desde += timedelta(days=1)
    fuente = movimientos(ids,a,b,costo,panel=por_activo,con_unidad=fisico,activo=activo,tiempos=tiempos)
    while lote := list(islice(fuente,2000)):
        if costo:
            t = perf_counter()
            orden = ordenes(lote)
            cambio = monedas(lote,orden)
            tiempos["monedas"] += perf_counter()-t
        for r in lote:
            if r["cancelada"]:
                if r["cantidad"] > 0:
                    avisos["Canceladas con saldo excluidas"] += 1
                continue
            reserva = r["pendiente"]
            if ((r["reservas"] or 0)>1 or bool(reserva)!=bool(r["cancelada_at"])
                    or (reserva is not None and reserva<=0) or r["cantidad"]<0):
                avisos["Saldos sin conciliar excluidos"] += 1
                continue
            neto = r["cantidad"] + (reserva or 0)
            if not neto:
                continue
            lineas += 1
            dia = r["fecha_vale"]
            uid = r.get("unidad_hist")
            if not unidades.get(uid):
                uid = r.get("unidad_catalogo")
                if fisico and unidades.get(uid):
                    respaldo += 1
            unidad = unidades.get(uid)
            if por_activo:
                g = grupo(r["activo_solicitud"] or 0,"Sin activo asignado")
            elif tool == "evolucion":
                g = intervalos[dia]
            else:
                g = grupo((r["material"],uid if fisico else None),r["etiqueta"],r["codigo_material"],unidad)
                if not detalle:
                    g["material_id"] = str(r["material"])
            g["lineas"] += 1
            if detalle:
                g.setdefault("solicitudes_distintas",set()).add(r["solicitud_pk"])
            if fisico:
                if unidad:
                    g["cantidad"] += neto
                else:
                    avisos["Sin unidad, cantidad no sumada"] += 1
            if "distintos" in g:
                g["distintos"].add({"vales":r["vale_salida_id"],"solicitudes":r["solicitud_pk"],
                                    "dias":dia,"meses":(dia.year,dia.month)}[key])
            if costo:
                valor, motivo = importe(r,neto,cambio)
                if valor is None:
                    g["faltan"] += 1
                    faltantes.append(dict(fecha=dia.isoformat(), distrito=r["vale_salida__solicitud__distrito__nombre"],
                        salida=r["pk"],vale=r["vale_salida__folio"],solicitud=r["vale_salida__solicitud__folio"],
                        codigo=r["codigo_material"],material=r["etiqueta"],cantidad=neto,
                        unidad=unidad if fisico else None,entrada=r["entrada"],
                        oc=r.get("oc_revision") or orden.get(r["entrada"]),motivo=motivo))
                else:
                    g["costo"] += valor
                    total += valor

    if por_activo:
        for pk in grupos:
            if pk:
                grupos[pk]["nombre"] = f"Activo #{pk}"
        for x in Activo.objects.filter(pk__in=list(grupos)).values("pk","eco_unidad","codigo","folio","nombre"):
            etiqueta = " · ".join(dict.fromkeys(s.strip() for s in (
                x["eco_unidad"] or x["codigo"] or x["folio"], x["nombre"]) if s and s.strip()))
            campos = [x["nombre"], x["eco_unidad"], x["codigo"], x["folio"], etiqueta]
            grupos[x["pk"]]["sin_clasificar"] = any(
                es_servicio_generico(v) for v in campos)
            if etiqueta:
                grupos[x["pk"]]["nombre"] = etiqueta
        nombres = Counter(g["nombre"] for g in grupos.values())
        for pk, g in grupos.items():
            if nombres[g["nombre"]] > 1:
                g["nombre"] += f" · #{pk}"
    filas = list(grupos.values()) if lineas else []
    solicitudes = set()
    for g in filas:
        if detalle:
            solicitudes.update(g.pop("solicitudes_distintas"))
        if "distintos" in g:
            g[key] = len(g.pop("distintos"))
            if key == "meses":
                g["recurrencia"] = recurrencia(g[key],meses_periodo)
        if costo and detalle:
            g["promedio"] = ((g["costo"]/g["cantidad"]).quantize(CENTAVO,rounding=ROUND_HALF_UP)
                             if g["cantidad"] and not g["faltan"] else None)
    if tool != "evolucion":
        filas.sort(key=lambda g: -(g[key] or 0))
    if sum(g["lineas"] for g in filas)!=lineas:
        raise ValueError
    datos = dict(filas=filas, alcance=cobertura(ids), inicio=a.isoformat(), fin=b.isoformat(),
                 lineas=lineas, solicitudes=len(solicitudes), costos=costo,
                 avisos=dict(avisos), respaldo=respaldo)
    if costo:
        if sum(g["costo"] for g in filas)!=total:
            raise ValueError
        datos.update(importe_conocido=total,valoradas=lineas-len(faltantes),excluidas=faltantes)
    if por_activo:
        # Los totales ya incluyen ambos conceptos. Separarlos antes de la vista y la IA.
        datos["filas"], datos["sin_asignar"] = [], []
        for fila in filas:
            fuera = not fila["activo"] or fila.get("sin_clasificar", False)
            datos["sin_asignar" if fuera else "filas"].append(fila)
    if tool=="pareto":
        if costo:
            corte_costos(filas,total,not faltantes and not avisos)
        else:
            clasificar(filas,key)
    return datos


def unico(pares):
    obj = dict(pares)
    if len(pares) != len(obj):
        raise ValueError
    return obj
