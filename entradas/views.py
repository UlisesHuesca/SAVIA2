from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Sum, Max, Count, Case, When, Value
from django.db.models.functions import Coalesce
from django.db import IntegrityError, transaction
from django.contrib import messages
from django.http import JsonResponse, HttpResponse, Http404
from django.core.mail import EmailMessage
from django.core.paginator import Paginator
from django.core.exceptions import ValidationError
from django.conf import settings
from django.core.cache import cache
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from compras.utils import usuario_puede_eliminar_evidencia
from utils.email_theme import obtener_tema_correo
from compras.models import Compra, ArticuloComprado, Evidencia, CategoriaEvidencia
from compras.forms import EvidenciaForm
from compras.filters import CompraFilter
from compras.views import attach_oc_pdf
from dashboard.models import Inventario, Order, ArticulosparaSurtir, Activo, Estatus_Activo
from requisiciones.models import Salidas, ArticulosRequisitados
from requisiciones import saldos_surtimiento as ss
from requisiciones.views import get_image_base64
from .models import Entrada, EntradaArticulo, Reporte_Calidad, No_Conformidad, NC_Articulo, Tipo_Nc
from .forms import EntradaArticuloForm, Reporte_CalidadForm, NoConformidadForm, NC_ArticuloForm, Cierre_NCForm
from .notificaciones import notificar_nc_comprador
from functools import partial
from proveedores_externos.forms import UploadFileForm
from tesoreria.models import Pago, AjusteProveedor
from user.models import Profile

import json
import decimal
import os
from datetime import date, datetime
from user.decorators import perfil_seleccionado_required, tipo_usuario_requerido
from io import BytesIO
from decimal import Decimal, ROUND_DOWN
from django.core.mail import EmailMessage, BadHeaderError
from smtplib import SMTPException
import socket
# Import Excel Stuff
import xlsxwriter
from xlsxwriter.utility import xl_col_to_name
import datetime as dt

# views.py
import io
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import letter
from reportlab.lib.colors import Color, black, white
from reportlab.lib.units import cm
from reportlab.lib import colors


# Create your views here.
@perfil_seleccionado_required
def pendientes_entrada(request):
    pk = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk)
    compras_base = Compra.objects.filter(
        Q(cond_de_pago__nombre ='CREDITO') | Q(pagada = True) |Q(monto_pagado__gt=0), 
        req__orden__distrito = usuario.distritos, entrada_completa = False,
        autorizado2= True).order_by('-folio')

    if usuario.tipo.almacen == True:
        entrada_productos = ArticuloComprado.objects.filter(
            Q(cantidad_pendiente__gt=0) | Q(cantidad_pendiente__isnull=True) | Q(seleccionado=True),
            oc__in=compras_base,
            entrada_completa=False,
            producto__producto__articulos__producto__producto__servicio=False,
        ).exclude(producto__producto__articulos__producto__producto__activo=True).distinct()


        compras = compras_base.filter(id__in = entrada_productos.values('oc_id'))
        
       
        #compras = compras_productos.filter(Q(solo_servicios=False) | (Q(solo_servicios=False) & Q(req__orden__staff=usuario)))
        
    else:
        compras = Compra.objects.none()


    myfilter = CompraFilter(request.GET, queryset=compras)
    compras = myfilter.qs

    if request.method == 'POST' and 'btnExcel' in request.POST:
        return convert_excel_matriz_compras_pendientes(entrada_productos)

    #Set up pagination
    p = Paginator(compras, 50)
    page = request.GET.get('page')
    compras_list = p.get_page(page)

    context = {
        'compras':compras,
        'myfilter':myfilter,
        'compras_list':compras_list,
        'origen':'entrada',
        }

    return render(request, 'entradas/pendientes_entrada.html', context)


@perfil_seleccionado_required
def entrada_servicios(request):
    pk = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk)

    compras_base = Compra.objects.filter(
            Q(cond_de_pago__nombre ='CREDITO') | Q(pagada = True) |Q(monto_pagado__gt=0), 
            req__orden__distrito = usuario.distritos, entrada_completa = False,
            autorizado2= True).order_by('-folio')

    entrada_productos = ArticuloComprado.objects.filter(
        Q(cantidad_pendiente__gt=0) | Q(cantidad_pendiente__isnull=True) | Q(seleccionado=True),
        oc__in=compras_base,
        entrada_completa=False,
        producto__producto__articulos__producto__producto__servicio=True,
        ).distinct()

    if usuario.tipo.almacenista == True:
        compras = compras_base.filter(id__in = entrada_productos.values('oc_id'))

    elif usuario.tipo.nombre == "SUPERVISIÓN_PROYECTOS":
        compras = compras_base.filter((Q(req__orden__proyecto__contrato__tiene_pozos=True) & Q(id__in=entrada_productos.values('oc_id'))) | Q(req__orden__staff=usuario)).distinct()
    else:
        #Este ciclo solo trae a la compras con servicios igual a false para utilizarla en el ciclo de abajo y ser marcadas como True en caso de que solo tengan servicios
        compras = compras_base.filter( req__orden__staff = usuario, id__in = entrada_productos.values('oc_id') )
        

    myfilter = CompraFilter(request.GET, queryset=compras)
    compras = myfilter.qs

    
    # Ahora, usamos este queryset de compras para filtrar ArticuloComprado.
    articulos_comprados = ArticuloComprado.objects.filter(oc__in=compras, entrada_completa = False).order_by('-oc__folio')

    if request.method == 'POST' and 'btnExcel' in request.POST:
        return convert_excel_matriz_compras_pendientes(articulos_comprados)

    #Set up pagination
    p = Paginator(compras, 50)
    page = request.GET.get('page')
    compras_list = p.get_page(page)

    context = {
        'compras':compras,
        'myfilter':myfilter,
        'compras_list':compras_list,
        }

    return render(request, 'entradas/pendientes_servicios.html', context)

@perfil_seleccionado_required
def entrada_activos(request):
    pk = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk)

    compras_base = Compra.objects.filter(
            Q(cond_de_pago__nombre ='CREDITO') | Q(pagada = True) |Q(monto_pagado__gt=0), 
            req__orden__distrito = usuario.distritos, entrada_completa = False,
            autorizado2= True).order_by('-folio')

    entrada_productos = ArticuloComprado.objects.filter(
        Q(cantidad_pendiente__gt=0) | Q(cantidad_pendiente__isnull=True) | Q(seleccionado=True),
        oc__in=compras_base,
        entrada_completa=False,
        producto__producto__articulos__producto__producto__activo=True,
        ).distinct()

    if usuario.tipo.activos == True:
        compras = compras_base.filter(id__in = entrada_productos.values('oc_id')).annotate(
            total_facturas=Count('facturas', filter=Q(facturas__hecho=True)),autorizadas=Count(Case(When(Q(facturas__autorizada=True, facturas__hecho=True), then=Value(1))))
                        )

    elif usuario.tipo.nombre == "SUPERVISIÓN_PROYECTOS":
        compras = compras_base.filter(req__orden__proyecto__contrato__tiene_pozos = True, id__in = entrada_productos.values('oc_id')).annotate(
            total_facturas=Count('facturas', filter=Q(facturas__hecho=True)),autorizadas=Count(Case(When(Q(facturas__autorizada=True, facturas__hecho=True), then=Value(1))))
                        )
    else:
        #Este ciclo solo trae a la compras con servicios igual a false para utilizarla en el ciclo de abajo y ser marcadas como True en caso de que solo tengan servicios
        compras = compras_base.filter( req__orden__staff = usuario).annotate(
            total_facturas=Count('facturas', filter=Q(facturas__hecho=True)),autorizadas=Count(Case(When(Q(facturas__autorizada=True, facturas__hecho=True), then=Value(1))))
                        )
        

    myfilter = CompraFilter(request.GET, queryset=compras)
    compras = myfilter.qs

    
    # Ahora, usamos este queryset de compras para filtrar ArticuloComprado.
    articulos_comprados = ArticuloComprado.objects.filter(oc__in=compras, entrada_completa = False).order_by('-oc__folio')

    if request.method == 'POST' and 'btnExcel' in request.POST:
        return convert_excel_matriz_compras_pendientes(articulos_comprados)

    #Set up pagination
    p = Paginator(compras, 50)
    page = request.GET.get('page')
    compras_list = p.get_page(page)

    for compra in compras_list:
        if compra.total_facturas == 0:
            compra.estado_facturas = 'sin_facturas'
        elif compra.autorizadas == compra.total_facturas:
            compra.estado_facturas = 'todas_autorizadas'
        else:
            compra.estado_facturas = 'pendientes'
            
        # Sumar totales de facturas relacionadas que cumplan con las condiciones
        #compra.suma_total_facturas = sum(
        #    decimal.Decimal(factura.emisor['total'])
        #    for factura in compra.facturas.all()
        #    if factura.factura_xml and factura.hecho and factura.autorizada and factura.emisor is not None
        #)

    context = {
        'compras':compras,
        'myfilter':myfilter,
        'compras_list':compras_list,
        'activo': True,
        'origen':'activo',
        }

    return render(request, 'entradas/pendientes_entrada.html', context)

@perfil_seleccionado_required
def pendientes_calidad(request):
    pk = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk)
    
    articulos_entrada = EntradaArticulo.objects.filter(
        articulo_comprado__producto__producto__articulos__producto__producto__critico = True,
        liberado = False, 
        articulo_comprado__oc__req__orden__distrito = usuario.distritos
        ).order_by('-entrada__oc__folio')

     #Set up pagination
    p = Paginator(articulos_entrada, 50)
    page = request.GET.get('page')
    articulos_entrada_list = p.get_page(page)

    print(articulos_entrada)
    context = {
        'articulos_entrada_list':articulos_entrada_list,
        'articulos_entrada':articulos_entrada,
        }

    return render(request, 'entradas/pendientes_calidad.html', context)

@perfil_seleccionado_required
def devolucion_a_proveedor(request):

    articulos = Reporte_Calidad.objects.filter(completo = True, autorizado = False)

    context = {
        'articulos':articulos,
        }

    return render(request, 'entradas/devolucion_a_proveedor.html', context)

def entrada_usada(request):
    return render(request, 'entradas/entrada_been_used.html')


def obtener_economicos_por_articulo(request, articulos_entrada):
    """Lee y valida un económico por cada unidad activa recibida."""
    economicos_por_articulo = {}
    todos_los_economicos = []

    for articulo in articulos_entrada:
        producto = (articulo.articulo_comprado.producto.producto.articulos.producto.producto)

        if not producto.activo:
            continue

        cantidad_decimal = Decimal(str(articulo.cantidad))

        if cantidad_decimal != cantidad_decimal.to_integral_value():
            raise ValidationError(
                f"La cantidad recibida de {producto.codigo} - "
                f"{producto.nombre} debe ser un número entero."
            )

        cantidad_recibida = int(cantidad_decimal)
        economicos_articulo = []

        for numero in range(1, cantidad_recibida + 1):
            nombre_campo = f"eco_{articulo.id}_{numero}"
            eco_unidad = request.POST.get(nombre_campo, "").strip().upper()

            if not eco_unidad:
                raise ValidationError(
                    f"Debes capturar el económico de la unidad {numero} de "
                    f"{producto.codigo} - {producto.nombre}."
                )

            economicos_articulo.append(eco_unidad)
            todos_los_economicos.append(eco_unidad)

        economicos_por_articulo[articulo.id] = economicos_articulo

    repetidos = sorted(
        eco
        for eco in set(todos_los_economicos)
        if todos_los_economicos.count(eco) > 1
    )

    if repetidos:
        raise ValidationError(
            "Los siguientes económicos están repetidos en la entrada: "
            + ", ".join(repetidos)
        )

    if todos_los_economicos:
        consulta = Q()
        for eco_unidad in todos_los_economicos:
            consulta |= Q(eco_unidad__iexact=eco_unidad)

        existentes = list(
            Activo.objects.filter(consulta).values_list("eco_unidad", flat=True)
        )

        if existentes:
            raise ValidationError(
                "Los siguientes económicos ya están registrados: "
                + ", ".join(str(eco) for eco in existentes)
            )

    return economicos_por_articulo


