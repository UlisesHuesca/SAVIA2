import json
import logging
import re
import secrets
from collections import Counter
import time

from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.core import signing
from . import ejecutivo
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST

from .autorizacion import configurado, vigente
from .orquestador import catalogo, consultar, unico, validar
from .periodos import limites
from .analisis import cobertura
from .models import TableroFavorito
from datetime import timedelta
from django.utils import timezone

log = logging.getLogger("django.savia_ia")


def error(status):
    return JsonResponse(dict(estado="error", texto={
        400: "Revisa la selección y las fechas. Elige hasta un año de días cerrados.",
        401: "Inicia sesión de nuevo.",
        403: "Acceso o sesión no vigente. Vuelve a abrir SAVIA BI.",
        429: "Límite de consultas alcanzado. Intenta más tarde.",
        503: "Consulta no disponible. Intenta más tarde.",
    }[status]), status=status)


def acceso(request):
    request._ia_manual = True
    if not request.user.is_authenticated:
        return error(401)
    if not configurado():
        return error(503)


def leer(request, token):
    session, scope = vigente(request)
    tab = session.get("ia_tabs", {}).get(token)
    if not tab or tab["scope"] != scope or tab["hasta"] <= time.time():
        raise PermissionError
    return session, tab


@transaction.atomic
def guardar(request, token, anterior=None, args=None):
    Session.objects.select_for_update().get(pk=request.session.session_key)
    if anterior is None:
        session, scope = vigente(request)
    else:
        session, actual = leer(request, token)
        if actual != anterior:
            raise PermissionError
        scope = actual["scope"]
    tabs = {k: v for k, v in session.get("ia_tabs", {}).items()
            if v["hasta"] > time.time() and k != token}
    while len(tabs) >= 8:
        tabs.pop(min(tabs, key=lambda k: tabs[k]["hasta"]))
    tabs[token] = dict(scope=scope, hasta=time.time()+900, contexto=args)
    session["ia_tabs"] = tabs
    session.save()
    return scope


def configuracion(tarjetas, costos):
    fichas = catalogo(costos)
    if type(tarjetas) is not list or not 1 <= len(tarjetas) <= 4:
        raise ValueError
    for item in tarjetas:
        if type(item) is not dict or set(item) != {"herramienta", "medida", "vista"}:
            raise ValueError
        if not all(type(v) is str for v in item.values()):
            raise ValueError
        ficha = fichas.get(item["herramienta"])
        if not ficha or item["medida"] not in ficha["medidas"] or item["vista"] not in ficha["vistas"]:
            raise ValueError
    return tarjetas


def favorito_actual(usuario, costos):
    raw = TableroFavorito.objects.filter(usuario=usuario).values_list("tarjetas", flat=True).first()
    if raw is None:
        return []
    try:
        return configuracion(json.loads(raw), costos)
    except ValueError:
        return None


@transaction.atomic
def guardar_favorito(request, token, tab, obj):
    if set(obj) != {"conversacion", "favorito"}:
        return error(400)
    try:
        tarjetas = configuracion(obj["favorito"], tab["scope"][5])
    except ValueError:
        return error(400)
    guardar(request, token, tab)
    TableroFavorito.objects.update_or_create(
        usuario=request.user, defaults={"tarjetas": json.dumps(tarjetas)})
    return JsonResponse(dict(estado="guardado"))


@never_cache
@require_GET
def chat(request):
    try:
        fallo = acceso(request)
        if fallo:
            return pantalla(request, fallo.status_code)
        token = secrets.token_urlsafe(32)
        scope = guardar(request, token)
        hoy = timezone.localdate()
        return render(request, "inteligencia/chat.html", dict(
            alcance=cobertura(scope[4]), costos=scope[5], periodos=list(limites(hoy)),
            herramientas=catalogo(scope[5]),
            favorito=favorito_actual(request.user, scope[5]),
            ayer=(hoy-timedelta(days=1)).isoformat(),
            token=token, rol=scope[3], distritos=len(scope[4])))
    except (PermissionError, Session.DoesNotExist):
        return pantalla(request, 403)
    except Exception:
        return pantalla(request, 503)


def pantalla(request, status):
    motivo = {
        401: "Inicia sesión para abrir SAVIA BI.",
        403: "No se pudo validar el acceso del perfil activo. Selecciona un perfil habilitado con permiso de salidas y distritos autorizados.",
        503: "SAVIA BI no está disponible en este momento. Intenta abrir la página más tarde.",
    }[status]
    return render(request, "inteligencia/acceso.html", {"motivo": motivo, "estado": status}, status=status)


