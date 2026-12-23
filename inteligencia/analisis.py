"""Salidas por fecha del vale, con el estado de devoluciones al consultar."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from itertools import groupby

from django.db.models import Count, F, Q, Sum
from itertools import islice
from time import perf_counter
from django.utils import timezone

from compras.models import Compra, Moneda
from dashboard.models import ArticulosparaSurtir, Inventario, Product, Unidad
from entradas.models import EntradaArticulo
from requisiciones.models import Devolucion_Articulos, Salidas
from user.models import Distrito
from dashboard.models import Activo
from collections import Counter

CENTAVO = Decimal("0.01")
BASE = "producto__articulos__producto"
PRODUCTO = BASE + "__producto"


def cobertura(ids):
    return ", ".join(str(n or "Sin nombre") for n in Distrito.objects.filter(
        pk__in=ids).order_by("nombre").values_list("nombre", flat=True))


def completar_historia(lote, modelo, clave, campo, destino):
    # El orden reproduce la última versión por fecha y, en empates, history_id.
    if not lote:
        return
    pendientes = defaultdict(list)
    for r in lote:
        pendientes[r[clave]].append(r)
    for grupo in pendientes.values():
        grupo.sort(key=lambda r: r["created_at"], reverse=True)
    historial = modelo.history.model.objects.filter(
        id__in=list(pendientes), history_date__lte=max(r["created_at"] for r in lote)
    ).order_by("id", "history_date", "history_id").values_list("id", "history_date", campo)
    ultimo = {}
    for pk, fecha, valor in historial.iterator(chunk_size=2000):
        grupo = pendientes[pk]
        while grupo and grupo[-1]["created_at"] < fecha:
            grupo.pop()[destino] = ultimo.get(pk)
        ultimo[pk] = valor
    for pk, grupo in pendientes.items():
        for r in grupo:
            r[destino] = ultimo.get(pk)


def completar_devoluciones(lote, alcance):
    # Leer el saldo y el estado junto a sus reservas en la misma sentencia.
    # Evita combinar saldos viejos con devoluciones recién autorizadas.
    filas = alcance.filter(pk__in=[r["pk"] for r in lote]).order_by()
    filtro = Q(devolucion__tipo__nombre="SALIDA",
               devolucion__autorizada__isnull=True,
               devolucion__devolucion_articulos__producto_id=F("producto_id"),
               devolucion__devolucion_articulos__complete=True)
    datos = filas.values("pk", "producto_id", "cantidad", "cancelada", "cancelada_at").annotate(
        pendiente=Sum("devolucion__devolucion_articulos__cantidad", filter=filtro),
        reservas=Count("devolucion__devolucion_articulos__pk", filter=filtro))
    por_id = {r["pk"]: r for r in datos}
    for r in lote:
        actual = por_id[r["pk"]]
        if actual["producto_id"] != r["producto_id"]:
            raise ValueError("Cambió el producto durante la consulta")
        r.update(actual)


def movimientos(ids, inicio, fin, costos, panel=False, con_unidad=True, activo=None, tiempos=None):
    if tiempos is None:
        tiempos = Counter()
    filas = Salidas.objects.filter(
        vale_salida__solicitud__distrito_id__in=ids,
        vale_salida__created_at__range=(inicio, fin),
        vale_salida__folio__isnull=False,
        **{PRODUCTO+"__servicio": False}
    ).exclude(vale_salida__cancelada=True).annotate(
        material=F(PRODUCTO+"_id"), etiqueta=F(PRODUCTO+"__nombre"),
        codigo_material=F(PRODUCTO+"__codigo"),
        fecha_vale=F("vale_salida__created_at"), solicitud_pk=F("vale_salida__solicitud_id"),
        unidad_catalogo=F(PRODUCTO+"__unidad_id"),
    )
    campos = ["pk", "producto_id", "material", "etiqueta", "codigo_material",
              "fecha_vale", "solicitud_pk", "vale_salida_id"]
    if con_unidad:
        campos.append("unidad_catalogo")
    if costos or con_unidad:
        campos.append("created_at")
    if activo is not None:
        filas = filas.filter(vale_salida__solicitud__activo_id=activo or None)
    if panel:
        filas = filas.annotate(activo_solicitud=F("vale_salida__solicitud__activo_id"))
        campos.append("activo_solicitud")
    if costos:
        filas = filas.annotate(inventario_pk=F(BASE+"_id"))
        campos.extend(["inventario_pk", "vale_salida__folio", "vale_salida__solicitud__folio",
                       "vale_salida__solicitud__distrito__nombre", "precio", "entrada"])
    fuente = filas.order_by("pk").values(*campos).iterator(chunk_size=2000)
    while True:
        inicio_lote = perf_counter()
        lote = list(islice(fuente, 2000))
        tiempos["salidas"] += perf_counter()-inicio_lote
        if not lote:
            return
        t = perf_counter()
        completar_devoluciones(lote, filas)
        tiempos["devoluciones"] += perf_counter()-t
        t = perf_counter()
        if con_unidad:
            completar_historia(lote, Product, "material", "unidad_id", "unidad_hist")
        if costos:
            sin_precio = [r for r in lote if not r["precio"] and not r["cancelada"]]
            completar_historia(sin_precio, ArticulosparaSurtir, "producto_id", "precio", "precio_surtido")
            sin_surtido = [r for r in sin_precio if not r["precio_surtido"]]
            completar_historia(sin_surtido, Inventario, "inventario_pk", "price", "precio_inv")
        tiempos["historia"] += perf_counter()-t
        yield from lote


def ordenes(lote):
    entradas = {r["entrada"] for r in lote if r["entrada"]}
    return dict(EntradaArticulo.objects.filter(pk__in=entradas).values_list(
        "pk", "entrada__oc_id"))


def monedas(lote, orden):
    # Buscar las condiciones de la OC vigentes al registrar cada salida.
    from bisect import bisect_right
    fechas, datos = defaultdict(list), defaultdict(list)
    if orden:
        qs = Compra.history.model.objects.filter(
            id__in=set(orden.values()), history_date__lte=max(r["created_at"] for r in lote)
        ).order_by("id", "history_date", "history_id")
        for pk, fecha, moneda, tc in qs.values_list("id", "history_date", "moneda_id", "tipo_de_cambio"):
            fechas[pk].append(fecha)
            datos[pk].append((moneda, tc))
    nombres = dict(Moneda.objects.filter(pk__in={m for v in datos.values() for m, _ in v})
                   .values_list("pk", "nombre"))

    def cambio(r):
        entrada = r["entrada"]
        if entrada == 0:
            return Decimal(1), None
        if entrada is None:
            return None, "Origen de la salida sin identificar"
        if entrada not in orden:
            return None, "No se encontró la línea de entrada"
        pk = orden[entrada]
        if not pk:
            return None, "Entrada sin orden de compra vinculada"
        r["oc_revision"] = pk
        i = bisect_right(fechas[pk], r["created_at"]) - 1
        if i < 0:
            return None, "Orden sin historial a la fecha de registro"
        moneda, tc = datos[pk][i]
        nombre = (nombres.get(moneda) or "").strip().upper()
        if nombre in ("PESOS", "MXN", "PESO MEXICANO"):
            return Decimal(1), None
        if nombre in ("USD", "DOLARES", "DÓLARES"):
            if tc and tc > 0:
                return tc, None
            return None, "Tipo de cambio USD ausente o no positivo"
        return None, "Moneda no admitida" if nombre else "Sin moneda identificada"
    return cambio


def importe(r, neto, cambio):
    for campo, origen in (("precio", "salida"), ("precio_surtido", "surtimiento"),
                          ("precio_inv", "inventario")):
        valor = r[campo]
        if not valor:
            continue
        if valor < 0:
            return None, "Precio negativo en " + origen
        factor, motivo = (Decimal(1), None) if campo == "precio_inv" else cambio(r)
        if motivo:
            return None, motivo
        precio = (valor * factor).quantize(CENTAVO, rounding=ROUND_HALF_UP)
        if precio <= 0:
            return None, "Precio unitario inferior a medio centavo"
        return (precio * neto).quantize(CENTAVO, rounding=ROUND_HALF_UP), None
    return None, "Sin precio positivo en salida, surtimiento ni inventario histórico"


def corte_costos(filas, total, completo):
    validas = [p for p in filas if p["costo"] is not None and p["costo"] > 0]
    if sum(p["costo"] for p in validas) != total:
        raise ValueError
    clasificar(validas, "costo")
    if not completo:
        for p in validas:
            p.pop("abc", None)


def periodo(inicio, fin):
    cursor = inicio.replace(day=1)
    while cursor <= fin:
        yield cursor.isoformat()[:7]
        cursor = (cursor + timedelta(days=32)).replace(day=1)


def recurrencia(activos, meses):
    for minimo, texto in [(10, "Permanente"), (7, "Frecuente"), (4, "Ocasional")]:
        if activos * 12 >= meses * minimo:
            return texto
    return "Esporádico"


def clasificar(filas, clave):
    # Para ABC y Pareto una misma frecuencia o costo no se parte en dos.
    orden = sorted(filas, key=lambda f: -f[clave])
    total = sum(f[clave] for f in orden)
    if not total:
        return
    suma = 0
    for _, grupo in groupby(orden, key=lambda f: f[clave]):
        clase = "A" if suma*100 < 80*total else "B" if suma*100 < 95*total else "C"
        for f in grupo:
            suma += f[clave]
            f["corte_"+clave] = clase == "A"
            f["acum_"+clave] = suma
            if clave == "costo":
                f["abc"] = clase


class Resumen:
    def __init__(self, inicio, fin, costos):
        self.costos = costos
        self.activos = defaultdict(set)
        self.detalle = defaultdict(dict)
        self.materiales = {}
        self.dias = Counter()
        self.periodos = []
        self.meses = {}
        self.indice = {}
        duracion = (fin - inicio).days + 1
        self.escala = "día" if duracion <= 7 else "semana" if duracion <= 31 else "mes"
        dia = inicio
        while dia <= fin:
            if self.escala == "día":
                ultimo = dia
            elif self.escala == "semana":
                ultimo = min(fin, dia + timedelta(days=6))
            else:
                siguiente = (dia.replace(day=1) + timedelta(days=32)).replace(day=1)
                ultimo = min(fin, siguiente - timedelta(days=1))
            punto = dict(desde=dia.isoformat(), hasta=ultimo.isoformat(), lineas=0)
            if costos:
                punto.update(importe=Decimal(0), valoradas=0)
            self.periodos.append(punto)
            while dia <= ultimo:
                self.indice[dia] = punto
                self.meses.setdefault(dia.strftime('%Y-%m'), len(self.meses))
                dia += timedelta(days=1)

    def registrar(self, fila, valor, neto, unidad):
        dia = fila["fecha_vale"]
        self.dias[dia] += 1
        activo = fila["activo_solicitud"]
        self.activos[activo].add(fila["solicitud_pk"])
        material = fila["material"]
        clave = (material, fila["unidad_hist"])
        if material not in self.materiales:
            self.materiales[material] = dict(
                nombre=fila["etiqueta"] or "Sin nombre", codigo=fila["codigo_material"],
                lineas=0, serie=[[0, None, Decimal(0)] if self.costos else [0] for _ in self.meses])
        producto = self.materiales[material]
        if clave not in self.detalle[activo]:
            self.detalle[activo][clave] = dict(
                nombre=producto["nombre"], codigo=producto["codigo"], unidad=unidad,
                cantidad=Decimal(0) if unidad else None, lineas=0)
        item = self.detalle[activo][clave]
        if unidad:
            item["cantidad"] += neto
        mes = producto["serie"][self.meses[dia.strftime("%Y-%m")]]
        punto = self.indice[dia]
        mes[0] += 1
        punto["lineas"] += 1
        for grupo in (producto, item):
            grupo["lineas"] += 1
            if self.costos:
                grupo.setdefault("costo", Decimal(0))
                grupo.setdefault("faltan", 0)
                if valor is None:
                    grupo["faltan"] += 1
                else:
                    grupo["costo"] += valor
        if self.costos and valor is not None:
            mes[2] += valor
            punto["importe"] += valor
            punto["valoradas"] += 1

    def datos(self, conciliado, completo):
        claves = [pk for pk in self.activos if pk is not None]
        etiquetas = {}
        for a in Activo.objects.filter(pk__in=claves).values("pk", "eco_unidad", "codigo", "folio", "nombre"):
            codigo = a["eco_unidad"] or a["codigo"] or a["folio"]
            etiquetas[a["pk"]] = " · ".join(dict.fromkeys(
                v.strip() for v in (codigo, a["nombre"]) if v and v.strip()))
        nombres = Counter(etiquetas.values())
        activos = []
        for pk, grupos in self.detalle.items():
            nombre = etiquetas.get(pk)
            if pk is None:
                nombre = "Sin activo asignado"
            elif not nombre or nombres[nombre] > 1:
                nombre = f"{nombre or 'Activo'} · #{pk}"
            items = list(grupos.values())
            a = dict(nombre=nombre, asignado=pk is not None, materiales=items,
                     solicitudes=len(self.activos[pk]), lineas=sum(g["lineas"] for g in items))
            if self.costos:
                a["faltan"] = sum(g["faltan"] for g in items)
                a["costo"] = sum(g["costo"] for g in items)
                for g in items:
                    g["promedio"] = ((g["costo"]/g["cantidad"]).quantize(CENTAVO, rounding=ROUND_HALF_UP)
                                     if g["cantidad"] and not g["faltan"] else None)
            activos.append(a)
        productos = list(self.materiales.values())
        if conciliado:
            clasificar(productos, "lineas")

        if sum(a["lineas"] for a in activos) != sum(p["lineas"] for p in productos):
            raise ValueError
        return dict(escala=self.escala, periodos=self.periodos, dias=len(self.dias),
                    solicitudes=sum(map(len, self.activos.values())), activos=len(claves),
                    productos=productos, desglose=activos)


def informe(ids, args, costos, meta):
    from itertools import islice
    inicio, fin = (date.fromisoformat(args[k]) for k in ("inicio", "fin"))
    meses = list(periodo(inicio, fin))
    grupos = {}
    importe_conocido = Decimal(0)
    valoradas = 0
    por_unidad = defaultdict(Decimal)
    alertas = defaultdict(int)
    excluidas = []
    respaldo = 0
    unidades = dict(Unidad.objects.values_list("id", "nombre"))
    meta["fase"] = "movimientos_anuales"
    panel = bool(meta.get("panel"))
    tablero = Resumen(inicio, fin, costos) if panel else None
    fuente = movimientos(ids, inicio, fin, costos, panel)
    while lote := list(islice(fuente, 1000)):
        if costos:
            orden = ordenes(lote)
            cambio = monedas(lote, orden)
        for r in lote:
            if r["cancelada"]:
                if r["cantidad"] > 0:
                    alertas["Canceladas con saldo excluidas, revisar historial"] += 1
                continue
            reserva = r["pendiente"]
            if ((r["reservas"] or 0) > 1 or bool(reserva) != bool(r["cancelada_at"])
                    or (reserva is not None and reserva <= 0) or r["cantidad"] < 0):
                alertas["Líneas excluidas por saldo o devolución sin conciliar"] += 1
                continue
            # El borrador ya redujo el saldo. Se restituye solo mientras está pendiente.
            neto = r["cantidad"] + (reserva or 0)
            if not neto:
                continue
            unidad = unidades.get(r["unidad_hist"])
            if not unidad and unidades.get(r["unidad_catalogo"]):
                r["unidad_hist"] = r["unidad_catalogo"]
                unidad = unidades[r["unidad_hist"]]
                respaldo += 1
            if not unidad:
                alertas["Líneas sin unidad en historial ni catálogo, cantidad no sumada"] += 1
            key = (r["material"], r["unidad_hist"])
            if key not in grupos:
                grupos[key] = dict(nombre=r["etiqueta"] or "Sin nombre", codigo=r["codigo_material"],
                    unidad=unidad, lineas=0, vales=set(), solicitudes=set(), dias=set(),
                    cantidad=Decimal(0) if unidad else None,
                    serie=[[0, Decimal(0) if unidad else None, None, set(), set(), set(), 0] for _ in meses])
                if costos:
                    grupos[key].update(costo=Decimal(0), faltantes=0)
                    for punto in grupos[key]["serie"]:
                        punto[2] = Decimal(0)
            g = grupos[key]
            dia = r["fecha_vale"]
            punto = g["serie"][meses.index(dia.isoformat()[:7])]
            g["lineas"] += 1
            punto[0] += 1
            punto[3].add(r["vale_salida_id"])
            punto[4].add(r["solicitud_pk"])
            punto[5].add(dia)
            punto[6] = 1
            g["vales"].add(r["vale_salida_id"])
            g["solicitudes"].add(r["solicitud_pk"])
            g["dias"].add(dia)
            if unidad:
                por_unidad[unidad] += neto
                g["cantidad"] += neto
                punto[1] += neto
            if costos:
                valor, motivo = importe(r, neto, cambio)
                if valor is None:
                    g["faltantes"] += 1
                    excluidas.append(dict(
                        fecha=dia.isoformat(), distrito=r["vale_salida__solicitud__distrito__nombre"],
                        salida=r["pk"], vale=r["vale_salida__folio"],
                        solicitud=r["vale_salida__solicitud__folio"],
                        codigo=r["codigo_material"], material=r["etiqueta"],
                        cantidad=neto, unidad=unidad, entrada=r["entrada"],
                        oc=r.get("oc_revision") or orden.get(r["entrada"]), motivo=motivo))
                    alertas["Líneas sin valoración histórica suficiente"] += 1
                else:
                    importe_conocido += valor
                    valoradas += 1
                    g["costo"] += valor
                    if punto[2] is not None:
                        punto[2] += valor

            if panel:
                tablero.registrar(r, valor if costos else None, neto, unidad)
    filas = list(grupos.values())
    for g in filas:
        for k in ("vales", "solicitudes", "dias"):
            g[k] = len(g[k])
        for punto in g["serie"]:
            punto[3:6] = map(len, punto[3:6])
        g["meses"] = sum(p[0] > 0 for p in g["serie"])
        g["recurrencia"] = recurrencia(g["meses"], len(meses))
        if costos:
            if g["faltantes"] == g["lineas"]:
                g["costo"] = None
            g["promedio"] = ((g["costo"]/g["cantidad"]).quantize(CENTAVO, rounding=ROUND_HALF_UP)
                             if g["cantidad"] and not g["faltantes"] else None)
    conciliado = not any(k.startswith(("Líneas excluidas", "Canceladas con saldo")) for k in alertas)
    completo = costos and conciliado and not excluidas
    if conciliado:
        clasificar(filas, "lineas")
    if costos:
        if valoradas + len(excluidas) != sum(g["lineas"] for g in filas):
            raise ValueError
        corte_costos(filas, importe_conocido, completo)
    resumen = dict(importe_conocido=importe_conocido, valoradas=valoradas, excluidas=excluidas) if costos else {}
    if panel:
        datos = tablero.datos(conciliado, completo)
        if costos:
            corte_costos(datos["productos"], importe_conocido, completo)
        resumen["tablero"] = datos
        if costos:
            activos = datos["desglose"]
            datos["asignado"] = sum((a["costo"] for a in activos if a["asignado"]), Decimal(0))
            if (sum(a["costo"] for a in activos) != importe_conocido
                    or sum(p["costo"] for p in datos["productos"]) != importe_conocido
                    or sum(a["lineas"] - a["faltan"] for a in activos) != valoradas):
                raise ValueError
        filas = []
    return dict(**resumen, respaldo=respaldo, unidades=sorted(por_unidad.items()), operacion="analisis", alcance=cobertura(ids), inicio=args["inicio"], fin=args["fin"],
                corte=timezone.localdate().isoformat(), meses=meses, filas=filas, avisos=dict(alertas),
                costos=costos, conciliado=conciliado, completo=completo, metrica=args["metrica"], vista=args["vista"],
                limite=args["limite"])