@perfil_seleccionado_required
@tipo_usuario_requerido('almacenista')
def articulos_entrada(request, pk):
    pk_perfil = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_perfil)
    compra = Compra.objects.get(id=pk)
    try:
        entrada = Entrada.objects.get(oc=compra, almacenista= usuario, completo = False)
    except Entrada.DoesNotExist:
        entrada = None  # Set entrada to None if no matching object is foundexcept 
    
    # Check if the `pk` is currently in use
    #print('entrada_value:', entrada)
    #print(cache.get(f'compra_in_use_{pk}'))
    if cache.get(f'compra_in_use_{pk}') and entrada is None:
        messages.error(request, "This entry is currently being accessed by another user.")
        return redirect('entrada-usada')  # Redirect to another view or template
    # Mark the `pk` as in use in the cache
    cache.set(f'compra_in_use_{pk}', True)  # Lock for 5 minutes (300 seconds)
    
    
    vale_entrada = Entrada.objects.filter(oc__req__orden__distrito = usuario.distritos)
    if usuario.tipo.almacen == True: #and compra.req.orden.staff == usuario:
        articulos = ArticuloComprado.objects.filter(
            oc=compra, entrada_completa=False, 
            producto__producto__articulos__producto__producto__servicio = False,
            producto__producto__articulos__producto__producto__activo = False, 
            seleccionado = False
            )
    else:
        articulos = ArticuloComprado.objects.none()

    entrada, created = Entrada.objects.get_or_create(oc=compra, almacenista= usuario, completo = False)
    articulos_entrada = EntradaArticulo.objects.filter(
        entrada = entrada,
        articulo_comprado__producto__producto__articulos__producto__producto__activo=False,
        )
  
    conteo_de_articulos = articulos.count()
    articulos_html = """
        <table border="1" style="border-collapse: collapse; width: 100%;">
            <thead>
                <tr>
                    <th>Producto Crítico</th>
                    <th>Requisitos</th>
                    <th>Requerimiento</th>
                </tr>
            </thead>
            <tbody>
        """

    
    form = EntradaArticuloForm()
    #max_folio = Requis.objects.filter(orden__distrito=usuario.distritos, complete=True).aggregate(Max('folio'))['folio__max']
    max_folio = vale_entrada.aggregate(Max('folio'))['folio__max']
    nuevo_folio = (max_folio or 0) + 1
    
    for articulo in articulos:
        #print('estoy pasando por aquí')
        if articulo.cantidad_pendiente == None or articulo.cantidad_pendiente == "":
            #print(articulo.cantidad)
            articulo.cantidad_pendiente = articulo.cantidad
            articulo.save()


    if request.method == 'POST' and 'entrada' in request.POST:
        articulos_comprados = ArticuloComprado.objects.filter(oc=pk)
        num_art_comprados = articulos_comprados.count()
        max_folio = vale_entrada.aggregate(Max('folio'))['folio__max']
        nuevo_folio = (max_folio or 0) + 1
        entrada.completo = True
        entrada.folio = nuevo_folio
        entrada.entrada_date = datetime.now()
        #max_folio = Requis.objects.filter(orden__distrito=usuario.distritos, complete=True).aggregate(Max('folio'))['folio__max']
        articulos_entregados = articulos_comprados.filter(entrada_completa=True)
        articulos_seleccionados = articulos_entregados.filter(seleccionado = True)
        num_art_entregados = articulos_entregados.count()
        for elemento in articulos_seleccionados:
            elemento.seleccionado = False
            elemento.save(update_fields=['seleccionado'])
        
        #Parte para envio de mensaje si hay productos criticos en las entradas
        articulos_html = """
            <table border="1" style="border-collapse: collapse; width: 100%;">
                <thead>
                    <tr>
                        <th>Código</th>
                        <th>Producto</th>
                        <th>Requerimiento</th>
                        <th>Comentarios</th>
                    </tr>
                </thead>
                <tbody>
            """
        productos_criticos = articulos_entrada.filter(articulo_comprado__producto__producto__articulos__producto__producto__critico=True)
        for articulo in productos_criticos:
            producto = articulo.articulo_comprado.producto.producto.articulos.producto.producto
            #requerimientos = producto.producto_calidad.requerimientos_calidad.all()
            pc = getattr(producto, "producto_calidad", None)  # o "productocalidad" si no usas related_name
            
            requerimientos = list(pc.requerimientos_calidad.all()) if pc else []
            # Tabla para productos criticos 
            if requerimientos:
                for requerimiento in requerimientos:
                    articulos_html += f"""
                        <tr>
                            <td>{producto.codigo}</td>
                            <td>{producto.nombre}</td>
                            <td>{requerimiento.requerimiento.nombre}</td>
                            <td>{requerimiento.comentarios}</td>
                        </tr>
                    """
            else:
                articulos_html += f"""
                    <tr>
                        <td>{producto.codigo}</td>
                        <td>{producto.nombre}</td>
                        <td>Sin requerimiento</td>
                        <td>Sin comentarios</td>
                    </tr>
                """
            articulos_html += """
                </tbody>
            </table>
            """
        if productos_criticos:
            # Consulta para obtener los usuarios
            calidad_usuarios = Profile.objects.filter(tipo__calidad=True, distritos=compra.req.orden.distrito)
            #calidad_usuarios = Profile.objects.filter(tipo__nombre = 'Admin')
            # Lista de correos electrónicos de los usuarios
            correos = [usuario.staff.staff.email for usuario in calidad_usuarios]
            articulos_correo = []

            for articulo in articulos_entrada:
                producto = ( articulo.articulo_comprado.producto.producto.articulos.producto.producto)

                if producto.critico:
                    articulos_correo.append({
                        "codigo": producto.codigo,
                        "nombre": producto.nombre,
                        "cantidad":articulo.cantidad,
                    })

                if articulos_correo:
                    es_savia_negro = bool(entrada.oc and entrada.oc.req and entrada.oc.req.orden and entrada.oc.req.orden.distrito and entrada.oc.req.orden.distrito.nombre == "Yerod")

                    contexto_correo = obtener_tema_correo(settings.STATIC_ROOT,es_savia_negro,)

                    contexto_correo.update({"entrada": entrada,"articulos": articulos_correo,})

                    html_message = render_to_string("emails/entradas/entrada_calidad.html",contexto_correo,)
                    try:
                        email = EmailMessage(
                            f'Entrada recibida: {entrada.folio}',
                            body=html_message,
                            from_email =settings.DEFAULT_FROM_EMAIL,
                            to=correos,
                            headers={'Content-Type': 'text/html'}
                            )
                        email.content_subtype = "html " # Importante para que se interprete como HTML
                        email.send()
                    except (BadHeaderError, SMTPException, socket.gaierror) as e:
                        error_message = f'La entrada {entrada.folio} ha sido creada, pero el correo no ha sido enviado debido a un error: {e}'
                        messages.error(request, error_message)
        for articulo in articulos_entrada:
            producto_surtir2 = ArticulosparaSurtir.objects.filter(articulos = articulo.articulo_comprado.producto.producto.articulos)
            producto_surtir = ArticulosparaSurtir.objects.get(articulos = articulo.articulo_comprado.producto.producto.articulos)
            producto_surtir.seleccionado = False
            print(producto_surtir)
            if producto_surtir.articulos.producto.producto.critico == True:
                print('Esta entrado al ciclo de calidad')
                producto_surtir.surtir = False
                articulo.liberado = False
            ############################################################################ Acá empieza el resurtimiento
            if entrada.oc.req.orden.tipo.tipo == 'resurtimiento': # or 
                #Estas son todas las solicitudes pendientes por surtir que se podrían surtir con el resurtimiento
                productos_pendientes_surtir = ArticulosparaSurtir.objects.filter(
                    articulos__producto__producto = articulo.articulo_comprado.producto.producto.articulos.producto.producto,
                    salida = False, 
                    articulos__orden__tipo__tipo = 'normal',
                    cantidad_requisitar__gt=0,
                    requisitar = True,
                    articulos__orden__requisitar = True,
                    articulos__producto__distrito = usuario.distritos
                    )
                inv_de_producto = Inventario.objects.get(producto = producto_surtir.articulos.producto.producto, distrito = usuario.distritos)
                print(inv_de_producto.cantidad)
                ################################################################################## Parte crítica del resurtimiento
                for producto in productos_pendientes_surtir:    #Recorremos todas las solicitudes pendientes por surtir una por una
                    if producto_surtir.cantidad > 0:             #Esto practicamente es un while gracias al for mientras la cantidad del resurtimiento sea mayor que 0
                        cantidad_requisitar = Decimal(producto.cantidad_requisitar).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
                        cantidad_surtir = Decimal(producto_surtir.cantidad).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
                        
                        # Determinamos la cantidad a surtir con min
                        cantidad_a_surtir = min(cantidad_requisitar, cantidad_surtir, ss.cantidad_pendiente(producto))
                        if cantidad_a_surtir <= 0:
                            continue
                        # Realizamos las actualizaciones
                        producto_surtir.cantidad -= cantidad_a_surtir
                        producto.cantidad += cantidad_a_surtir
                        producto.cantidad_requisitar -= cantidad_a_surtir 
                        inv_de_producto.cantidad -= cantidad_a_surtir
                        inv_de_producto.cantidad_entradas -= cantidad_a_surtir
                        producto.surtir = True
                        # Actualizamos el estado del producto si ya no requiere más surtido
                        if producto.cantidad_requisitar == 0:
                            producto.requisitar = False
                           
                        
                        producto_surtir.save()
                        producto.save()
                        inv_de_producto.save()
                        solicitud = Order.objects.get(id = producto_surtir.articulos.orden.id)
                        productos_orden = ArticulosparaSurtir.objects.filter(articulos__orden = solicitud, requisitar=False).count()
                        if productos_orden == 0:
                            solicitud.requisitar = False
                            solicitud.save()
            #######################################################################################################
            elif entrada.oc.req.orden.tipo.tipo == 'normal':
                if articulo.articulo_comprado.producto.producto.articulos.producto.producto.servicio == True:
                    producto_surtir.surtir = False
                else:
                    producto_surtir.surtir = True
                print('Entrada de tipo normal sin activo')
            producto_surtir.save()
            articulo.save()    
        evalua_entrada_completa(articulos_comprados,num_art_comprados, compra)
        entrada.save()
        messages.success(request, f'La entrada {entrada.folio} se ha realizado con éxito')
        cache.delete(f'compra_is_use_{pk}')
        return redirect('pendientes_entrada')
    
    elif cache.get(f'compra_in_use_{pk}') and usuario !=  entrada.almacenista:
        #messages.error(request, "This entry is currently being accessed by another user.")
        return redirect('entrada-usada')  # Redirect to another view or template

    context = {
        'articulos':articulos,
        'max_folio': nuevo_folio,
        'entrada':entrada,
        'compra':compra,
        'form':form,
        'articulos_entrada':articulos_entrada,
        'es_entrada_activos': False,
        }

    return render(request, 'entradas/articulos_entradas.html', context)

