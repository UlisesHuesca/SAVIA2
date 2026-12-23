from types import SimpleNamespace

from django.conf import settings
from django.contrib.auth import get_user
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.middleware import SessionMiddleware
from django.utils.cache import patch_vary_headers

from user.models import Distrito, Profile


# Mismos perfiles que Análisis Inventario. Se evalúa únicamente el perfil seleccionado.
PERFILES_BI = frozenset({"Admin", "Subdirector_Administrativo"})


class Sesiones(SessionMiddleware):
    def process_response(self, request, response):
        # El chat guarda explícitamente la sesión bajo bloqueo.
        if getattr(request, "_ia_manual", False):
            patch_vary_headers(response, ("Cookie",))
            return response
        return super().process_response(request, response)


def configurado():
    return settings.SAVIA_IA_ENABLED


def permite_costos(user):
    # Sin permiso configurado, disponible para todo el piloto autorizado.
    permiso = getattr(settings, "SAVIA_IA_PERMISO_COSTOS", "")
    return not permiso or user.has_perm(permiso)


def perfil(user, pk):
    if not user.is_authenticated or not user.is_active or type(pk) is not int:
        raise PermissionError
    p = Profile.objects.select_related("tipo").filter(
        pk=pk, staff__staff_id=user.pk, st_activo=True, proveedor__isnull=True,
        sustituto__isnull=True, tipo__proveedor_externo=False,
    ).first()
    if not p or p.tipo.nombre not in PERFILES_BI:
        raise PermissionError
    if f"{user.pk}:{pk}:{p.tipo_id}" not in settings.SAVIA_IA_PILOTO:
        raise PermissionError
    if not user.has_perm("requisiciones.view_salidas"):
        raise PermissionError
    ids = (p.almacen.values_list("distrito_id", flat=True)
           if p.tipo.nombre == "Admin" else [p.distritos_id])
    distritos = list(Distrito.objects.filter(pk__in=ids, status=True).exclude(
        nombre__in=["BRASIL", "ALTAMIRA ALTERNATIVO", "VH SECTOR 6", "Yerod"]
    ).order_by("pk").values_list("pk", flat=True))
    if not distritos:
        raise PermissionError
    return [user.pk, pk, p.tipo_id, p.tipo.nombre, distritos, permite_costos(user)]


def vigente(request):
    session = SessionStore(request.session.session_key)
    user = get_user(SimpleNamespace(session=session))
    if not user.is_authenticated or user.pk != request.user.pk:
        raise PermissionError
    pk = session.get("selected_profile_id")
    if pk != request.session.get("selected_profile_id"):
        raise PermissionError
    return session, perfil(user, pk)
