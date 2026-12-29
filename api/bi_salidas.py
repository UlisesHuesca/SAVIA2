"""POC-006. Consulta privada para un solo propietario de Sites."""
import os
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from secrets import compare_digest
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import DatabaseError
from django.db.models import Count, Sum
from django.http import JsonResponse
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import APIException, AuthenticationFailed, PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.views import APIView

from requisiciones.models import Salidas
from user.models import Distrito, Profile
from user.utils import obtener_empresa_por_host


def config(key):
    return os.getenv("SAVIA_BI_" + key, "")


class OwnerAuthentication(BaseAuthentication):
    def authenticate_header(self, request):
        return "Bearer"

    def authenticate(self, request):
        token = config("TOKEN")
        if not (request.is_secure() and re.fullmatch(r"[A-Za-z0-9_-]{43,128}", token)
                and compare_digest(request.headers.get("Authorization", "").encode(),
                                   ("Bearer " + token).encode())):
            raise AuthenticationFailed()
        owner = config("OWNER")
        if (not owner.strip() or request.headers.get("X-Savia-Visitor") != owner
                or obtener_empresa_por_host(request) != "VORDCAB"
                or not re.fullmatch(r"[1-9][0-9]{0,17}", config("USER_ID"))):
            raise PermissionDenied()
        user = get_user_model().objects.filter(pk=int(config("USER_ID")), is_active=True).first()
        if not user or not user.has_perm("requisiciones.view_salidas"):
            raise PermissionDenied()
        return user, None


def authorized_districts(user, *, for_costs=False):
    if not re.fullmatch(r"[1-9][0-9]{0,17}", config("PROFILE_ID")):
        raise PermissionDenied()
    profile = Profile.objects.select_related("tipo", "distritos").filter(
        pk=int(config("PROFILE_ID")), staff__staff_id=user.pk, st_activo=True,
        sustituto__isnull=True, tipo__isnull=False, proveedor__isnull=True,
    ).first()
    if not profile or not (profile.tipo.nombre or "").strip():
        raise PermissionDenied()
    if for_costs and (profile.tipo.proveedor_externo is not False
                      or profile.tipo.nombre not in {"Admin", "Subdirector_Administrativo"}):
        raise PermissionDenied()
    excluded = {"YEROD", "BRASIL", "ALTAMIRA ALTERNATIVO", "VH SECTOR 6"}
    home = profile.distritos
    if home and (not home.status or not (home.nombre or "").strip()
                 or home.nombre.strip().upper() in excluded):
        raise PermissionDenied()
    if profile.tipo.nombre in ("Control", "Admin"):
        ids = profile.almacen.values_list("distrito_id", flat=True)
    else:
        ids = [profile.distritos_id]
    zones = {str(pk): name.strip() for pk, name in
             Distrito.objects.filter(pk__in=ids, status=True).values_list("pk", "nombre")
             if (name or "").strip() and name.strip().upper() not in excluded}
    if not zones:
        raise PermissionDenied()
    return zones


def filters(params):
    keys = {"fecha_inicio", "fecha_fin"}
    if (not keys <= set(params) <= keys | {"distrito"}
            or any(len(params.getlist(k)) != 1 for k in params)):
        raise ValueError
    start, end = (date.fromisoformat(params[k]) for k in ("fecha_inicio", "fecha_fin"))
    zone = params.get("distrito")
    if (start.isoformat() != params["fecha_inicio"] or end.isoformat() != params["fecha_fin"]
            or not 0 <= (end - start).days < 31
            or end >= datetime.now(ZoneInfo("America/Mexico_City")).date()
            or (zone is not None and not re.fullmatch(r"[1-9][0-9]{0,17}", zone))):
        raise ValueError
    return start, end, zone


def permite_importes(user, zones):
    from inteligencia.autorizacion import permite_costos

    if not (user.is_authenticated and user.is_active and zones
            and user.has_perm("requisiciones.view_salidas") and permite_costos(user)):
        return False
    try:
        allowed = authorized_districts(user, for_costs=True)
    except PermissionDenied:
        return False
    return set(zones).issubset(allowed)


def costos_bi(zones, start, end, zone):
    from inteligencia.orquestador import consultar
    ids = [int(zone)] if zone else list(map(int, zones))
    data = consultar(ids, "evolucion", "costo", start, end, None, Counter(), diario=True)

    def resumen(n, ok, amount):
        return dict(partidas=n, valoradas=ok, sin_valorar=n-ok,
                    importe_conocido=format(amount, ".2f") if ok else None)

    daily = [dict(fecha=(start + timedelta(days=i)).isoformat(),
                  **resumen(row["lineas"], row["lineas"]-row["faltan"], row["costo"]))
             for i, row in enumerate(data["filas"])]
    return dict(moneda="MXN", dias=daily, avisos=data["avisos"],
                **resumen(data["lineas"], data["valoradas"], data["importe_conocido"]))