@perfil_seleccionado_required
@tipo_usuario_requerido('activos')
def articulos_entrada_activos(request, pk):
    pk_perfil = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_perfil)
    compra = Compra.objects.get(id=pk)
    try:
        entrada = Entrada.objects.get(oc=compra, almacenista= usuario, completo = False)
    except Entrada.DoesNotExist:
        entrada = None  # Set entrada to None if no matching object is foundexcept 
    
    # Check if the `pk` is currently in use
    #print('entrada_value:', entrada)
    cache_key = f'compra_in_use_{pk}'
    if cache.get(cache_key) and entrada is None:
        messages.error(
            request,
            'Esta entrada está siendo utilizada por otro usuario.',
        )
        return redirect('entrada-usada')
    # Mark the `pk` as in use in the cache
    cache.set(cache_key,True,timeout=300,)

    
    
    vale_entrada = Entrada.objects.filter(oc__req__orden__distrito = usuario.distritos)
    if usuario.tipo.activos == True: #and compra.req.orden.staff == usuario:
        articulos = ArticuloComprado.objects.filter(
            oc=compra, entrada_completa=False, 
            producto__producto__articulos__producto__producto__servicio = False,
            producto__producto__articulos__producto__producto__activo = True, 
            seleccionado = False
            )
        
    else:
        articulos = ArticuloComprado.objects.none()

    entrada, created = Entrada.objects.get_or_create(oc=compra, almacenista= usuario, completo = False)
    articulos_entrada = EntradaArticulo.objects.filter(
        entrada = entrada,
        articulo_comprado__producto__producto__articulos__producto__producto__activo=True,
        )
  
    #conteo_de_articulos = articulos.count()
    #articulos_html = """
    #    <table border="1" style="border-collapse: collapse; width: 100%;">
    #        <thead>
    #            <tr>
    #                <th>Producto Crítico</th>
    #                <th>Requisitos</th>
    #                <th>Requerimiento</th>
    #            </tr>
    #        </thead>
    #        <tbody>
    #    """

    
    form = EntradaArticuloForm()
    #max_folio = Requis.objects.filter(orden__distrito=usuario.distritos, complete=True).aggregate(Max('folio'))['folio__max']
    max_folio = vale_entrada.aggregate(Max('folio'))['folio__max']
    nuevo_folio = (max_folio or 0) + 1
    
    for articulo in articulos:
        #print('estoy pasando por aquí')
        if articulo.cantidad_pendiente == None or articulo.cantidad_pendiente == "":
            #print(articulo.cantidad)
            articulo.cantidad_pendiente = articulo.cantidad
            articulo.save()

    print("METHOD:", request.method)
    print("POST:", request.POST)
    print("ENTRADA:", request.POST.get("entrada"))


    if request.method == 'POST' and 'entrada' in request.POST:
        print('en algun punto se está deteniendo')
        try:
            # Primero se validan todos los economicos.
            # En este momento todavía no se modifica la base de datos.
            economicos_por_articulo = (obtener_economicos_por_articulo(request=request, articulos_entrada=articulos_entrada,))
            with transaction.atomic():
                #Bloquear la entrada durante el cierre.
                entrada = Entrada.objects.select_for_update().get(id = entrada.id, completo = False)
                # Volver a consultar las partidas dentro de la transacción.
                articulos_entrada = EntradaArticulo.objects.filter(
                    entrada=entrada, 
                    articulo_comprado__producto__producto__articulos__producto__producto__activo=True,
                ).select_related(
                    'articulo_comprado__producto__producto__articulos__producto__producto'
                )
                if not articulos_entrada.exists():
                    raise ValidationError('No hay activos agregados a la entrada.')

                articulos_comprados = ArticuloComprado.objects.filter(oc=compra)
                num_art_comprados = articulos_comprados.count()
                max_folio = vale_entrada.aggregate(Max('folio'))['folio__max']
                nuevo_folio = (max_folio or 0) + 1

                entrada.completo = True
                entrada.folio = nuevo_folio
                entrada.entrada_date = datetime.now()
        
                articulos_comprados.filter(entrada_completa=True, seleccionado = True).update(seleccionado = False)

                for articulo in articulos_entrada:
                    producto_surtir = (ArticulosparaSurtir.objects.select_for_update().get(articulos = (articulo.articulo_comprado.producto.producto.articulos)))
                    producto = (producto_surtir.articulos.producto.producto)

                    #Proteccion adicional del lado del servidor
                    if not producto.activo:
                        raise ValidationError(f'El producto {producto.codigo} no está configurado como activo')

                    cantidad_decimal = Decimal(str(articulo.cantidad))

                    if (cantidad_decimal != cantidad_decimal.to_integral_value()):
                        raise ValidationError(f'La cantidad recibida de 'f'{producto.codigo} debe ser entera.')

                    cantidad_recibida = int(cantidad_decimal)

                    economicos = economicos_por_articulo.get(articulo.id,[],)

                    if len(economicos) != cantidad_recibida:
                        raise ValidationError(f'La cantidad de económicos capturados para {producto.codigo} no coincide con la cantidad recibida.')

                    inv_de_producto = (Inventario.objects.select_for_update().get(producto=producto, distrito=usuario.distritos,))

                    producto_surtir.seleccionado = False
                    producto_surtir.cantidad = 0
                    producto_surtir.cantidad_requisitar = 0
                    producto_surtir.surtir = False
                    producto_surtir.requisitar = False

                    
                       
                    inv_de_producto.cantidad += articulo.cantidad
                    inv_de_producto.save(update_fields=['cantidad'])

                    producto_surtir.save(update_fields=['seleccionado','cantidad','cantidad_requisitar','surtir','requisitar',])

                    if producto.critico:
                        articulo.liberado = False
                        articulo.save(update_fields=['liberado'])

                    #Se crea ub objeto Activo Individual por cada económico capturado
                    estatus_pre_alta = Estatus_Activo.objects.get(nombre='PREALTA')
                    # Precio unitario original del artículo comprado
                    precio_unitario = Decimal(
                        str(articulo.articulo_comprado.precio_unitario or 0)
                    )

                    # Valores generales de la OC
                    costo_oc = Decimal(str(compra.costo_oc or 0))
                    costo_total_oc = Decimal(str(compra.costo_plus_adicionales or 0))

                    # Prorratear impuestos, retenciones y fletes
                    if costo_oc > 0:
                        factor_prorrateo = costo_total_oc / costo_oc
                        precio_adquisicion = precio_unitario * factor_prorrateo
                    else:
                        precio_adquisicion = precio_unitario

                    precio_prorrateado = precio_adquisicion.quantize(
                        Decimal('0.01'),
                        rounding=ROUND_HALF_UP,
                    )

                    pago_con_tipo_cambio = (compra.pagos.filter(hecho=True, tipo_de_cambio__isnull=False,).exclude(tipo_de_cambio=0).order_by('-pagado_real', '-id').first())

                    moneda_oc = compra.moneda.nombre.upper() if compra.moneda else ''

                    if moneda_oc == 'DOLARES':
                        if pago_con_tipo_cambio is None:
                            messages.error(
                                request,
                                'La orden de compra está en dólares, pero no existe '
                                'un pago con tipo de cambio registrado.'
                            )
                            return redirect(request.path)

                        tipo_cambio = Decimal(
                            str(pago_con_tipo_cambio.tipo_de_cambio)
                        )

                        precio_adquisicion = precio_prorrateado * tipo_cambio

                    else:
                        tipo_cambio = Decimal('1')
                        precio_adquisicion = precio_prorrateado



                    for eco_unidad in economicos:
                        Activo.objects.create(
                            nombre=producto.nombre[:20],
                            descripcion=producto.nombre[:100],
                            activo = inv_de_producto,
                            eco_unidad = eco_unidad,
                            creado_por=usuario,
                            entrada_articulo=articulo,
                            completo = True,
                            estatus= estatus_pre_alta,
                            proveedor_adquisicion=entrada.oc.proveedor,
                            precio_adquisicion=precio_adquisicion,
                            fecha_adquisicion = entrada.entrada_date,
                            )
                        
                evalua_entrada_completa(articulos_comprados, num_art_comprados, compra,)
                entrada.save(update_fields=['completo','folio','entrada_date',])
        except ValidationError as error:
            messages.error(request,str(error),)
            return redirect(request.path)

        except IntegrityError:
            messages.error(
                request,
                (
                    'No fue posible crear los activos. Verifica que '
                    'los números económicos no estén registrados.'
                ),
            )
            return redirect(request.path)

        messages.success(
            request,
            (
                f'La entrada {entrada.folio} se realizó correctamente '
                'y los activos fueron registrados.'
            ),
        )

        cache.delete(cache_key)

        return redirect('entrada-activos')
    else:
        print('en algun punto se está deteniendo')

                        
    context = {
        'articulos':articulos,
        'max_folio': nuevo_folio,
        'entrada':entrada,
        'compra':compra,
        'form':form,
        'articulos_entrada':articulos_entrada,
        'es_entrada_activos': True,
        }

    return render(request, 'entradas/articulos_entradas.html', context)

@perfil_seleccionado_required
def articulos_entrada_servicios(request, pk):
    pk_perfil = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_perfil)
    vale_entrada = Entrada.objects.filter(oc__req__orden__distrito = usuario.distritos)
    compra = Compra.objects.get(id = pk)
   
    articulos = ArticuloComprado.objects.filter(
        oc=pk, 
        entrada_completa = False,  
        seleccionado = False, 
        producto__producto__articulos__producto__producto__servicio = True)


    compra = Compra.objects.get(id=pk)
    conteo_de_articulos = articulos.count()


    entrada, created = Entrada.objects.get_or_create(oc=compra, almacenista= usuario, completo = False)
    articulos_entrada = EntradaArticulo.objects.filter(entrada = entrada)
    form = EntradaArticuloForm()
    #max_folio = Requis.objects.filter(orden__distrito=usuario.distritos, complete=True).aggregate(Max('folio'))['folio__max']
    max_folio = vale_entrada.aggregate(Max('folio'))['folio__max']
    nuevo_folio = (max_folio or 0) + 1
    
    for articulo in articulos:
        if articulo.cantidad_pendiente == None or articulo.cantidad_pendiente == "":
            articulo.cantidad_pendiente = articulo.cantidad


    if request.method == 'POST' and 'entrada' in request.POST:
        articulos_comprados = ArticuloComprado.objects.filter(oc=pk)
        num_art_comprados = articulos_comprados.count()
        max_folio = vale_entrada.aggregate(Max('folio'))['folio__max']
        nuevo_folio = (max_folio or 0) + 1
        entrada.completo = True
        entrada.folio = nuevo_folio
        entrada.entrada_date = datetime.now()
        #max_folio = Requis.objects.filter(orden__distrito=usuario.distritos, complete=True).aggregate(Max('folio'))['folio__max']
        articulos_entregados = articulos_comprados.filter(entrada_completa=True)
        articulos_seleccionados = articulos_entregados.filter(seleccionado = True)
        num_art_entregados = articulos_entregados.count()
        for elemento in articulos_seleccionados:
            elemento.seleccionado = False
            elemento.save()

        for articulo in articulos_entrada:
            producto_surtir = ArticulosparaSurtir.objects.get(articulos = articulo.articulo_comprado.producto.producto.articulos)
            producto_surtir.seleccionado = False
            print(producto_surtir)
            if producto_surtir.articulos.producto.producto.critico == True:
                print('Esta entrado al ciclo de calidad')
                producto_surtir.surtir = False
                articulo.liberado = False
                archivo_oc = attach_oc_pdf(request, articulo.articulo_comprado.oc.id)
            #    email = EmailMessage(
            #            f'Compra Autorizada {compra.get_folio}',
            #            f'Estimado *Inserte nombre de especialista*,\n Estás recibiendo este correo porque se ha recibido en almacén el producto código:{producto_surtir.articulos.producto.producto.codigo} descripción:{producto_surtir.articulos.producto.producto.nombre} el cual requiere la liberación de calidad\n Este mensaje ha sido automáticamente generado por SAVIA VORDTEC',
            #            'savia@vordcab.com',
            #            ['ulises_huesc@hotmail.com'],
            #            )
            #    email.attach(f'OC_folio:{articulo.articulo_comprado.oc.folio}.pdf',archivo_oc,'application/pdf')
            #    email.send()
            elif entrada.oc.req.orden.tipo.tipo == 'resurtimiento':
                #Estas son todas las solicitudes pendientes por surtir que se podrían surtir con el resurtimiento
                productos_pendientes_surtir = ArticulosparaSurtir.objects.filter(
                    articulos__producto__producto = articulo.articulo_comprado.producto.producto.articulos.producto.producto,
                    salida = False, 
                    articulos__orden__tipo__tipo = 'normal',
                    cantidad_requisitar__gt=0,
                    articulos__producto__distrito = usuario.distritos
                    )
                inv_de_producto = Inventario.objects.get(producto = producto_surtir.articulos.producto.producto, distrito = usuario.distritos)
                print(inv_de_producto.cantidad)
                for producto in productos_pendientes_surtir:    #Recorremos todas las solicitudes pendientes por surtir una por una
                    if producto_surtir.cantidad > 0:             #Esto practicamente es un while gracias al for mientras la cantidad del resurtimiento sea mayor que 0
                        cantidad_requisitar = Decimal(producto.cantidad_requisitar).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
                        cantidad_surtir = Decimal(producto_surtir.cantidad).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
                        
                        # Determinamos la cantidad a surtir con min
                        cantidad_a_surtir = min(cantidad_requisitar, cantidad_surtir, ss.cantidad_pendiente(producto))
                        if cantidad_a_surtir <= 0:
                            continue
                        # Realizamos las actualizaciones
                        producto_surtir.cantidad -= cantidad_a_surtir
                        producto.cantidad += cantidad_a_surtir
                        producto.cantidad_requisitar -= cantidad_a_surtir 
                        inv_de_producto.cantidad -= cantidad_a_surtir
                        inv_de_producto.cantidad_entradas -= cantidad_a_surtir
                        
                        # Actualizamos el estado del producto si ya no requiere más surtido
                        if producto.cantidad_requisitar == 0:
                            producto.requisitar = False
                            producto.surtir = True
                        
                        producto_surtir.save()
                        producto.save()
                        inv_de_producto.save()
                        solicitud = Order.objects.get(id = producto_surtir.articulos.orden.id)
                        productos_orden = ArticulosparaSurtir.objects.filter(articulos__orden = solicitud, requisitar=False).count()
                        if productos_orden == 0:
                            solicitud.requisitar = False
                            solicitud.save()
                        
            elif entrada.oc.req.orden.tipo.tipo == 'normal':
                if articulo.articulo_comprado.producto.producto.articulos.producto.producto.servicio == True:
                    producto_surtir.surtir = False
                else:
                    producto_surtir.surtir = True
            producto_surtir.save()
            articulo.save()    
        evalua_entrada_completa(articulos_comprados,num_art_comprados, compra)
        entrada.save()
        messages.success(request, f'La entrada {entrada.folio} se ha realizado con éxito')
        return redirect('entrada-servicios')

    context = {
        'articulos':articulos,
        'max_folio': nuevo_folio,
        'entrada':entrada,
        'compra':compra,
        'form':form,
        'articulos_entrada':articulos_entrada,
        }

    return render(request, 'entradas/servicios_entradas.html', context)


