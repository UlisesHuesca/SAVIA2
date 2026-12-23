"""Devoluciones de SALIDA. El borrador ya descuenta la cantidad una vez."""
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone

from dashboard.models import Inventario
from user.models import Profile
from .models import Devolucion, Devolucion_Articulos, Salidas, ValeSalidas


def perfil(request):
    usuario = get_object_or_404(
        Profile.objects.filter(
            Q(staff__staff_id=request.user.pk, sustituto__isnull=True)
            | Q(sustituto__staff_id=request.user.pk)),
        pk=request.session.get("selected_profile_id"), st_activo=True,
    )
    if not usuario.distritos_id:
        raise PermissionDenied
    return usuario


def bloquear_salida(usuario, pk):
    # Serializar incluso resoluciones de líneas diferentes del mismo vale.
    ref = get_object_or_404(Salidas, pk=pk)
    vale = get_object_or_404(ValeSalidas.objects.select_for_update(), pk=ref.vale_salida_id)
    if not vale.solicitud_id or vale.solicitud.distrito_id != usuario.distritos_id:
        raise PermissionDenied
    salida = get_object_or_404(Salidas.objects.select_for_update(), pk=pk, vale_salida=vale)
    if not salida.producto_id:
        raise PermissionDenied
    return vale, salida


def bloquear(request, ref, editor=False):
    usuario = perfil(request)
    vale, salida = bloquear_salida(usuario, ref.salida_id)
    dev = get_object_or_404(Devolucion.objects.select_for_update(), pk=ref.pk,
                            salida=salida, solicitud_id=vale.solicitud_id, tipo_id=ref.tipo_id)
    if editor and (dev.almacenista_id != usuario.pk or not usuario.tipo.almacen):
        raise PermissionDenied
    if not editor and not (usuario.tipo.superintendente or (
            usuario.tipo.subdirector and usuario.distritos.nombre != "BOCA DEL RIO")):
        raise PermissionDenied
    return vale, salida, dev


def detalles(dev):
    return Devolucion_Articulos.objects.filter(vale_devolucion=dev)


def en_conflicto(dev):
    otras = Devolucion.objects.filter(salida_id=dev.salida_id, autorizada=None).exclude(pk=dev.pk)
    return otras.filter(complete=True).exists() or Devolucion_Articulos.objects.filter(
        vale_devolucion__in=otras).exists()


def invalida(vale, salida, dev):
    return (dev.autorizada is not None or vale.cancelada or salida.cancelada
            or salida.cantidad < 0 or en_conflicto(dev))


def reservado(dev, salida):
    filas = list(detalles(dev).select_for_update()[:2])
    if len(filas) != 1 or not salida.cancelada_at:
        return None
    item = filas[0]
    if not item.complete or item.producto_id != salida.producto_id or item.cantidad <= 0:
        return None
    return item


@transaction.atomic
def editar(request, ref, data):
    vale, salida, dev = bloquear(request, ref, editor=True)
    if (dev.complete or invalida(vale, salida, dev)
            or str(data.get("id")) != str(salida.producto_id)):
        return JsonResponse({"error": "Revisa el estado de la devolución."}, status=409)
    action = data.get("action")
    if action == "add":
        if detalles(dev).exists() or salida.cancelada_at:
            return JsonResponse({"error": "Ya hay una devolución en proceso."}, status=409)
        try:
            cantidad = Decimal(str(data.get("val_cantidad")))
            if (not cantidad.is_finite() or not 0 < cantidad <= salida.cantidad
                    or cantidad != cantidad.quantize(Decimal("0.01"))):
                raise ValueError
        except (InvalidOperation, ValueError):
            return JsonResponse({"error": "Cantidad no válida."}, status=400)
        comentario = data.get("comentario") or ""
        if not isinstance(comentario, str) or len(comentario) > 100:
            return JsonResponse({"error": "Comentario no válido."}, status=400)
        detalles(dev).create(vale_devolucion=dev, producto_id=salida.producto_id,
                            cantidad=cantidad, precio=salida.precio,
                            comentario=comentario, complete=True)
        salida.cantidad -= cantidad
        salida.cancelada_at = timezone.now()
        salida.seleccionado = True
    elif action == "remove":
        item = reservado(dev, salida)
        if item is None:
            return JsonResponse({"error": "Revisa el detalle del borrador."}, status=409)
        salida.cantidad += item.cantidad
        salida.cancelada_at = None
        salida.seleccionado = False
        item.delete()
    else:
        return JsonResponse({"error": "Acción no válida."}, status=400)
    salida.save(update_fields=["cantidad", "cancelada_at", "seleccionado"])
    return JsonResponse("Item updated, action executed: " + action, safe=False)


def aviso(request, texto):
    messages.warning(request, texto)
    return redirect("matriz-autorizar-devolucion")


@transaction.atomic
def resolver(request, ref, autorizar):
    vale, salida, dev = bloquear(request, ref)
    if not dev.complete or invalida(vale, salida, dev):
        return aviso(request, "Devolución ya resuelta o no disponible. Actualiza la matriz.")
    item = reservado(dev, salida)
    if item is None:
        return aviso(request, "Revisa el saldo y los detalles antes de resolver esta devolución.")
    if autorizar:
        # El saldo procede del borrador. Solo se repone el inventario.
        origen = salida.producto.articulos.producto
        if not origen.producto_id:
            return aviso(request, "Falta identificar el material de origen.")
        try:
            stock = Inventario.objects.select_for_update().get(
                producto_id=origen.producto_id, distrito_id=vale.solicitud.distrito_id)
        except (Inventario.DoesNotExist, Inventario.MultipleObjectsReturned):
            return aviso(request, "Revisa el inventario del material en este distrito.")
        stock.cantidad += item.cantidad
        stock._change_reason = f"Devolución de salida {dev.pk}"
        stock.save(update_fields=["cantidad"])
    else:
        salida.cantidad += item.cantidad
    salida.seleccionado = False
    salida.cancelada = salida.cantidad == 0
    salida.cancelada_at = timezone.now() if salida.cancelada else None
    salida.save(update_fields=["cantidad", "seleccionado", "cancelada", "cancelada_at"])
    dev.autorizada = autorizar
    dev.save(update_fields=["autorizada"])
    # Una reserva pendiente con saldo cero sigue activa hasta su resolución.
    if salida.cancelada and not Salidas.objects.filter(
            Q(cantidad__gt=0) | Q(cancelada_at__isnull=False),
            vale_salida=vale, cancelada=False).exists():
        vale.cancelada = True
        vale.save(update_fields=["cancelada"])
    messages.success(request, "Devolución autorizada." if autorizar else "Devolución rechazada.")
    return redirect("matriz-autorizar-devolucion")