def report(zones, start, end, zone):
    if zone is not None:
        if zone not in zones:
            raise PermissionDenied()
        zones = {zone: zones[zone]}
    product = "producto__articulos__producto__producto"
    rows = Salidas.objects.filter(
        vale_salida__solicitud__distrito_id__in=list(zones),
        vale_salida__created_at__range=(start, end),
        vale_salida__folio__isnull=False,
        producto__articulos__producto__producto__servicio=False,
    ).order_by().values_list(
        "vale_salida__created_at", "vale_salida__solicitud__distrito_id",
        product + "_id", product + "__codigo", product + "__nombre",
        product + "__unidad__nombre",
    ).annotate(n=Count("pk"), amount=Sum("cantidad"))
    daily, districts, frequency = Counter(), Counter(), Counter()
    labels, codes, names = {}, set(), set()
    missing_code = missing_name = 0
    distinct = defaultdict(lambda: (set(), set()))
    quantities = defaultdict(Counter)
    no_unit = 0
    for day, district, pk, code, name, unit, count, amount in rows.iterator(chunk_size=512):
        code, name = (code or "").strip(), (name or "").strip()
        for key in (day, str(district)):
            if code:
                distinct[key][0].add(code)
            if name:
                distinct[key][1].add(name)
        if unit and unit.strip():
            quantities[unit][day] += amount
        else:
            no_unit += count
        daily[day] += count
        districts[str(district)] += count
        frequency[pk] += count
        labels[pk] = dict(material_id=pk, codigo=code or None, nombre=name or None)
        if code:
            codes.add(code)
        else:
            missing_code += count
        if name:
            names.add(name)
        else:
            missing_name += count
    days = (end - start).days + 1
    def diversity(key):
        return dict(codigos_material_distintos=len(distinct[key][0]),
                    nombres_material_distintos=len(distinct[key][1]))

    ranking = sorted(frequency, key=lambda k: (-frequency[k], k))[:10]
    return dict(
        contrato="salidas_materiales.v1", origen="SAVIA2", revision_datos=None,
        consultado_en=datetime.now(timezone.utc).isoformat(), cobertura="completa",
        fecha_inicio=start.isoformat(), fecha_fin=end.isoformat(), distrito=zone,
        resumen_periodo=[dict(total_lineas=sum(daily.values()), dias_calendario=days,
                              codigos_material_distintos=len(codes), nombres_material_distintos=len(names),
                              distritos=len(districts), sin_codigo=missing_code,
                              sin_nombre=missing_name, sin_distrito=0)],
        salidas_distrito=[dict(distrito_id=k, nombre=zones[k], lineas=districts[k], **diversity(k))
                          for k in sorted(districts, key=int)],
        salidas_diarias=[dict(fecha=d.isoformat(), lineas=daily[d], **diversity(d))
                         for d in (start + timedelta(days=i) for i in range(days))],
        partidas_sin_unidad=no_unit,
        cantidades_diarias=[
            dict(unidad=u, valores=[format(quantities[u][start + timedelta(days=i)], ".2f")
                                   for i in range(days)])
            for u in sorted(quantities)
        ],
        ranking_materiales=[dict(labels[k], posicion=i, lineas=frequency[k])
                            for i, k in enumerate(ranking, 1)],
    )


def error(status):
    return JsonResponse({"error": "Consulta no disponible."}, status=status)


@method_decorator(never_cache, name="dispatch")
class SalidasBI(APIView):
    http_method_names = ["get"]
    authentication_classes = [OwnerAuthentication]
    permission_classes = [IsAuthenticated]
    renderer_classes = [JSONRenderer]

    def dispatch(self, request, *args, **kwargs):
        if config("ENABLED") != "1":
            return error(404)
        return super().dispatch(request, *args, **kwargs)

    def handle_exception(self, exc):
        if isinstance(exc, (DatabaseError, TimeoutError)):
            return error(503)
        if isinstance(exc, APIException):
            response = error(exc.status_code)
            if exc.status_code == 401:
                response["WWW-Authenticate"] = "Bearer"
            return response
        return super().handle_exception(exc)

    def get(self, request):
        try:
            params = request.query_params.copy()
            cost = params.pop("costos", None)
            if cost not in (None, ["1"]):
                return error(400)
            args = filters(params)
        except ValueError:
            return error(400)
        zones = authorized_districts(request.user)
        if cost and not permite_importes(request.user, zones):
            return error(403)
        data = report(zones, *args)
        if cost:
            data["costos"] = costos_bi(zones, *args)
        return JsonResponse(data)