def evalua_entrada_completa(articulos_comprados, num_art_comprados, compra):
    for articulo in articulos_comprados:
        if articulo.cantidad_pendiente == 0:  #Si la cantidad de la compra es igual a la cantidad entonces la entrada está completamente entregada
            articulo.entrada_completa = True
        articulo.seleccionado = False
        articulo.save()
        #Se compara los articulos comprados contra los articulos que han entrado y que están totalmente entregados
    num_art_entregados = articulos_comprados.filter(entrada_completa=True).count()
    if num_art_comprados == num_art_entregados:
        compra.entrada_completa = True
    compra.save()  

@transaction.atomic
def update_entrada(request):
    data = json.loads(request.body)
    cantidad = decimal.Decimal(data["cantidad_ingresada"])
    action = data["action"]
    producto_id = int(data["producto"])
    pk = int(data["entrada_id"])
    #referencia = data["referencia"]

    entrada = Entrada.objects.select_for_update().get(id=pk, completo=False)
    producto_comprado = ArticuloComprado.objects.select_for_update().get(id=producto_id, oc=entrada.oc)
    print('producto comprado:',producto_comprado)
    aggregation = EntradaArticulo.objects.filter(
        articulo_comprado=producto_comprado, entrada__cancelada=False,
    ).aggregate(
        suma_cantidad = Sum('cantidad'),                       #Suma de todos los artículos que han entrado
        suma_cantidad_por_surtir = Sum('cantidad_por_surtir') #Suma de todos los articulos que no se han despachado y que ya se les dio entrada
    )

    suma_cantidad = aggregation['suma_cantidad'] or 0
    pendientes_surtir = aggregation['suma_cantidad_por_surtir'] or 0
    #print(suma_cantidad)
    print('suma_cantidad:',suma_cantidad)
    producto_surtir = ArticulosparaSurtir.objects.select_for_update().get(
        pk=producto_comprado.producto.producto_id)
    if action == "add":
        if not cantidad.is_finite() or not 0 < cantidad <= producto_comprado.cantidad - suma_cantidad:
            return JsonResponse({"error": "Cantidad inválida o superior a la compra pendiente."}, status=409)
        if EntradaArticulo.objects.filter(entrada=entrada, articulo_comprado=producto_comprado).exists():
            return JsonResponse({"error": "La partida ya fue agregada a esta entrada."}, status=409)
        if entrada.oc.req.orden.tipo.tipo == "normal":
            pendiente = ss.cantidad_pendiente(producto_surtir)
            material = producto_surtir.articulos.producto.producto
            if material.critico and not material.servicio:
                por_liberar = EntradaArticulo.objects.filter(
                    articulo_comprado__producto__producto=producto_surtir,
                    entrada__cancelada=False, liberado=False,
                ).annotate(revisado=Coalesce(
                    Sum("reporte_calidad__cantidad", filter=Q(reporte_calidad__completo=True)),
                    Value(Decimal("0.00"))))
                pendiente -= sum(max(0, item.cantidad - item.revisado) for item in por_liberar)
            if cantidad > pendiente:
                return JsonResponse({"error": "La recepción excede la demanda pendiente. Revisa apartados y requisición."}, status=409)
        entrada_item = EntradaArticulo.objects.create(entrada=entrada, articulo_comprado=producto_comprado)
    elif action == "remove":
        entrada_item = EntradaArticulo.objects.get(entrada=entrada, articulo_comprado=producto_comprado)
    else:
        return JsonResponse({"error": "Acción inválida."}, status=400)
    producto_inv = Inventario.objects.select_for_update().get(
        producto=producto_surtir.articulos.producto.producto, distrito=entrada.oc.req.orden.distrito)
    if producto_inv.producto.servicio == False:
        monto_inventario = producto_inv.cantidad * producto_inv.price + producto_inv.apartada() * producto_inv.price
        cantidad_inventario = producto_inv.cantidad + producto_inv.apartada()
        monto_total = monto_inventario + entrada_item.cantidad * producto_comprado.precio_unitario
        nueva_cantidad_inventario =  cantidad_inventario + entrada_item.cantidad
    

    if action == "add":
        #if not entrada_item.cantidad:
      
        entrada_item.cantidad = cantidad
        entrada_item.cantidad_por_surtir = (
            0 if producto_inv.producto.servicio or producto_inv.producto.critico else cantidad)
        entrada_item.agotado = producto_inv.producto.servicio
        entrada_item.liberado = not producto_inv.producto.critico
        #entrada_item.referencia = referencia
        
        total_entradas_pendientes = pendientes_surtir + entrada_item.cantidad
        total_entradas = suma_cantidad + entrada_item.cantidad
        print('total entradas:',total_entradas)
       
        total_entradas_redondeado = Decimal(str(total_entradas)).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)
        cantidad_comprada_redondeada =  Decimal(str(producto_comprado.cantidad)).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP,)

        if total_entradas_redondeado > cantidad_comprada_redondeada: #Si la cantidad de las entradas es mayor a la cantidad de la compra se rechaza
            messages.error(request,f'La cantidad de entradas {total_entradas} es mayor que la cantidad comprada {producto_comprado.cantidad}')
        else:
            print('cantidad pendiente:',producto_comprado.cantidad_pendiente)
            entrada_item.save(update_fields=['cantidad','cantidad_por_surtir','agotado','liberado'])
            #print(total_entradas)
            producto_comprado.cantidad_pendiente = producto_comprado.cantidad - total_entradas
            print('cantidad pendiente2:',producto_comprado.cantidad_pendiente)
            producto_comprado.save()
            
            if producto_inv.producto.servicio == False:
                if cantidad_inventario == 0:
                    precio_unit_promedio = producto_comprado.precio_unitario
                else:
                    precio_unit_promedio = monto_total/nueva_cantidad_inventario

                producto_inv.price = precio_unit_promedio

            if producto_inv.producto.servicio:
                producto_surtir.cantidad_requisitar -= entrada_item.cantidad
                producto_surtir.surtir = False
                producto_surtir.save(update_fields=["cantidad_requisitar", "surtir"])
            elif not producto_inv.producto.critico:
            ##########################################################InicioEvitar
                #Esta parte determina el comportamiento de todos las solicitudes que se tienen que activar cuando la entrada es de resurtimiento
                if entrada.oc.req.orden.tipo.tipo == 'resurtimiento':
                    if producto_surtir: #producto_surtir es la solicitud de la que proviene el resurtimiento (ArticulosparaSurtir)
                        producto_inv.cantidad_entradas = pendientes_surtir + entrada_item.cantidad #la cantidad de entrada es igual a la sumatoria de la cantidad pendiente_surtir + cantidad de la entrada 
                        producto_surtir.cantidad_requisitar = producto_surtir.cantidad_requisitar - entrada_item.cantidad 
                        producto_inv.cantidad = producto_inv.cantidad + entrada_item.cantidad 
                        producto_inv.cantidad_apartada =  producto_inv.apartada()
                        if producto_surtir.cantidad_requisitar == 0:
                            producto_surtir.requisitar = False
                        producto_surtir.precio = producto_comprado.precio_unitario
                        producto_surtir.save()
                        producto_inv.save()
                    producto_inv._change_reason = f'Se modifica el inventario en view: update_entrada. Esto es una entrada para resurtimiento Entrada:{entrada_item.entrada.folio}'
                else:
                    print('Es una entrada normal')  
                    producto_inv.cantidad_entradas = pendientes_surtir + entrada_item.cantidad #Todo lo que está pendiente en una entrada más la entrada misma
                    producto_inv.cantidad_apartada =  producto_inv.apartada() #producto_inv.apartada_entradas        #No se si esto siga teniendo sentido
                    producto_surtir.cantidad += entrada_item.cantidad  
                    #print(producto_surtir)
                    #print('producto_surtir_cantidad', producto_surtir.cantidad)                     #Al producto disponible para surtir se le suma lo que entra
                    #Es probable que esta cantidad ya le esté restando en otro lado
                    producto_surtir.cantidad_requisitar -= entrada_item.cantidad   #Al producto pendiente por requisitar se le resta lo que entra
                    producto_inv._change_reason = 'Se modifica el inventario en view: update_entrada. Esto es una entrada para solicitud normal'
                    producto_inv.save()
                entrada.entrada_date = date.today()
                entrada.entrada_hora = datetime.now().time()
                entrada.save()
                producto_surtir.save()
            #Se guardan todas las bases de datos

            #cantidad_entradas = entradas_producto.cantidad - entradas_producto.cantidad_por_surtir
            messages.success(request,'Haz agregado exitosamente un producto')
            if producto_comprado.producto.producto.articulos.producto.producto.servicio == True:
                salida = Salidas.objects.create(producto=producto_surtir, salida_firmada=True,
                    cantidad=entrada_item.cantidad, entrada=entrada_item.pk,
                    precio=producto_comprado.precio_unitario)
                salida.comentario = 'Esta salida es un  servicio por lo tanto no pasa por almacén y no existe registro de la salida del mismo'
                producto_surtir.surtir = False
                salida.save()
            #Cree una variable booleana temporal para quitarlo del seleccionable
            producto_comprado.seleccionado = True
            producto_comprado.save()
            producto_inv.save()


    elif action == "remove":
        if producto_inv.producto.servicio == False:
            monto_total = monto_inventario
            print('monto_total:',monto_total)
        else:
            monto_total = 0
        if monto_total == 0:
            producto_inv.price = 0
        else:
            if cantidad_inventario == 0:
                producto_inv.price = 0
            else:
                producto_inv.price = monto_total/cantidad_inventario or 0
        if producto_inv.producto.servicio:
            salida = Salidas.objects.filter(producto=producto_surtir, entrada=entrada_item.pk, salida_firmada=True)
            if salida.count() != 1:
                return JsonResponse({"error": "La salida automática no está vinculada a esta entrada. Revisa el registro."}, status=409)
            salida.delete()
            producto_surtir.cantidad_requisitar += entrada_item.cantidad
            producto_surtir.surtir = False
            producto_surtir.save(update_fields=["cantidad_requisitar", "surtir"])
        elif not producto_inv.producto.critico:
            #cantidad_total = cantidad_inventario - entrada_item.cantidad
            if entrada.oc.req.orden.tipo.tipo == 'resurtimiento':
                producto_surtir.cantidad = producto_surtir.cantidad - entrada_item.cantidad
                producto_surtir.cantidad_requisitar = producto_surtir.cantidad_requisitar + entrada_item.cantidad
                producto_inv.cantidad = producto_inv.cantidad - entrada_item.cantidad
                producto_surtir.requisitar = True
                producto_surtir.save(update_fields=['cantidad','cantidad_requisitar'])
                #if producto_surtir.cantidad > entrada_item.cantidad:
                #    producto_surtir.cantidad = producto_surtir.cantidad - entrada_item.cantidad
                #if producto_surtir.cantidad <= entrada_item.cantidad:
                #    producto_surtir.cantidad_requisitar = producto_surtir.cantidad
                #    producto_surtir.cantidad = 0
                #    producto_inv.cantidad = producto_inv.cantidad - entrada_item.cantidad + producto_surtir.cantidad
                #    producto_inv.cantidad_apartada = producto_inv.cantidad_apartada - producto_surtir.cantidad_requisitar
                #    producto_surtir.save()

            else:
                #producto_inv.cantidad_apartada = producto_inv.cantidad_apartada - entrada_item.cantidad
                producto_surtir.cantidad_requisitar = producto_surtir.cantidad_requisitar + entrada_item.cantidad
                producto_surtir.cantidad = producto_surtir.cantidad - entrada_item.cantidad
                if producto_surtir.cantidad == 0:
                    producto_surtir.surtir = False
                    producto_surtir.precio = 0
                producto_surtir.save()
            

            producto_inv._change_reason = 'Se está borrando una entrada. view: update_entrada'
            producto_inv.cantidad_entradas = producto_inv.cantidad_entradas - entrada_item.cantidad
        if producto_comprado.cantidad_pendiente == None:
            producto_comprado.cantidad_pendiente = 0
        producto_comprado.cantidad_pendiente = producto_comprado.cantidad_pendiente + entrada_item.cantidad
        producto_comprado.entrada_completa = False
        producto_comprado.seleccionado = False
        messages.success(request,'Has eliminado el artículo con éxito')
        entrada_item.save()
        producto_inv.save()
        producto_comprado.save()
        entrada_item.delete()
    mensaje ='Item was ' + action
    return JsonResponse(mensaje, safe=False)
    