def lectura(request, token, tab, obj, meta):
    meta.update(fase="indicadores", tool="analizar")
    if set(obj)!={"conversacion","analizar"}:
        return error(400)
    if not ejecutivo.disponible():
        return JsonResponse(dict(texto="OpenAI no está configurado para SAVIA BI."), status=503)
    try:
        fichas = ejecutivo.recuperar(obj["analizar"], token, tab["scope"][5])
    except (ValueError, signing.BadSignature):
        return JsonResponse(dict(texto="Actualiza las tarjetas antes de analizarlas."), status=400)
    if not any(x["lineas"] for x in fichas):
        return JsonResponse(dict(texto="No hay salidas para analizar."), status=400)
    clave = f"ia:analizar:{request.user.pk}:{int(time.time()//60)}"
    if not cache.add(clave, 1, 90) and cache.incr(clave)>2:
        return error(429)
    meta["fase"] = "openai"
    try:
        informe = ejecutivo.analizar(fichas, meta)
    except Exception as exc:
        meta["clase"] = type(exc).__name__
        return JsonResponse(dict(texto="No se pudo generar el análisis. Los gráficos siguen disponibles."), status=503)
    meta["fase"] = "revalidar"
    guardar(request, token, tab)
    meta["estado"] = "analisis"
    return JsonResponse(dict(estado="analisis", informe=informe))


def procesar(request, meta):
    fallo = acceso(request)
    if fallo:
        return fallo
    if request.headers.get("Origin") != request.build_absolute_uri("/").rstrip("/"):
        return error(403)
    if request.content_type != "application/json":
        return error(400)
    try:
        if int(request.META.get("CONTENT_LENGTH") or 0) > 32768:
            return error(400)
        obj = json.loads(request.body.decode(), object_pairs_hook=unico)
        if type(obj) is not dict:
            return error(400)
        token = obj.get("conversacion")
        if not re.fullmatch(r"[\w-]{43}", token):
            return error(400)
    except (AttributeError, ValueError, TypeError, RecursionError):
        return error(400)
    meta["fase"] = "sesion"
    _, tab = leer(request, token)
    if "analizar" in obj:
        return lectura(request, token, tab, obj, meta)
    if len(request.body)>4096:
        return error(400)
    if "favorito" in obj:
        meta.update(fase="favorito", tool="favorito")
        clave = f"ia:fav:{request.user.pk}:{int(time.time()//60)}"
        if not cache.add(clave, 1, 90) and cache.incr(clave) > 6:
            return error(429)
        respuesta = guardar_favorito(request, token, tab, obj)
        meta["estado"] = "guardado" if respuesta.status_code == 200 else "error"
        return respuesta
    meta["fase"] = "cuota"
    key = f"ia:{request.user.pk}:{int(time.time()//60)}"
    if not cache.add(key, 1, 90) and cache.incr(key) > 6:
        return error(429)
    try:
        args = validar(obj, tab["scope"][5])
    except (KeyError, TypeError, ValueError, OverflowError):
        return error(400)
    meta.update(fase="consulta", tool=args[0])
    inicio_consulta = time.monotonic()
    tiempos = Counter()
    datos = consultar(tab["scope"][4], *args, tiempos=tiempos)
    if args[-1] is None and ejecutivo.disponible():
        try:
            datos["ficha"] = ejecutivo.firmar(datos, args, token)
        except Exception as exc:
            log.warning("SAVIA_BI_INDICADORES clase=%s", type(exc).__name__)
    meta["fase"] = "guardar"
    guardar(request, token, tab)
    meta["estado"] = "resultado"
    respuesta = JsonResponse(dict(estado="resultado", datos=datos))
    tiempos["total"] = time.monotonic()-inicio_consulta
    resumen = ", ".join(f"{k};dur={v*1000:.1f}" for k, v in tiempos.items())
    respuesta["Server-Timing"] = resumen
    if tiempos["total"] >= 5:
        log.warning("SAVIA_IA_TIEMPOS tool=%s medida=%s %s", args[0], args[1], resumen)
    return respuesta


@never_cache
@require_POST
@csrf_protect
def mensajes(request):
    inicio = time.monotonic()
    meta = dict(tokens=None, tool="-")
    try:
        response = procesar(request, meta)
    except (PermissionError, Session.DoesNotExist):
        response = error(403)
    except Exception as exc:
        meta["clase"] = type(exc).__name__
        response = error(503)
    if response.status_code == 503:
        log.warning("SAVIA_IA_503 fase=%s proveedor_http=%s codigo=%s clase=%s ms=%d",
                    meta.get("fase", "configuracion"), meta.get("http", "-"),
                    meta.get("codigo", "-"), meta.get("clase", "-"),
                    1000*(time.monotonic()-inicio))
    log.info("ia estado=%s http=%s ms=%d tool=%s tokens=%s",
             meta.get("estado", "error"), response.status_code,
             1000*(time.monotonic()-inicio), meta["tool"], meta["tokens"])
    return response
