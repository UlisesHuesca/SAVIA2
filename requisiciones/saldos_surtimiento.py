"""Límites de surtimiento de una partida de solicitud normal."""
from decimal import Decimal

from django.db.models import DecimalField, ExpressionWrapper, F, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce

from dashboard.models import ArticulosparaSurtir
from .models import Devolucion_Articulos, Salidas


def con_saldo(partidas):
    """Calcula la demanda restante, incluyendo movimientos en preparación."""
    campo = DecimalField(max_digits=14, decimal_places=2)
    cero = Value(Decimal("0.00"), output_field=campo)
    salidas = Salidas.objects.filter(
        producto_id=OuterRef("pk"), cancelada=False,
    ).order_by().values("producto_id").annotate(total=Sum("cantidad")).values("total")
    devoluciones = Devolucion_Articulos.objects.filter(
        Q(vale_devolucion__autorizada__isnull=True) | Q(vale_devolucion__autorizada=True),
        producto_id=OuterRef("pk"), complete=True,
        vale_devolucion__tipo__nombre__in=("APARTADO", "SIN SALIDA", "SALIDA"),
    ).order_by().values("producto_id").annotate(total=Sum("cantidad")).values("total")
    return partidas.annotate(
        saldo_demanda=ExpressionWrapper(
            F("articulos__cantidad")
            - Coalesce(Subquery(salidas, output_field=campo), cero)
            - Coalesce(Subquery(devoluciones, output_field=campo), cero),
            output_field=campo,
        ),
    )


def disponibles(partidas):
    """El saldo registrado debe ser positivo, estar apartado y caber en la demanda."""
    return con_saldo(partidas).filter(
        surtir=True, cantidad__gt=0, cantidad__lte=F("saldo_demanda"),
        articulos__producto__producto__servicio=False,
    )


def saldo_demanda(producto):
    return max(Decimal("0.00"), con_saldo(
        ArticulosparaSurtir.objects.filter(pk=producto.pk)
    ).values_list("saldo_demanda", flat=True).get())


def saldo_surtible(producto):
    if not producto.surtir or producto.articulos.producto.producto.servicio:
        return Decimal("0.00")
    if 0 < producto.cantidad <= saldo_demanda(producto):
        return producto.cantidad
    return Decimal("0.00")


def cantidad_pendiente(producto):
    """Parte de la demanda que aún puede abastecerse sin duplicar apartados."""
    if producto.cantidad < 0:
        return Decimal("0.00")
    return max(Decimal("0.00"), min(
        producto.cantidad_requisitar,
        saldo_demanda(producto) - producto.cantidad,
    ))