@perfil_seleccionado_required
@transaction.atomic
def reporte_calidad(request, pk):
    pk_perfil = request.session.get('selected_profile_id')
    perfil = Profile.objects.get(id = pk_perfil)
    articulo_entrada = EntradaArticulo.objects.select_for_update().get(id=pk)
    form = Reporte_CalidadForm()
    # evidencias = Evidencia.objects.filter(oc = articulo_entrada.entrada.oc)
    evidencias = list(Evidencia.objects.filter(oc = articulo_entrada.entrada.oc))

    for ev in evidencias:
        ev.puede_eliminar = usuario_puede_eliminar_evidencia(perfil,ev)


    categoria_calidad = get_object_or_404(CategoriaEvidencia, nombre="Calidad", activo=True)
    
    form_evidencia = EvidenciaForm()
    if 'categoria' in form_evidencia.fields:
        form_evidencia.fields['categoria'].queryset = CategoriaEvidencia.objects.filter(id=categoria_calidad.id)
        form_evidencia.fields['categoria'].initial = categoria_calidad
        form_evidencia.fields['categoria'].disabled = True 

    calidad_producto = Reporte_Calidad.objects.filter(articulo = articulo_entrada, completo = True)
    reporte_actual, created = Reporte_Calidad.objects.get_or_create(articulo = articulo_entrada, completo = False)
    sum_articulos_reportes = 0
    producto = (articulo_entrada.articulo_comprado.producto.producto.articulos.producto.producto)
    pc = getattr(producto, "producto_calidad", None)
    requerimientos = list(pc.requerimientos_calidad.all()) if pc else []

    for item in calidad_producto:
        sum_articulos_reportes = item.cantidad + sum_articulos_reportes

    restantes_liberacion = articulo_entrada.cantidad - sum_articulos_reportes

    if request.method =='POST':
        if 'btn_evidencia' in request.POST:
            archivo = request.FILES.get('file')
            comentario = request.POST.get('comentario', None)
            
            if not archivo:
                messages.error(request, 'Debes subir un archivo de evidencia.')
            else:
                Evidencia.objects.create(
                    oc=articulo_entrada.entrada.oc,
                    file=archivo,
                    hecho=True,
                    uploaded=datetime.now(),
                    subido_por=perfil,
                    comentario=comentario,
                    categoria=categoria_calidad,
                )
                messages.success(request, 'La evidencia se subió correctamente.')
            return redirect('reporte_calidad', pk=pk)
            
        if 'reporte' in request.POST:
            if articulo_entrada.liberado or not articulo_entrada.entrada.completo:
                messages.warning(request, "La entrada ya fue liberada o todavía no se ha completado.")
                return redirect("pendientes_calidad")
            form = Reporte_CalidadForm(request.POST, request.FILES, instance=reporte_actual)
            if 0 < decimal.Decimal(request.POST['cantidad']) <= restantes_liberacion:
                if not request.POST['autorizado'] == None:
                    if form.is_valid():
                        item = form.save(commit=False)
                        item.articulo = articulo_entrada
                        item.reporte_date = date.today()
                        item.reporte_hora = datetime.now().time()
                        producto_surtir = ArticulosparaSurtir.objects.select_for_update().get(
                            pk=articulo_entrada.articulo_comprado.producto.producto_id)
                        articulos_restantes = articulo_entrada.cantidad - item.cantidad - sum_articulos_reportes
                        es_servicio = producto_surtir.articulos.producto.producto.servicio
                        es_normal = articulo_entrada.entrada.oc.req.orden.tipo.tipo == "normal"
                        aprobados = calidad_producto.filter(autorizado=True).aggregate(total=Sum("cantidad"))["total"] or 0
                        if item.autorizado:
                            if es_servicio:
                                # Ya existe una salida automática del servicio; calidad no crea existencias.
                                articulo_entrada.cantidad_por_surtir = 0
                                articulo_entrada.agotado = True
                                producto_surtir.surtir = False
                                producto_surtir.save(update_fields=["surtir"])
                            else:
                                if (es_normal and item.cantidad > ss.cantidad_pendiente(producto_surtir)):
                                    messages.error(request, "La liberación excede la demanda pendiente. Concilia la solicitud.")
                                    return redirect("reporte_calidad", pk=pk)
                                articulo_entrada.cantidad_por_surtir = min(
                                    articulo_entrada.cantidad_por_surtir or 0, aprobados) + item.cantidad
                                articulo_entrada.agotado = False
                                inventario = Inventario.objects.select_for_update().get(
                                    pk=producto_surtir.articulos.producto_id)
                                if not es_normal:
                                    inventario.cantidad += item.cantidad
                                else:
                                    producto_surtir.cantidad += item.cantidad
                                    producto_surtir.cantidad_requisitar -= item.cantidad
                                    producto_surtir.surtir = producto_surtir.cantidad > 0
                                    producto_surtir.save(update_fields=["cantidad", "cantidad_requisitar", "surtir"])
                                inventario.cantidad_entradas += item.cantidad
                                inventario.cantidad_apartada = inventario.apartada()
                                inventario._change_reason = f"Liberación de calidad de entrada {articulo_entrada.pk}"
                                inventario.save(update_fields=["cantidad", "cantidad_entradas", "cantidad_apartada"])
                            if articulos_restantes == 0:
                                articulo_entrada.liberado = True

                        if item.autorizado is False:
                            if es_servicio:
                                salida = Salidas.objects.filter(
                                    producto=producto_surtir, entrada=articulo_entrada.pk, salida_firmada=True).first()
                                if not salida or salida.cantidad < item.cantidad:
                                    messages.error(request, "Revisa la salida automática vinculada antes de rechazar el servicio.")
                                    return redirect("reporte_calidad", pk=pk)
                                salida.cantidad -= item.cantidad
                                salida.cancelada = salida.cantidad == 0
                                salida.save(update_fields=["cantidad", "cancelada"])
                                producto_surtir.cantidad_requisitar += item.cantidad
                                producto_surtir.surtir = False
                                producto_surtir.save(update_fields=["cantidad_requisitar", "surtir"])
                                articulo_entrada.cantidad_por_surtir = 0
                            else:
                                # Una cantidad rechazada nunca entró a existencias disponibles.
                                articulo_entrada.cantidad_por_surtir = min(
                                    articulo_entrada.cantidad_por_surtir or 0, aprobados)
                            articulo_entrada.agotado = articulo_entrada.cantidad_por_surtir == 0
                            if restantes_liberacion == item.cantidad:
                                articulo_entrada.cantidad -= item.cantidad
                            
                            tipo_nc = Tipo_Nc.objects.get(id = 2)
                            no_conformidad, created = No_Conformidad.objects.get_or_create(
                                oc = articulo_entrada.entrada.oc, 
                                almacenista=perfil, 
                                comentario = item.comentarios,
                                tipo_nc= tipo_nc,
                                completo = True, 
                                nc_date = date.today(),
                                nc_hora = datetime.now().time())
                            no_conformidad.save()
                            articulos_nc = NC_Articulo.objects.create(
                                nc = no_conformidad,
                                cantidad = item.cantidad,
                                articulo_comprado = articulo_entrada.articulo_comprado)
                            print('articulos_nc')
                            if articulos_restantes == 0:
                                articulo_entrada.liberado = True
                            articulos_nc.save()
                        articulo_entrada.save()
                        item.completo = True
                        item.save()
                        messages.success(request, 'Has generado exitosamente tu reporte')
                        return redirect('pendientes_calidad')
                else:
                    messages.error(request, 'Debes elegir un Status de liberación')
            else:
                messages.error(request, 'La cantidad liberada no puede ser mayor que cantidad de entradas restante')
                        
            pass 
                     

    context = {
        'evidencias': evidencias,
        'form': form,
        'form_evidencia': form_evidencia, 
        'articulo_entrada': articulo_entrada,
        'restantes_liberacion': restantes_liberacion,
        'requerimientos': requerimientos,
        'categoria_calidad': categoria_calidad,
        'puede_subir_evidencia': True, 
        }

    return render(request,'entradas/calidad_entrada.html',context)


@perfil_seleccionado_required
def matriz_nc(request):
    pk_perfil = request.session.get('selected_profile_id')
    perfil = Profile.objects.get(id = pk_perfil)
    if perfil.tipo.nombre == "VIS_ADQ":
        ncs= No_Conformidad.objects.filter(completo = True).order_by('-id')
    else:
        ncs= No_Conformidad.objects.filter(completo = True, oc__req__orden__distrito = perfil.distritos).order_by('-id')
    

    context = {
        #'form': form,
        'ncs': ncs,
        'perfil': perfil,
        }

    return render(request,'entradas/matriz_nc.html',context)

