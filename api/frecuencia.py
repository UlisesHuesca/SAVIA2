"""Frecuencia de líneas de salida. Piloto cerrado por defecto."""
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import DatabaseError
from django.db.models import Count
from django.http import JsonResponse
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import APIException
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.views import APIView

from requisiciones.models import Salidas
from user.models import Distrito, Profile


def error(status):
    return JsonResponse({"error": "Consulta no disponible."}, status=status)


def filtros(params):
    if set(params) != {"operacion", "inicio", "fin", "limite"}:
        raise ValueError
    if any(len(params.getlist(k)) != 1 for k in params):
        raise ValueError
    if params["operacion"] != "frecuencia" or not re.fullmatch(
        r"[1-9]|[1-4][0-9]|50", params["limite"]
    ):
        raise ValueError
    inicio, fin = (date.fromisoformat(params[k]) for k in ("inicio", "fin"))
    if (inicio.isoformat(), fin.isoformat()) != (params["inicio"], params["fin"]):
        raise ValueError
    hoy = datetime.now(ZoneInfo("America/Mexico_City")).date()
    if not 0 <= (fin - inicio).days < 31 or fin >= hoy:
        raise ValueError
    return inicio, fin, int(params["limite"])


def alcance(user):
    mapa = getattr(settings, "SAVIA004_PERFILES", {})
    perfil_id = mapa.get(str(user.pk)) if isinstance(mapa, dict) else None
    if type(perfil_id) is not int or perfil_id <= 0 or not user.is_active:
        return []
    if not user.has_perm("requisiciones.view_salidas"):
        return []
    perfil = Profile.objects.select_related("tipo").filter(
        pk=perfil_id, staff__staff_id=user.pk, st_activo=True,
        sustituto__isnull=True, tipo__isnull=False,
    ).first()
    if not perfil or not (perfil.tipo.nombre or "").strip():
        return []
    if perfil.tipo.nombre in ("Control", "Admin"):
        ids = perfil.almacen.values_list("distrito_id", flat=True)
    else:
        ids = [perfil.distritos_id]
    return list(Distrito.objects.filter(pk__in=ids).exclude(
        nombre__in=["BRASIL", "ALTAMIRA ALTERNATIVO", "VH SECTOR 6", "Yerod"]
    ).values_list("pk", flat=True))


def frecuencia(ids, inicio, fin, limite, *, productos_visibles=None):
    clave = "producto__articulos__producto__producto_id"
    filas = (Salidas.objects.filter(
        vale_salida__solicitud__distrito_id__in=ids,
        vale_salida__created_at__range=(inicio, fin),
        vale_salida__folio__isnull=False,
        producto__articulos__producto__producto__servicio=False,
    ).values(clave).annotate(n=Count("pk")).order_by("-n", clave))
    grupos = []
    total = resto = faltan = distintos = 0
    for pk, n in filas.values_list(clave, "n").iterator(chunk_size=256):
        total += n
        if pk is None:
            faltan += n
            continue
        distintos += 1
        if distintos > limite and n < grupos[limite - 1]["lineas"]:
            resto += n
            continue
        # Solo el chat interno solicita las claves. La API conserva los alias.
        if productos_visibles is not None:
            productos_visibles.append(pk)
        grupos.append({"alias": f"Material {distintos}", "lineas": n})
    return dict(version=1, operacion="frecuencia", cobertura="completa",
                unidad="lineas", fecha_base="vale", alcance="perfil_autorizado",
                inicio=inicio.isoformat(), fin=fin.isoformat(), limite=limite,
                total_lineas=total, materiales_distintos=distintos,
                sin_identidad=faltan, grupos=grupos, resto_lineas=resto,
                empate_en_corte=len(grupos) > limite)


@method_decorator(never_cache, name="dispatch")
class FrecuenciaMateriales(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]
    renderer_classes = [JSONRenderer]
    http_method_names = ["get"]

    def dispatch(self, request, *args, **kwargs):
        if getattr(settings, "SAVIA004_API_ENABLED", False) is not True:
            return error(404)
        try:
            return super().dispatch(request, *args, **kwargs)
        except (DatabaseError, TimeoutError):
            return error(503)

    def handle_exception(self, exc):
        if isinstance(exc, APIException):
            response = error(exc.status_code)
            if exc.status_code == 401:
                response["WWW-Authenticate"] = "Token"
            return response
        return super().handle_exception(exc)

    def get(self, request):
        try:
            args = filtros(request.query_params)
        except ValueError:
            return error(400)
        ids = alcance(request.user)
        if not ids:
            return error(403)
        return JsonResponse(frecuencia(ids, *args))