@perfil_seleccionado_required
def productos_nc(request, pk):
    pk_perfil = request.session.get('selected_profile_id')
    perfil = Profile.objects.get(id = pk_perfil)
    articulos_nc = NC_Articulo.objects.filter(nc = pk)

    context = {
        'articulos_nc': articulos_nc,
    }

    return render(request, 'entradas/productos_nc.html', context)

@perfil_seleccionado_required
@transaction.atomic
def cierre_nc(request, pk):

    pk_perfil = request.session.get('selected_profile_id')
    perfil = get_object_or_404(Profile, id=pk_perfil)

    nc = get_object_or_404(No_Conformidad, id=pk)
    oc = nc.oc
  
    # 1. BLOQUEAR OBJETOS DURANTE EL POST

    if request.method == 'POST':

        # Bloquear primero la OC para mantener el mismo
        # orden de bloqueo utilizado en Tesorería.

        oc = get_object_or_404(Compra.objects.select_for_update(), id=nc.oc_id)

        nc = get_object_or_404(No_Conformidad.objects.select_for_update(), id=pk, oc=oc)

        if nc.fecha_cierre:
            messages.error(request,'Esta NC ya fue cerrada.')
            return redirect('matriz-nc')

    # 2. IDENTIFICAR TIPO DE NO CONFORMIDAD

    es_administrativa = bool(nc.tipo_nc_id and (nc.tipo_nc.nombre or '').strip().lower() == 'administrativa')

    articulos_nc = NC_Articulo.objects.filter(nc=nc).select_related('articulo_comprado')

 
    # 3. RECUPERAR AJUSTE EXISTENTE
  

    ajuste_existente = None

    if es_administrativa:

        ajuste_existente = AjusteProveedor.objects.filter(nc=nc, oc=oc, origen__in=AjusteProveedor.ORIGENES_REGULARIZACION).first()

   
    # 4. FORMULARIO
    

    form = Cierre_NCForm(instance=nc)

    if request.method == 'POST':

        form = Cierre_NCForm(request.POST, request.FILES, instance=nc)

        if form.is_valid():

            nc = form.save(commit=False)

            nombre_cierre = str(nc.cierre).strip().lower()

            # ===========================================
            # 5. NO CONFORMIDAD ADMINISTRATIVA
            # ===========================================

            if es_administrativa:

                # Las NC administrativas únicamente
                # admiten resoluciones financieras.

                if nombre_cierre not in ['regresar monto', 'saldo a favor']:

                    messages.error(
                        request,
                        'Una NC administrativa requiere '
                        'una resolución financiera.'
                    )

                    return redirect('cierre-nc', pk=pk)

                # Identificar el mecanismo de recuperación.

                tipo_ajuste = ('DEVOLUCION' if nombre_cierre == 'regresar monto' else 'SALDO_FAVOR')

                # Recuperar el ajuste generado cuando
                # Tesorería solicitó la regularización.

                try:

                    ajuste = (AjusteProveedor.objects.select_for_update().get(
                            nc=nc,
                            oc=oc,
                            origen__in=(
                                AjusteProveedor.ORIGENES_REGULARIZACION
                            )
                        )
                    )

                except AjusteProveedor.DoesNotExist:

                    messages.error(request,'Esta NC administrativa no tiene una regularización asociada.')

                    return redirect('cierre-nc', pk=pk)

                except AjusteProveedor.MultipleObjectsReturned:

                    messages.error(request,'Esta NC tiene más de una regularización asociada. Es necesario revisar los registros.')

                    return redirect('cierre-nc', pk=pk)

                # Verificar que no haya sido rechazada.

                if ajuste.esta_aprobado is False:

                    messages.error(request,'La regularización fue rechazada por la Superintendencia de Tesorería.')

                    return redirect('matriz-nc')

                # Evitar modificar una resolución previamente definida.

                if ajuste.tipo and ajuste.tipo != tipo_ajuste:

                    messages.warning(request,'Esta regularización ya tiene una resolución financiera definida.')

                    return redirect('matriz-nc')

                # =======================================
                # DEFINIR TIPO DE RECUPERACIÓN
                # =======================================

                if ajuste.tipo != tipo_ajuste:

                    ajuste.tipo = tipo_ajuste

                    ajuste.save(update_fields=['tipo'])

                # Guardar la resolución de la NC.
                # Todavía no establecer fecha_cierre.

                nc.save(update_fields=['cierre'])

                
                # MENSAJE SEGÚN ESTADO DE AUTORIZACIÓN

                if ajuste.esta_aprobado is None:

                    messages.success(
                        request,f'Se ha definido la recuperación financiera del ajuste AJ-{ajuste.id} como {ajuste.get_tipo_display()}. Pendiente de autorización por Tesorería.'
                    )

                else:

                    messages.success(
                        request,f'Se ha definido la recuperación financiera del ajuste AJ-{ajuste.id} como {ajuste.get_tipo_display()}. La regularización está autorizada.'
                        )

                return redirect('matriz-nc')

            # ===========================================
            # 6. NO CONFORMIDAD OPERATIVA
            # ===========================================

            # Identificar si existen pagos efectivos.

            tiene_pagos = Pago.objects.filter(
                oc=oc,
                hecho=True,
                eliminado=False,
                spei_devuelto=False,
                monto__gt=0
            ).exclude(tipo__nombre='ABONO').exists()

           
            # 6.1. REACTIVAR ENTRADA

            if nc.cierre.id == 3:

                oc.entrada_completa = False

                for articulo_nc in articulos_nc:

                    producto = (ArticuloComprado.objects.select_for_update().get(id=articulo_nc.articulo_comprado_id))

                    producto.entrada_completa = False

                    producto.cantidad_pendiente = ((producto.cantidad_pendiente or 0) - articulo_nc.cantidad)

                    if producto.cantidad_pendiente < 0:

                        messages.error(request,'La cantidad pendiente no puede ser negativa.')

                        transaction.set_rollback(True)

                        return redirect('cierre-nc', pk=pk)

                    producto.save(update_fields=['entrada_completa','cantidad_pendiente'])

                oc.save(update_fields=['entrada_completa'])

            # 6.2. REGRESAR MONTO O SALDO A FAVOR

            elif nombre_cierre in ['regresar monto', 'saldo a favor']:

                if not oc.pagada:

                    messages.error(request, 'La OC debe estar totalmente pagada.')

                    return redirect('cierre-nc', pk=pk)

                if AjusteProveedor.objects.filter(nc=nc).exists():

                    messages.error(request, 'Esta NC ya tiene un ajuste financiero.')

                    return redirect('matriz-nc')

                tipo_ajuste = ('DEVOLUCION' if nombre_cierre == 'regresar monto' else 'SALDO_FAVOR')

                # En una NC operativa sí se crea
                # un nuevo objeto AjusteProveedor.

                ajuste = AjusteProveedor(
                    oc=oc,
                    nc=nc,
                    origen='NO_CONFORMIDAD',
                    tipo=tipo_ajuste,
                    monto=form.cleaned_data['monto_ajuste'],
                    motivo=form.cleaned_data['motivo_ajuste'],
                    comprobante_pdf=form.cleaned_data.get(
                        'comprobante_ajuste'
                    ),
                    creado_por=perfil,
                    esta_aprobado=None
                )

                ajuste.save()

            # ===========================================
            # 6.3. MATERIAL NO ENTREGADO
            # ===========================================

            elif nombre_cierre == 'material no entregado':
                if oc.pagada:
                    messages.error(request,'Debes seleccionar una resolución financiera.')
                    return redirect('cierre-nc', pk=pk)

                if tiene_pagos:

                    messages.error(request,'El tratamiento de OC parcialmente pagadas aún no está habilitado.')
                    return redirect('cierre-nc', pk=pk)

                oc.entrada_completa = False

                for articulo_nc in articulos_nc:

                    producto = (ArticuloComprado.objects.select_for_update().get(id=articulo_nc.articulo_comprado_id))
                    producto.entrada_completa = False
                    producto.cantidad_pendiente = ((producto.cantidad_pendiente or 0)- articulo_nc.cantidad)

                    if producto.cantidad_pendiente < 0:

                        messages.error(request,'La cantidad pendiente no puede ser negativa.')

                        transaction.set_rollback(True)

                        return redirect('cierre-nc', pk=pk)

                    producto.save(update_fields=['entrada_completa','cantidad_pendiente'])

                oc.save(update_fields=['entrada_completa'])

            # 6.4. RESOLUCIÓN NO VÁLIDA

            else:
                messages.error(request,'La resolución seleccionada no es válida.')
                return redirect('cierre-nc', pk=pk)
           
            # 7. CIERRE DEFINITIVO DE LA NC OPERATIVA
           
            nc.fecha_cierre = date.today()

            nc.save(update_fields=['cierre', 'fecha_cierre'])

            messages.success(request, 'Has cerrado la No Conformidad correctamente.')

            return redirect('matriz-nc')


    context = {
        'form': form,
        'nc': nc,
        'articulos_nc': articulos_nc,
        'es_administrativa': es_administrativa,
        'ajuste_existente': ajuste_existente,
    }

    return render(request, 'entradas/cierre_nc.html', context)

@perfil_seleccionado_required
def matriz_reportes_calidad(request):
    pk_perfil = request.session.get('selected_profile_id')
    perfil = Profile.objects.get(id = pk_perfil)
    reportes = Reporte_Calidad.objects.filter(completo = True, articulo__entrada__oc__req__orden__distrito = perfil.distritos)
    form = Reporte_CalidadForm()
    #articulos_reportes = Reporte_Calidad.objects.filter(articulo = articulo_entrada, completo = True)
    #reporte_actual, created = Reporte_Calidad.objects.get_or_create(articulo = articulo_entrada, completo = False)
    #sum_articulos_reportes = 0

    #for item in articulos_reportes:
    #    sum_articulos_reportes = item.cantidad + sum_articulos_reportes

    #restantes_liberacion = articulo_entrada.cantidad - sum_articulos_reportes


    context = {
        #'form': form,
        'reportes':reportes,
        #'restantes_liberacion': restantes_liberacion,
        }

    return render(request,'entradas/matriz_reportes_calidad.html',context)

@perfil_seleccionado_required
def productos(request, pk):
    
    compra = Compra.objects.get(id=pk)
    articulos_comprados = ArticuloComprado.objects.filter(oc=compra, entrada_completa=False)
    origen = request.GET.get('origen', 'entrada')
    print(origen)
    # Se utiliza una lista controlada de rutas.
    # No se redirige directamente a un valor recibido por GET.
    rutas_regreso = {
        'entrada': {
            'url': reverse('pendientes_entrada'),
            'texto': 'Regresar a entradas',
        },
        'servicio': {
            'url': reverse('entrada-servicios'),
            'texto': 'Regresar a servicios',
        },
        'activo':{
            'url': reverse('entrada-activos'),
            'texto': 'Regresar a activos',
        }
    }

    configuracion_regreso = rutas_regreso.get(
        origen,
        rutas_regreso['entrada'],
    )

    context = {
        'compra': compra,
        'articulos_comprados': articulos_comprados,
        'origen': origen,
        'url_regreso': configuracion_regreso['url'],
        'texto_regreso': configuracion_regreso['texto'],
    }

    return render(request, 'entradas/productos.html', context)

@perfil_seleccionado_required
@transaction.atomic
def no_conformidad(request, pk):
    # Obtén la compra y el perfil asociado con la sesión actual
    compra = Compra.objects.get(id=pk)
    pk_perfil = request.session.get('selected_profile_id')
    perfil = Profile.objects.get(id = pk_perfil)
    articulos = ArticuloComprado.objects.filter(oc=pk, entrada_completa = False, seleccionado = False, producto__producto__articulos__producto__producto__servicio = False)

    for articulo in articulos:
        if articulo.cantidad_pendiente == None:
            articulo.cantidad_pendiente = articulo.cantidad

    productos_para_select2 = [
        {'id': producto.id,
         'text': str(producto.producto.producto.articulos.producto), 
         'cantidad': str(producto.cantidad), 
         'cantidad_pendiente': str(producto.cantidad_pendiente),
        } 
        for producto in articulos
    ]

    no_conformidad = No_Conformidad.objects.filter(oc=compra, almacenista=perfil, completo=False).first()

    articulos_nc = (NC_Articulo.objects.filter(nc=no_conformidad) if no_conformidad else NC_Articulo.objects.none())

    form = NC_ArticuloForm()
    form2 = NoConformidadForm()
    # Si el método de la petición es POST, procesar el formulario
    if request.method == 'POST':

        # 1. VALIDAR EXISTENCIA DE LA NC
        if no_conformidad is None:

            messages.error(request, 'Debes agregar al menos un artículo a la No Conformidad.')

            return redirect('no-conformidad', pk=compra.id)

        # Bloquear la NC para evitar que se complete dos veces.

        no_conformidad = (No_Conformidad.objects.select_for_update().filter(id=no_conformidad.id, completo=False).first())

        if no_conformidad is None:

            messages.warning(request, 'Esta No Conformidad ya fue procesada.')

            return redirect('pendientes_entrada')

    
        # 2. VALIDAR FORMULARIO
    
        form2 = NoConformidadForm(request.POST,instance=no_conformidad)

        if form2.is_valid():

            no_conf = form2.save(commit=False)

            articulos_comprados = ArticuloComprado.objects.filter(oc=compra)

            num_art_comprados = articulos_comprados.count()

            # 3. ACTUALIZAR ARTÍCULOS
            

            for articulo in articulos_nc:

                articulo_comprado = articulos_comprados.get(producto=articulo.articulo_comprado.producto)

                total_cantidad = EntradaArticulo.objects.filter(entrada__oc=compra, articulo_comprado=articulo.articulo_comprado).aggregate(
                    total=Sum('cantidad')
                )['total']

                cantidad_entradas = total_cantidad or 0

                articulo_requisitado = ArticulosRequisitados.objects.get(req=compra.req, producto=articulo.articulo_comprado.producto.producto)

                if articulo_comprado.cantidad_pendiente is None:

                    articulo_comprado.cantidad_pendiente = 0

                # Evaluar si se completó la entrada considerando
                # la cantidad recibida y la cantidad en NC.

                if articulo_comprado.cantidad == (articulo.cantidad + cantidad_entradas):

                    articulo_comprado.entrada_completa = True

                articulo_comprado.seleccionado = False
                articulo_requisitado.sel_comp = False

                articulo_comprado.save(update_fields=['entrada_completa','seleccionado','cantidad_pendiente'])

                articulo_requisitado.save(update_fields=['sel_comp'])

        
            # 4. EVALUAR ENTRADA COMPLETA
        

            evalua_entrada_completa(articulos_comprados,num_art_comprados,compra)

        
            # 5. COMPLETAR NO CONFORMIDAD
        

            ahora = timezone.localtime()

            no_conf.completo = True
            no_conf.nc_date = ahora.date()
            no_conf.nc_hora = ahora.time()

            no_conf.save(update_fields=['tipo_nc','comentario','completo','nc_date','nc_hora'])

            # 6. NOTIFICAR AL COMPRADOR
        
            transaction.on_commit(partial(notificar_nc_comprador,request,no_conf))

            # 7. CONFIRMAR OPERACIÓN
        

            messages.success(request,'Has completado la No Conformidad de manera exitosa.')

            return redirect('pendientes_entrada')

        else:

            messages.error(request,'No fue posible validar la No Conformidad.')
    


    context = {
        'productos_para_select2':productos_para_select2,
        'compra':compra,
        'articulos_nc':articulos_nc,
        'form': form,
        'form2':form2,
        'no_conformidad': no_conformidad,
    }

    return render(request, 'entradas/no_conformidad.html', context)

@perfil_seleccionado_required
@transaction.atomic
def update_no_conformidad(request):
    #Solo se evaluan las cantidades pero no se afectan
    data = json.loads(request.body)
    cantidad = decimal.Decimal(data["cantidad_ingresada"])
    action = data["action"]
    producto_id = int(data["producto"])
    pk_perfil = request.session.get('selected_profile_id')
    perfil = Profile.objects.get(id=pk_perfil)

    
    producto_comprado = ArticuloComprado.objects.get(id = producto_id)
    nc,created = No_Conformidad.objects.get_or_create(oc=producto_comprado.oc, almacenista=perfil, completo = False)
    
    nc_producto = NC_Articulo.objects.filter(articulo_comprado=producto_comprado,nc__oc=producto_comprado.oc,nc__completo=True
                                             ).aggregate(total=Sum('cantidad'))

    entradas_producto = EntradaArticulo.objects.filter(articulo_comprado = producto_comprado, entrada__oc = producto_comprado.oc, entrada__completo = True
                                                       ).aggregate(suma_entradas=Sum('cantidad'),pendientes_surtir=Sum('cantidad_por_surtir'))
    
    suma_nc_producto = nc_producto['total'] or 0
    suma_entradas = entradas_producto['suma_entradas'] or 0
    pendientes_surtir = entradas_producto['pendientes_surtir'] or 0

    if action == "add":
        total_entradas = pendientes_surtir + suma_nc_producto + cantidad

        if total_entradas > producto_comprado.cantidad: #Si la cantidad de las entradas es mayor a la cantidad de la compra se rechaza
            messages.error(request,f'La cantidad de entradas sobrepasa la cantidad comprada {total_entradas} > {cantidad}')
        else:
            nc_item, created = NC_Articulo.objects.get_or_create(nc=nc, articulo_comprado = producto_comprado)
            nc_item.cantidad = cantidad
            nc_item.save()
            #Cree una variable booleana temporal para quitarlo del seleccionable
            producto_comprado.seleccionado = True
            producto_comprado.save(update_fields=['seleccionado'])
            messages.success(request,f'Has agregado el artículo con éxito {total_entradas}')
            
    elif action == "remove":
        nc_item = NC_Articulo.objects.filter(nc=nc, articulo_comprado = producto_comprado).first()
        if nc_item:
            nc_item.delete()
            producto_comprado.seleccionado = False
            #Se borra el elemento de las entradas
            #Guardado de bases de datos
        
            producto_comprado.save(update_fields=['seleccionado'])
            messages.success(request,'Has eliminado el artículo con éxito')
    return JsonResponse({'success': True, 'action':action, 'nc_id':nc.id})


def convert_excel_matriz_compras_pendientes(articulos_comprados):
      #print('si entra a la función')
    # Crea un objeto BytesIO para guardar el archivo Excel
    output = BytesIO()

    # Crea un libro de trabajo y añade una hoja
    workbook = xlsxwriter.Workbook(output, {'in_memory': True})
    worksheet = workbook.add_worksheet("Producto_pendientes")

     
    date_format = workbook.add_format({'num_format': 'dd/mm/yyyy'})
    # Define los estilos
    head_style = workbook.add_format({'bold': True, 'font_color': 'FFFFFF', 'bg_color': '333366', 'font_name': 'Arial', 'font_size': 11})
    body_style = workbook.add_format({'font_name': 'Calibri', 'font_size': 10})
    money_style = workbook.add_format({'num_format': '$ #,##0.00', 'font_name': 'Calibri', 'font_size': 10})
    date_style = workbook.add_format({'num_format': 'dd/mm/yyyy', 'font_name': 'Calibri', 'font_size': 10})
    percent_style = workbook.add_format({'num_format': '0.00%', 'font_name': 'Calibri', 'font_size': 10})
    messages_style = workbook.add_format({'font_name':'Arial Narrow', 'font_size':11})

    columns = ['Compra', 'Requisición','Solicitud', 'Codigo', 'Producto', 'Cantidad Pendiente', 'Unidad','Proveedor',
               'Usuario Solicitante','Pagada','Ultimo pago']

    columna_max = len(columns)+2

    worksheet.write(0, columna_max - 1, 'Reporte Creado Automáticamente por SAVIA Vordcab. UH', messages_style)
    worksheet.write(1, columna_max - 1, 'Software desarrollado por Grupo Vordcab S.A. de C.V.', messages_style)
    worksheet.set_column(columna_max - 1, columna_max, 30)  # Ajusta el ancho de las columnas nuevas
    
   
    for i, column in enumerate(columns):
        worksheet.write(0, i, column, head_style)
        worksheet.set_column(i, i, 15)  # Ajusta el ancho de las columnas

    worksheet.set_column('L:L', 12,  money_style)
    worksheet.set_column('M:M', 12, money_style) 
    # Asumiendo que ya tienes tus datos de compras
    row_num = 0
    for articulo in articulos_comprados:
        row_num += 1
        # Aquí asumimos que ya hiciste el procesamiento necesario de cada compra
        pagos = Pago.objects.filter(oc=articulo.oc)
        if pagos:
            ultimo = pagos.last()
        else:
            ultimo = None
        if articulo.oc.pagada == True:
            pago = 'Pagada'
        elif articulo.oc.pagada == False and ultimo:
            pago = 'Pagada parcialmente'
        else:
            pago = 'No pagado'
        if pagos:
            ultimo = pagos.last()
            if ultimo.pagado_date:
                ultimo = str(ultimo.pagado_date.date())
            else:
                ultimo = ''
        else:
            ultimo = ''
        row = [
            articulo.oc.folio,
            articulo.oc.req.folio,
            articulo.oc.req.orden.folio,
            articulo.producto.producto.articulos.producto.producto.codigo,
            articulo.producto.producto.articulos.producto.producto.nombre,
            articulo.cantidad_pendiente if articulo.cantidad_pendiente != None else articulo.cantidad,
            articulo.producto.producto.articulos.producto.producto.unidad.nombre,
            articulo.oc.proveedor.nombre.razon_social,
            f"{articulo.oc.req.orden.staff.staff.staff.first_name} {articulo.oc.req.orden.staff.staff.staff.last_name}",
            pago,
            ultimo,
            
        ]
        
        for col_num, cell_value in enumerate(row):
        # Define el formato por defecto
            cell_format = body_style

            # Aplica el formato de fecha para las columnas con fechas
            if col_num in [7, 8]:  # Asume que estas son tus columnas de fechas
                cell_format = date_style
        
            # Aplica el formato de dinero para las columnas con valores monetarios
            elif col_num in [11, 12]:  # Asume que estas son tus columnas de dinero
                cell_format = money_style

            # Finalmente, escribe la celda con el valor y el formato correspondiente
            worksheet.write(row_num, col_num, cell_value, cell_format)

      
        #worksheet.write_formula(row_num, 19, f'=IF(ISBLANK(R{row_num+1}), L{row_num+1}, L{row_num+1}*R{row_num+1})', money_style)
    
   
    workbook.close()

    # Construye la respuesta
    output.seek(0)

    response = HttpResponse(
        output.read(), 
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
    response['Content-Disposition'] = f'attachment; filename=Producto_pendientes_entrada_{dt.date.today()}.xlsx'
      # Establecer una cookie para indicar que la descarga ha iniciado
    response.set_cookie('descarga_iniciada', 'true', max_age=20)  # La cookie expira en 20 segundos
    output.close()
    return response



PRUSSIAN_BLUE = Color(0.0859375, 0.1953125, 0.30859375)

def generar_pdf_reporte_calidad_individual(request, reporte_id):
    try:
        reporte = Reporte_Calidad.objects.select_related(
            "articulo__articulo_comprado__oc",
            "articulo__articulo_comprado__producto__producto__articulos__orden__proyecto",
            "articulo__articulo_comprado__producto__producto__articulos__orden__subproyecto",
        ).get(id=reporte_id)
    except Reporte_Calidad.DoesNotExist:
        raise Http404("Reporte no encontrado")

    compra = reporte.articulo.articulo_comprado.oc
    producto = reporte.articulo.articulo_comprado.producto.producto.articulos.producto.producto
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)

    # --- Encabezado estilo Vordcab ---
    y = _draw_header(c, compra)

    # --- Título del reporte ---
    c.setFont("Helvetica-Bold", 14)
    c.setFillColor(PRUSSIAN_BLUE)
    c.drawCentredString(300, y - 20, "REPORTE DE CALIDAD")
    y -= 40

    # --- Datos generales ---
    c.setFont("Helvetica", 10)
    c.setFillColor(black)
    c.drawString(40, y, f"Folio OC: {compra.folio}")
    c.drawString(250, y, f"Proveedor: {compra.proveedor.nombre if compra.proveedor else ''}")
    y -= 20
    c.drawString(40, y, f"Proyecto: {reporte.articulo.articulo_comprado.producto.producto.articulos.orden.proyecto.nombre}")
    c.drawString(250, y, f"Subproyecto: {reporte.articulo.articulo_comprado.producto.producto.articulos.orden.subproyecto.nombre}")
    y -= 30

    # --- Información del producto ---
    c.setFont("Helvetica-Bold", 11)
    c.setFillColor(PRUSSIAN_BLUE)
    c.drawString(40, y, "Producto inspeccionado:")
    c.setFont("Helvetica", 10)
    c.setFillColor(black)
    y -= 15
    c.drawString(50, y, f"{producto.codigo} | {producto.nombre}")
    y -= 15
    c.drawString(50, y, f"Unidad: {producto.unidad.nombre if producto.unidad else ''}")
    y -= 25

    # --- Información del reporte ---
    c.setFont("Helvetica-Bold", 11)
    c.setFillColor(PRUSSIAN_BLUE)
    c.drawString(40, y, "Detalles del reporte:")
    c.setFont("Helvetica", 10)
    c.setFillColor(black)
    y -= 15
    c.drawString(50, y, f"Fecha: {reporte.reporte_date or 'N/A'}")
    c.drawString(250, y, f"Hora: {reporte.reporte_hora or 'N/A'}")
    y -= 15
    c.drawString(50, y, f"Cantidad revisada: {reporte.cantidad}")
    y -= 15
    c.drawString(50, y, f"Completo: {'Sí' if reporte.completo else 'No'}")
    c.drawString(250, y, f"Autorizado: {'Sí' if reporte.autorizado else 'Pendiente'}")
    y -= 15
    c.drawString(50, y, f"Comentarios: {reporte.comentarios or 'Sin comentarios'}")
    y -= 30

    # --- Requerimientos de criticidad ---
    c.setFont("Helvetica-Bold", 11)
    c.setFillColor(PRUSSIAN_BLUE)
    c.drawString(40, y, "Requerimientos de criticidad:")
    y -= 15
    c.setFont("Helvetica", 10)
    c.setFillColor(black)

    producto_calidad = getattr(producto, "producto_calidad", None)
    requerimientos = producto_calidad.requerimientos_calidad.all() if producto_calidad else []
    if requerimientos:
        for req in requerimientos:
            c.drawString(50, y, f"• {req.requerimiento.nombre}: {req.comentarios}")
            y -= 12
            if y < 100:
                c.showPage()
                y = _draw_header(c, compra)
                y -= 40
    else:
        c.drawString(50, y, "Sin requerimientos definidos.")
        y -= 20

    # --- Imagen del reporte ---
    if reporte.image:
        try:
            c.setFont("Helvetica-Bold", 11)
            c.setFillColor(PRUSSIAN_BLUE)
            c.drawString(40, y, "Evidencia fotográfica:")
            y -= 10
            c.drawImage(reporte.image.path, 60, y - 120, width=120, height=120)
            y -= 140
        except Exception:
            c.setFillColor(black)
            c.drawString(50, y, "(No se pudo cargar la imagen del reporte)")
            y -= 15

    # --- Pie de página ---
    c.setFont("Helvetica-Oblique", 8)
    c.setFillColor(black)
    c.drawCentredString(300, 40, "Documento generado automáticamente por SAVIA 2.0")

    c.showPage()
    c.save()
    pdf = buf.getvalue()
    buf.close()

    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="Reporte_Calidad_{reporte.id}.pdf"'
    response.write(pdf)
    return response



def pdf_reporte_calidad(request, reporte_id):
    PRUSSIAN_BLUE = Color(0.0859375, 0.1953125, 0.30859375)

    try:
        reporte = Reporte_Calidad.objects.select_related(
            "articulo__articulo_comprado__oc",
            "articulo__articulo_comprado__producto__producto__articulos__orden__proyecto",
            "articulo__articulo_comprado__producto__producto__articulos__orden__subproyecto",
        ).get(id=reporte_id)
    except Reporte_Calidad.DoesNotExist:
        raise Http404("Reporte no encontrado")

    compra = reporte.articulo.articulo_comprado.oc
    producto = reporte.articulo.articulo_comprado.producto.producto.articulos.producto.producto
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)

    # --- Encabezado estilo Vordcab ---
    y = _draw_header(c, compra)

    # Sello de estado (usa reporte.autorizado)
    _draw_status_badge(c, reporte.autorizado)
    # (Opcional) Watermark diagonal suave
    _draw_watermark_if_needed(c, reporte.autorizado)


    # --- Título del reporte ---
    c.setFont("Helvetica-Bold", 14)
    c.setFillColor(PRUSSIAN_BLUE)
    c.drawCentredString(300, y - 20, "REPORTE DE CALIDAD")
    y -= 40

    # --- Datos generales ---
    c.setFont("Helvetica", 10)
    c.setFillColor(black)
    c.drawString(40, y, f"Folio OC: {compra.folio}")
    c.drawString(250, y, f"Proveedor: {compra.proveedor.nombre if compra.proveedor else ''}")
    y -= 20
    c.drawString(40, y, f"Proyecto: {reporte.articulo.articulo_comprado.producto.producto.articulos.orden.proyecto.nombre}")
    c.drawString(40, y - 12, f"Subproyecto: {reporte.articulo.articulo_comprado.producto.producto.articulos.orden.subproyecto.nombre}")
    y -= 30

    # --- Información del producto ---
    c.setFont("Helvetica-Bold", 11)
    c.setFillColor(PRUSSIAN_BLUE)
    c.drawString(40, y, "Producto inspeccionado:")
    c.setFont("Helvetica", 10)
    c.setFillColor(black)
    y -= 15
    c.drawString(50, y, f"{producto.codigo} | {producto.nombre}")
    y -= 15
    c.drawString(50, y, f"Unidad: {producto.unidad.nombre if producto.unidad else ''}")
    y -= 25

    # --- Información del reporte ---
    c.setFont("Helvetica-Bold", 11)
    c.setFillColor(PRUSSIAN_BLUE)
    c.drawString(40, y, "Detalles del reporte:")
    c.setFont("Helvetica", 10)
    c.setFillColor(black)
    y -= 15
    c.drawString(50, y, f"Fecha: {reporte.reporte_date or 'N/A'}")
    c.drawString(250, y, f"Hora: {reporte.reporte_hora or 'N/A'}")
    y -= 15
    c.drawString(50, y, f"Cantidad revisada: {reporte.cantidad}")
    y -= 15
    c.drawString(50, y, f"Completo: {'Sí' if reporte.completo else 'No'}")
    c.drawString(250, y, f"Autorizado: {'Sí' if reporte.autorizado else 'Pendiente'}")
    y -= 15
    c.drawString(50, y, f"Comentarios: {reporte.comentarios or 'Sin comentarios'}")
    y -= 30

    # --- Requerimientos de criticidad ---
    c.setFont("Helvetica-Bold", 11)
    c.setFillColor(PRUSSIAN_BLUE)
    c.drawString(40, y, "Requerimientos de criticidad:")
    y -= 15
    c.setFont("Helvetica", 10)
    c.setFillColor(black)

    producto_calidad = getattr(producto, "producto_calidad", None)
    requerimientos = producto_calidad.requerimientos_calidad.all() if producto_calidad else []
    if requerimientos:
        for req in requerimientos:
            c.drawString(50, y, f"• {req.requerimiento.nombre}: {req.comentarios}")
            y -= 12
            if y < 100:
                c.showPage()
                y = _draw_header(c, compra)
                y -= 40
    else:
        c.drawString(50, y, "Sin requerimientos definidos.")
        y -= 20

    # --- Imagen del reporte ---
    if reporte.image:
        try:
            c.setFont("Helvetica-Bold", 11)
            c.setFillColor(PRUSSIAN_BLUE)
            c.drawString(40, y, "Evidencia fotográfica:")
            y -= 10
            c.drawImage(reporte.image.path, 60, y - 200, width=200, height=200, preserveAspectRatio=True, mask='auto')
            y -= 140
        except Exception:
            c.setFillColor(black)
            c.drawString(50, y, "(No se pudo cargar la imagen del reporte)")
            y -= 15

    # --- Pie de página ---
    c.setFont("Helvetica-Oblique", 8)
    c.setFillColor(black)
    c.drawCentredString(300, 40, "Documento generado automáticamente por SAVIA 2.0")

    c.showPage()
    c.save()
    pdf = buf.getvalue()
    buf.close()

    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="Reporte_Calidad_{reporte.id}.pdf"'
    response.write(pdf)
    return response


# Encabezado corporativo reutilizable
def _draw_header(c, compra):
    prussian_blue = PRUSSIAN_BLUE
    c.setFillColor(black)
    c.setFont('Helvetica', 8)
    caja_iso = 760

    c.drawString(430, caja_iso, 'Preparado por:')
    #c.drawString(405, caja_iso - 10, 'SUPT. DE ADQUISIONES')
    c.drawString(520, caja_iso, 'Aprobación')
    c.drawString(515, caja_iso - 10, 'SUBD ADTVO')
    c.drawString(150, caja_iso - 20, 'Número de documento')
    #c.drawString(160, caja_iso - 30, 'SEOV-ADQ-N4-01.02')
    c.drawString(245, caja_iso - 20, 'Clasificación del documento')
    c.drawString(275, caja_iso - 30, 'Controlado')
    c.drawString(355, caja_iso - 20, 'Nivel del documento')
    c.drawString(380, caja_iso - 30, 'N5')
    c.drawString(440, caja_iso - 20, 'Revisión No.')
    #c.drawString(452, caja_iso - 30, '003')
    c.drawString(510, caja_iso - 20, 'Fecha de Emisión')
    #c.drawString(525, caja_iso - 30, '13/11/2017')

    c.setFillColor(prussian_blue)
    c.rect(150, 750, 250, 20, fill=True, stroke=False)
    c.setFillColor(white)
    c.setFont('Helvetica-Bold', 14)
    c.drawCentredString(280, 755, 'Reporte de Calidad')
    c.setFillColor(black)
    c.drawInlineImage('static/images/logo_vordcab.jpg', 45, 730, 3 * cm, 1.5 * cm)
    return 700

def _draw_status_badge(c, status, x=400, y=705):
    """
    Dibuja un badge de estado en la esquina superior derecha.
    status: True -> AUTORIZADO (verde)
            False -> NO AUTORIZADO (rojo)
            None -> PENDIENTE (ámbar)
    (x,y) es la esquina inferior-izquierda del badge.
    """
    if status is True:
        txt, fill = "LIBERADO POR CALIDAD", colors.green
    elif status is False:
        txt, fill = "NO LIBERADO POR CALIDAD", colors.red
    else:
        txt, fill = "PENDIENTE", colors.orange

    # Caja
    c.setFillColor(fill)
    c.setStrokeColor(fill)
    c.rect(x- 10, y, 150, 22, fill=True, stroke=False)

    # Texto
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 11)
    # Centrar horizontalmente en la caja (130 de ancho)
    c.drawCentredString(x + 65, y + 6, txt)

def _draw_watermark_if_needed(c, status):
    """
    Watermark diagonal suave según el estado.
    Solo para NO AUTORIZADO (rojo) o PENDIENTE (ámbar).
    """
    if status is True:
        return
    c.saveState()
    c.setFont("Helvetica-Bold", 60)
    c.setFillColor(colors.lightcoral if status is False else colors.lightgoldenrodyellow)
    # Girar y posicionar
    c.translate(120, 200)
    c.rotate(30)
    c.drawString(0, 0, "NO LIBERADO" if status is False else "PENDIENTE")
    c.restoreState()