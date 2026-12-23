from django.shortcuts import render, redirect, get_object_or_404
from django.http import HttpResponse, FileResponse, Http404, JsonResponse
from django.core.exceptions import PermissionDenied
from django.core.mail import EmailMessage, BadHeaderError
from django.core.paginator import Paginator
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Count, Q, Case, Exists, OuterRef, When, Value, CharField, Sum, DecimalField, F, BooleanField, DateField
from django.db.models.functions import Concat, Coalesce, Cast
from django.contrib import messages
#from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.utils.timezone import localtime
from django.utils import timezone
from django.urls import reverse
from django.utils.dateparse import parse_date, parse_datetime
from django.template.loader import render_to_string
from django.urls import reverse, NoReverseMatch
from django.views.decorators.http import require_POST

from smtplib import SMTPException

from user.models import Distrito, Empresa
from compras.models import ArticuloComprado, Compra, TipoPrioridad, Evidencia
from compras.forms import EvidenciaForm, CategoriaEvidencia
from compras.filters import CompraFilter
from compras.views import dof, attach_oc_pdf, attach_antisoborno_pdf, attach_codigo_etica_pdf, attach_aviso_privacidad_pdf, attach_politica_proveedor, generar_pdf_nueva #convert_excel_matriz_compras
from compras.utils import obtener_correcciones_oc, CAMPOS_COMERCIALES_OC
from dashboard.models import Subproyecto, Producto_Calidad
from utils.email_theme import obtener_tema_correo
from .liquidacion import evaluar_liquidacion_pago
from .models import Pago, Cuenta, Facturas, Comprobante_saldo_favor, Saldo_Cuenta, Tipo_Pago, Complemento_Pago, EstadoCuenta, AjusteProveedor, AplicacionCredito
from gastos.models import Solicitud_Gasto, Articulo_Gasto, Factura, ValeRosa
from gastos.views import render_pdf_gasto, crear_pdf_cfdi_gasto, generar_pdf_vale_rosa, crear_pdf_cfdi_buffer as cfdi_buffer
from gastos.services.cfdi import extraer_datos_del_xml, eliminar_caracteres_invalidos
from gastos.services.validacion_sat import validar_conceptos_sat
from viaticos.views import generar_pdf_viatico
from viaticos.models import Solicitud_Viatico, Viaticos_Factura, Concepto_Viatico
from finanzas.models import Exhibit, Linea_Exhibit
from requisiciones.views import get_image_base64
from tesoreria.services.complemento_pdf import generar_pdf_complemento
from .forms import (PagoForm, Facturas_Form, Facturas_Completas_Form, Saldo_Form, ComprobanteForm, CompraSaldo_Form, Cargo_Abono_Form, Cargo_Abono_Tipo_Form, 
                    Saldo_Inicial_Form, Transferencia_Form, UploadFileForm, UploadComplementoForm, Cargo_Abono_No_Documento_Form, EstadoCuentaForm, FacturaPDFForm,
                    DevolucionProveedorForm, SaldoFavorProveedorForm, AjusteProveedorAdministrativoForm)
from .filters import PagoFilter, Matriz_Pago_Filter, Estado_Cuenta_Filter
from viaticos.filters import Solicitud_Viatico_Filter
from gastos.filters import Solicitud_Gasto_Filter
from entradas.models import No_Conformidad, Tipo_Nc
from entradas.notificaciones import notificar_nc_comprador
from functools import partial
from user.models import Profile
from .utils import extraer_texto_de_pdf, encontrar_variables, extraer_texto_pdf_prop, descargar_documentos_pagos, extraer_datos_xml_carpetas
import pytz  # Si estás utilizando pytz para manejar zonas horarias
from io import BytesIO
from num2words import num2words
import json
import qrcode
import tempfile
import socket
from PIL import Image

import re

from .tasks import validar_lote_facturas
from urllib.parse import urlencode
import requests
from xml.sax.saxutils import escape


from datetime import date, datetime, timedelta, time as datetime_time
import datetime as dt
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
import decimal
import os
import io
import zipfile
import xml.etree.ElementTree as ET


#Excel stuff
import xlsxwriter
from xlsxwriter.utility import xl_col_to_name


from openpyxl import Workbook
from openpyxl.styles import NamedStyle, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.styles import numbers
from openpyxl.chart import BarChart, Reference


#PDF generator
from reportlab.pdfgen import canvas
from reportlab.lib import colors
from reportlab.lib.colors import Color, black, blue, red, white
from reportlab.lib.units import cm
from reportlab.lib.pagesizes import letter
from reportlab.rl_config import defaultPageSize
from compras.tasks import convert_excel_matriz_compras_task
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_RIGHT
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Frame, PageBreak
from bs4 import BeautifulSoup
from user.decorators import perfil_seleccionado_required, tipo_usuario_requerido
import subprocess
import paramiko
import logging
from PyPDF2 import PdfMerger
from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image, KeepTogether, HRFlowable,)
from reportlab.lib.styles import ParagraphStyle
from urllib.parse import urlencode, quote

#Para conectar con API del SAT
from zeep import Client
import time
# Configurar logger
LOG_PATH = '/home/savia/logs/pagos_sftp.log'
os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
logging.basicConfig(
    filename=LOG_PATH,
    level=logging.INFO,
    format='[%(asctime)s] %(levelname)s: %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)


@perfil_seleccionado_required
@tipo_usuario_requerido('tesoreria','finanzas')
def compras_por_pagar(request):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    almacenes_distritos = set(usuario.almacen.values_list('distrito__id', flat=True))
    tipos_prioridad = TipoPrioridad.objects.all()
    compras = Compra.objects.none()
    if usuario.tipo.cuentas_por_pagar:
        facturas_oc = Facturas.objects.filter(
            oc=OuterRef('pk'),
            hecho=True,
        )
        facturas_oc_pendientes = facturas_oc.exclude(autorizada=True)

        compras = (
            Compra.objects.filter(
                autorizado2=True,
                para_pago=False,
                pagada=False,
                regresar_oc=False,
                cerrar_sin_pago_completo=False,
                req__orden__distrito__in=almacenes_distritos,
            )
            .annotate(
                tiene_facturas_oc=Exists(facturas_oc),
                pendientes_oc=Exists(facturas_oc_pendientes),
            )
            .annotate(
                estado_facturas=Case(
                    When(
                        tiene_facturas_oc=False,
                        then=Value('sin_facturas'),
                    ),
                    When(
                        pendientes_oc=False,
                        then=Value('todas_autorizadas'),
                    ),
                    default=Value('pendientes'),
                    output_field=CharField(),
                )
            )
            .order_by('-folio')
        )
        
    
    #compras = Compra.objects.filter(autorizado2=True, pagada=False).order_by('-folio')
    myfilter = CompraFilter(request.GET, queryset=compras)
    compras = myfilter.qs
    
    p = Paginator(compras, 50)
    page = request.GET.get('page')
    compras_list = p.get_page(page)
    
    if request.method == 'POST' and 'btnReporte' in request.POST:
        #if usuario.tipo.tesoreria or usuario.tipo.finanzas:
        return convert_excel_matriz_compras_tesoreria(compras, incluir_monto_sia=False)
        #else:
        #    return convert_excel_matriz_compras_autorizadas(compras)
       
    
    if request.method == 'POST':
        compra_ids = request.POST.getlist('compra_ids')
        print(compra_ids)
        if compra_ids:
            for compra_id in compra_ids:
                parcial = request.POST.get(f'parcial_{compra_id}')
                print(parcial)
                  # Asegurarte de que monto no sea None y que sea un número válido
                if parcial:
                    try:
                        parcial = float(parcial)
                    except ValueError:
                        parcial = 0  # O algún valor por defecto en caso de error
                Compra.objects.filter(id=compra_id).update(para_pago=True, parcial = parcial, tesorero =usuario)
            # Después de la actualización, redirige para restablecer el conteo y sumatoria
            return redirect('compras-por-pagar')
        elif 'btnReporteXML' in request.POST:
        
            datos_xml_lista = []
            for compra in compras:
                for factura in compra.facturas.all():
                        if factura.factura_xml:
                            datos_xml_lista.append(extraer_datos_xml_carpetas(factura.factura_xml.path, f"OC{compra.folio}", factura.fecha_subido, compra.req.orden.distrito.nombre, "NA", "NA", factura))
              
            output = generar_excel_xmls(datos_xml_lista)
            response = HttpResponse(
                output.getvalue(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = 'attachment; filename=reporte_facturas.xlsx'
            response.set_cookie('descarga_iniciada', 'true', max_age=20)
            return response
        elif 'btnDescargarFacturas' in request.POST:
            print("Descargas")
            compra_ids = request.POST.getlist('compra_ids_accion')  # <- tus checkboxes actuales
            print(compra_ids)
            # Si hay selección, filtra; si no, usa todas
            compras_descarga = compras    
            if compra_ids:
                compras_descarga = compras.filter(id__in=compra_ids).distinct()
            print('usuario.usuario.tipo.documentos:', usuario.tipo.documentos)
            #if usuario.distritos.nombre == "MATRIZ" and usuario.tipo.documentos == False:
            zip_buffer = BytesIO()
            datos_xml_lista = []
            processed_docs = set()

            with zipfile.ZipFile(zip_buffer, 'w') as zip_file:
                #zip_file.mkdir("GENERAL_PDFs")
                #zip_file.mkdir("GENERAL_XMLs")

                for compra in compras_descarga:
                    carpeta = None   
                        
                        
                    carpeta = f'COMPRA_{compra.folio}_{compra.req.orden.distrito.nombre}'
                    #zip_file.mkdir(carpeta)
                    for factura in compra.facturas.all():
                        if factura.factura_pdf:
                            zip_file.write(factura.factura_pdf.path, os.path.join(carpeta, os.path.basename(factura.factura_pdf.path)))
                            uuid = factura.uuid if factura.uuid else 'SIN_UUID'
                            zip_file.write(factura.factura_pdf.path, f"GENERAL_PDFs/{factura.id}_{uuid}.pdf")
                        if factura.factura_xml:
                            zip_file.write(factura.factura_xml.path, os.path.join(carpeta, os.path.basename(factura.factura_xml.path)))
                            uuid = factura.uuid if factura.uuid else 'SIN_UUID'
                            gen_path = f"GENERAL_XMLs/{factura.id}_{uuid}.xml"
                            zip_file.write(factura.factura_xml.path, gen_path)
                            datos_xml_lista.append(extraer_datos_xml_carpetas(factura.factura_xml.path, f"OC{compra.folio}", factura.fecha_subido, compra.req.orden.distrito.nombre, "NA", gen_path, factura))
                        for complemento in factura.complementos.all():
                            if complemento.complemento_pdf:     #Encarpeta el complemento_pdf
                                complemento_file_name = os.path.basename(complemento.complemento_pdf.path)
                                zip_file.write(complemento.complemento_pdf.path, os.path.join(carpeta, complemento_file_name))
                            if complemento.complemento_xml:     #Encarpeta el complemento_xml
                                complemento_file_name = os.path.basename(complemento.complemento_xml.path)
                                zip_file.write(complemento.complemento_xml.path, os.path.join(carpeta, complemento_file_name))
                    if compra.id not in processed_docs:
                        pdf_buf = generar_pdf_nueva(compra)
                        zip_file.writestr(os.path.join(carpeta, f'OC_{compra.folio}.pdf'), pdf_buf.getvalue())
                        processed_docs.add(compra.id)
                        # 🚀 Incluir los complementos de pago relacionados en la misma carpeta
                                
                # Excel de resumen
                output = BytesIO()
                wb = Workbook()
                ws = wb.active
                ws.title = "Resumen XML"
                columnas = ['Distrito','Folio','Fecha subida','Fecha factura', 'Razón Social', 'Folio Fiscal (UUID)', 
                            'Monto Total Factura', 'Tipo de Moneda', 'Forma de pago','Método de Pago',
                            'Receptor (Empresa) Nombre', 'Beneficiario', 'Archivo', 'Tipo de Documento','Fecha Validación SAT', 'EstadoSAT']
                ws.append(columnas)
                for dato in datos_xml_lista:
                    ws.append([dato.get(col, '') for col in columnas])
                for col in ['G']:
                    for row in range(2, ws.max_row + 1):
                        ws[f"{col}{row}"].number_format = numbers.FORMAT_CURRENCY_USD_SIMPLE
                wb.save(output)
                zip_file.writestr("GENERAL_XMLs/reporte_facturas.xlsx", output.getvalue())

            zip_buffer.seek(0)
            response = HttpResponse(zip_buffer, content_type='application/zip')
            response.set_cookie('descarga_iniciada', 'true', max_age=20)
            response['Content-Disposition'] = 'attachment; filename=pagos.zip'
            return response

    context= {
        'usuario':usuario,
        'compras':compras,
        'myfilter':myfilter,
        'compras_list':compras_list,
        'tipos_prioridad': tipos_prioridad,
        }

    return render(request, 'tesoreria/compras_por_pagar.html',context)

def actualizar_prioridad(request):
    if request.method == 'POST':
        data = json.loads(request.body)
        compra_id = data.get('compra_id')
        tipo_prioridad_id = data.get('tipo_prioridad_id')
        compra = Compra.objects.get(pk=compra_id)
        tipo = TipoPrioridad.objects.get(pk=tipo_prioridad_id)
        compra.tipo_prioridad = tipo
        compra.save()
        return JsonResponse({'success': True, 'tipo': tipo.nombre})
    return JsonResponse({'success': False}, status=400)

# Create your views here.
@perfil_seleccionado_required
@tipo_usuario_requerido('tesoreria','finanzas')
def compras_autorizadas(request):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    almacenes_distritos = set(usuario.almacen.values_list('distrito__id', flat=True))
   
    
    if usuario.tipo.tesoreria == True:
        if usuario.tipo.rh:
            compras = Compra.objects.none()
        elif usuario.tipo.tesoreria: 
            compras = Compra.objects.filter(
                Q(tesorero__isnull=True) | Q(tesorero__tipo__tesoreria=True), # 👈 Filtra que quien envió a pago sea Tesorería
                para_pago=True,
                pagada=False,
                cerrar_sin_pago_completo = False,
                autorizado2=True, 
                req__orden__distrito__in = almacenes_distritos
            ).annotate(
                total_facturas=Count('facturas', filter=Q(facturas__oc__isnull=False)),
                autorizadas=Count(Case(When(Q(facturas__autorizada=True, facturas__oc__isnull=False), then=Value(1))))
            ).order_by('-folio')
    elif usuario.tipo.finanzas:
        compras = Compra.objects.filter(
            para_pago=True,
            pagada=False,
            cerrar_sin_pago_completo = False,
            autorizado2=True, 
            tesorero__tipo__finanzas=True,  # 👈 Filtra que quien envió a pago sea Finanzas, aquí tengo un error porque por ejemplo Eracilia que dejo el cargo y se le cambió el perfil ya no permite identificar el tipo como finanzas
            req__orden__distrito = usuario.distritos
        ).annotate(
            total_facturas=Count('facturas', filter=Q(facturas__oc__isnull=False)),
            autorizadas=Count(Case(When(Q(facturas__autorizada=True, facturas__oc__isnull=False), then=Value(1))))
        ).order_by('-folio')
    
        
    
   
    
    #compras = Compra.objects.filter(autorizado2=True, pagada=False).order_by('-folio')
    myfilter = CompraFilter(request.GET, queryset=compras)
    compras = myfilter.qs
    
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

    if request.method == 'POST':
        if 'btnReporte' in request.POST:
            if usuario.tipo.tesoreria:
                return convert_excel_matriz_compras_tesoreria(compras, incluir_monto_sia=True)
            else:
                return convert_excel_matriz_compras_autorizadas(compras)
        elif 'btnDescargarFacturas' in request.POST:
            print("Descargas")
            compra_ids = request.POST.getlist('compra_ids_accion')  # <- tus checkboxes actuales
            print(compra_ids)
            # Si hay selección, filtra; si no, usa todas
            compras_descarga = compras    
            if compra_ids:
                compras_descarga = compras.filter(id__in=compra_ids).distinct()
            print('usuario.usuario.tipo.documentos:', usuario.tipo.documentos)
            #if usuario.distritos.nombre == "MATRIZ" and usuario.tipo.documentos == False:
            zip_buffer = BytesIO()
            datos_xml_lista = []
            processed_docs = set()

            with zipfile.ZipFile(zip_buffer, 'w') as zip_file:
                #zip_file.mkdir("GENERAL_PDFs")
                #zip_file.mkdir("GENERAL_XMLs")

                for compra in compras_descarga:
                    carpeta = None   
                        
                        
                    carpeta = f'COMPRA_{compra.folio}_{compra.req.orden.distrito.nombre}'
                    #zip_file.mkdir(carpeta)
                    for factura in compra.facturas.all():
                        if factura.factura_pdf:
                            zip_file.write(factura.factura_pdf.path, os.path.join(carpeta, os.path.basename(factura.factura_pdf.path)))
                            uuid = factura.uuid if factura.uuid else 'SIN_UUID'
                            zip_file.write(factura.factura_pdf.path, f"GENERAL_PDFs/{factura.id}_{uuid}.pdf")
                        if factura.factura_xml:
                            zip_file.write(factura.factura_xml.path, os.path.join(carpeta, os.path.basename(factura.factura_xml.path)))
                            uuid = factura.uuid if factura.uuid else 'SIN_UUID'
                            gen_path = f"GENERAL_XMLs/{factura.id}_{uuid}.xml"
                            zip_file.write(factura.factura_xml.path, gen_path)
                            datos_xml_lista.append(extraer_datos_xml_carpetas(factura.factura_xml.path, f"OC{compra.folio}", factura.fecha_subido, compra.req.orden.distrito.nombre, "NA", gen_path, factura))
                        for complemento in factura.complementos.all():
                            if complemento.complemento_pdf:     #Encarpeta el complemento_pdf
                                complemento_file_name = os.path.basename(complemento.complemento_pdf.path)
                                zip_file.write(complemento.complemento_pdf.path, os.path.join(carpeta, complemento_file_name))
                            if complemento.complemento_xml:     #Encarpeta el complemento_xml
                                complemento_file_name = os.path.basename(complemento.complemento_xml.path)
                                zip_file.write(complemento.complemento_xml.path, os.path.join(carpeta, complemento_file_name))
                    if compra.id not in processed_docs:
                        pdf_buf = generar_pdf_nueva(compra)
                        zip_file.writestr(os.path.join(carpeta, f'OC_{compra.folio}.pdf'), pdf_buf.getvalue())
                        processed_docs.add(compra.id)
                        # 🚀 Incluir los complementos de pago relacionados en la misma carpeta
                                
                # Excel de resumen
                output = BytesIO()
                wb = Workbook()
                ws = wb.active
                ws.title = "Resumen XML"
                columnas = ['Distrito','Folio','Fecha subida','Fecha factura', 'Razón Social', 'Folio Fiscal (UUID)', 
                            'Monto Total Factura', 'Tipo de Moneda', 'Forma de pago','Método de Pago',
                            'Receptor (Empresa) Nombre', 'Beneficiario', 'Archivo', 'Tipo de Documento','Fecha Validación SAT', 'EstadoSAT']
                ws.append(columnas)
                for dato in datos_xml_lista:
                    ws.append([dato.get(col, '') for col in columnas])
                for col in ['G']:
                    for row in range(2, ws.max_row + 1):
                        ws[f"{col}{row}"].number_format = numbers.FORMAT_CURRENCY_USD_SIMPLE
                wb.save(output)
                zip_file.writestr("GENERAL_XMLs/reporte_facturas.xlsx", output.getvalue())

            zip_buffer.seek(0)
            response = HttpResponse(zip_buffer, content_type='application/zip')
            response.set_cookie('descarga_iniciada', 'true', max_age=20)
            response['Content-Disposition'] = 'attachment; filename=pagos.zip'
            return response
    

    context= {
        'compras':compras,
        'myfilter':myfilter,
        'compras_list':compras_list,
        }

    return render(request, 'tesoreria/compras_autorizadas.html',context)


# Create your views here.
@perfil_seleccionado_required
def tiempo_proceso_autorizacion(request):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    almacenes_distritos = set(usuario.almacen.values_list('id', flat=True))
    print('almacenes:',almacenes_distritos)
    num_almacenes = usuario.almacen.count()

    print(num_almacenes)
    if usuario.tipo.nombre == "Admin":  
        compras = Compra.objects.filter(
            autorizado2 = True, 
            req__orden__distrito__in = almacenes_distritos
        ).order_by('-folio')#.annotate(
   
    else: 
        compras = Compra.objects.filter(
            autorizado2 = True, 
            req__orden__distrito__in = almacenes_distritos
        ).order_by('-folio')#.annotate(
        print(compras)

    myfilter = CompraFilter(request.GET, queryset=compras)
    compras = myfilter.qs
    
    p = Paginator(compras, 50)
    page = request.GET.get('page')
    compras_list = p.get_page(page)

    if request.method == 'POST' and 'btnReporte' in request.POST:
        return convert_excel_matriz_tiempo_proceso(compras)
    

    context= {
        'num_almacenes': num_almacenes,
        'compras':compras,
        'myfilter':myfilter,
        'compras_list':compras_list,
        }

    return render(request, 'tesoreria/tiempos_proceso.html',context)

@perfil_seleccionado_required
@tipo_usuario_requerido('tesoreria','finanzas')
def transferencia_cuentas(request, pk):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    tipos_pago = Tipo_Pago.objects.all()
    transferencia = tipos_pago.get(id = 3)
    abono = tipos_pago.get(id = 2)
    transaccion, created = Pago.objects.get_or_create(tesorero = usuario, hecho=False, tipo = transferencia, cuenta=None)
    transaccion2, created = Pago.objects.get_or_create(tesorero = usuario, hecho=False, tipo = abono)
    form = Cargo_Abono_Form(instance=transaccion)
    form_transferencia = Transferencia_Form(prefix='abono')
    #pk_cuenta = request.GET.get('cuenta')
    cuenta = get_object_or_404(Cuenta, id=pk)
    #cuenta = Cuenta.objects.get(id=pk_cuenta)
    error_messages = []

    #form.fields['tipo_pago'].queryset = Tipo_Pago.objects.get(id = 3)
    print(Tipo_Pago.objects.filter(id=3))
    cuentas = Cuenta.objects.filter(moneda__nombre = 'PESOS')
      
    cuentas_para_select2 = [
        {'id': cuenta.id,
         'text': str(cuenta.cuenta) +' '+ str(cuenta.moneda), 
         'moneda': str(cuenta.moneda),
        } for cuenta in cuentas]

    if request.method == 'POST':
        if "envio" in request.POST:
            form = Cargo_Abono_Form(request.POST, request.FILES, instance = transaccion)
            form_transferencia = Transferencia_Form(request.POST, instance = transaccion2, prefix='abono')
            
            if form.is_valid() and form_transferencia.is_valid():
                cargo = form.save(commit=False)
                cargo.pagado_date = date.today()
                cargo.tipo = Tipo_Pago.objects.get(id = 3)
                cargo.pagado_hora = datetime.now().time() 
                cargo.hecho = True
                
                CUENTA_VOS = "0167229585"
                abono = form_transferencia.save(commit=False)
                abono.monto = cargo.monto
                abono.tipo = Tipo_Pago.objects.get(id = 2)
                abono.comentario = f"{cargo.comentario} (Relacionado con cuenta {cargo.cuenta})"
                abono.pagado_real = cargo.pagado_real
                abono.pagado_date = date.today()
                abono.pagado_hora = datetime.now().time()
                abono.hecho = True
                abono.distrito = cargo.cuenta.encargado.distritos
                abono.save()

                cargo.distrito = abono.cuenta.encargado.distritos
                if str(abono.cuenta.cuenta) == CUENTA_VOS:
                    cargo.comentario = f"VOS - {cargo.comentario}"
                else:
                    cargo.comentario = f"{cargo.comentario} (Relacionado con cuenta {abono.cuenta})"

                cargo.save()
                messages.success(request,f'{usuario.staff.staff.first_name}, Has agregado correctamente el traspaso')
                return redirect('control-bancos', pk = cuenta.id)
            else:
                for field, errors in form.errors.items():
                    error_messages.append(f"{field}: {errors.as_text()}")
                for field, errors in form_transferencia.errors.items():
                    error_messages.append(f"{field}: {errors.as_text()}")

    context= {
        'form':form,
        'form_transferencia': form_transferencia,
        'cuenta': cuenta,
        'cuentas_para_select2': cuentas_para_select2,
        'error_messages': error_messages,
    }

    return render(request, 'tesoreria/transferencia_cuentas.html',context)

@perfil_seleccionado_required
@tipo_usuario_requerido('tesoreria','finanzas')
def cargo_abono(request, pk):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    enproceso = Tipo_Pago.objects.get(id = 3)
    cuenta = get_object_or_404(Cuenta, id=pk)
    transaccion, created = Pago.objects.get_or_create(tesorero = usuario, hecho=False, cuenta = cuenta, tipo = enproceso)
    form = Cargo_Abono_No_Documento_Form(instance=transaccion)
    cargo_abono_solo = True
    cuentas = Cuenta.objects.filter(moneda__nombre = 'PESOS')
    distritos = Distrito.objects.exclude(id__in = [7,8,16,17]).exclude(status=False) #7 MATRIZ ALTERNATIVO, 8 ALTAMIRA ALTERNATIVO,16 BRASIL
    form.fields['tipo'].queryset = Tipo_Pago.objects.filter(id__in=[1, 2])
    form.fields['distrito'].queryset = distritos
   

    if request.method == 'POST':
        if "envio" in request.POST:
            form = Cargo_Abono_No_Documento_Form(request.POST, instance = transaccion)
            if form.is_valid():
                pago = form.save(commit = False)
                pago.pagado_date = date.today()
                pago.pagado_hora = datetime.now().time()
                pago.hecho = True
                pago.save()   
                return redirect('control-bancos', pk = cuenta.id)
            else:
                error_str = form.errors.as_text()
                messages.error(request, f'{usuario.staff.staff.first_name}, el formulario tiene errores: {error_str}')

    context= {
        'form':form,
        'cuenta': cuenta,
        'cargo_abono_solo': cargo_abono_solo,
    }

    return render(request, 'tesoreria/cargo_abono.html',context)

@perfil_seleccionado_required
@tipo_usuario_requerido('tesoreria','finanzas')
def cargo_abono_documento(request, pk):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    enproceso = Tipo_Pago.objects.get(id = 3)
    cuenta = get_object_or_404(Cuenta, id=pk)
    transaccion, created = Pago.objects.get_or_create(tesorero = usuario, hecho=False, cuenta = cuenta, tipo = enproceso)
    form = Cargo_Abono_Tipo_Form(instance=transaccion)
    distritos = Distrito.objects.exclude(id__in = [7,8,16]).exclude(status=False) #7 MATRIZ ALTERNATIVO, 8 ALTAMIRA ALTERNATIVO,16 BRASIL
    
    cuentas = Cuenta.objects.filter(moneda__nombre = 'PESOS')
    form.fields['tipo'].queryset = Tipo_Pago.objects.filter(id__in=[1, 2])
    form.fields['distrito'].queryset = distritos

    if request.method == 'POST':
        if "envio" in request.POST:
            form = Cargo_Abono_Tipo_Form(request.POST, request.FILES, instance = transaccion)
            if form.is_valid():
                pago = form.save(commit = False)
                pago.pagado_date = date.today()
                pago.pagado_hora = datetime.now().time()
                pago.hecho = True
                #Se elimina el concepto del movimiento directo a la cuenta, todos son movimientos separados que suman y restan cuando deba sacarse el cálculo
                #cuenta = Cuenta.objects.get(cuenta = pago.cuenta.cuenta, moneda = pago.cuenta.moneda)               
                pago.save()   
                return redirect('control-bancos', pk = cuenta.id)
            else:
                error_str = form.errors.as_text()
                messages.error(request, f'{usuario.staff.staff.first_name}, el formulario tiene errores: {error_str}')

    context= {
        'form':form,
        #'form_transferencia': form_transferencia,
        'cuenta': cuenta,
    }

    return render(request, 'tesoreria/cargo_abono.html',context)


@perfil_seleccionado_required
@tipo_usuario_requerido('finanzas','tesoreria')
def saldo_inicial(request, pk):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    cuenta = Cuenta.objects.get(id = pk)
    saldo, created = Saldo_Cuenta.objects.get_or_create(hecho=False, cuenta = cuenta)
    form = Saldo_Inicial_Form(instance = saldo)

   
      
    #cuentas_para_select2 = [
    #    {'id': cuenta.id,
    #     'text': str(cuenta.cuenta) +' '+ str(cuenta.moneda), 
    #     'moneda': str(cuenta.moneda),
    #    } for cuenta in cuentas]
    
    if request.method == 'POST' and "envio" in request.POST:
        form = Saldo_Inicial_Form(request.POST, instance = saldo)
        if form.is_valid():
            saldo = form.save(commit = False)
            saldo.updated = date.today()
            #saldo.pagado_hora = datetime.now().time()
            saldo.hecho = True
            saldo.updated_by = usuario
            #Se elimina el concepto del movimiento directo a la cuenta, todos son movimientos separados que suman y restan cuando deba sacarse el cálculo
            #cuenta = Cuenta.objects.get(cuenta = pago.cuenta.cuenta, moneda = pago.cuenta.moneda)               
            saldo.save()   
            messages.success(request,f'{usuario.staff.staff.first_name}, Has agregado correctamente el saldo inicial de la cuenta')
            return redirect('control-bancos', pk = cuenta.id)
        else:
            messages.error(request,f'{usuario.staff.staff.first_name}, No está validando')

    context = {
        'cuenta':cuenta,
        'form':form,
    }

    return render(request, 'tesoreria/saldo_inicial.html',context)



def prellenar_formulario(request):
    print("Método:", request.method)
    #print("X-Requested-With:", request.headers.get('X-Requested-With'))

    if request.method == 'POST' and request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        pdf_content = request.FILES.get('comprobante_pago')
        
        if not pdf_content:
            return JsonResponse({'error': 'No file uploaded'}, status=400)
        
        pdf_content = pdf_content.read()
        texto_extraido = extraer_texto_de_pdf(pdf_content)
        print("Texto extraído:", texto_extraido)
        datos_extraidos = encontrar_variables(texto_extraido)
        print("Datos extraídos:", datos_extraidos)
        
        fecha_str = datos_extraidos.get('fecha', '').strip()

        fecha_formato_correcto = None  # Valor por defecto en caso de que no se pueda procesar la fecha
        
        if fecha_str:
            try:
                fecha_obj = datetime.strptime(fecha_str, '%d/%m/%Y')
                fecha_formato_correcto = fecha_obj.strftime('%Y-%m-%d')
            except ValueError:
                # Opcional: Agregar alguna forma de logging o notificación de que la fecha no es válida
                print('Se lo llevó madres')
                pass
        
        numero_cuenta_extraido = datos_extraidos.get('cuenta_retiro', '').strip().lstrip('0')
        cuenta_objeto = None
        
        if numero_cuenta_extraido:
            try:
                cuenta_objeto = Cuenta.objects.get(cuenta__contains=numero_cuenta_extraido)
            except Cuenta.DoesNotExist:
                # Manejar el caso donde la cuenta no existe
                return JsonResponse({'error': 'Account not found'}, status=404)
        
        divisa_cuenta_extraida = datos_extraidos.get('divisa_cuenta', '').strip()
        
        datos_para_formulario = {
            'monto': datos_extraidos.get('importe_operacion', '').replace('MXP', '').replace(',', '').strip() or None,
            'pagado_real': fecha_formato_correcto,  # Valor procesado o None
            'cuenta': cuenta_objeto.id if cuenta_objeto else None,
            'divisa_cuenta': divisa_cuenta_extraida or None,
            'hora_operacion': datos_extraidos.get('hora_operacion', '') or None,
        }
        
        return JsonResponse(datos_para_formulario)
    
    return JsonResponse({'error': 'Invalid request'}, status=400)

def notificar_pago_compra(request, compra, pago, productos_criticos):

    es_savia_negro = (compra.req.orden.distrito.nombre.strip().upper() == 'YEROD')

    contexto_base = obtener_tema_correo(settings.STATIC_ROOT, es_savia_negro)

    nombre_solicitante = (
        f'{compra.req.orden.staff.staff.staff.first_name} '
        f'{compra.req.orden.staff.staff.staff.last_name}'
    )

    nombre_tesorero = (
        f'{pago.tesorero.staff.staff.first_name} '
        f'{pago.tesorero.staff.staff.last_name}'
    )

    nombre_creador = (
        f'{compra.creada_por.staff.staff.first_name} '
        f'{compra.creada_por.staff.staff.last_name}'
    )

    contexto_base.update({
        'compra': compra,
        'nombre_creador': nombre_creador,
    })

    # ===================================================
    # CORREO INTERNO
    # ===================================================

    try:

        contexto_pago = contexto_base.copy()

        contexto_pago.update({'nombre_solicitante': nombre_solicitante, 'nombre_tesorero': nombre_tesorero,})

        html_message = render_to_string('emails/compras/compra_pagada.html', contexto_pago)

        email_interno = EmailMessage(
            f'OC Pagada {compra.folio} | '
            f'RQ: {compra.req.folio} | '
            f'Sol: {compra.req.orden.folio}',
            body=html_message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[compra.req.orden.staff.staff.staff.email],
        )

        email_interno.content_subtype = 'html'

        email_interno.send()

    except Exception as error:

        logging.exception('Error enviando correo interno de pago')

        messages.warning(request,'El pago fue registrado, pero no se pudo enviar el correo al solicitante.')

    # ===================================================
    # CORREO AL PROVEEDOR
    # ===================================================

    try:

        contexto_proveedor = contexto_base.copy()

        contexto_proveedor.update({
            'contacto_proveedor': (
                compra.proveedor.contacto
                or 'representante del proveedor'
            ),
            'nombre_proveedor': compra.proveedor.nombre,
            'productos_criticos': productos_criticos,
        })

        html_message = render_to_string('emails/compras/orden_compra_asignada.html', contexto_proveedor)

        email_proveedor = EmailMessage(
            f'Compra Autorizada {compra.folio} | SAVIA 2.1',
            body=html_message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[compra.creada_por.staff.staff.email, compra.proveedor.email,], #'ulises_huesc@hotmail.com', 
        )

        email_proveedor.content_subtype = 'html'

        if not compra.entrada_completa:

            email_proveedor.attach(f'OC_folio_{compra.folio}.pdf',attach_oc_pdf(request, compra.id),'application/pdf')

        if not es_savia_negro:

            email_proveedor.attach('Politica_antisoborno.pdf',attach_antisoborno_pdf(request),'application/pdf')

            email_proveedor.attach('Aviso_de_privacidad.pdf',attach_aviso_privacidad_pdf(request),'application/pdf')

            email_proveedor.attach('Codigo_de_etica.pdf', attach_codigo_etica_pdf(request), 'application/pdf')

            email_proveedor.attach('Politica_de_proveedor.pdf', attach_politica_proveedor(request), 'application/pdf')

        pagos = Pago.objects.filter(oc=compra, hecho=True, eliminado=False, spei_devuelto=False).exclude(tipo__nombre='ABONO')

        for pago_registrado in pagos:

            if not pago_registrado.comprobante_pago:
                continue

            with pago_registrado.comprobante_pago.open('rb') as archivo:

                email_proveedor.attach(f'Pago_{pago_registrado.id}.pdf', archivo.read(), 'application/pdf')

        email_proveedor.send()

    except Exception as error:

        logging.exception('Error enviando correo de pago al proveedor')

        messages.warning(request,'El pago fue registrado, pero no se pudo enviar el correo al proveedor.')


@perfil_seleccionado_required
@tipo_usuario_requerido('tesoreria','finanzas')
@transaction.atomic
def compras_pagos(request, pk):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    compras = Compra.objects.select_for_update() if request.method == 'POST' else Compra.objects
    compra = get_object_or_404(compras, id=pk)

    cero = Decimal('0.00')
    tolerancia = Decimal('0.20')
    moneda_oc = compra.moneda.nombre
    tiene_nc_administrativa = compra.no_conformidad.filter(tipo_nc__nombre__iexact='Administrativa').exists()
    if tiene_nc_administrativa:
        distrito = compra.req.orden.distrito_id
        if usuario.tipo.tesoreria:
            if not usuario.almacen.filter(distrito_id=distrito).exists():
                raise Http404
        elif distrito != usuario.distritos_id:
            raise Http404

    productos = ArticuloComprado.objects.filter(oc=pk)
    productos_criticos = productos.filter(producto__producto__articulos__producto__producto__critico=True)
    pagos = Pago.objects.filter(oc=compra.id, hecho=True, spei_devuelto = False, eliminado = False).exclude(tipo__nombre='ABONO').select_related('cuenta__moneda')
    sub = Subproyecto.objects.get(id=compra.req.orden.subproyecto.id)
    pagos_alt = pagos
    suma_pago = cero
    suma_pago_usd = cero
    
    for pago in pagos:
        
        if moneda_oc == "DOLARES":
            if pago.cuenta.moneda.nombre == "PESOS":
                if not pago.tipo_de_cambio or pago.tipo_de_cambio <= 0:

                    messages.error(request,f'El pago #{pago.id} no tiene un tipo de cambio válido.')

                    return redirect('compras-autorizadas')
                suma_pago += pago.monto
                suma_pago_usd +=  (pago.monto/pago.tipo_de_cambio)
            else:
                suma_pago += pago.monto * (pago.tipo_de_cambio or compra.tipo_de_cambio)
                suma_pago_usd += pago.monto
        else:
            suma_pago += pago.monto

    pagos_previos = (suma_pago_usd if moneda_oc == 'DOLARES' else suma_pago)
   
    if moneda_oc == 'PESOS':
        cuentas = Cuenta.objects.filter(moneda__nombre = 'PESOS')
        
    elif moneda_oc == 'DOLARES':
        cuentas = Cuenta.objects.filter(moneda__nombre__in=['PESOS', 'DOLARES'])

        
    elif moneda_oc == 'REAIS':
        cuentas = Cuenta.objects.filter(moneda__nombre = 'REAIS')
    else:
        cuentas = Cuenta.objects.none()

    cuentas_para_select2 = [
        {'id': cuenta.id,
         'text': str(cuenta.cuenta) +' '+ str(cuenta.moneda), 
         'moneda': str(cuenta.moneda),
        } for cuenta in cuentas
    ]

    # Descontar las notas de crédito aplicadas
    creditos_aplicados = list(
        compra.creditos_aplicados.select_related(
                'ajuste',
                'ajuste__oc',
                'ajuste__nc',
                'aplicado_por__staff__staff'
            ).order_by('-aplicado_en')
        )

    monto_creditos_aplicados = sum(
        (
            credito.monto
            for credito in creditos_aplicados
            if not credito.cancelado
        ),
        cero
    )


    ajustes_administrativos = compra.ajustes_proveedor.filter(
        **AjusteProveedor.FILTROS_REGULARIZACION,
    ).select_related('nc', 'aprobado_por')

    monto_ajustes_administrativos = (compra.monto_ajustes_administrativos)

    costo_oc = compra.costo_plus_adicionales

    monto_liquidado = (pagos_previos + monto_creditos_aplicados)

    obligacion_bancaria = (costo_oc - monto_creditos_aplicados)

    remanente = costo_oc - monto_liquidado

    limite_registro_pago = (obligacion_bancaria + monto_ajustes_administrativos)

    remanente_registro = max(cero, limite_registro_pago - pagos_previos)

    excedente_registrado = max(cero, monto_liquidado - costo_oc)

    regularizacion_habilitada = (monto_ajustes_administrativos > 0 and remanente_registro > 0)

    tiene_nc_operativa = (compra.no_conformidad.exclude(tipo_nc__nombre__iexact='Administrativa').exists())

    puede_registrar_pago = (not tiene_nc_operativa and (not tiene_nc_administrativa or regularizacion_habilitada)
        and (not compra.pagada or regularizacion_habilitada))

    if compra.pagada and not regularizacion_habilitada:

        messages.error(request,'Esta orden de compra ya está pagada y no tiene ajustes administrativos pendientes de regularizar.')

        return redirect('compras-autorizadas')


    creditos = AjusteProveedor.objects.filter(tipo='SALDO_FAVOR', esta_aprobado=True, oc__proveedor=compra.proveedor, oc__moneda=compra.moneda,
                                              oc__req__orden__distrito=compra.req.orden.distrito
    ).exclude(oc=compra
    ).select_related('oc','oc__moneda','nc'
    ).order_by('id')

    creditos_disponibles = [
        credito
        for credito in creditos
        if credito.saldo_disponible > 0
    ]

    total_creditos_disponibles = sum(
        (
            credito.saldo_disponible
            for credito in creditos_disponibles
        ),
        cero
    )

    pago, created = Pago.objects.get_or_create(tesorero = usuario, oc__req__orden__distrito = usuario.distritos, oc=compra, hecho=False)
    form = PagoForm(instance=pago)

    base_url = reverse('compras-autorizadas')
    filtros = {
        'proveedor': request.GET.get('proveedor', ''),
        'distrito': request.GET.get('distrito', ''),
        'start_date': request.GET.get('start_date', ''),
        'end_date': request.GET.get('end_date', ''),
    }
    # Codificar los parámetros
    query_string = urlencode(filtros)
    #print('query_string:',filtros)
    
   
   
    
    redirect_url = f"{base_url}?{query_string}" if query_string else base_url
    print('redirect_url',redirect_url)
    
    if request.method == 'POST':
        print('entra al post')
        if "envio" in request.POST:
            if not puede_registrar_pago:

                messages.error(request,'La OC tiene una No Conformidad que impide el registro del pago o requiere autorización.')

                return redirect(redirect_url)
            form = PagoForm(request.POST, request.FILES or None, instance = pago)
            if tiene_nc_administrativa:
                form.fields['cuenta'].queryset = cuentas
            if form.is_valid():
                pago = form.save(commit = False)
                pago.pagado_date =  timezone.now()
                pago.hecho = True
                cuenta = pago.cuenta

                monto_original = pago.monto

                if monto_original is None or monto_original <= 0:

                    messages.error(request,'El monto del pago debe ser mayor a cero.')

                    return redirect(redirect_url)

                monto_actual = monto_original
              
                if moneda_oc == 'DOLARES':
                    if cuenta.moneda.nombre == 'PESOS':
                        if (not pago.tipo_de_cambio or pago.tipo_de_cambio <= 0):

                            messages.error(request, 'Debes capturar un tipo de cambio válido.')

                            return redirect(redirect_url)

                        monto_actual = (monto_original / pago.tipo_de_cambio)

                total_bancario = (pagos_previos + monto_actual)
                
             
             
                admite_pago, oc_liquidada = (
                    evaluar_liquidacion_pago(
                        costo_oc,
                        total_bancario,
                        monto_creditos_aplicados,
                        tolerancia,
                        ajustes_administrativos=(
                            monto_ajustes_administrativos
                        )
                    )
                )
                if not admite_pago:

                    messages.error(request, f'El pago supera el límite autorizado de la OC. Monto permitido: {remanente_registro:,.4f} {moneda_oc}.')

                    return redirect(redirect_url)

                parcialidad = compra.parcial or cero

                if not regularizacion_habilitada:

                    if (parcialidad > 0 and parcialidad < remanente and monto_actual > parcialidad + tolerancia):

                        messages.error(request,'El pago supera la parcialidad autorizada.')

                        return redirect(redirect_url)

                compra.monto_pagado = total_bancario
                if abs(monto_actual - compra.parcial) <= tolerancia:
                    compra.para_pago = False
                if oc_liquidada:
                    compra.pagada = True
                    compra.para_pago = False  # NUEVA LÍNEA
                 
                pago.save()
                compra.save()
                transaction.on_commit(
                    lambda: notificar_pago_compra(
                        request,
                        compra,
                        pago,
                        productos_criticos
                    )
                )

                messages.success(request, f'Gracias por registrar tu pago, {usuario.staff.staff.first_name}')
                return redirect(redirect_url)
          
     
            else:
                form = PagoForm()
                messages.error(request,f'{usuario.staff.staff.first_name}, No se pudo subir tu documento')
        elif "cerrar_sin_pago" in request.POST:
            permitido = ((usuario.tipo.supervisor and usuario.distritos.nombre == 'MATRIZ') or usuario.tipo.superintendente)
            if not permitido:
                messages.error(request,'No tienes autorización para cerrar esta OC.')
                return redirect(redirect_url)
            
            compra.comentario_cierre = request.POST.get('comentario_cierre')
            compra.cerrar_sin_pago_completo = True
            compra.fecha_cierre = date.today()
            compra.persona_cierre = usuario 
            compra.para_pago = False  # (si aplica para cerrar la compra)
            compra.save()
            messages.success(request, f'Compra {compra.folio} cerrada sin pago completo.')
            return redirect('compras-autorizadas')  # o donde desees redirigir
        #    messages.error(request,f'{usuario.staff.staff.first_name}, No está validando')

    context= {
        'compra':compra,

        'pago':pago,
        'form':form,
        
        'monto':suma_pago,
        'suma_pago_usd': suma_pago_usd,
        'pagos_alt':pagos_alt,
        'pagos_previos': pagos_previos,
        
        'cuentas_para_select2': cuentas_para_select2,

        'remanente':remanente,
        
        # Créditos
        'creditos_disponibles': creditos_disponibles,
        'total_creditos_disponibles': total_creditos_disponibles,
        'creditos_aplicados': creditos_aplicados,
        'monto_creditos_aplicados': monto_creditos_aplicados,

        # Información financiera
        'costo_oc': costo_oc,
        'monto_liquidado': monto_liquidado,
        'obligacion_bancaria': obligacion_bancaria,
        'remanente': remanente,

        # Regularización administrativa
        'ajustes_administrativos': ajustes_administrativos,
        'monto_ajustes_administrativos': monto_ajustes_administrativos,
        'limite_registro_pago': limite_registro_pago,
        'remanente_registro': remanente_registro,
        'excedente_registrado': excedente_registrado,

        # Control del formulario
        'regularizacion_habilitada': regularizacion_habilitada,
        'puede_registrar_pago': puede_registrar_pago,
        'tiene_nc_administrativa': tiene_nc_administrativa,
        'tiene_nc_operativa': tiene_nc_operativa,

    }

    return render(request, 'tesoreria/compras_pagos.html',context)

@perfil_seleccionado_required
@tipo_usuario_requerido('tesoreria','finanzas')
@transaction.atomic
def edit_pago(request, pk):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    pago = Pago.objects.get(id=pk)
    print('pago_id',pk)
     
    compras = Compra.objects.select_for_update() if request.method == 'POST' else Compra.objects
    compra = compras.get(id=pago.oc_id)
    if request.method == 'POST':
        pago = get_object_or_404(Pago.objects.select_for_update(), id=pk, oc=compra)
    productos = ArticuloComprado.objects.filter(oc=compra.id)
    pagos = Pago.objects.filter(oc=compra.id, hecho=True) #.aggregate(Sum('monto'))
    sub = Subproyecto.objects.get(id=compra.req.orden.subproyecto.id)
    pagos_alt = Pago.objects.filter(oc=compra.id, hecho=True)
    suma_pago = 0

    for item in pagos:
        if item.oc.moneda.nombre == "DOLARES":
            if item.cuenta.moneda.nombre == "PESOS":
                monto_pago = item.monto/item.tipo_de_cambio
                suma_pago = suma_pago + monto_pago
            else:
                suma_pago = suma_pago + item.monto
        else:
            suma_pago = suma_pago + item.monto


    if compra.moneda.nombre == 'PESOS':
        cuentas = Cuenta.objects.filter(moneda__nombre = 'PESOS')
    if compra.moneda.nombre == 'DOLARES':
        cuentas = Cuenta.objects.all()

    remanente = compra.costo_oc - suma_pago
    # Verificar si es un POST para guardar los cambios
    print(pago)
    if request.method == "POST":
        form = PagoForm(request.POST, request.FILES or None, instance=pago)
        if "btn_actualizar" in request.POST:
            if form.is_valid():
                form.save()
                messages.success(request,f'Has actualizado el pago {pago.id} de manera satisfactoria')
                # Redirigir al usuario a donde quieras luego de guardar los cambios
                return redirect('compras-autorizadas')
        if "btn_eliminar" in request.POST:
            print('ya estoy aquí')
            if compra.moneda.nombre == "PESOS":
                sub.gastado = sub.gastado - pago.monto
                compra.monto_pagado = compra.monto_pagado - pago.monto
            if compra.moneda.nombre == "DOLARES":
                if pago.cuenta.moneda.nombre == "PESOS": #Si la cuenta es en pesos
                    sub.gastado = sub.gastado - pago.monto * pago.tipo_de_cambio
                    compra.monto_pagado = compra.monto_pagado - pago.monto * pago.tipo_de_cambio
                if pago.cuenta.moneda.nombre == "DOLARES":
                    tipo_de_cambio = decimal.Decimal(dof())
                    sub.gastado = sub.gastado - pago.monto * tipo_de_cambio
                    compra.monto_pagado = compra.monto_pagado - pago.monto
                
                messages.success(request,f'Has eliminado el pago {pago.id} de manera satisfactoria')
            pago.delete()
            return redirect('compras-autorizadas')
    else:
        # Si no es un POST, simplemente carga el formulario con el objeto Pago
        form = PagoForm(instance=pago)


    context= {
        'compra':compra,
        'pago':pago,
        'form':form,
        'monto':suma_pago,
        'suma_pagos': suma_pago,
        'pagos_alt':pagos_alt,
        'cuentas':cuentas,
        'remanente':remanente,
    }
    return render(request, 'tesoreria/compras_pagos.html', context)


@perfil_seleccionado_required
def edit_comprobante_pago(request, pk):
    pago = Pago.objects.get(id = pk)
    #print(pago.id)
    form = ComprobanteForm(instance = pago)

    if request.method == 'POST':
        form = ComprobanteForm(request.POST, request.FILES, instance=pago)
        if form.is_valid():
            form.save()
            return HttpResponse(status=204) #No content to render nothing and send a "signal" to javascript in order to close window
    
    context = {
        'pago':pago,
        'form':form, 
    }
    
    return render(request, 'tesoreria/edit_comprobante_pago.html',context)


@perfil_seleccionado_required
@transaction.atomic
def saldo_a_favor(request, pk):
 
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id=pk_profile)

    compra = get_object_or_404(Compra, id=pk)

    # 1. INFORMACIÓN FINANCIERA DE LA OC

    pagos = Pago.objects.filter(oc=compra, hecho=True, eliminado=False, spei_devuelto=False).exclude(tipo__nombre='ABONO').select_related('cuenta__moneda')

    suma_pago = Decimal('0.00')

    for item in pagos:
        if compra.moneda.nombre == 'DOLARES':
            if item.cuenta.moneda.nombre == 'PESOS':
                monto_pago = item.monto / item.tipo_de_cambio

            else:
                monto_pago = item.monto
        else:
            monto_pago = item.monto

        suma_pago += monto_pago

    total_oc = compra.costo_plus_adicionales
    remanente = total_oc - suma_pago

    # 2. FORMULARIO ADMINISTRATIVO

    form = AjusteProveedorAdministrativoForm()

    if request.method == 'POST':

        form = AjusteProveedorAdministrativoForm(request.POST,request.FILES)

        if form.is_valid():        
            ahora = timezone.localtime()
            tipo_nc = Tipo_Nc.objects.get(nombre__iexact='Administrativa')

            # 3. CREAR NC ADMINISTRATIVA
           
            nc = No_Conformidad.objects.create(
                almacenista=usuario,
                oc=compra,
                comentario=form.cleaned_data['motivo'][:250],
                tipo_nc=tipo_nc,
                nc_date=ahora.date(),
                nc_hora=ahora.time(),
                completo=True
            )
          
            # 4. CREAR AJUSTE ADMINISTRATIVO

            ajuste = form.save(commit=False)

            ajuste.oc = compra
            ajuste.nc = nc
            ajuste.origen = 'PAGO_EXCESO'
            ajuste.tipo = None
            ajuste.creado_por = usuario
            ajuste.esta_aprobado = None
            
            ajuste.save()

            # NOTIFICAR AL COMPRADOR

            transaction.on_commit(partial(notificar_nc_comprador, request, nc, ajuste))

            messages.success(request,f'Se ha generado correctamente la NC administrativa #{nc.id} y el ajuste #{ajuste.id}. Pendiente de autorización.')

            return HttpResponse(status=204)

   
    # 6. HISTORIAL DE AJUSTES

    ajustes = AjusteProveedor.objects.filter(oc=compra).select_related('nc','nc__tipo_nc','creado_por','aprobado_por').order_by('-creado_en')

    context = {
        'compra': compra,
        'usuario': usuario,
        'monto': suma_pago,
        'total_oc': total_oc,
        'remanente': remanente,
        'form': form,
        'ajustes': ajustes,
    }

    return render(request, 'tesoreria/saldo_a_favor.html', context)

# Create your views here.
@perfil_seleccionado_required
@tipo_usuario_requerido('tesoreria','finanzas','compras')
def matriz_pagos(request):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    almacenes_distritos = set(usuario.almacen.values_list('distrito__id', flat=True))
    if usuario.tipo.rh == True:

        vales_gasto_aprobados = ValeRosa.objects.filter(
            gasto_id=OuterRef('gasto_id'),
            esta_aprobado=True,
        )
        
        vales_viatico_aprobados = ValeRosa.objects.filter(
            viatico_id=OuterRef('viatico_id'),
            esta_aprobado=True,
        )
        
        
        facturas_oc = Facturas.objects.filter(
            oc=OuterRef('oc'),
            hecho=True
        )
        
        facturas_oc_pendientes = facturas_oc.exclude(
            autorizada = True
        )
        
        facturas_gasto = Factura.objects.filter(
            solicitud_gasto=OuterRef('gasto'),
            hecho=True
        )
        
        facturas_gasto_pendientes = facturas_gasto.exclude(
            autorizada = True
        )
        
        facturas_viatico = Viaticos_Factura.objects.filter(
            solicitud_viatico=OuterRef('viatico'),
            hecho=True
        )
        
        facturas_viatico_pendientes = facturas_viatico.exclude(
            autorizada = True
        )


        pagos = Pago.objects.filter(
            gasto__distrito__in = almacenes_distritos,
            gasto__autorizar2 = True, 
            gasto__tipo__tipo__in = ['APOYOS A EMPLEADOS', 'APOYO DE RENTA',] , 
        hecho=True
        ).select_related(
            'gasto',
            'gasto__distrito',
            'gasto__tipo',
        ).annotate(
            tiene_facturas_gasto=Exists(
                facturas_gasto,
            ),
            pendientes_gasto=Exists(
                facturas_gasto_pendientes,
            ),
            ).annotate(
                estado_facturas=Case(
                    When(
                        tiene_facturas_gasto=False,
                        then=Value('sin_facturas'),
                    ),
                    When(
                        pendientes_gasto=False,
                        then=Value('todas_autorizadas'),
                    ),
                    default=Value('pendientes'),
                    output_field=CharField(),
                ),
            ).order_by('-pagado_real')

    elif usuario.tipo.comprador:
        facturas_oc = Facturas.objects.filter(
            oc=OuterRef('oc'),
            hecho=True
        )

        facturas_oc_pendientes = facturas_oc.exclude(autorizada = True)

        pagos = (
            Pago.objects
            .filter(oc__req__orden__distrito__in=almacenes_distritos, oc__autorizado2=True, hecho=True)
            .select_related(
                'oc',
                'oc__req',
                'oc__req__orden',
                'oc__req__orden__distrito',
            )
            .annotate(
            tiene_facturas_oc=Exists(facturas_oc),
            pendientes_oc=Exists(facturas_oc_pendientes),
            )
            .annotate(
            estado_facturas=Case(
                        # OC
                When(
                oc__isnull=False,
                tiene_facturas_oc=False,
                then=Value('sin_facturas')
                ),
                When(
                oc__isnull=False,
                pendientes_oc=False,
                then=Value('todas_autorizadas')
                ),
                default=Value('pendientes'),
                output_field=CharField()
                )
            )
            .order_by('-pagado_real')
        )
    elif usuario.distritos.nombre == "MATRIZ":
        filtro_pagos = (
            Q(oc__req__orden__distrito__in=almacenes_distritos, oc__autorizado2=True) |
            Q(viatico__distrito__in=almacenes_distritos, viatico__autorizar2=True) |
            Q(gasto__distrito__in=almacenes_distritos, gasto__autorizar2=True) |
            Q(gasto__tipo__tipo='NOMINA')
        )

        vales_gasto_aprobados = ValeRosa.objects.filter(gasto_id=OuterRef('gasto_id'), esta_aprobado=True,)

        vales_viatico_aprobados = ValeRosa.objects.filter(viatico_id=OuterRef('viatico_id'), esta_aprobado=True,)

        facturas_oc = Facturas.objects.filter(oc=OuterRef('oc'), hecho=True)

        facturas_oc_pendientes = facturas_oc.exclude(autorizada = True)

        facturas_gasto = Factura.objects.filter(solicitud_gasto=OuterRef('gasto'), hecho=True)

        facturas_gasto_pendientes = facturas_gasto.exclude(autorizada = True)

        facturas_viatico = Viaticos_Factura.objects.filter(solicitud_viatico=OuterRef('viatico'), hecho=True)

        facturas_viatico_pendientes = facturas_viatico.exclude(autorizada = True)

        evidencias_oc = Evidencia.objects.filter(oc_id=OuterRef('oc_id'), hecho=True)

        evidencias_gasto = Evidencia.objects.filter(gasto_id=OuterRef('gasto_id'), hecho=True)

        evidencias_viatico = Evidencia.objects.filter(viatico_id=OuterRef('viatico_id'),hecho=True)
                
        pagos = (Pago.objects
            .filter(filtro_pagos, hecho=True)
            .select_related(
                'oc',
                'oc__req',
                'oc__req__orden',
                'oc__req__orden__distrito',
                'viatico',
                'viatico__distrito',
                'gasto',
                'gasto__distrito',
                'gasto__tipo',
            )
             .annotate(
            tiene_facturas_oc=Exists(facturas_oc),
            pendientes_oc=Exists(facturas_oc_pendientes),

            tiene_facturas_gasto=Exists(facturas_gasto),
            pendientes_gasto=Exists(facturas_gasto_pendientes),

            tiene_facturas_viatico=Exists(facturas_viatico),
            pendientes_viatico=Exists(facturas_viatico_pendientes),

              # Vales aprobados, independientemente de su color
            tiene_vale_gasto_aprobado=Exists(
                vales_gasto_aprobados
            ),
            tiene_vale_viatico_aprobado=Exists(
                vales_viatico_aprobados
            ),
            tiene_evidencia_oc=Exists(evidencias_oc),
            tiene_evidencia_gasto=Exists(evidencias_gasto),
            tiene_evidencia_viatico=Exists(evidencias_viatico)
        )
        .annotate(
            estado_facturas=Case(
                # OC
                When(
                    oc__isnull=False,
                    tiene_facturas_oc=False,
                    then=Value('sin_facturas')
                ),
                When(
                    oc__isnull=False,
                    pendientes_oc=False,
                    then=Value('todas_autorizadas')
                ),

                # Gasto
                When(
                    gasto__isnull=False,
                    tiene_facturas_gasto=False,
                    then=Value('sin_facturas')
                ),
                When(
                    gasto__isnull=False,
                    pendientes_gasto=False,
                    then=Value('todas_autorizadas')
                ),

                # Viático
                When(
                    viatico__isnull=False,
                    tiene_facturas_viatico=False,
                    then=Value('sin_facturas')
                ),
                When(
                    viatico__isnull=False,
                    pendientes_viatico=False,
                    then=Value('todas_autorizadas')
                ),

                default=Value('pendientes'),
                output_field=CharField()
            ),
            tiene_documentos_para_envio=Case(
                When(
                    oc__isnull=False,
                    tiene_evidencia_oc=True,
                    then=Value(True),
                ),
                When(
                    Q(gasto__isnull=False) &
                    (Q(tiene_evidencia_gasto=True) | Q(tiene_vale_gasto_aprobado=True)),
                    then=Value(True),
                ),
                When(
                    Q(viatico__isnull=False) &
                    (Q(tiene_vale_viatico_aprobado=True) | Q(tiene_evidencia_viatico=True)),
                    then=Value(True),
                ),
                default=Value(False),
                output_field=BooleanField(),
            ),

        )
            .order_by('-pagado_real')
        )

        #for p in pagos[:20]:
        #    print(
        #        p.id,
        #        p.gasto_id,
        #        p.tiene_facturas_gasto,
        #        p.pendientes_gasto,
        #        p.estado_facturas
        #    )
            
    else:    
        filtro_pagos = (
            Q(oc__req__orden__distrito__in=almacenes_distritos, oc__autorizado2=True) |
            Q(viatico__distrito__in=almacenes_distritos, viatico__autorizar2=True) |
            Q(gasto__distrito__in=almacenes_distritos, gasto__autorizar2=True)
        )

        vales_gasto_aprobados = ValeRosa.objects.filter(gasto_id=OuterRef('gasto_id'), esta_aprobado=True,)
        
        vales_viatico_aprobados = ValeRosa.objects.filter(viatico_id=OuterRef('viatico_id'), esta_aprobado=True,)

        facturas_oc = Facturas.objects.filter(oc=OuterRef('oc'), hecho=True)

        facturas_oc_pendientes = facturas_oc.exclude(autorizada=True)

        facturas_gasto = Factura.objects.filter(solicitud_gasto=OuterRef('gasto'), hecho=True)

        facturas_gasto_pendientes = facturas_gasto.exclude(autorizada=True)

        facturas_viatico = Viaticos_Factura.objects.filter(solicitud_viatico=OuterRef('viatico'), hecho=True)

        facturas_viatico_pendientes = facturas_viatico.exclude(autorizada=True)

        evidencias_oc = Evidencia.objects.filter(oc_id=OuterRef('oc_id'), hecho=True)
        
        evidencias_gasto = Evidencia.objects.filter(gasto_id=OuterRef('gasto_id'), hecho=True)
        
        evidencias_viatico = Evidencia.objects.filter(viatico_id=OuterRef('viatico_id'),hecho=True)

        pagos = (
            Pago.objects
            .filter(filtro_pagos, hecho=True)
            .exclude(gasto__tipo__tipo__in=["NOMINA","PTU"])
            .select_related(
                'oc',
                'oc__req',
                'oc__req__orden',
                'oc__req__orden__distrito',
                'viatico',
                'viatico__distrito',
                'gasto',
                'gasto__distrito',
                'gasto__tipo',
            )
            .annotate(
            tiene_facturas_oc=Exists(facturas_oc),
            pendientes_oc=Exists(facturas_oc_pendientes),

            tiene_facturas_gasto=Exists(facturas_gasto),
            pendientes_gasto=Exists(facturas_gasto_pendientes),

            tiene_facturas_viatico=Exists(facturas_viatico),
            pendientes_viatico=Exists(facturas_viatico_pendientes),
            tiene_vale_gasto_aprobado=Exists(vales_gasto_aprobados),
            tiene_vale_viatico_aprobado=Exists(vales_viatico_aprobados),
            tiene_evidencia_oc=Exists(evidencias_oc),
            tiene_evidencia_gasto=Exists(evidencias_gasto),
            tiene_evidencia_viatico=Exists(evidencias_viatico)
        )
        .annotate(
            estado_facturas=Case(
                # OC
                When(
                    oc__isnull=False,
                    tiene_facturas_oc=False,
                    then=Value('sin_facturas')
                ),
                When(
                    oc__isnull=False,
                    pendientes_oc=False,
                    then=Value('todas_autorizadas')
                ),

                # Gasto
                When(
                    gasto__isnull=False,
                    tiene_facturas_gasto=False,
                    then=Value('sin_facturas')
                ),
                When(
                    gasto__isnull=False,
                    pendientes_gasto=False,
                    then=Value('todas_autorizadas')
                ),

                # Viático
                When(
                    viatico__isnull=False,
                    tiene_facturas_viatico=False,
                    then=Value('sin_facturas')
                ),
                When(
                    viatico__isnull=False,
                    pendientes_viatico=False,
                    then=Value('todas_autorizadas')
                ),

                default=Value('pendientes'),
                output_field=CharField()
            ),
            tiene_documentos_para_envio=Case(
                When(
                    oc__isnull=False,
                    tiene_evidencia_oc=True,
                    then=Value(True),
                ),
                When(
                    Q(gasto__isnull=False) &
                    (Q(tiene_evidencia_gasto=True) | Q(tiene_vale_gasto_aprobado=True)),
                    then=Value(True),
                ),
                When(
                    Q(viatico__isnull=False) &
                    (Q(tiene_vale_viatico_aprobado=True) | Q(tiene_evidencia_viatico=True)),
                    then=Value(True),
                ),
                default=Value(False),
                output_field=BooleanField(),
            ),
        )
            .order_by('-pagado_real')
        )

    pagos = pagos.filter(eliminado=False)
    
    myfilter = Matriz_Pago_Filter(request.GET, queryset=pagos, tesorero = usuario)
    
    pagos = myfilter.qs
    

    
    #Los distritos se definen de forma "dinámica" de acuerdo a los almacenes que tiene el usuario en el perfil
    distritos = Distrito.objects.filter(id__in=almacenes_distritos).exclude(nombre__in = ["Yerod","BRASIL"])
    tesoreros = Profile.objects.filter(tipo__nombre__in = ["Tesoreria","Tesoreria_Documentos" ], st_activo = True, distritos__in = almacenes_distritos)
    #Set up pagination
    p = Paginator(pagos, 50)
    page = request.GET.get('page')
    pagos_list = p.get_page(page)
    for pago in pagos_list:
        if pago.gasto:
            articulos_gasto = Articulo_Gasto.objects.filter(gasto=pago.gasto)

            proyectos = set()
            subproyectos = set()

            for articulo in articulos_gasto:
                if articulo.proyecto:
                    proyectos.add(str(articulo.proyecto.nombre))
                if articulo.subproyecto:
                    subproyectos.add(str(articulo.subproyecto.nombre))
            pago.proyectos = ', '.join(proyectos)
            pago.subproyectos = ', '.join(subproyectos)
        
            #print('pago.proyectos:', pago.proyectos)

    if request.method == 'POST': 
        print('request POST',request.POST)
        if 'btnReporte' in request.POST:
            pagos_excel = pagos.select_related(
                #Cuenta bancaria
                'cuenta',
                'cuenta__moneda',
                'tipo',
                #Orden de compra
                'oc__req__orden__distrito',
                'oc__req__orden__proyecto',
                'oc__req__orden__subproyecto',
                'oc__req__orden__staff__staff__staff',
                'oc__proveedor',
                'oc__moneda',
                'oc__oc_autorizada_por2__staff__staff',
                'oc__creada_por__staff__staff',
                   # Gasto
                'gasto__distrito',
                'gasto__tipo',
                'gasto__staff__staff__staff',
                'gasto__colaborador__staff__staff',
                'gasto__superintendente__staff__staff',
                'gasto__autorizado_por2__staff__staff',

                # Viático
                'viatico__distrito',
                'viatico__proyecto',
                'viatico__subproyecto',
                'viatico__staff__staff__staff',
                'viatico__colaborador__staff__staff',
                'viatico__gerente__staff__staff',
            )

            # =====================================================
            # CONTABILIZAR DEVOLUCIONES CON AFECTACIÓN COMERCIAL
            # =====================================================

            inicio_historicos = time.perf_counter()
            cero = Decimal('0')
            centavos = Decimal('0.01')

            # Recuperar los campos comerciales definidos en compras/utils.py
            campos_afectacion = tuple(Compra._meta.get_field(campo).attname for campo in CAMPOS_COMERCIALES_OC)

            # Identificar las OC incluidas en el reporte de pagos
            ids_oc = (pagos.filter(oc_id__isnull=False).order_by().values_list('oc_id', flat=True).distinct())

            # Identificar las OC que históricamente fueron devueltas
            ids_devueltas = (Compra.history.filter(id__in=ids_oc, regresar_oc=True,).order_by().values_list('id', flat=True).distinct())

            # Recuperar masivamente los registros históricos
            historicos = (Compra.history.filter(id__in=ids_devueltas).exclude(history_type='-').order_by('id', 'history_date', 'history_id')
                .values(
                    'id',
                    'regresar_oc',
                    'complete',
                    *campos_afectacion,
                )
            )

            devoluciones_oc = {}

            oc_actual = None
            anterior = None
            devolucion = None

            for historico in historicos.iterator(chunk_size=2000):

                compra_id = historico['id']

                # Reiniciar variables al cambiar de OC
                if compra_id != oc_actual:

                    oc_actual = compra_id
                    anterior = None
                    devolucion = None

                    devoluciones_oc[compra_id] = 0

                # Detectar devolución
                if historico['regresar_oc'] and (
                    anterior is None
                    or not anterior['regresar_oc']
                ):

                    devolucion = historico

                # Detectar finalización de la corrección
                elif (
                    devolucion is not None
                    and not historico['regresar_oc']
                    and historico['complete']
                ):

                    # Importe anterior a la corrección
                    total_anterior = (
                        (devolucion['costo_oc'] or cero)
                        + (devolucion['impuestos'] or cero)
                        - (devolucion['retencion'] or cero)
                        + (devolucion['costo_fletes'] or cero)
                    )

                    # Importe posterior a la corrección
                    total_nuevo = (
                        (historico['costo_oc'] or cero)
                        + (historico['impuestos'] or cero)
                        - (historico['retencion'] or cero)
                        + (historico['costo_fletes'] or cero)
                    )

                    misma_moneda = (
                        historico['moneda_id'] == devolucion['moneda_id']
                        and historico['moneda_id'] is not None
                    )

                    if misma_moneda:

                        diferencia = (total_nuevo - total_anterior).quantize(
                            centavos,
                            rounding=ROUND_HALF_UP,
                        )

                        # Contabilizar únicamente afectaciones económicas
                        if diferencia != cero:

                            devoluciones_oc[compra_id] += 1

                    devolucion = None

                anterior = historico
                            
           
            return convert_excel_matriz_pagos_xlsxwriter(pagos_excel, devoluciones_oc=devoluciones_oc,)
        
        elif 'btnReporteXML' in request.POST:
            fecha_inicio_raw = (request.POST.get('fecha_inicio') or request.GET.get('start_date') or '').strip()
            fecha_fin_raw = (request.POST.get('fecha_fin') or request.GET.get('end_date') or '').strip()

            try:
                fecha_inicio = parse_date(fecha_inicio_raw) if fecha_inicio_raw else None
                fecha_fin = parse_date(fecha_fin_raw) if fecha_fin_raw else None
            except ValueError:
                messages.error(request, 'Revisa las fechas del reporte XML.')
                return redirect('matriz-pagos')

            if not (fecha_inicio and fecha_fin):
                messages.warning(
                    request,
                    'Para generar el reporte XML primero debes ingresar un rango de fechas (Desde y Hasta). '
                    'NOTA IMPORTANTE: Si el rango de fechas es demasiado amplio, el sistema puede no completar '
                    'el reporte, por lo cual se recomienda como máximo un mes.'
                )
                return redirect(request.get_full_path())

            if fecha_inicio > fecha_fin:
                messages.error(request, 'La fecha inicial debe ser anterior o igual a la final.')
                return redirect('matriz-pagos')

            folio = (request.POST.get('folio') or request.GET.get('folio') or '').strip()
            if folio and (not folio.isdecimal() or len(folio) > 10 or int(folio) > 2147483647):
                messages.error(request, 'Ingresa un folio numérico o deja el campo vacío.')
                return redirect('matriz-pagos')
            pagos_reporte = pagos

            tesorero_id = request.POST.get('tesorero')
            if tesorero_id:
                pagos_reporte = pagos_reporte.filter(tesorero_id=tesorero_id)

            distrito_id = request.POST.get('distrito')
            es_matriz = usuario.distritos.nombre == 'MATRIZ' and not usuario.tipo.documentos
            if es_matriz and distrito_id:
                pagos_reporte = pagos_reporte.filter(
                    Q(gasto__distrito_id=distrito_id) |
                    Q(oc__req__orden__distrito_id=distrito_id) |
                    Q(viatico__distrito_id=distrito_id)
                )

            if folio:
                pagos_reporte = pagos_reporte.filter(
                    Q(gasto__folio=folio) |
                    Q(oc__folio=folio) |
                    Q(viatico__folio=folio)
                )

            if request.POST.get('fecha_inicio') or request.POST.get('fecha_fin'):
                real = Q()
                registro = Q()
                if fecha_inicio:
                    real &= Q(pagado_real__gte=fecha_inicio)
                    registro &= Q(pagado_date__date__gte=fecha_inicio)
                if fecha_fin:
                    real &= Q(pagado_real__lte=fecha_fin)
                    registro &= Q(pagado_date__date__lte=fecha_fin)
                pagos_reporte = pagos_reporte.filter(real | registro)

            pagos_xml = pagos_reporte.select_related(
                'cuenta',
                'cuenta__moneda',
                'tipo',
                'oc__req__orden__distrito',
                'oc__req__orden__proyecto',
                'oc__req__orden__subproyecto',
                'oc__req__orden__staff__staff__staff',
                'oc__proveedor',
                'oc__moneda',
                'oc__oc_autorizada_por2__staff__staff',
                'oc__creada_por__staff__staff',
                'gasto__distrito',
                'gasto__tipo',
                'gasto__staff__staff__staff',
                'gasto__colaborador__staff__staff',
                'gasto__superintendente__staff__staff',
                'gasto__autorizado_por2__staff__staff',
                'viatico__distrito',
                'viatico__proyecto',
                'viatico__subproyecto',
                'viatico__staff__staff__staff',
                'viatico__colaborador__staff__staff',
                'viatico__gerente__staff__staff',
            )

            datos_xml_lista = []
            stats_xml = {
                "pagos": 0,
                "ok": 0,
                "sin_archivo": 0,
                "faltante_disco": 0,
                "error_parseo": 0,
                "ejemplo_faltante": "",
            }

            def _registrar_xml(pago, factura, file_field, folio_doc, fecha, distrito, beneficiario):
                if not file_field or not getattr(file_field, "name", ""):
                    stats_xml["sin_archivo"] += 1
                    print(f"  [XML][SIN ARCHIVO] Pago {pago.id} / Factura {factura.id}: sin XML registrado")
                    return

                path_xml = file_field.path
                if not os.path.exists(path_xml):
                    stats_xml["faltante_disco"] += 1
                    if not stats_xml["ejemplo_faltante"]:
                        stats_xml["ejemplo_faltante"] = path_xml
                    print(f"  [XML][FALTANTE]    Pago {pago.id} / Factura {factura.id}: no existe -> {path_xml}")
                    return

                try:
                    dato = extraer_datos_xml_carpetas(
                        path_xml, folio_doc, fecha, distrito, beneficiario, "NA", factura
                    )
                    datos_xml_lista.append(dato)
                    stats_xml["ok"] += 1
                    print(f"  [XML][OK]          Pago {pago.id} / Factura {factura.id} -> {folio_doc}")
                except Exception as e:
                    stats_xml["error_parseo"] += 1
                    print(f"  [XML][ERROR]       Pago {pago.id} / Factura {factura.id}: {e}")

            print("\n" + "=" * 72)
            print("REPORTE XML - DIAGNÓSTICO")
            print("=" * 72)

            for pago in pagos_xml:
                stats_xml["pagos"] += 1

                if pago.gasto:
                    gasto = pago.gasto
                    for factura in gasto.facturas.all():
                        sg = factura.solicitud_gasto
                        if sg:
                            if sg.colaborador and getattr(sg.colaborador, "staff", None):
                                beneficiario = (
                                    f"{sg.colaborador.staff.staff.first_name} "
                                    f"{sg.colaborador.staff.staff.last_name}"
                                )
                            elif getattr(sg, "staff", None):
                                beneficiario = (
                                    f"{sg.staff.staff.staff.first_name} "
                                    f"{sg.staff.staff.staff.last_name}"
                                )
                            else:
                                beneficiario = "No disponible"
                        else:
                            beneficiario = "No disponible"

                        fecha_subida = (
                            factura.fecha_subida.astimezone(tz=None).replace(tzinfo=None)
                            if factura.fecha_subida else "No disponible"
                        )
                        _registrar_xml(
                            pago, factura, factura.archivo_xml,
                            f"G{gasto.folio}", fecha_subida,
                            gasto.distrito.nombre, beneficiario,
                        )

                elif pago.oc:
                    oc = pago.oc
                    for factura in oc.facturas.all():
                        _registrar_xml(
                            pago, factura, factura.factura_xml,
                            f"OC{oc.folio}", factura.fecha_subido,
                            oc.req.orden.distrito.nombre, "NA",
                        )

                elif pago.viatico:
                    viatico = pago.viatico
                    for factura in viatico.facturas.all():
                        sv = factura.solicitud_viatico
                        if sv:
                            if sv.colaborador and getattr(sv.colaborador, "staff", None):
                                beneficiario = (
                                    f"{sv.colaborador.staff.staff.first_name} "
                                    f"{sv.colaborador.staff.staff.last_name}"
                                )
                            elif getattr(sv, "staff", None):
                                beneficiario = (
                                    f"{sv.staff.staff.staff.first_name} "
                                    f"{sv.staff.staff.staff.last_name}"
                                )
                            else:
                                beneficiario = "No disponible"
                        else:
                            beneficiario = "No disponible"

                        fecha_subida = (
                            factura.fecha_subido.astimezone(tz=None).replace(tzinfo=None)
                            if factura.fecha_subido else "No disponible"
                        )
                        _registrar_xml(
                            pago, factura, factura.factura_xml,
                            f"V{viatico.folio}", fecha_subida,
                            viatico.distrito.nombre, beneficiario,
                        )

            for dato in datos_xml_lista:
                try:
                    rfc_emisor = dato.get('RFC Emisor', '')
                    rfc_receptor = dato.get('RFC Receptor', '')
                    total_sat = dato.get('Total SAT', 0)
                    uuid = dato.get('Folio Fiscal (UUID)', '')

                    if rfc_emisor and rfc_receptor and uuid:
                        dato['EstadoSAT'] = consultar_estatus_sat(
                            rfc_emisor=rfc_emisor,
                            rfc_receptor=rfc_receptor,
                            total=total_sat,
                            uuid=uuid,
                        )
                        dato['Fecha Validación SAT'] = (
                            timezone.localtime(timezone.now()).replace(tzinfo=None)
                        )
                    else:
                        dato['EstadoSAT'] = 'No fue posible validar: faltan datos del CFDI'
                        dato['Fecha Validación SAT'] = ''
                except Exception as e:
                    print(f"  [SAT][ERROR] {e}")
                    dato['EstadoSAT'] = 'Error al consultar SAT'
                    dato['Fecha Validación SAT'] = ''

            print("-" * 72)
            print("RESUMEN REPORTE XML")
            print(f"  Pagos procesados : {stats_xml['pagos']}")
            print(f"  XML extraídos OK : {stats_xml['ok']}")
            print(f"  XML faltantes    : {stats_xml['faltante_disco']}")
            print(f"  XML sin registrar: {stats_xml['sin_archivo']}")
            print(f"  XML con error    : {stats_xml['error_parseo']}")
            if stats_xml["ejemplo_faltante"]:
                print(f"  Ejemplo ruta faltante: {stats_xml['ejemplo_faltante']}")
            print("=" * 72)

            if not datos_xml_lista:
                return redirect(request.get_full_path())

            try:
                output = generar_excel_xmls(datos_xml_lista)
            except Exception as e:
                print(f"[REPORTE XML][ERROR] al generar Excel: {e}")
                return redirect(request.get_full_path())

            response = HttpResponse(
                output.getvalue(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = 'attachment; filename=reporte_facturas.xlsx'
            response.set_cookie('descarga_iniciada', 'true', max_age=20)
            return response

        elif 'btnDescargarFacturas' in request.POST:
            fecha_inicio_raw = (request.POST.get('fecha_inicio') or request.GET.get('start_date') or '').strip()
            fecha_fin_raw = (request.POST.get('fecha_fin') or request.GET.get('end_date') or '').strip()
            folio = (request.POST.get('folio') or request.GET.get('folio') or '').strip()

            try:
                fecha_inicio = parse_date(fecha_inicio_raw) if fecha_inicio_raw else None
                fecha_fin = parse_date(fecha_fin_raw) if fecha_fin_raw else None
            except ValueError:
                messages.error(request, 'Revisa las fechas para la descarga de facturas.')
                return redirect('matriz-pagos')

            tiene_rango_fechas = bool(fecha_inicio and fecha_fin)
            tiene_folio = bool(folio)

            if not (tiene_rango_fechas or tiene_folio):
                messages.warning(
                    request,
                    'Para descargar las facturas primero debes ingresar un rango de fechas (Desde y Hasta) y/o un Folio. '
                    'NOTA IMPORTANTE: Si el rango de fechas es demasiado amplio, el sistema puede no completar '
                    'la descarga, por lo cual se recomienda como máximo un mes.'
                )
                return redirect(request.get_full_path())

            if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
                messages.error(request, 'La fecha inicial debe ser anterior o igual a la final.')
                return redirect('matriz-pagos')

            if folio and (not folio.isdecimal() or len(folio) > 10 or int(folio) > 2147483647):
                messages.error(request, 'Ingresa un folio numérico o deja el campo vacío.')
                return redirect('matriz-pagos')

            pagos_descarga = pagos

            tesorero_id = request.POST.get('tesorero')
            if tesorero_id:
                pagos_descarga = pagos_descarga.filter(tesorero_id=tesorero_id)

            distrito_id = request.POST.get('distrito')
            es_matriz = usuario.distritos.nombre == 'MATRIZ' and not usuario.tipo.documentos
            if es_matriz and distrito_id:
                pagos_descarga = pagos_descarga.filter(
                    Q(gasto__distrito_id=distrito_id) |
                    Q(oc__req__orden__distrito_id=distrito_id) |
                    Q(viatico__distrito_id=distrito_id)
                )

            tipo_documento = request.POST.get('tipo_documento')
            if tipo_documento == "gastos":
                pagos_descarga = pagos_descarga.filter(gasto__isnull=False)
            elif tipo_documento == "compras":
                pagos_descarga = pagos_descarga.filter(oc__isnull=False)
            elif tipo_documento == "viaticos":
                pagos_descarga = pagos_descarga.filter(viatico__isnull=False)

            if folio:
                pagos_descarga = pagos_descarga.filter(
                    Q(gasto__folio=folio) |
                    Q(oc__folio=folio) |
                    Q(viatico__folio=folio)
                )

            cuenta_id = request.POST.get('cuenta_bancaria')
            if cuenta_id:
                pagos_descarga = pagos_descarga.filter(cuenta_id=cuenta_id)

            if request.POST.get('fecha_inicio') or request.POST.get('fecha_fin'):
                real = Q()
                registro = Q()
                if fecha_inicio:
                    real &= Q(pagado_real__gte=fecha_inicio)
                    registro &= Q(pagado_date__date__gte=fecha_inicio)
                if fecha_fin:
                    real &= Q(pagado_real__lte=fecha_fin)
                    registro &= Q(pagado_date__date__lte=fecha_fin)
                pagos_descarga = pagos_descarga.filter(real | registro)

            return descargar_documentos_pagos(pagos_descarga)
        
        elif 'validacion' in request.POST:
            pago_ids = request.POST.getlist('pago_ids')
            print("Pagos seleccionados para imprimir:", pago_ids)  
            pagos = Pago.objects.filter(id__in=pago_ids)
            facturas_validadas = 0  # Inicializar contador

           
            for pago in pagos:
                facturas = []
                if pago.gasto:
                    facturas = pago.gasto.facturas.filter(hecho=True)
                    
                elif pago.oc:
                    facturas = pago.oc.facturas.filter(hecho=True)
                   
                elif pago.viatico:
                    
                    facturas = pago.viatico.facturas.filter(hecho=True)
                    #print(facturas)

                for factura in facturas:
                    if not factura.autorizada:
                        factura.autorizada = True
                        factura.autorizada_el = timezone.now()  # Opcional
                        factura.save()
                        facturas_validadas += 1

            if facturas_validadas > 0:
                messages.success(request, f'{len(pago_ids)} pagos validados correctamente.')
            elif not pago_ids:
                messages.warning(request,'No seleccionaste ningún pago para validación.')
            else:
                messages.warning(request,'No se validó ninguna factura. Los pagos seleccionados no tienen facturas pendientes de validación.')
                
            return redirect('matriz-pagos') 
        elif 'btnImprimir' in request.POST:
            pago_ids = request.POST.getlist('imprimir_ids')
            pagos = Pago.objects.filter(id__in=pago_ids)

            if not pagos.exists():
                return HttpResponse(
                    "No se seleccionaron pagos válidos.",
                    content_type="text/plain"
                )

            merger = PdfMerger()

            for pago in pagos:
                complementos_agregados = set()

                if (
                    pago.comprobante_pago
                    and os.path.exists(pago.comprobante_pago.path)
                ):
                    merger.append(
                        pago.comprobante_pago.path,
                        import_outline=False
                    )

                if pago.gasto:
                    buffer = render_pdf_gasto(pago.gasto.id)
                    facturas = pago.gasto.facturas.filter(hecho=True)

                elif pago.oc:
                    buffer = generar_pdf_nueva(pago.oc)
                    facturas = pago.oc.facturas.filter(hecho=True)

                elif pago.viatico:
                    buffer = generar_pdf_viatico(pago.viatico.id)
                    facturas = pago.viatico.facturas.filter(hecho=True)

                else:
                    buffer = None
                    facturas = []

                if buffer:
                    with tempfile.NamedTemporaryFile(
                        delete=False,
                        suffix=".pdf"
                    ) as temp_caratula:
                        temp_caratula.write(buffer.read())
                        temp_caratula.flush()
                        caratula_path = temp_caratula.name

                    merger.append(
                        caratula_path,
                        import_outline=False
                    )

                for factura in facturas:
                    factura_path = None

                    if pago.gasto and factura.archivo_pdf:
                        factura_path = factura.archivo_pdf.path

                    elif (pago.oc or pago.viatico) and factura.factura_pdf:
                        factura_path = factura.factura_pdf.path

                    if factura_path:
                        extension = os.path.splitext(factura_path)[1].lower()

                        if (
                            extension == ".pdf"
                            and os.path.exists(factura_path)
                        ):
                            merger.append(
                                factura_path,
                                import_outline=False
                            )
                        else:
                            print(
                                f"Factura omitida: {factura.id} -> "
                                f"{factura_path}"
                            )

                    if pago.oc:
                        complementos = (
                            factura.complementos
                            .filter(hecho=True)
                            .exclude(complemento_pdf__isnull=True)
                            .exclude(complemento_pdf="")
                            .order_by("fecha_subido", "id")
                        )
                    else:
                        complementos = []

                    for complemento in complementos:
                        if complemento.id in complementos_agregados:
                            continue

                        complemento_path = complemento.complemento_pdf.path
                        extension = os.path.splitext(complemento_path)[1].lower()

                        if (
                            extension != ".pdf"
                            or not os.path.exists(complemento_path)
                        ):
                            continue

                        merger.append(
                            complemento_path,
                            import_outline=False
                        )

                        complementos_agregados.add(complemento.id)

            with tempfile.NamedTemporaryFile(
                delete=False,
                suffix=".pdf"
            ) as temp_final:
                merger.write(temp_final.name)
                temp_file_path = temp_final.name

            merger.close()

            request.session["temp_pdf_path"] = temp_file_path
            return redirect("mostrar-pdf")

           
        elif 'enviar_a_control' in request.POST:
            ids = request.POST.getlist('compra_ids')
            if ids:
                pagos = Pago.objects.filter(id__in=ids)
                for pago in pagos:
                    pago.control_documentos = True
                    pago.fecha_control_documentos = datetime.today()
                    pago.save()

            return redirect('matriz-pagos')  
            
           
        
       
        
    context= {
        'pagos_list':pagos_list,
        'pagos':pagos,
        'myfilter':myfilter,
        'tesoreros':tesoreros,
        'distritos':distritos,
        'usuario':usuario,
        }

    return render(request, 'tesoreria/matriz_pagos.html',context)


@perfil_seleccionado_required
def control_documentos(request):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    almacenes_distritos = set(usuario.almacen.values_list('distrito__id', flat=True))
    exhibits = Exhibit.objects.all().order_by('-created_at')  # o algún filtro útil
    if usuario.distritos.nombre == "MATRIZ":
        filtro_pagos = (
            Q(oc__req__orden__distrito__in=almacenes_distritos, oc__autorizado2=True) |
            Q(viatico__distrito__in=almacenes_distritos, viatico__autorizar2=True) |
            Q(gasto__distrito__in=almacenes_distritos, gasto__autorizar2=True) |
            Q(gasto__tipo__tipo='NOMINA')
        )
    
        vales_gasto_aprobados = ValeRosa.objects.filter(
            gasto_id=OuterRef('gasto_id'),
            esta_aprobado=True,
        )
    
        vales_viatico_aprobados = ValeRosa.objects.filter(
            viatico_id=OuterRef('viatico_id'),
            esta_aprobado=True,
        )
    
    
        facturas_oc = Facturas.objects.filter(
            oc=OuterRef('oc'),
            hecho=True
        )
    
        facturas_oc_pendientes = facturas_oc.exclude(
            autorizada = True
        )
    
        facturas_gasto = Factura.objects.filter(
            solicitud_gasto=OuterRef('gasto'),
            hecho=True
        )
    
        facturas_gasto_pendientes = facturas_gasto.exclude(
            autorizada = True
        )
    
           
    
        facturas_viatico = Viaticos_Factura.objects.filter(
            solicitud_viatico=OuterRef('viatico'),
            hecho=True
        )
    
        facturas_viatico_pendientes = facturas_viatico.exclude(
            autorizada = True
        )
            
        pagos = (Pago.objects
            .filter(filtro_pagos, hecho=True, control_documentos = True)
            .select_related(
                'oc',
                'oc__req',
                'oc__req__orden',
                'oc__req__orden__distrito',
                'viatico',
                'viatico__distrito',
                'gasto',
                'gasto__distrito',
                'gasto__tipo',
            )
            .annotate(
            tiene_facturas_oc=Exists(facturas_oc),
            pendientes_oc=Exists(facturas_oc_pendientes),
    
            tiene_facturas_gasto=Exists(facturas_gasto),
            pendientes_gasto=Exists(facturas_gasto_pendientes),
    
            tiene_facturas_viatico=Exists(facturas_viatico),
            pendientes_viatico=Exists(facturas_viatico_pendientes),
    
            # Vales aprobados, independientemente de su color
            tiene_vale_gasto_aprobado=Exists(
                vales_gasto_aprobados
            ),
            tiene_vale_viatico_aprobado=Exists(
                vales_viatico_aprobados
            ),
            )
            .annotate(
            estado_facturas=Case(
                # OC
                When(
                    oc__isnull=False,
                    tiene_facturas_oc=False,
                    then=Value('sin_facturas')
                ),
                When(
                    oc__isnull=False,
                    pendientes_oc=False,
                    then=Value('todas_autorizadas')
                ),
    
                # Gasto
                When(
                    gasto__isnull=False,
                    tiene_facturas_gasto=False,
                    then=Value('sin_facturas')
                ),
                When(
                    gasto__isnull=False,
                    pendientes_gasto=False,
                    then=Value('todas_autorizadas')
                ),
    
                # Viático
                When(
                    viatico__isnull=False,
                    tiene_facturas_viatico=False,
                    then=Value('sin_facturas')
                ),
                When(
                    viatico__isnull=False,
                    pendientes_viatico=False,
                    then=Value('todas_autorizadas')
                ),
    
                default=Value('pendientes'),
                output_field=CharField()
            ),
            tiene_documentos_para_envio=Case(
                When(
                    gasto__isnull=False,
                    tiene_vale_gasto_aprobado=True,
                    then=Value(True),
                ),
                When(
                    viatico__isnull=False,
                    tiene_vale_viatico_aprobado=True,
                    then=Value(True),
                ),
                default=Value(False),
                output_field=BooleanField(),
            ),
    
            )
                .order_by('-pagado_real')
            )
        print('que mierda',pagos)
                
    else:    
        filtro_pagos = (
            Q(oc__req__orden__distrito__in=almacenes_distritos, oc__autorizado2=True) |
            Q(viatico__distrito__in=almacenes_distritos, viatico__autorizar2=True) |
            Q(gasto__distrito__in=almacenes_distritos, gasto__autorizar2=True) 
        )
    
        facturas_oc = Facturas.objects.filter(
            oc=OuterRef('oc'),
            hecho=True
        )
    
        facturas_oc_pendientes = facturas_oc.exclude(
            autorizada=True
        )
    
        facturas_gasto = Factura.objects.filter(
            solicitud_gasto=OuterRef('gasto'),
            hecho=True
        )
    
        facturas_gasto_pendientes = facturas_gasto.exclude(
            autorizada=True
        )
     
    
        facturas_viatico = Viaticos_Factura.objects.filter(
            solicitud_viatico=OuterRef('viatico'),
            hecho=True
        )
    
        facturas_viatico_pendientes = facturas_viatico.exclude(
            autorizada=True
        )
    
        pagos = (
            Pago.objects
            .filter(filtro_pagos, hecho=True, control_documentos = True)
            .exclude(gasto__tipo__tipo__in=["NOMINA","PTU"])
            .select_related(
                'oc',
                'oc__req',
                'oc__req__orden',
                'oc__req__orden__distrito',
                'viatico',
                'viatico__distrito',
                'gasto',
                'gasto__distrito',
                'gasto__tipo',
            )
            .annotate(
                tiene_facturas_oc=Exists(facturas_oc),
                pendientes_oc=Exists(facturas_oc_pendientes),
    
                tiene_facturas_gasto=Exists(facturas_gasto),
                pendientes_gasto=Exists(facturas_gasto_pendientes),
    
                tiene_facturas_viatico=Exists(facturas_viatico),
                pendientes_viatico=Exists(facturas_viatico_pendientes),
            )
            .annotate(
                estado_facturas=Case(
                    # OC
                    When(
                        oc__isnull=False,
                        tiene_facturas_oc=False,
                        then=Value('sin_facturas')
                    ),
                    When(
                        oc__isnull=False,
                        pendientes_oc=False,
                        then=Value('todas_autorizadas')
                    ),
    
                    # Gasto
                    When(
                        gasto__isnull=False,
                        tiene_facturas_gasto=False,
                        then=Value('sin_facturas')
                    ),
                    When(
                        gasto__isnull=False,
                        pendientes_gasto=False,
                        then=Value('todas_autorizadas')
                    ),
    
                    # Viático
                    When(
                        viatico__isnull=False,
                        tiene_facturas_viatico=False,
                        then=Value('sin_facturas')
                    ),
                    When(
                        viatico__isnull=False,
                        pendientes_viatico=False,
                        then=Value('todas_autorizadas')
                    ),
    
                    default=Value('pendientes'),
                    output_field=CharField()
                )
            )
                .order_by('-pagado_real')
            )


    pagos = pagos.filter(eliminado=False)
    myfilter = Matriz_Pago_Filter(request.GET, queryset=pagos, tesorero=usuario)
    pagos = myfilter.qs
    #Los distritos se definen de forma "dinámica" de acuerdo a los almacenes que tiene el usuario en el perfil
    distritos = Distrito.objects.filter(id__in=almacenes_distritos)
    tesoreros = Profile.objects.filter(tipo__nombre__in = ["Tesoreria","Tesoreria_Documentos","Admin" ], st_activo = True, distritos__in = almacenes_distritos)

    if usuario.distritos.nombre == "MATRIZ":
        if usuario.tipo.supervisor:
            if usuario.tipo.tesoreria:
                cuentas = Cuenta.objects.filter(encargado__tipo__tesoreria = True).exclude(distrito__nombre = "BRASIL")
            elif usuario.tipo.finanzas:
                cuentas = Cuenta.objects.filter(encargado__tipo__finanzas = True).exclude(distrito__nombre = "BRASIL")
                #print(cuentas)
        else:
            if usuario.tipo.tesoreria:
                cuentas = Cuenta.objects.filter(Q(encargado=usuario) | Q(visores=usuario))
            elif usuario.tipo.finanzas:
                cuentas = Cuenta.objects.filter(Q(encargado = usuario) | Q(visores=usuario))
    elif usuario.tipo.nombre == "SUPERVISIÓN_PROYECTOS":
        cuentas = Cuenta.objects.filter(visores = usuario)
    else:
        if usuario.tipo.tesoreria:
            cuentas = Cuenta.objects.filter(Q(encargado=usuario) | Q(visores=usuario))
        elif usuario.tipo.finanzas:
            cuentas = Cuenta.objects.filter(Q(encargado = usuario) | Q(visores=usuario))
   
    empresas = Empresa.objects.all()
    #Set up pagination
    p = Paginator(pagos, 50)
    page = request.GET.get('page')
    pagos_list = p.get_page(page)
    

    if request.method == 'POST': 
        if 'btnReporte' in request.POST:
            pagos_excel = pagos.select_related(
                #Cuenta bancaria
                'cuenta',
                'cuenta__moneda',
                'tipo',
                #Orden de compra
                'oc__req__orden__distrito',
                'oc__req__orden__proyecto',
                'oc__req__orden__subproyecto',
                'oc__req__orden__staff__staff__staff',
                'oc__proveedor',
                'oc__moneda',
                'oc__oc_autorizada_por2__staff__staff',
                'oc__creada_por__staff__staff',
                # Gasto
                'gasto__distrito',
                'gasto__tipo',
                'gasto__staff__staff__staff',
                'gasto__colaborador__staff__staff',
                'gasto__superintendente__staff__staff',
                'gasto__autorizado_por2__staff__staff',
            
                # Viático
                'viatico__distrito',
                'viatico__proyecto',
                'viatico__subproyecto',
                'viatico__staff__staff__staff',
                'viatico__colaborador__staff__staff',
                'viatico__gerente__staff__staff',
            )
            
                       
            return convert_excel_matriz_pagos_xlsxwriter(pagos_excel)
        elif 'btnReporteXML' in request.POST:
            fecha_inicio = parse_date(request.POST.get('fecha_inicio'))
            fecha_fin = parse_date(request.POST.get('fecha_fin'))
            distrito_id = request.POST.get('distrito')
            tesorero_id = request.POST.get('tesorero')
            folio = request.POST.get('folio')
            cuenta = request.POST.get('cuenta_bancaria')

            if usuario.distritos.nombre == "MATRIZ":
                pagos = Pago.objects.filter(hecho=True)
                if fecha_inicio and fecha_fin:
                    pagos = pagos.filter(Q(pagado_real__range=[fecha_inicio, fecha_fin])|Q(pagado_date__range=[fecha_inicio, fecha_fin]))
              
                    #if distrito_id:
                    #    pagos = pagos.filter(
                    #        Q(gasto__distrito_id=distrito_id) |
                    #        Q(oc__req__orden__distrito_id=distrito_id) |
                    #        Q(viatico__distrito_id=distrito_id)
                    #    )

                    #if tesorero_id:
                    #    pagos = pagos.filter(tesorero_id=tesorero_id)

                if folio:
                    pagos = pagos.filter(
                        Q(gasto__folio=folio) |
                        Q(oc__folio=folio) |
                        Q(viatico__folio=folio)
                    )
                if distrito_id:
                    pagos = pagos.filter(
                        Q(gasto__distrito_id=distrito_id) |
                        Q(oc__req__orden__distrito_id=distrito_id) |
                        Q(viatico__distrito_id=distrito_id)
                    )

                if tesorero_id:
                    pagos = pagos.filter(tesorero_id=tesorero_id)

                if cuenta:
                    pagos = pagos.filter(cuenta = cuenta) 
            else:
                pagos = pagos.filter(
                    Q(pagado_real__range=[fecha_inicio, fecha_fin])|Q(pagado_date__range=[fecha_inicio, fecha_fin]),
                    Q(gasto__distrito=usuario.distritos) |
                    Q(oc__req__orden__distrito=usuario.distritos) |
                    Q(viatico__distrito=usuario.distritos)
                )
             
            datos_xml_lista = []
            for pago in pagos:
                if pago.gasto:
                    gasto = pago.gasto
                    for factura in gasto.facturas.all():
                        beneficiario = factura.solicitud_gasto.colaborador.staff.staff.first_name + ' ' + factura.solicitud_gasto.colaborador.staff.staff.last_name  if factura.solicitud_gasto.colaborador else factura.solicitud_gasto.staff.staff.staff.first_name + ' ' + factura.solicitud_gasto.staff.staff.staff.last_name
                        fecha_subida = factura.fecha_subida.astimezone(tz=None).replace(tzinfo=None) if factura.fecha_subida else 'No disponible'      
                        if factura.archivo_xml:     
                            datos_xml_lista.append(extraer_datos_xml_carpetas(factura.archivo_xml.path, f"G{gasto.folio}", fecha_subida, gasto.distrito.nombre, beneficiario, "NA", factura))    
                elif pago.oc:
                    oc = pago.oc
                    for factura in oc.facturas.all():
                        if factura.factura_xml:
                            datos_xml_lista.append(extraer_datos_xml_carpetas(factura.factura_xml.path, f"OC{oc.folio}", factura.fecha_subido, oc.req.orden.distrito.nombre, "NA", "NA", factura))
                elif pago.viatico:
                    viatico = pago.viatico
                    for factura in viatico.facturas.all():
                        beneficiario = factura.solicitud_viatico.colaborador.staff.staff.first_name + ' ' + factura.solicitud_viatico.colaborador.staff.staff.last_name  if factura.solicitud_viatico.colaborador else factura.solicitud_gasto.staff.staff.staff.first_name + ' ' + factura.solicitud_gasto.staff.staff.staff.last_name
                        fecha_subida = factura.fecha_subido.astimezone(tz=None).replace(tzinfo=None) if factura.fecha_subido else 'No disponible' # Formato YYYY-MM-DD
                        if factura.factura_xml:
                            datos_xml_lista.append(extraer_datos_xml_carpetas(factura.factura_xml.path, f"V{viatico.folio}", fecha_subida, viatico.distrito.nombre, beneficiario, "NA", factura))
            output = generar_excel_xmls(datos_xml_lista)
            response = HttpResponse(
                output.getvalue(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = 'attachment; filename=reporte_facturas.xlsx'
            response.set_cookie('descarga_iniciada', 'true', max_age=20)
            return response
                       
      
        elif 'btnDescargarFacturas' in request.POST:   
            fecha_inicio = parse_date(request.POST.get('fecha_inicio'))
            fecha_fin = parse_date(request.POST.get('fecha_fin'))
            distrito_id = request.POST.get('distrito')
            tesorero_id = request.POST.get('tesorero')
            folio = request.POST.get('folio')
            tipo_documento = request.POST.get('tipo_documento') 
            cuenta = request.POST.get('cuenta_bancaria')
            
            print(usuario.tipo.documentos)
            if usuario.distritos.nombre == "MATRIZ":
                
                
                if fecha_inicio and fecha_fin:
                    pagos = pagos.filter(pagado_real__range=[fecha_inicio, fecha_fin]) 
                    
                if tipo_documento == "gastos":
                    pagos = pagos.filter(gasto__isnull=False)
                elif tipo_documento == "compras":
                    pagos = pagos.filter(oc__isnull=False)
                elif tipo_documento == "viaticos":
                    pagos = pagos.filter(viatico__isnull=False)

                if distrito_id:
                    pagos = pagos.filter(
                        Q(gasto__distrito_id=distrito_id) |
                        Q(oc__req__orden__distrito_id=distrito_id) |
                        Q(viatico__distrito_id=distrito_id)
                    )

                if tesorero_id:
                    pagos = pagos.filter(tesorero_id=tesorero_id)

                if folio:
                    pagos = pagos.filter(
                        Q(gasto__folio=folio) |
                        Q(oc__folio=folio) |
                        Q(viatico__folio=folio)
                    )

                if cuenta:
                    pagos = pagos.filter(cuenta = cuenta)

            else:
                pagos = pagos.filter(
                    Q(gasto__distrito=usuario.distritos) |
                    Q(oc__req__orden__distrito=usuario.distritos) |
                    Q(viatico__distrito=usuario.distritos)
                ).filter(
                    Q(pagado_real__range=[fecha_inicio, fecha_fin]) |
                    Q(pagado_real__isnull=True, pagado_date__range=[fecha_inicio, fecha_fin])
                )
                
                if tipo_documento == "gastos":
                    pagos = pagos.filter(gasto__isnull=False)
                elif tipo_documento == "compras":
                    pagos = pagos.filter(oc__isnull=False)
                elif tipo_documento == "viaticos":
                    pagos = pagos.filter(viatico__isnull=False)


            return descargar_documentos_pagos(pagos)
        
        elif 'asignar_exhibit' in request.POST:
            print('entro')
            exhibit_id = request.POST.get('exhibit_id')
            exhibit = Exhibit.objects.get(id=exhibit_id)
            pagos = Pago.objects.filter(id__in=request.POST.getlist('compra_ids'))
            for pago in pagos:
                pago.exhibit = exhibit
                pago.save()
            return redirect('control-documentos')
    
   
    context= {
        'pagos_list':pagos_list,
        'pagos':pagos,
        'myfilter':myfilter,
        'tesoreros':tesoreros,
        'distritos':distritos,
        'cuentas':cuentas,
        'usuario':usuario,
        'empresas':empresas,
        'exhibits': exhibits,
        }

    return render(request, 'tesoreria/control_documentos.html',context)

def agregar_vales_rosa_generados(zip_file, carpeta, gasto=None, viatico=None):
    if gasto is not None:
        vales = gasto.vales_rosa.filter(esta_aprobado=True)  # related_name='vales_rosa'
    
    elif viatico is not None:
       vales = viatico.vales_rosa_viatico.filter(esta_aprobado=True)  # related_name='vales_rosa_viatico'
    else:
        return

    for vale in vales:
        pdf_buf = generar_pdf_vale_rosa(vale.id) 
        nombre_pdf = f"VALE_{vale.color}_{vale.id}.pdf"
        zip_file.writestr(os.path.join(carpeta, "VALES", nombre_pdf), pdf_buf.getvalue())

@perfil_seleccionado_required
@tipo_usuario_requerido('tesoreria','finanzas')
def control_cuentas(request):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    perfiles_consulta = [usuario.id]

    if usuario.sustituto:
        usuario_sustituido = Profile.objects.filter(staff = usuario.staff, st_activo = True).first()
        if usuario_sustituido:
            perfiles_consulta.append(usuario_sustituido.id)

    
    if usuario.distritos.nombre == "MATRIZ":
        if usuario.tipo.supervisor:
            if usuario.tipo.tesoreria:
                cuentas = Cuenta.objects.filter(encargado__tipo__tesoreria = True).exclude(distrito__nombre = "BRASIL")
            elif usuario.tipo.finanzas:
                cuentas = Cuenta.objects.filter(encargado__tipo__finanzas = True).exclude(distrito__nombre = "BRASIL")
            
            #print(cuentas)
        else:
            if usuario.tipo.tesoreria:
                cuentas = Cuenta.objects.filter(Q(encargado=usuario) | Q(visores=usuario))
            elif usuario.tipo.finanzas:
                if not usuario_sustituido:
                    cuentas = Cuenta.objects.filter(Q(encargado=usuario) | Q(visores=usuario))
                else:
                    cuentas = Cuenta.objects.filter(Q(encargado__id__in = perfiles_consulta) | Q(visores__id__in=perfiles_consulta))
    elif usuario.tipo.nombre == "SUPERVISIÓN_PROYECTOS":
        cuentas = Cuenta.objects.filter(visores = usuario)

            
    else:
        cuentas = Cuenta.objects.filter(encargado__distritos__nombre = usuario.distritos.nombre)
    
    context= {
        'cuentas': cuentas,
        }

    return render(request, 'tesoreria/control_cuentas.html',context)


def sum_firmada(qs):
    return qs.aggregate(total=Coalesce(Sum(Case(
        When(tipo__isnull=True, then=-F('monto')),
        When(tipo__nombre='CARGO', then=-F('monto')),
        # explícito por si usas ABONO
        When(tipo__nombre='ABONO', then=F('monto')),
        default=F('monto'),
        output_field=DecimalField(max_digits=18, decimal_places=2),
    )), Value(Decimal('0.00'))))['total'] or Decimal('0.00')


def limpiar_nombre_descarga(valor, valor_default):
    nombre = str(valor or '').strip()

    # Eliminar caracteres no permitidos en nombres de Windows
    nombre = re.sub(r'[<>:"/\\|?*\x00-\x1F]', '_', nombre)
    nombre = re.sub(r'\s+', ' ', nombre)

    return nombre or valor_default

def descargar_movimientos_manuales(pagos):
    movimientos = (pagos.filter(oc__isnull=True, gasto__isnull=True, viatico__isnull=True, hecho=True, eliminado=False,)
        .exclude(comprobante_pago__isnull=True)
        .exclude(comprobante_pago='')
        .order_by('pagado_real', 'pagado_hora', 'id')
    )

    if not movimientos.exists():
        return None

    zip_buffer = io.BytesIO()
    carpetas_utilizadas = set()
    archivos_agregados = 0

    with zipfile.ZipFile(
        zip_buffer,
        mode='w',
        compression=zipfile.ZIP_DEFLATED
    ) as zip_file:

        for pago in movimientos:

            # Fecha del movimiento
            if pago.pagado_real:
                fecha = pago.pagado_real.strftime('%Y-%m-%d')

            elif pago.pagado_date:
                fecha = timezone.localtime(pago.pagado_date).strftime('%Y-%m-%d')

            else:
                fecha = 'SIN_FECHA'

            # En movimientos manuales tomaremos este campo
            proveedor = limpiar_nombre_descarga(pago.empresa_beneficiario,'SIN_PROVEEDOR')

            monto = Decimal(pago.monto or Decimal('0.00'))

            monto_nombre = f'{monto:.2f}'.replace('.', '_')

            nombre_base = (f'{fecha}_{proveedor}_{monto_nombre}')

            nombre_carpeta = nombre_base

            # Evitar carpetas duplicadas
            if nombre_carpeta in carpetas_utilizadas:
                nombre_carpeta = (f'{nombre_base}_PAGO_{pago.id}')

            carpetas_utilizadas.add(nombre_carpeta)

            archivo = pago.comprobante_pago

            nombre_archivo = limpiar_nombre_descarga(os.path.basename(archivo.name),f'ARCHIVO_PAGO_{pago.id}')

            ruta_dentro_zip = (f'{nombre_carpeta}/{nombre_archivo}')

            try:
                archivo.open('rb')

                zip_file.writestr(ruta_dentro_zip,archivo.read())

                archivos_agregados += 1

            except (FileNotFoundError, OSError):
                continue

            finally:
                try:
                    archivo.close()
                except Exception:
                    pass

    if archivos_agregados == 0:
        return None

    zip_buffer.seek(0)

    fecha_descarga = timezone.localdate().strftime('%Y-%m-%d')

    response = HttpResponse(zip_buffer.getvalue(),content_type='application/zip')

    response['Content-Disposition'] = ('attachment; 'f'filename="movimientos_manuales_{fecha_descarga}.zip"')

    return response




@perfil_seleccionado_required
@tipo_usuario_requerido('tesoreria','finanzas')
def control_bancos(request, pk):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    # Obtener la cuenta seleccionada en el filtro
    
    cuenta = Cuenta.objects.get(id=pk)
    cuenta_saldos = Saldo_Cuenta.objects.filter(cuenta=cuenta).order_by('-fecha_inicial')
    ultimo_saldo = cuenta_saldos.filter(hecho =True).first() if cuenta_saldos.exists() else None

    if ultimo_saldo is not None:
        fecha_saldo = ultimo_saldo.fecha_inicial
        pagos = Pago.objects.filter(
            cuenta = cuenta,
            eliminado=False,
            hecho=True,
            pagado_real__gte= fecha_saldo # Filtrar pagos hechos después del último saldo
        ).order_by('pagado_real',  'pagado_hora','-tipo__id')  
    else:
        pagos = Pago.objects.filter(cuenta = cuenta, hecho= True, eliminado=False).order_by('pagado_real', 'pagado_hora','-tipo__id')  
    
    
    myfilter = Matriz_Pago_Filter(request.GET, queryset=pagos, tesorero = usuario)
    pagos = myfilter.qs
    print(pagos)
      # Valores para mostrar solo cuando se calcule
    saldo_final = None
    saldo_trasladado = None
    start_date = None
    end_date = None

    

    if request.GET.get('btnDescargarManuales') == '1':
        response = descargar_movimientos_manuales(pagos)

        if response is None:
            messages.warning(
                request,
                (
                    'No se encontraron movimientos manuales '
                    'con archivos adjuntos para descargar.'
                )
            )

            # Conserva los filtros, pero elimina el parámetro
            # que activa la descarga.
            parametros = request.GET.copy()
            parametros.pop('btnDescargarManuales', None)

            url = request.path

            if parametros:
                url = f'{url}?{parametros.urlencode()}'

            return redirect(url)

        response.set_cookie(key='descarga_iniciada', value='true', max_age=60, path='/', httponly=False, samesite='Lax',)

        return response

    # ==============================================
    # PAGINACIÓN
    # =============================================

    p = Paginator(pagos, 25)
    page = request.GET.get('page')
    pagos_list = p.get_page(page)

    if request.method == 'POST':
        start_date = request.GET.get('start_date')
        if 'btnReporte' in request.POST:
            
            #pagos = pagos.order_by('pagado_real')
            return convert_excel_control_bancos(cuenta.id, pagos, ultimo_saldo, start_date)
        elif 'btnRecalcular' in request.POST:
            start_date_raw = request.POST.get('start_date') or None
            end_date_raw = request.POST.get('end_date') or None

            # Si tu campo pagado_real es DateField, esto es suficiente:
            start_date = start_date_raw or None
            end_date = end_date_raw or None

            # Último saldo (base)
            saldo_obj = (Saldo_Cuenta.objects
                        .filter(cuenta=cuenta, hecho=True)
                        .order_by('-fecha_inicial')
                        .first())

            saldo_base = (saldo_obj.monto_inicial if saldo_obj else Decimal('0.00')) or Decimal('0.00')
            fecha_base = saldo_obj.fecha_inicial if saldo_obj else None

            # 1) TRASLADO: si hay start_date > fecha_base, ajusta saldo base con pagos intermedios
            if fecha_base and start_date and start_date > str(fecha_base):
                intermedios = pagos.filter(
                    pagado_real__gte=fecha_base,
                    pagado_real__lt=start_date
                ).aggregate(
                    cargos=Coalesce(Sum('monto', filter=Q(tipo__isnull=True) | Q(tipo__nombre='CARGO')), Decimal('0.00')),
                    abonos=Coalesce(Sum('monto', filter=Q(tipo__isnull=False) & ~Q(tipo__nombre='CARGO')), Decimal('0.00')),
                )
                saldo_trasladado = saldo_base - intermedios['cargos'] + intermedios['abonos']
                inicio_periodo = start_date
            else:
                # sin start_date o start_date <= saldo base => no hay traslado
                saldo_trasladado = saldo_base
                inicio_periodo = str(fecha_base) if fecha_base else None

            # 2) MOVIMIENTOS DEL PERÍODO
            # - Si no hay end_date, usamos hoy
            fin_periodo = end_date or date.today()

            movimientos_cargos = Decimal('0.00')
            movimientos_abonos = Decimal('0.00')
            print(inicio_periodo, fin_periodo)
            if inicio_periodo:  # sólo si tenemos un inicio
                periodo = pagos.filter(
                    pagado_real__gte=inicio_periodo,
                    pagado_real__lte=fin_periodo
                ).aggregate(
                    cargos=Coalesce(Sum('monto', filter=Q(tipo__isnull=True) | ~Q(tipo__nombre='ABONO')), Decimal('0.00')),
                    abonos=Coalesce(Sum('monto', filter=Q(tipo__isnull=False) & Q(tipo__nombre='ABONO')), Decimal('0.00')),
                )
                movimientos_cargos = periodo['cargos']
                movimientos_abonos = periodo['abonos']

            # 3) SALDO FINAL
            saldo_final = saldo_trasladado - movimientos_cargos + movimientos_abonos
        #elif 'btnDescargarManuales' in request.POST:
        #    response = descargar_movimientos_manuales(pagos)

         #   if response is None:
         #       messages.warning(
         #           request,
         #           (
         #               'No se encontraron movimientos manuales '
         #               'con archivos adjuntos para descargar.'
         #           )
         #       )
         #       return redirect(request.get_full_path())

            


           

 
    context= {
        'pagos_list':pagos_list,
        'cuenta': cuenta,
        'pagos':pagos,
        'myfilter':myfilter,
        # Solo aparecen si se calculó
        'saldo_final': saldo_final,
        'saldo_trasladado': saldo_trasladado,
        'start_date': start_date,
        'end_date': end_date,
        }

    return render(request, 'tesoreria/control_bancos.html',context)


def generar_excel_xmls(datos_xml_lista):
    output = BytesIO()
    wb = Workbook()
    ws = wb.active
    ws.title = "Resumen XML"

    columnas = [
        'Distrito', 'Folio', 'Fecha subida', 'Fecha factura', 'Razón Social', 'Folio Fiscal (UUID)',
        'Monto Total Factura', 'Tipo de Moneda', 'Forma de pago', 'Método de Pago',
        'Receptor (Empresa) Nombre', 'Beneficiario', 'Archivo', 'Tipo de Documento','RFC Emisor', 'RFC Receptor', 'Total SAT', 
        'Fecha Validación SAT', 'EstadoSAT'
    ]
    ws.append(columnas)

    for dato in datos_xml_lista:
        ws.append([dato.get(col, '') for col in columnas])

    # Aplicar formato monetario a la columna G (Monto Total Factura)
    for row in range(2, ws.max_row + 1):
        ws[f"G{row}"].number_format = numbers.FORMAT_CURRENCY_USD_SIMPLE

    wb.save(output)
    output.seek(0)
    return output





    


def extraer_datos_del_complemento(ruta_xml):
    try:
        tree = ET.parse(ruta_xml)
        root = tree.getroot()
    except (ET.ParseError, FileNotFoundError) as e:
        print(f"Error al parsear el archivo XML: {e}")
        return None, [], []

    ns = {
        'cfdi': 'http://www.sat.gob.mx/cfd/4',
        'tfd': 'http://www.sat.gob.mx/TimbreFiscalDigital',
        'pago20': 'http://www.sat.gob.mx/Pagos20',
    }

    uuid = None
    ids_documentos = []
    fechas_pago = []

    complemento = root.find('cfdi:Complemento', ns)

    if complemento is not None:
        timbre_fiscal = complemento.find(
            'tfd:TimbreFiscalDigital',
            ns
        )

        if timbre_fiscal is not None:
            uuid = timbre_fiscal.get('UUID', '').upper()

    pagos = (
        complemento.find('pago20:Pagos', ns)
        if complemento is not None
        else None
    )

    if pagos is not None:
        for pago in pagos.findall('pago20:Pago', ns):

            # Fecha real indicada en el complemento de pago
            fecha_pago_xml = pago.get('FechaPago')

            if fecha_pago_xml:
                try:
                    fecha_pago = datetime.fromisoformat(
                        fecha_pago_xml.replace('Z', '+00:00')
                    ).date()

                    if fecha_pago not in fechas_pago:
                        fechas_pago.append(fecha_pago)

                except (TypeError, ValueError):
                    print(
                        f"FechaPago inválida en el XML: {fecha_pago_xml}"
                    )

            # UUID de las facturas relacionadas
            doctos = pago.findall(
                'pago20:DoctoRelacionado',
                ns
            )

            for docto in doctos:
                id_doc = docto.get('IdDocumento')

                if id_doc:
                    id_doc = id_doc.upper()

                    if id_doc not in ids_documentos:
                        ids_documentos.append(id_doc)

    return uuid, ids_documentos, fechas_pago




@require_POST
def eliminar_pago(request, pago_id):
    print('estoy en eliminar_pago',pago_id)
    pago = get_object_or_404(Pago, id=pago_id)

    # Protección extra backend (NO confiar solo en template)
    if pago.oc or pago.gasto or pago.viatico:
        return redirect(request.META.get('HTTP_REFERER'))

    pago.eliminado = True
    pago.save()

    return redirect(request.META.get('HTTP_REFERER'))

def generar_archivo_zip(facturas, compra):
    nombre = compra.folio if compra.folio else ''
    zip_filename = f'facturas_compragasto-{nombre}.zip'
    
    # Crear un archivo zip en memoria
    in_memory_zip = io.BytesIO()

    with zipfile.ZipFile(in_memory_zip, 'w') as zip_file:
        for factura in facturas:
            if factura.factura_pdf:
                pdf_path = factura.factura_pdf.path
                zip_file.write(pdf_path, os.path.basename(pdf_path))
            if factura.factura_xml:
                # Generar el PDFreader
                response = generar_cfdi(None, factura.id)
                pdf_filename = f"{factura.id}.pdf" if factura.id else f"factura_{factura.id}.pdf"
                # Añadir el contenido del PDF al ZIP
                zip_file.writestr(pdf_filename, response.content)
                #Añadir el xml
                xml_path = factura.factura_xml.path
                zip_file.write(xml_path, os.path.basename(xml_path))

    # Resetear el puntero del archivo en memoria
    in_memory_zip.seek(0)

    return in_memory_zip, zip_filename

@perfil_seleccionado_required
@tipo_usuario_requerido('compras','proveedor_externo','activos')
def matriz_facturas_nomodal(request, pk):
    #print('estoy en matriz_facturas_nomodal')
    pk_perfil = request.session.get('selected_profile_id')
    perfil = Profile.objects.get(id = pk_perfil)

    try:
        if perfil.tipo.nombre == "PROVEEDOR_EXTERNO":
            base_url = reverse('matriz-oc-proveedores')
            compra = get_object_or_404(Compra, id=pk, proveedor__nombre = perfil.proveedor)
            next_url = base_url
        else:
            compra = get_object_or_404(Compra, id=pk)
            next_url = request.GET.get('next', 'matriz-compras')
            try:
                base_url = reverse(next_url)
            except NoReverseMatch:
                base_url = next_url

    except Http404:
        messages.error(request,"No tienes acceso a esta orden de compra.")
        if perfil.tipo.nombre == "PROVEEDOR_EXTERNO":
            return redirect('matriz-oc-proveedores')
        else:
            return redirect('matriz-compras')
        #return redirect(next_url)
    facturas = Facturas.objects.filter(oc = compra, hecho=True)
    pagos = Pago.objects.filter(oc = compra)

    form = Facturas_Completas_Form(instance=compra)
    # Construir los parámetros de filtro
    print('base_url',base_url)
    filtros = {
        'proveedor': request.GET.get('proveedor', ''),
        'distrito': request.GET.get('distrito', ''),
        'start_date': request.GET.get('start_date', ''),
        'end_date': request.GET.get('end_date', ''),
    }
    # Codificar los parámetros
    query_string = urlencode(filtros)
    print('query_string_validación')
    
    for pago in pagos:
        fecha_pdf = None
        if pago.comprobante_pago:
            try:
                texto = extraer_texto_pdf_prop(pago.comprobante_pago)
                variables = encontrar_variables(texto)
                fecha_pdf = variables.get('fecha', 'No disponible')
            except Exception as e:
                fecha_pdf = f"Error: {str(e)}"

        pago.fecha_pdf = fecha_pdf  # Asignar el valor a la variable de instancia
        #print(pago.fecha_pdf)  # Imprimir el valor de fecha_pdf

    evidencias = (compra.evidencias.filter(hecho=True, categoria__nombre="Soporte Administrativo").select_related('categoria', 'subido_por').order_by('-uploaded', '-id'))
    
    #categorias_evidencia = (CategoriaEvidencia.objects.filter(activo=True).order_by('nombre'))
    categoria_soporte = get_object_or_404(
        CategoriaEvidencia,
        nombre="Soporte Administrativo",
        activo=True,
    )
    
    # form_evidencia = EvidenciaForm() 
    form_evidencia = EvidenciaForm(mostrar_categoria=True, initial={'categoria': categoria_soporte.pk},)
    form_evidencia.fields['categoria'].disabled = True
   
    if request.method == 'POST':
        #connector = '&' if '?' in base_url else '?'
        #print(query_string)
        redirect_url = f"{base_url}?{query_string}" if query_string else base_url
        print('imprimiendo',redirect_url)
        form = Facturas_Completas_Form(request.POST, instance=compra)
        if "btn_factura_completa" in request.POST:
            fecha_hora = datetime.today()
            for factura in facturas:
                checkbox_name = f'autorizar_factura_{factura.id}'
                #print("Nombre del checkbox esperado:", checkbox_name)  # Imprimir el nombre esperado
                if checkbox_name in request.POST:
                    factura.autorizada = True
                    factura.autorizada_por = perfil
                    factura.autorizada_el = fecha_hora
                else:
                    factura.autorizada = False
                factura.save()
            if form.is_valid():
                form.save()
                messages.success(request,'Has cambiado el status de facturas completas')
                return redirect(redirect_url)
            else:
                messages.error(request,'No está validando')
        elif "btn_descargar_todo" in request.POST:
            in_memory_zip, zip_filename = generar_archivo_zip(facturas, compra)
            response = HttpResponse(in_memory_zip, content_type='application/zip')
            response['Content-Disposition'] = f'attachment; filename="{zip_filename}"'
            return response
        elif 'btn_evidencia' in request.POST:
            form_evidencia = EvidenciaForm(request.POST, request.FILES, mostrar_categoria=True, initial={'categoria': categoria_soporte.pk},)
            form_evidencia.fields['categoria'].disabled = True
            if form_evidencia.is_valid():
                evidencia = form_evidencia.save(commit=False)
                evidencia.gasto = None
                evidencia.oc = compra
                evidencia.viatico = None
                evidencia.subido_por = perfil
                evidencia.uploaded = timezone.localdate()
                evidencia.hecho = True
                evidencia.save()

                messages.success(request,'La evidencia se registró correctamente.')
                return redirect(request.path)
        
    context={
        'next_url':next_url,
        'pagos':pagos,
        'form':form,
        'facturas':facturas,
        'compra':compra,
        'evidencias': evidencias,
        'correcciones_oc': obtener_correcciones_oc(compra, solo_afectacion=True,),
        'puede_subir_evidencia': True,  # Sustituir por permiso real
        'form_evidencia':form_evidencia,
        }

    return render(request, 'tesoreria/matriz_factura_no_modal.html', context)

@perfil_seleccionado_required
@tipo_usuario_requerido('compras','proveedor_externo')
def matriz_complementos(request, pk):
    print('estoy en matriz_complementos')
    pk_perfil = request.session.get('selected_profile_id')
    perfil = Profile.objects.get(id = pk_perfil)

    try:
        if perfil.tipo.nombre == "PROVEEDOR_EXTERNO":
            next_url = 'matriz-oc-proveedores'
            print(next_url)
            factura = get_object_or_404(Facturas, id=pk, oc__proveedor__nombre = perfil.proveedor)
        else:
            factura = get_object_or_404(Facturas, id=pk)
            next_url = request.GET.get('next','matriz-compras')
    except Http404:
        messages.error(request, "No tienes acceso a esta orden de compra.")
        return redirect(next_url)
    complementos = Complemento_Pago.objects.filter(facturas=factura, hecho=True)
    #pagos = Factura.objects.filter(oc = compra)
    #form = Facturas_Completas_Form(instance=compra)
    

    if request.method == 'POST':
        #form = Facturas_Completas_Form(request.POST, instance=compra)
        #if "btn_factura_completa" in request.POST:
        #    fecha_hora = datetime.today()
        #    for factura in facturas:
        #        checkbox_name = f'autorizar_factura_{factura.id}'
                #print("Nombre del checkbox esperado:", checkbox_name)  # Imprimir el nombre esperado
        #        if checkbox_name in request.POST:
        #            factura.autorizada = True
        #            factura.autorizada_por = perfil
        #            factura.autorizada_el = fecha_hora
        #        else:
        #            factura.autorizada = False
        #        factura.save()
        #    if form.is_valid():
        #        form.save()
        #        messages.success(request,'Haz cambiado el status de facturas completas')
        #        return redirect(next_url)
        #    else:
        #        messages.error(request,'No está validando')
        #elif "btn_descargar_todo" in request.POST:
        #    in_memory_zip, zip_filename = generar_archivo_zip(facturas, compra)
        #    response = HttpResponse(in_memory_zip, content_type='application/zip')
        #    response['Content-Disposition'] = f'attachment; filename="{zip_filename}"'
        #    return response
        print(request.POST)
        if 'salir' in request.POST:
            return redirect(next_url)

    context={
        #'pagos':pagos,
        #'form':form,
        'factura':factura,
        'complementos':complementos,
        }

    return render(request, 'tesoreria/matriz_complementos.html', context)



def guardar_factura(factura, archivo_procesado, nombre_archivo,  uuid_extraido, fecha_timbrado_extraida, usuario, comentario):
    factura.factura_xml.save(nombre_archivo, archivo_procesado)
    factura.uuid = uuid_extraido
    factura.fecha_timbrado = fecha_timbrado_extraida
    factura.hecho = True
    factura.fecha_subido = date.today()
    factura.hora_subido = datetime.now().time()
    factura.subido_por = usuario
    factura.comentario = comentario
    factura.save()

@perfil_seleccionado_required
@tipo_usuario_requerido('compras','proveedor_externo')
def factura_nueva(request, pk):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    try:
        if usuario.tipo.nombre == "PROVEEDOR_EXTERNO":
            base_url = reverse('matriz-oc-proveedores')
            compra = get_object_or_404(Compra, id=pk, proveedor__nombre = usuario.proveedor)
                
        else:
            compra = get_object_or_404(Compra, id=pk)
            next_url = request.GET.get('next', 'matriz-compras')
            try:
                base_url = reverse(next_url)
            except NoReverseMatch:
                base_url = next_url
    
    except Http404:
        messages.error(request,"No tienes acceso a esta orden de compra.")
        if usuario.tipo.nombre == "PROVEEDOR_EXTERNO":
            return redirect('matriz-oc-proveedores')
        else:
            return redirect('matriz-compras')
    #compra = Compra.objects.get(id = pk)
    #facturas = Facturas.objects.filter(pago = pago, hecho=True)

    form = UploadFileForm()

    if request.method == 'POST':
        if 'btn_registrar' in request.POST:
            form = UploadFileForm(request.POST, request.FILES)
            if request.FILES.getlist("archivo_pdf"):
                messages.error(
                    request,
                    "Ya no se permite cargar facturas PDF. "
                    "Debes seleccionar archivos XML."
                )
            if form.is_valid():
                archivos_xml = request.FILES.getlist('archivo_xml')
                comentario = request.POST.get("comentario", "").strip()[:100]
                if not archivos_xml:
                    messages.error(request,"Debes seleccionar al menos un archivo XML.")

                else:
                    facturas_registradas = []
                    facturas_duplicadas = []
                    facturas_invalidas = []
                    if compra.req.orden.distrito.nombre == "Yerod":
                        RFC_RECEPTORES_ESPERADOS = {"OSY260827551"}
                    else:
                        RFC_RECEPTORES_ESPERADOS = {"GVO020226811","SPP0605268G8"}
                    rfc_proveedor = (compra.proveedor.nombre.rfc or "").strip().upper()
                
                    fecha_actual = datetime.today()
                    mes_actual = fecha_actual.month
                    año_actual = fecha_actual.year
                    print(fecha_actual)

                    for archivo_xml in archivos_xml:
                        # 1. Comprobar extensión
                        if not archivo_xml.name.lower().endswith(".xml"):
                            facturas_invalidas.append(
                                f"{archivo_xml.name}: "
                                "solo se admiten archivos XML."
                            )
                            continue

                               # 2. Procesar archivo
                        archivo_xml.seek(0)

                        archivo_procesado = eliminar_caracteres_invalidos(archivo_xml)

                        # 3. Extraer datos del CFDI
                        datos = extraer_datos_del_xml(archivo_procesado)

                        if datos is None:
                            facturas_invalidas.append(
                                f"{archivo_xml.name}: "
                                "XML inválido o incompleto."
                            )
                            continue

                        uuid_extraido = datos["uuid"]
                        fecha_timbrado_extraida = datos["fecha_timbrado"]

                        rfc_receptor = (datos["rfc_receptor"] or "").strip().upper()
                        rfc_emisor = (datos["rfc_emisor"] or "").strip().upper()
                        tipo_comprobante = datos["tipo_comprobante"]

                        # 4. No admitir complementos de pago
                        if tipo_comprobante == "P":
                            facturas_invalidas.append(
                                f"{archivo_xml.name}: "
                                "es un complemento de pago."
                            )
                            continue
                    
                        # Solo CFDI de ingreso, puede servir pero ahora aún queda pendiente la implementación
                        #if tipo_comprobante != "I":
                        #    facturas_invalidas.append(
                        #        f"{archivo_xml.name}: "
                        #        f"tipo de comprobante no permitido "
                        #        f"({tipo_comprobante})."
                        #    )
                        #    continue

                        if not rfc_emisor or rfc_emisor != rfc_proveedor:
                            messages.error(
                                request,
                                f"El RFC emisor ({rfc_emisor or 'NO IDENTIFICADO'}) "
                                f"no coincide con el RFC del proveedor de la OC "
                                f"({rfc_proveedor or 'NO REGISTRADO'}). "
                                f"Archivo: {archivo_xml.name}"
                            )
                            continue


                        # 6. RFC receptor autorizado
                        if rfc_receptor not in RFC_RECEPTORES_ESPERADOS:
                            facturas_invalidas.append(
                                f"{archivo_xml.name}: "
                                f"RFC receptor no permitido ({rfc_receptor})."
                            )
                            continue

                        # 7. Buscar duplicados en los tres módulos
                        filtros = {"uuid": uuid_extraido,}

                        factura_gasto = Factura.objects.filter(**filtros).first()
                        
                        factura_compra = Facturas.objects.filter(**filtros).first()

                        factura_viatico = Viaticos_Factura.objects.filter(**filtros).first()

                        existentes = [
                            existente
                            for existente in (
                                factura_gasto,
                                factura_compra,
                                factura_viatico,
                            )
                            if existente is not None
                        ]

                        reemplazables = []

                        for existente in existentes:

                            if isinstance(existente, Factura):
                                solicitud = existente.solicitud_gasto

                                puede_reemplazar = (
                                    solicitud is not None
                                    and (
                                        solicitud.autorizar is False
                                        or solicitud.autorizar2 is False
                                    )
                                )

                            elif isinstance(existente, Facturas):
                                oc = existente.oc

                                puede_reemplazar = (
                                    oc is not None
                                    and (
                                        oc.autorizado1 is False
                                        or oc.autorizado2 is False
                                    )
                                )

                            else:
                                solicitud = existente.solicitud_viatico

                                puede_reemplazar = (
                                    solicitud is not None
                                    and (
                                        solicitud.autorizar is False
                                        or solicitud.autorizar2 is False
                                    )
                                )

                            if puede_reemplazar:
                                reemplazables.append(existente)

                        if len(reemplazables) != len(existentes):
                            facturas_duplicadas.append(uuid_extraido)
                            continue

                        # 8. Crear nueva factura
                        factura = Facturas(oc=compra, hecho=False)

                        archivo_procesado.seek(0)

                        # 9. Registrar
                        with transaction.atomic():

                            for existente in reemplazables:
                                existente.delete()

                            guardar_factura(
                                factura,
                                archivo_procesado,
                                archivo_xml.name,
                                uuid_extraido,
                                fecha_timbrado_extraida,
                                usuario,
                                comentario
                            )

                        facturas_registradas.append(uuid_extraido)

                    # 10. Resultados de la carga
                    if facturas_registradas:
                        messages.success(
                            request,
                            "Facturas registradas correctamente:\n"
                            + "\n".join(facturas_registradas)
                        )

                    if facturas_duplicadas:
                        messages.warning(
                            request,
                            "Facturas duplicadas:\n"
                            + "\n".join(facturas_duplicadas)
                        )

                    if facturas_invalidas:
                        messages.error(
                            request,
                            "Facturas rechazadas:\n"
                            + "\n".join(facturas_invalidas)
                        )

                    return HttpResponse(status=204)
            else:
                messages.error(request,'No se pudo subir tu documento')

    context={
        'form':form,
        'compra':compra,
        }

    return render(request, 'tesoreria/registrar_nueva_factura.html', context)


@perfil_seleccionado_required
@tipo_usuario_requerido('compras','proveedor_externo','tesoreria')
def complemento_nuevo(request, pk):
    print('complementos vverga')
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    #try:
    #    if usuario.tipo.nombre == "PROVEEDOR_EXTERNO":
    #        next_url = 'matriz-oc-proveedores'
    #        print(next_url)
    #        complemento = get_object_or_404(Complemento_Pago, id=pk, facturas__oc__proveedor__nombre = usuario.proveedor)
    #    else:
            # 
   #         complemento = get_object_or_404(Complemento_Pago, id=pk)
   #         next_url = request.GET.get('next','matriz-compras')
    #except Http404:
    #    messages.error(request, "No tienes acceso a esta orden de compra.")
    #    return redirect(next_url)

    form = UploadComplementoForm()

    if request.method == 'POST' and 'btn_registrar' in request.POST:
        
        form = UploadComplementoForm(request.POST, request.FILES or None)
        
        if form.is_valid():
            archivos_pdf = request.FILES.getlist('complemento_pdf')
            archivos_xml = request.FILES.getlist('complemento_xml')
           
            if not archivos_pdf and not archivos_xml:
                messages.error(request, 'Debes subir al menos un archivo PDF o XML.')
                return HttpResponse(status=204)

            # Listas de seguimiento
            complementos_invalidos = []
            complementos_duplicados = []
            complementos_registrados = []
            pdf_sin_complemento = []
            comentario = request.POST.get('comentario', '')
            #print(comentario)
            
            # Determinar el número máximo de archivos a procesar
            max_len = max(len(archivos_pdf), len(archivos_xml))

            for i in range(max_len):
                archivo_pdf = archivos_pdf[i] if i < len(archivos_pdf) else None
                archivo_xml = archivos_xml[i] if i < len(archivos_xml) else None
                complemento_final = None  # Variable para almacenar el complemento en el que se trabajará

                # Procesar XML si está presente
                if archivo_xml:
                    try:
                        archivo_procesado = eliminar_caracteres_invalidos(archivo_xml)

                        # Guardar el archivo XML en un archivo temporal para procesarlo
                        with tempfile.NamedTemporaryFile(delete=False, suffix='.xml') as tmp:
                            for chunk in archivo_procesado.chunks():
                                tmp.write(chunk)
                            tmp_path = tmp.name

                        try:
                            # Extraer datos desde el archivo temporal
                            uuid_complemento, uuids_facturas, fechas_complemento = extraer_datos_del_complemento(tmp_path)
                        finally:
                            # Asegurar que el archivo temporal se borre aunque falle
                            os.remove(tmp_path)


                        # Validaciones de UUID y relación con factura
                        if not uuid_complemento:
                            complementos_invalidos.append(
                                f'{archivo_xml.name}: no contiene un UUID válido.'
                            )
                            continue

                        if not fechas_complemento:
                            complementos_invalidos.append(
                                f'{archivo_xml.name}: no contiene una FechaPago válida.'
                            )
                            continue

                        # Buscar las facturas antes de crear el complemento
                        facturas_relacionadas = Facturas.objects.filter(
                            uuid__in=uuids_facturas
                        )

                        print('facturas_relacionadas:', facturas_relacionadas)

                        if not facturas_relacionadas.exists():
                            complementos_invalidos.append(
                                f'{archivo_xml.name}: no se encontraron facturas relacionadas.'
                            )
                            continue

                        oc_ids = facturas_relacionadas.exclude(
                            oc_id__isnull=True
                        ).values_list(
                            'oc_id',
                            flat=True
                        )

                        fechas_pagos_savia = set(
                            Pago.objects.filter(
                                oc_id__in=oc_ids,
                                hecho=True,
                                eliminado=False,
                            ).annotate(
                                fecha_pago=Coalesce(
                                    Cast('pagado_real', output_field=DateField()),
                                    Cast('pagado_date', output_field=DateField()),
                                    output_field=DateField())
                            ).filter(
                                fecha_pago__isnull= False
                            ).values_list(
                                'fecha_pago',
                                flat=True
                            )
                        )

                        print("========== VALIDACIÓN COMPLEMENTO ==========")
                        print("UUID COMPLEMENTO:", uuid_complemento)
                        print("UUID FACTURAS:", uuids_facturas)
                        print("FECHAS XML:", fechas_complemento)
                        print("FECHAS SAVIA:", fechas_pagos_savia)

                        print("TIPOS FECHAS XML:", [
                            type(fecha) for fecha in fechas_complemento
                        ])

                        print("TIPOS FECHAS SAVIA:", [
                            type(fecha) for fecha in fechas_pagos_savia
                        ])

                        print("PAGOS DE LA OC:", list(
                            Pago.objects.filter(oc_id__in=oc_ids).values(
                                'id',
                                'oc_id',
                                'hecho',
                                'eliminado',
                                'pagado_real'
                            )
                        ))
                        print("===========================================")

                        fechas_no_coincidentes = [
                            fecha
                            for fecha in fechas_complemento
                            if fecha not in fechas_pagos_savia
                        ]

                        if fechas_no_coincidentes:
                            fechas_xml_texto = ', '.join(
                                fecha.strftime('%d/%m/%Y')
                                for fecha in fechas_no_coincidentes
                            )

                            fechas_savia_texto = (
                                ', '.join(
                                    fecha.strftime('%d/%m/%Y')
                                    for fecha in sorted(fechas_pagos_savia)
                                )
                                if fechas_pagos_savia
                                else 'ninguna'
                            )

                            complementos_invalidos.append(
                                f'{archivo_xml.name}: la fecha del complemento '
                                f'({fechas_xml_texto}) no corresponde con ninguno de los pagos. '
                                f'Fechas registradas de pago: '
                                f'{fechas_savia_texto}.'
                            )
                            continue

                        # Buscar complemento duplicado después de validar las fechas
                        complemento_existente = Complemento_Pago.objects.filter(
                            uuid=uuid_complemento
                        ).first()

                      
                        if complemento_existente:
                            complementos_duplicados.append(uuid_complemento)
                            complemento_final = complemento_existente

                        else:
                            complemento_final = Complemento_Pago.objects.create(
                                complemento_xml=archivo_xml,
                                uuid=uuid_complemento,
                                subido_por=usuario,
                                fecha_subido=date.today(),
                                hora_subido=datetime.now().time(),
                                comentario=comentario,
                                hecho=True
                            )

                            complemento_final.facturas.set(facturas_relacionadas)
                            complementos_registrados.append(uuid_complemento)
                            # generar_pdf_complemento(complemento_final)


                          

                    except Exception as e:
                        messages.error(request, f"Error al procesar {archivo_xml.name}: {e}")
                        continue

                # Procesar PDF y asociarlo con el mismo complemento
                if archivo_pdf:
                    if complemento_final:
                        complemento_final.complemento_pdf = archivo_pdf  # ✅ ADHERIR PDF AL COMPLEMENTO EXISTENTE
                        complemento_final.save()
                        complementos_registrados.append(f"PDF: {archivo_pdf.name}")
                    else:
                        pdf_sin_complemento.append(archivo_pdf.name)  # 📌 Registrar PDFs sin complemento

                # if (complemento_final and complemento_final.complemento_xml and not complemento_final.complemento_pdf):
                #     if generar_pdf_complemento(complemento_final):
                #         complementos_registrados.append(
                #             f"PDF generado automaticamente: {complemento_final.uuid}"
                #         )


            # Generar mensajes para el usuario
            if complementos_registrados:
                messages.success(request, f'Se han registrado los siguientes complementos: {", ".join(complementos_registrados)}')
            if complementos_duplicados:
                messages.warning(request, f'Los siguientes complementos ya estaban registrados y no se duplicaron: {", ".join(complementos_duplicados)}')
            if complementos_invalidos:
                messages.error(request,'No se registraron los siguientes complementos: '+ ' | '.join(complementos_invalidos))
            if pdf_sin_complemento:
                messages.error(request, f'Los siguientes archivos PDF no tienen un complemento de pago asociado y no se guardaron: {", ".join(pdf_sin_complemento)}')

            # Cerrar el modal solamente si hubo registros y no hubo errores
            if (
                complementos_registrados
                and not complementos_invalidos
                and not pdf_sin_complemento
            ):
                return HttpResponse(status=204)

        else:
            messages.error(request, 'No se pudo subir tu documento.')

    context={
        'form':form,
        }

    return render(request, 'tesoreria/registrar_nuevo_complemento.html', context)

@perfil_seleccionado_required
@tipo_usuario_requerido('compras')
def factura_compra_edicion(request, pk):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    factura = Facturas.objects.get(id = pk)
    #facturas = Facturas.objects.filter(pago = pago, hecho=True)
    #factura, created = Facturas.objects.get_or_create(pago=pago, hecho=False)
    form = Facturas_Form(instance= factura)

    if request.method == 'POST':
        if 'btn_edicion' in request.POST:
            form = Facturas_Form(request.POST or None, request.FILES or None, instance = factura)
            if form.is_valid():
                factura = form.save(commit = False)
                factura.subido_por = usuario
                factura.save()
                form.save()
                messages.success(request,'Las facturas se subieron de manera exitosa')
            else:
                messages.error(request,'No se pudo subir tu documento')


    context={
        'factura':factura,
        'form':form,
        }

    return render(request, 'tesoreria/factura_compra_edicion.html', context)

@perfil_seleccionado_required
@tipo_usuario_requerido('compras','proveedor_externo')
def factura_eliminar(request, pk):
    pk_perfil = request.session.get('selected_profile_id')
    perfil = Profile.objects.get(id = pk_perfil)

    try:
        if perfil.tipo.nombre == "PROVEEDOR_EXTERNO":
            base_url = reverse('matriz-oc-proveedores')
            factura = get_object_or_404(Facturas, id=pk, oc__proveedor__nombre = perfil.proveedor)
                    
        else:
            factura = get_object_or_404(Facturas, id=pk)
            next_url = request.GET.get('next', 'matriz-compras')
            try:
                base_url = reverse(next_url)
            except NoReverseMatch:
                base_url = next_url
    except Http404:
        messages.error(request,"No tienes acceso a esta orden de compra.")
        if perfil.tipo.nombre == "PROVEEDOR_EXTERNO":
            return redirect('matriz-oc-proveedores')
        else:
            return redirect('matriz-compras')


    compra = factura.oc
    comentario = request.POST.get('comentario')
    # Obtener el parámetro `next` de la URL
    next_url = request.GET.get('next', None)
    
    # Construir la URL de la matriz de facturas de viáticos
    matriz_url = reverse('matriz-facturas-nomodal', args=[compra.id])
  
   
   

    static_path = settings.STATIC_ROOT
    img_path = os.path.join(static_path,'images','SAVIA_Logo.png')
    img_path2 = os.path.join(static_path,'images','logo_vordcab.jpg')
    image_base64 = get_image_base64(img_path)
    logo_v_base64 = get_image_base64(img_path2)
    # Crear el mensaje HTML
    html_message = f"""
    <html>
        <head>
            <meta charset="UTF-8">
        </head>
        <body style="font-family: Arial, sans-serif; color: #333; background-color: #f4f4f4; margin: 0; padding: 0;">
            <table width="100%" cellspacing="0" cellpadding="0" style="background-color: #f4f4f4; padding: 20px;">
                <tr>
                    <td align="center">
                        <table width="600px" cellspacing="0" cellpadding="0" style="background-color: #ffffff; padding: 20px; border-radius: 10px;">
                            <tr>
                                <td align="center">
                                    <img src="data:image/jpeg;base64,{logo_v_base64}" alt="Logo" style="width: 100px; height: auto;" />
                                </td>
                            </tr>
                            <tr>
                                <td style="padding: 20px;">
                                    <p style="font-size: 18px; text-align: justify;">
                                        <p>Estimado {factura.subido_por.staff.staff.first_name} {factura.subido_por.staff.staff.last_name},</p>
                                    </p>
                                    <p style="font-size: 16px; text-align: justify;">
                                        Estás recibiendo este correo porque tu factura subida el: <strong>{factura.fecha_subido}</strong> en la compra <strong>{factura.oc.folio}</strong> ha sido eliminada.</p>
                                    <p>Comentario:</p>
                                    {comentario}
                                    </p>
                                <p style="font-size: 16px; text-align: justify;">
                                    Att: {perfil.staff.staff.first_name} {perfil.staff.staff.last_name}
                                </p>
                                    <p style="text-align: center; margin: 20px 0;">
                                        <img src="data:image/png;base64,{image_base64}" alt="Imagen" style="width: 50px; height: auto; border-radius: 50%;" />
                                    </p>
                                    <p style="font-size: 14px; color: #999; text-align: justify;">
                                        Este mensaje ha sido automáticamente generado por SAVIA 2.0
                                    </p>
                                </td>
                            </tr>
                        </table>
                    </td>
                </tr>
            </table>
        </body>
    </html>
    """
    try:
        email = EmailMessage(
            f'Factura eliminada',
            body=html_message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[compra.creada_por.staff.staff.email],
            headers={'Content-Type': 'text/html'}
            )
        email.content_subtype = "html" # Importante para que se interprete como HTML
        if factura.factura_pdf:
            pdf_path = factura.factura_pdf.path
            if os.path.exists(pdf_path):  # Verificar si el archivo realmente existe
                with open(pdf_path, 'rb') as pdf_file:
                    email.attach(factura.factura_pdf.name, pdf_file.read(), 'application/pdf')
            else:
                print(f"El archivo PDF no se encuentra en la ruta: {pdf_path}")

        if factura.factura_xml:
            xml_path = factura.factura_xml.path
            if os.path.exists(xml_path):  # Verificar si el archivo realmente existe
                with open(xml_path, 'rb') as xml_file:
                    email.attach(factura.factura_xml.name, xml_file.read(), 'application/xml')
            else:
                print(f"El archivo XML no se encuentra en la ruta: {xml_path}")

        email.send()
        messages.success(request, f'La factura {factura.id} ha sido eliminada exitosamente')
    except (BadHeaderError, SMTPException, socket.gaierror) as e:
        error_message = f'La factura {factura.id} ha sido eliminada, pero el correo no ha sido enviado debido a un error: {e}'
        messages.success(request, error_message)
    factura.delete()

    # Redirigir a 'matriz-facturas-viaticos' con el parámetro `next` si existe
    if next_url:
        return redirect(f'{matriz_url}?next={next_url}')
    else:
        return redirect(matriz_url)
    

@perfil_seleccionado_required
@tipo_usuario_requerido('compras','proveedor_externo')
def complemento_eliminar(request, pk):
    pk_perfil = request.session.get('selected_profile_id')
    perfil = Profile.objects.get(id = pk_perfil)
    try:
        if perfil.tipo.nombre == "PROVEEDOR_EXTERNO":
            next_url = 'matriz-oc-proveedores'
            print(next_url)
            complemento = get_object_or_404(Complemento_Pago, id=pk, facturas__oc__proveedor__nombre = perfil.proveedor)
        else:
            #
            complemento = get_object_or_404(Complemento_Pago, id=pk)
            next_url = request.GET.get('next','matriz-compras')
    except Http404:
        messages.error(request, "No tienes acceso a esta orden de compra.")
        return redirect(next_url)

    complemento = Complemento_Pago.objects.get(id = pk)
    factura = complemento.facturas.first()
    comentario = request.POST.get('comentario')
    # Obtener el parámetro `next` de la URL
    next_url = request.GET.get('next', None)

    # Construir la URL de la matriz de facturas de viáticos
    matriz_url = reverse('matriz-complementos', args=[factura.id])

    static_path = settings.STATIC_ROOT
    img_path = os.path.join(static_path,'images','SAVIA_Logo.png')
    img_path2 = os.path.join(static_path,'images','logo_vordcab.jpg')
    image_base64 = get_image_base64(img_path)
    logo_v_base64 = get_image_base64(img_path2)
    # Crear el mensaje HTML
    html_message = f"""
    <html>
        <head>
            <meta charset="UTF-8">
        </head>
        <body style="font-family: Arial, sans-serif; color: #333; background-color: #f4f4f4; margin: 0; padding: 0;">
            <table width="100%" cellspacing="0" cellpadding="0" style="background-color: #f4f4f4; padding: 20px;">
                <tr>
                    <td align="center">
                        <table width="600px" cellspacing="0" cellpadding="0" style="background-color: #ffffff; padding: 20px; border-radius: 10px;">
                            <tr>
                                <td align="center">
                                    <img src="data:image/jpeg;base64,{logo_v_base64}" alt="Logo" style="width: 100px; height: auto;" />
                                </td>
                            </tr>
                            <tr>
                                <td style="padding: 20px;">
                                    <p style="font-size: 18px; text-align: justify;">
                                        <p>Estimado {complemento.subido_por.staff.staff.first_name} {complemento.subido_por.staff.staff.last_name},</p>
                                    </p>
                                    <p style="font-size: 16px; text-align: justify;">
                                        Estás recibiendo este correo porque tu complemento subido el: <strong>{complemento.fecha_subido}</strong> en la compra <strong>{factura.oc.folio}</strong> ha sido eliminado.</p>
                                    <p>Comentario:</p>
                                    {comentario}
                                    </p>
                                <p style="font-size: 16px; text-align: justify;">
                                    Att: {perfil.staff.staff.first_name} {perfil.staff.staff.last_name}
                                </p>
                                    <p style="text-align: center; margin: 20px 0;">
                                        <img src="data:image/png;base64,{image_base64}" alt="Imagen" style="width: 50px; height: auto; border-radius: 50%;" />
                                    </p>
                                    <p style="font-size: 14px; color: #999; text-align: justify;">
                                        Este mensaje ha sido automáticamente generado por SAVIA 2.0
                                    </p>
                                </td>
                            </tr>
                        </table>
                    </td>
                </tr>
            </table>
        </body>
    </html>
    """
    try:
        email = EmailMessage(
            f'Complemento eliminado',
            body=html_message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[factura.oc.creada_por.staff.staff.email],
            headers={'Content-Type': 'text/html'}
            )
        email.content_subtype = "html " # Importante para que se interprete como HTML
        if complemento.complemento_pdf:
            pdf_path = complemento.complemento_pdf.path
            if os.path.exists(pdf_path):  # Verificar si el archivo realmente existe
                with open(pdf_path, 'rb') as pdf_file:
                    email.attach(complemento.complemento_pdf.name, pdf_file.read(), 'application/pdf')
            else:
                print(f"El archivo PDF no se encuentra en la ruta: {pdf_path}")

        if complemento.complemento_xml:
            xml_path = complemento.complemento_xml.path
            if os.path.exists(xml_path):  # Verificar si el archivo realmente existe
                with open(xml_path, 'rb') as xml_file:
                    email.attach(complemento.complemento_xml.name, xml_file.read(), 'application/xml')
            else:
                print(f"El archivo XML no se encuentra en la ruta: {xml_path}")

        email.send()
        messages.success(request, f'El complemento de pago {complemento.id} ha sido eliminado exitosamente')
    except (BadHeaderError, SMTPException, socket.gaierror) as e:
        error_message = f'El complemento {complemento.id} ha sido eliminado, pero el correo no ha sido enviado debido a un error: {e}'
        messages.success(request, error_message)
    complemento.delete()

    # Redirigir a 'matriz-facturas-viaticos' con el parámetro `next` si existe
    if next_url:
        return redirect(f'{matriz_url}?next={next_url}')
    else:
        return redirect(matriz_url)

@perfil_seleccionado_required
def mis_gastos(request):
    pk_profile = request.session.get('selected_profile_id')
    usuario_original = Profile.objects.get(id = pk_profile)

    perfiles_consulta = [usuario_original.id]
    
    if usuario_original.sustituto:
        usuario_sustituido = Profile.objects.filter(staff = usuario_original.staff, tipo__subdirector = True, st_activo = True).first()
        if usuario_sustituido:
            perfiles_consulta.append(usuario_sustituido.id)

    gastos = Solicitud_Gasto.objects.filter(
        Q(staff_id__in = perfiles_consulta) |
        Q(colaborador_id__in = perfiles_consulta), 
        distrito = usuario_original.distritos, 
        complete=True
        ).distinct().order_by('-folio')
    
    myfilter = Solicitud_Gasto_Filter(request.GET,queryset=gastos,perfil=usuario_original,)
    gastos = myfilter.qs



    for gasto in gastos:
        articulos_gasto = Articulo_Gasto.objects.filter(gasto=gasto)

        proyectos = set()
        subproyectos = set()
        gasto.creado_reciente = (gasto.approbado_fecha2 >= timezone.now() - timedelta(days=30)) if gasto.approbado_fecha2 else True
        for articulo in articulos_gasto:
            if articulo.proyecto:
                proyectos.add(str(articulo.proyecto.nombre))
            if articulo.subproyecto:
                subproyectos.add(str(articulo.subproyecto.nombre))

        gasto.proyectos = ', '.join(proyectos)
        gasto.subproyectos = ', '.join(subproyectos)

    p = Paginator(gastos, 20)
    page = request.GET.get('page')
    gastos_list = p.get_page(page)

    if request.method =='POST' and 'btnExcel' in request.POST:
        return convert_excel_gasto(gastos)
    
    usuario_view = True
    #print('usuario_view:',usuario_view) 
    context= {
        'gastos':gastos,
        'myfilter':myfilter,
        'gastos_list': gastos_list,
        'usuario_view': usuario_view,
        }

    return render(request, 'tesoreria/mis_gastos.html',context)

@perfil_seleccionado_required
def mis_viaticos(request):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    if usuario.sustituto:
        usuario = Profile.objects.filter(staff = usuario.staff, tipo__subdirector = True, st_activo = True).first()
    
    viaticos = Solicitud_Viatico.objects.filter(Q(staff__staff = usuario.staff) |Q(colaborador__staff = usuario.staff), complete=True).order_by('-folio')
    myfilter = Solicitud_Viatico_Filter(request.GET, queryset=viaticos)
    viaticos = myfilter.qs



    for viatico in viaticos:
        viatico.creado_reciente = (viatico.approved_at2 >= timezone.now() - timedelta(days=30)) if viatico.approved_at2 else True

    p = Paginator(viaticos, 20)
    page = request.GET.get('page')
    viaticos_list = p.get_page(page)

    usuario_view = True
        
    context= {
        'viaticos':viaticos,
        'myfilter':myfilter,
        'viaticos_list': viaticos_list,
        'usuario_view': usuario_view,
        }

    return render(request, 'tesoreria/mis_viaticos.html',context)

@perfil_seleccionado_required
def mis_comprobaciones_gasto(request):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    año_actual = datetime.now().year
    año_anterior = año_actual - 1
    inicio = datetime(año_anterior, 1, 1)
    fin = datetime(año_actual, 12, 31, 23, 59, 59)

    print(año_actual)
    print(año_anterior)
    # QuerySet base (por usuario, fechas, autorizaciones, etc.)
    gastos = Solicitud_Gasto.objects.filter(
        Q(staff=usuario) | Q(colaborador=usuario),
        autorizar2=True,
        created_at__range=(inicio, fin),
        complete=True
    ).annotate(
        facturas_hechas=Count('facturas', filter=Q(facturas__hecho=True))
    ).order_by('-folio')
    
    #).annotate(total_facturas=Count('facturas', filter=Q(facturas__hecho=True)),autorizadas=Count(Case(When(Q(facturas__hecho=True), then=Value(1))))
    #            ).order_by('-folio')
    print('gastos:',gastos)
    
    myfilter = Solicitud_Gasto_Filter(request.GET, queryset=gastos)
    gastos = myfilter.qs

    
   
    suma = decimal.Decimal(0)
    total_monto_gastos = decimal.Decimal(0)
    total_todas_facturas = decimal.Decimal(0)
    for gasto in gastos:
        
        suma = decimal.Decimal('0')
       
        total_monto_gastos += gasto.get_total_solicitud
        for factura in gasto.facturas.all():
            if factura.archivo_xml and factura.hecho: 
                try:
                    if factura.emisor is not None:
                        suma += decimal.Decimal(factura.emisor['total'])
                except FileNotFoundError:
                    # Ignorar o registrar si el archivo XML no existe
                    pass
        gasto.suma_total_facturas = suma
        total_todas_facturas += gasto.suma_total_facturas

    p = Paginator(gastos, 25)
    page = request.GET.get('page')
    gastos_list = p.get_page(page)

    if request.method =='POST':
        if 'btnExcel' in request.POST:
            return convert_comprobacion_gastos_to_xls2(gastos, año_actual,total_todas_facturas,total_monto_gastos)
            
        if 'btnImprimir' in request.POST or 'btnCorreo' in request.POST:
            # Obtener los IDs de los gastos seleccionados
            ids = request.POST.getlist('gastos')
            print(ids)
            tabla_gastos = """
            <table border="1" cellpadding="6" cellspacing="0" style="border-collapse: collapse; font-size: 14px; width: 100%;">
                <thead style="background-color: #eaeaea;">
                    <tr>
                        <th>Folio</th>
                        <th>Monto Solicitado</th>
                        <th>Monto Comprobado</th>
                        <th>Diferencia</th>
                    </tr>
                </thead>
                <tbody>
            """
            gastos_enviar = Solicitud_Gasto.objects.filter(id__in=ids).prefetch_related('facturas', 'articulos')
            merger = PdfMerger()
            folios_gastos_enviados = []
           
            for gasto in gastos_enviar:
                # 1. Generar la carátula en memoria
                gasto.suma_total_facturas = decimal.Decimal(0)
                buffer = render_pdf_gasto(gasto.id)
                with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as temp_caratula:
                    temp_caratula.write(buffer.read())
                    caratula_path = temp_caratula.name
                merger.append(caratula_path)
                folios_gastos_enviados.append(str(gasto.folio))
                # 2. Comprobantes de pago (justo después de la carátula)
                for pago in gasto.pagosg.filter(hecho=True):
                    #print('esta entrando pago',pago)
                    if pago.comprobante_pago and os.path.exists(pago.comprobante_pago.path):
                        try:
                            merger.append(pago.comprobante_pago.path, import_outline=False)
                        except Exception as e:
                            print(f"Error al agregar comprobante de pago para gasto {gasto.folio}: {e}")

                suma = decimal.Decimal("0")
                for factura in gasto.facturas.all():
                    if not factura.archivo_xml or not factura.hecho:
                        continue

                    # Generar PDF directamente desde el XML
                    try:
                        buffer = cfdi_buffer(factura)

                        if buffer:
                            buffer.seek(0)

                            # Agregar el PDF generado al documento consolidado
                            merger.append(buffer, import_outline=False)

                    except Exception as e:
                        print(f"Error al generar PDF desde XML para factura {factura.id}: {e}")

                    # Calcular monto comprobado
                    try:
                        if factura.emisor is not None:
                            suma += decimal.Decimal(str(factura.emisor["total"]))

                    except (KeyError, TypeError, ValueError, InvalidOperation):
                        pass

                gasto.suma_total_facturas = suma
                comprobado = gasto.suma_total_facturas
                monto = gasto.get_total_solicitud  # o gasto.monto si lo prefieres
                diferencia = comprobado - monto
                tabla_gastos += f"""
                    <tr>
                        <td>{gasto.folio}</td>
                        <td>${monto:,.2f}</td>
                        <td>${comprobado:,.2f}</td>
                        <td style="color: {'green' if diferencia > 0 else 'red' if diferencia < 0 else 'black'};">
                            ${diferencia:,.2f}
                        </td>
                    </tr>
                """


                 # ⚠️ Salimos del bucle antes de escribir o cerrar
            if not merger.pages:
                merger.close()
                messages.warning(request, "Debes seleccionar al menos un gasto para generar la comprobación.")
                return redirect(request.path)

           
           
            if 'btnImprimir' in request.POST:
                tipo = 'gasto'
                acuse_buffer = generar_acuse_recibo(usuario, gastos_enviar, tipo)
                with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as temp_acuse:
                    temp_acuse.write(acuse_buffer.read())
                    acuse_path = temp_acuse.name
                merger.append(acuse_path)
            
            
            with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as temp_file:
                merger.write(temp_file.name)
                temp_file_path = temp_file.name

           
            merger.close()
            print('temp_file_path:', temp_file_path)
            if 'btnImprimir' in request.POST:
                #return FileResponse(open(temp_file_path, 'rb'), content_type='application/pdf')
                # Guarda la ruta del archivo temporal en la sesión
                request.session['temp_pdf_path'] = temp_file_path
                return redirect('mostrar-pdf')
            if 'btnCorreo' in request.POST:
                # 2. Leer el contenido del archivo temporal
                with open(temp_file_path, 'rb') as f:
                    contenido_pdf = f.read()
                nombre_archivo = f"Comprobacion_gastos_{'_'.join(folios_gastos_enviados)}.pdf"
                static_path = settings.STATIC_ROOT
                img_path = os.path.join(static_path,'images','SAVIA_Logo.png')
                img_path2 = os.path.join(static_path,'images','logo_vordcab.jpg')
                image_base64 = get_image_base64(img_path)
                logo_v_base64 = get_image_base64(img_path2)
                html_message = f"""
                <html>
                    <head>
                        <meta charset="UTF-8">
                    </head>
                    <body style="font-family: Arial, sans-serif; color: #333; background-color: #f4f4f4; margin: 0; padding: 0;">
                        <table width="100%" cellspacing="0" cellpadding="0" style="background-color: #f4f4f4; padding: 20px;">
                            <tr>
                                <td align="center">
                                    <table width="600px" cellspacing="0" cellpadding="0" style="background-color: #ffffff; padding: 20px; border-radius: 10px;">
                                        <tr>
                                            <td align="center">
                                                <img src="data:image/jpeg;base64,{logo_v_base64}" alt="Logo" style="width: 100px; height: auto;" />
                                            </td>
                                        </tr>
                                        <tr>
                                            <td style="padding: 20px;">
                                                <p style="font-size: 18px; text-align: justify;">
                                                    A quien corresponda,
                                                </p>
                                                <p style="font-size: 18px; text-align: justify;">
                                                    Adjunto la comprobación de gastos de los siguientes folios: {', '.join(folios_gastos_enviados)},
                                                </p>
                                            </td>
                                        </tr>
                                        <tr>
                                            <td style="padding: 20px;">
                                            {tabla_gastos}
                                            </td>
                                        </tr>
                                    </table>
                                    <table width="600px" cellspacing="0" cellpadding="0" style="background-color: #ffffff; padding: 20px; border-radius: 10px;">
                                        <tr>
                                            <td>
                                                <p style="font-size: 18px; text-align: justify;">
                                                Atte.
                                                </p>
                                                <p style="font-size: 18px; text-align: justify;">
                                                {request.user.get_full_name()}
                                                </p>
                                                <p style="text-align: center; margin: 20px 0;">
                                                    <img src="data:image/png;base64,{image_base64}" alt="Imagen" style="width: 50px; height: auto; border-radius: 50%;" />
                                                </p>
                                                <p style="font-size: 14px; color: #999; text-align: justify;">
                                                    Este mensaje ha sido generado por SAVIA 2.0
                                                </p>
                                            </td>
                                        </tr>
                                    </table>
                                </td>
                            </tr>
                        </table>
                    </body>
                </html>
                """
                # Lista base con el remitente y alguien más si quieres
                correos = [request.user.email]
                #otros_correos = []
                # Si se marcó el checkbox de RH
                if request.POST.get('enviarRH'):
                    personal_rh = Profile.objects.filter(tipo__rh=True, distritos=usuario.distritos, st_activo = True, tipo__documentos = True)
                    for persona in personal_rh:
                        if persona.staff.staff.email:
                            correos.append(persona.staff.staff.email)

                # Si se marcó el checkbox de contabilidad y tesorería
                if request.POST.get('enviarContabilidad'):
                    personal_ct = Profile.objects.filter(tipo__tesoreria=True, tipo__rh = False, distritos=usuario.distritos, st_activo = True, tipo__documentos = True)
                    for persona in personal_ct:
                        if persona.staff.staff.email:
                            correos.append(persona.staff.staff.email)

                # Elimina duplicados
                correos = list(set(correos))
                print('correos:',correos)
                email = EmailMessage(
                subject=f"Comprobación de Gastos - {request.user.get_full_name()} - G{', '.join(folios_gastos_enviados)}",
                body=html_message,
                from_email=settings.DEFAULT_FROM_EMAIL,
                to = correos,   
                headers={'Content-Type': 'text/html'}
            )
            email.attach(nombre_archivo, contenido_pdf, 'application/pdf')
            # Adjuntar los XMLs de las facturas
            # Adjuntar XML y PDF generado para cada CFDI
            # Adjuntar únicamente los XML originales
            for gasto in gastos_enviar:
                for factura in gasto.facturas.all():

                    if not factura.archivo_xml or not factura.hecho:
                        continue

                    try:
                        with factura.archivo_xml.open("rb") as archivo:
                            contenido_xml = archivo.read()

                        nombre_xml = (f"G{gasto.folio}_F{factura.uuid or factura.id}.xml")

                        email.attach(nombre_xml, contenido_xml, "application/xml")

                    except Exception as e:
                        print(f"Error adjuntando XML {factura.id}: {type(e).__name__}: {e}")

            email.content_subtype = "html"
            email.send()
                        
            messages.success(request, "El correo fue enviado exitosamente.")
            return redirect('mis-comprobaciones-gasto')
        
    
    context= {
        'gastos':gastos,
        'total_todas_facturas':total_todas_facturas,
        'total_monto_gastos':total_monto_gastos,
        'año_actual':str(año_actual),
        'año_anterior':str(año_anterior),
        'myfilter':myfilter,
        'gastos_list': gastos_list,
        }

    return render(request, 'tesoreria/mis_comprobaciones_gasto.html',context)

@perfil_seleccionado_required
def mis_comprobaciones_viaticos(request):
    pk_profile = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id = pk_profile)
    año_actual = datetime.now().year
    año_anterior = año_actual - 1
    inicio = datetime(año_anterior, 1, 1)
    fin = datetime(año_actual, 12, 31, 23, 59, 59)



    viaticos = Solicitud_Viatico.objects.filter(
        Q(staff=usuario) | Q(colaborador=usuario),
        autorizar2=True,
        created_at__range=(inicio, fin),
        complete=True
    ).annotate(
        total_facturas=Count('facturas', filter=Q(facturas__hecho=True))                    
    ).order_by('-folio')
    print(viaticos)
    suma = decimal.Decimal(0)
    total_monto_viaticos = decimal.Decimal(0)
    total_todas_facturas = decimal.Decimal(0)
    for viatico in viaticos:
        suma = decimal.Decimal('0')
        total_monto_viaticos += viatico.get_total
        for factura in viatico.facturas.all():
            if factura.factura_xml and factura.hecho: 
                try:
                    if factura.emisor is not None:
                        suma += decimal.Decimal(factura.emisor['total'])
                except FileNotFoundError:
                    # Ignorar o registrar si el archivo XML no existe
                    pass
        viatico.suma_total_facturas = suma
        total_todas_facturas += viatico.suma_total_facturas

    
    if request.method =='POST':
        if 'btnExcel' in request.POST:
            return convert_comprobacion_viaticos_to_xls2(viaticos, año_actual,total_todas_facturas,total_monto_viaticos)
        if 'btnImprimir' in request.POST or 'btnCorreo' in request.POST:
            # Obtener los IDs de los gastos seleccionados
            ids = request.POST.getlist('gastos')
            print(ids)
            tabla_viaticos = """
            <table border="1" cellpadding="6" cellspacing="0" style="border-collapse: collapse; font-size: 14px; width: 100%;">
                <thead style="background-color: #eaeaea;">
                    <tr>
                        <th>Folio</th>
                        <th>Monto Solicitado</th>
                        <th>Monto Comprobado</th>
                        <th>Diferencia</th>
                    </tr>
                </thead>
                <tbody>
            """
            viaticos_enviar = Solicitud_Viatico.objects.filter(id__in=ids).prefetch_related('facturas', 'conceptos')
            merger = PdfMerger()
            folios_viaticos_enviados = []
           
            for viatico in viaticos_enviar:
                # 1. Generar la carátula en memoria
                buffer =generar_pdf_viatico(viatico.id) # >>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>><
                with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as temp_caratula:
                    temp_caratula.write(buffer.read())
                    caratula_path = temp_caratula.name
                merger.append(caratula_path)
                folios_viaticos_enviados.append(str(viatico.folio))
                # 2. Comprobantes de pago (justo después de la carátula)
                for pago in viatico.pagosv.filter(hecho=True):
                    #print('esta entrando pago',pago)
                    if pago.comprobante_pago and os.path.exists(pago.comprobante_pago.path):
                        try:
                            merger.append(pago.comprobante_pago.path, import_outline=False)
                        except Exception as e:
                            print(f"Error al agregar comprobante de pago para gasto {viatico.folio}: {e}")

                suma = 0
                for factura in viatico.facturas.all():
                    
                    if factura.factura_pdf and factura.hecho: 
                        path = factura.factura_pdf.path
                        if os.path.exists(path):  # ✅ Validación que te faltó
                            merger.append(path)
                        else:
                            print(f"Archivo no encontrado: {path}")
                    elif factura.factura_xml and factura.hecho:
                        try:
                            buffer = crear_pdf_cfdi_buffer(factura)  # <-- aquí llamas a tu función que genera el PDF desde XML
                            with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as temp_pdf:
                                temp_pdf.write(buffer.read())
                                temp_pdf.flush()
                                merger.append(temp_pdf.name, import_outline=False)
                        except Exception as e:
                            print(f"Error al generar PDF desde XML para factura {factura.id}: {str(e)}") 

                    if factura.factura_xml and factura.hecho: 
                        try:
                            if factura.emisor is not None:
                                suma += decimal.Decimal(factura.emisor['total'])
                        except FileNotFoundError:
                            # Ignorar o registrar si el archivo XML no existe
                            pass
                        viatico.suma_total_facturas = suma    
                    
                    
                
                comprobado = viatico.suma_total_facturas
                monto = viatico.get_total  # o gasto.monto si lo prefieres
                diferencia = comprobado - monto
                tabla_viaticos += f"""
                    <tr>
                        <td>{viatico.folio}</td>
                        <td>${monto:,.2f}</td>
                        <td>${comprobado:,.2f}</td>
                        <td style="color: {'green' if diferencia > 0 else 'red' if diferencia < 0 else 'black'};">
                            ${diferencia:,.2f}
                        </td>
                    </tr>
                """


                 # ⚠️ Salimos del bucle antes de escribir o cerrar
            if not merger.pages:
                merger.close()
                messages.warning(request, "Debes seleccionar al menos un gasto para generar la comprobación.")
                return redirect(request.path)

           
           
            if 'btnImprimir' in request.POST:
                tipo = 'viatico'
                acuse_buffer = generar_acuse_recibo(usuario, viaticos_enviar, tipo)
                with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as temp_acuse:
                    temp_acuse.write(acuse_buffer.read())
                    acuse_path = temp_acuse.name
                merger.append(acuse_path)
            
            
            with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as temp_file:
                merger.write(temp_file.name)
                temp_file_path = temp_file.name

           
            merger.close()
            print('temp_file_path:', temp_file_path)
            if 'btnImprimir' in request.POST:
                #return FileResponse(open(temp_file_path, 'rb'), content_type='application/pdf')
                # Guarda la ruta del archivo temporal en la sesión
                request.session['temp_pdf_path'] = temp_file_path
                return redirect('mostrar-pdf')
            if 'btnCorreo' in request.POST:
                # 2. Leer el contenido del archivo temporal
                with open(temp_file_path, 'rb') as f:
                    contenido_pdf = f.read()
                nombre_archivo = f"Comprobacion_viaticos_{'_'.join(folios_viaticos_enviados)}.pdf"
                static_path = settings.STATIC_ROOT
                img_path = os.path.join(static_path,'images','SAVIA_Logo.png')
                img_path2 = os.path.join(static_path,'images','logo_vordcab.jpg')
                image_base64 = get_image_base64(img_path)
                logo_v_base64 = get_image_base64(img_path2)
                html_message = f"""
                <html>
                    <head>
                        <meta charset="UTF-8">
                    </head>
                    <body style="font-family: Arial, sans-serif; color: #333; background-color: #f4f4f4; margin: 0; padding: 0;">
                        <table width="100%" cellspacing="0" cellpadding="0" style="background-color: #f4f4f4; padding: 20px;">
                            <tr>
                                <td align="center">
                                    <table width="600px" cellspacing="0" cellpadding="0" style="background-color: #ffffff; padding: 20px; border-radius: 10px;">
                                        <tr>
                                            <td align="center">
                                                <img src="data:image/jpeg;base64,{logo_v_base64}" alt="Logo" style="width: 100px; height: auto;" />
                                            </td>
                                        </tr>
                                        <tr>
                                            <td style="padding: 20px;">
                                                <p style="font-size: 18px; text-align: justify;">
                                                    A quien corresponda,
                                                </p>
                                                <p style="font-size: 18px; text-align: justify;">
                                                    Adjunto la comprobación de viáticos de los siguientes folios: {', '.join(folios_viaticos_enviados)},
                                                </p>
                                            </td>
                                        </tr>
                                        <tr>
                                            <td style="padding: 20px;">
                                            {tabla_viaticos}
                                            </td>
                                        </tr>
                                    </table>
                                    <table width="600px" cellspacing="0" cellpadding="0" style="background-color: #ffffff; padding: 20px; border-radius: 10px;">
                                        <tr>
                                            <td>
                                                <p style="font-size: 18px; text-align: justify;">
                                                Atte.
                                                </p>
                                                <p style="font-size: 18px; text-align: justify;">
                                                {request.user.get_full_name()}
                                                </p>
                                                <p style="text-align: center; margin: 20px 0;">
                                                    <img src="data:image/png;base64,{image_base64}" alt="Imagen" style="width: 50px; height: auto; border-radius: 50%;" />
                                                </p>
                                                <p style="font-size: 14px; color: #999; text-align: justify;">
                                                    Este mensaje ha sido generado por SAVIA 2.0
                                                </p>
                                            </td>
                                        </tr>
                                    </table>
                                </td>
                            </tr>
                        </table>
                    </body>
                </html>
                """
                # Lista base con el remitente y alguien más si quieres
                correos = [request.user.email]
                #otros_correos = []
                # Si se marcó el checkbox de RH
                if request.POST.get('enviarRH'):
                    personal_rh = Profile.objects.filter(tipo__rh=True, distritos=usuario.distritos, st_activo = True, tipo__documentos = True)
                    for persona in personal_rh:
                        if persona.staff.staff.email:
                            correos.append(persona.staff.staff.email)

                # Si se marcó el checkbox de contabilidad y tesorería
                if request.POST.get('enviarContabilidad'):
                    personal_ct = Profile.objects.filter(tipo__tesoreria=True, tipo__rh = False, distritos=usuario.distritos, st_activo = True, tipo__documentos = True)
                    for persona in personal_ct:
                        if persona.staff.staff.email:
                            correos.append(persona.staff.staff.email)

                # Elimina duplicados
                correos = list(set(correos))
                print('correos:',correos)
                email = EmailMessage(
                subject=f"Comprobación de Viáticos - {request.user.get_full_name()} - G{', '.join(folios_viaticos_enviados)}",
                body=html_message,
                from_email=settings.DEFAULT_FROM_EMAIL,
                to = correos,   
                headers={'Content-Type': 'text/html'}
            )
            email.attach(nombre_archivo, contenido_pdf, 'application/pdf')
            # Adjuntar los XMLs de las facturas
            for viatico in viaticos_enviar:
                for factura in viatico.facturas.all():
                    if factura.factura_xml and factura.hecho:
                        try:
                            path = factura.factura_xml.path
                            if os.path.exists(path):
                                nombre_xml = f"V{viatico.folio}_F{factura.uuid}.xml"
                                with open(path, 'rb') as f:
                                    email.attach(nombre_xml, f.read(), 'application/xml')
                            else:
                                print(f"XML no encontrado: {path}")
                        except Exception as e:
                            print(f"Error al adjuntar XML: {e}")
            email.content_subtype = "html"
            email.send()

            messages.success(request, "El correo fue enviado exitosamente.")
            return redirect('mis-comprobaciones-gasto')
    

    context= {
        'viaticos':viaticos,
        'total_todas_facturas':total_todas_facturas,
        'total_monto_viaticos':total_monto_viaticos,
        'año_actual':str(año_actual),
        'año_anterior':str(año_anterior),
        #'myfilter':myfilter,
        }

    return render(request, 'tesoreria/mis_comprobaciones_viaticos.html',context)

#@perfil_seleccionado_required
def mostrar_pdf(request):
    pdf_path = request.session.get('temp_pdf_path')

    if not pdf_path or not os.path.exists(pdf_path):
        return HttpResponse("Archivo PDF no encontrado.", status=404)

    return FileResponse(open(pdf_path, 'rb'), content_type='application/pdf')


def convert_comprobacion_gastos_to_xls2(entradas, año_actual, total_todas_facturas, total_monto_gastos):
    # Crea un objeto BytesIO para guardar el archivo Excel
    output = BytesIO()

    # Crea un libro de trabajo y añade una hoja
    workbook = xlsxwriter.Workbook(output, {'in_memory': True})
    worksheet = workbook.add_worksheet("Mis_gastos_" + str(año_actual))

     
    date_format = workbook.add_format({'num_format': 'dd/mm/yyyy'})
    # Define los estilos
    head_style = workbook.add_format({'bold': True, 'font_color': 'FFFFFF', 'bg_color': '333366', 'font_name': 'Arial', 'font_size': 11})
    body_style = workbook.add_format({'font_name': 'Calibri', 'font_size': 10})
    money_style = workbook.add_format({'num_format': '$ #,##0.00', 'font_name': 'Calibri', 'font_size': 10})
    date_style = workbook.add_format({'num_format': 'dd/mm/yyyy', 'font_name': 'Calibri', 'font_size': 10})
    percent_style = workbook.add_format({'num_format': '0.00%', 'font_name': 'Calibri', 'font_size': 10})
    messages_style = workbook.add_format({'font_name':'Arial Narrow', 'font_size':11})

    #columns = ['Folio Solicitud', 'Solicitante', 'Almacenista','Proyecto', 'Subproyecto', 'Fecha creación','Productos','Tipo','Autorizada','Fecha autorización','Comentario']
    columns = ['Folio Gasto','Comentario', 'Solicitante', 'Importe','Monto XML',]

    columna_max = len(columns)+2

    worksheet.write(0, columna_max - 1, 'Reporte Creado Automáticamente por SAVIA 2.0 Vordcab. UH', messages_style)
    worksheet.write(1, columna_max - 1, 'Software desarrollado por Grupo Vordcab S.A. de C.V.', messages_style)
    worksheet.write(2, columna_max - 1, 'Monto total de facturas:', messages_style)
    worksheet.write(2, columna_max, total_todas_facturas, messages_style)
    worksheet.write(3, columna_max - 1, 'Monto total de importe: ', messages_style)
    worksheet.write(3, columna_max, total_monto_gastos, messages_style)
    worksheet.set_column(columna_max - 1, columna_max, 30)  # Ajusta el ancho de las columnas nuevas

    for i, column in enumerate(columns):
        worksheet.write(0, i, column, head_style)
        worksheet.set_column(i, i, 15)  # Ajusta el ancho de las columnas

    row_num = 0
    for gasto in entradas:
        row_num += 1
        # Crear la lista de productos con nombre y cantidad
        #productos_lista = [
        #    f"{producto['producto__producto__nombre']} (Cantidad: {producto['cantidad']})"
        #    for producto in dev.solicitud.productos.values('producto__producto__nombre', 'cantidad')
        #]
        # Unir la lista en una cadena
        #productos_str = ", ".join(productos_lista)

        row = [
            gasto.folio,
            gasto.comentario,
            f"{gasto.staff.staff.staff.first_name} {gasto.staff.staff.staff.last_name}",
            gasto.get_total_solicitud,
            gasto.suma_total_facturas,
        ]
        
        for col_num, cell_value in enumerate(row):
        # Define el formato por defecto
            cell_format = body_style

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
    response['Content-Disposition'] = f'attachment; filename=Mis_gastos_{año_actual} {dt.date.today()}.xlsx'

      # Establecer una cookie para indicar que la descarga ha iniciado
    response.set_cookie('descarga_iniciada', 'true', max_age=20)  # La cookie expira en 20 segundos
    output.close()
    return response

def convert_comprobacion_viaticos_to_xls2(entradas, año_actual, total_todas_facturas, total_monto_viaticos):
    # Crea un objeto BytesIO para guardar el archivo Excel
    output = BytesIO()

    # Crea un libro de trabajo y añade una hoja
    workbook = xlsxwriter.Workbook(output, {'in_memory': True})
    worksheet = workbook.add_worksheet("Mis_viaticos_" + str(año_actual))

     
    date_format = workbook.add_format({'num_format': 'dd/mm/yyyy'})
    # Define los estilos
    head_style = workbook.add_format({'bold': True, 'font_color': 'FFFFFF', 'bg_color': '333366', 'font_name': 'Arial', 'font_size': 11})
    body_style = workbook.add_format({'font_name': 'Calibri', 'font_size': 10})
    money_style = workbook.add_format({'num_format': '$ #,##0.00', 'font_name': 'Calibri', 'font_size': 10})
    date_style = workbook.add_format({'num_format': 'dd/mm/yyyy', 'font_name': 'Calibri', 'font_size': 10})
    percent_style = workbook.add_format({'num_format': '0.00%', 'font_name': 'Calibri', 'font_size': 10})
    messages_style = workbook.add_format({'font_name':'Arial Narrow', 'font_size':11})

    #columns = ['Folio Solicitud', 'Solicitante', 'Almacenista','Proyecto', 'Subproyecto', 'Fecha creación','Productos','Tipo','Autorizada','Fecha autorización','Comentario']
    columns = ['Folio Viatico','Motivo', 'Solicitante', 'Importe','Monto XML',]

    columna_max = len(columns)+2

    worksheet.write(0, columna_max - 1, 'Reporte Creado Automáticamente por SAVIA 2.0 Vordcab. UH', messages_style)
    worksheet.write(1, columna_max - 1, 'Software desarrollado por Grupo Vordcab S.A. de C.V.', messages_style)
    worksheet.write(2, columna_max - 1, 'Monto total de facturas:', messages_style)
    worksheet.write(2, columna_max, total_todas_facturas, messages_style)
    worksheet.write(3, columna_max - 1, 'Monto total de importe: ', messages_style)
    worksheet.write(3, columna_max, total_monto_viaticos, messages_style)
    worksheet.set_column(columna_max - 1, columna_max, 30)  # Ajusta el ancho de las columnas nuevas

    for i, column in enumerate(columns):
        worksheet.write(0, i, column, head_style)
        worksheet.set_column(i, i, 15)  # Ajusta el ancho de las columnas

    row_num = 0
    for viatico in entradas:
        row_num += 1
        # Crear la lista de productos con nombre y cantidad
        #productos_lista = [
        #    f"{producto['producto__producto__nombre']} (Cantidad: {producto['cantidad']})"
        #    for producto in dev.solicitud.productos.values('producto__producto__nombre', 'cantidad')
        #]
        # Unir la lista en una cadena
        #productos_str = ", ".join(productos_lista)

        row = [
            viatico.folio,
            viatico.motivo,
            f"{viatico.staff.staff.staff.first_name} {viatico.staff.staff.staff.last_name}",
            viatico.get_total,
            viatico.suma_total_facturas,
        ]
        
        for col_num, cell_value in enumerate(row):
        # Define el formato por defecto
            cell_format = body_style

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
    response['Content-Disposition'] = f'attachment; filename=Mis_viaticos_{año_actual} {dt.date.today()}.xlsx'
      # Establecer una cookie para indicar que la descarga ha iniciado
    response.set_cookie('descarga_iniciada', 'true', max_age=20)  # La cookie expira en 20 segundos
    output.close()
    return response

def convert_excel_matriz_compras_autorizadas(compras):
    response= HttpResponse(content_type = "application/ms-excel")
    response['Content-Disposition'] = 'attachment; filename = Pendientes_de_pago_' + str(dt.date.today())+'.xlsx'
    wb = Workbook()
    ws = wb.create_sheet(title='Compras Autorizadas')
    #Comenzar en la fila 1
    row_num = 1

    #Create heading style and adding to workbook | Crear el estilo del encabezado y agregarlo al Workbook
    head_style = NamedStyle(name = "head_style")
    head_style.font = Font(name = 'Arial', color = '00FFFFFF', bold = True, size = 11)
    head_style.fill = PatternFill("solid", fgColor = '00003366')
    wb.add_named_style(head_style)
    #Create body style and adding to workbook
    body_style = NamedStyle(name = "body_style")
    body_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(body_style)
    #Create messages style and adding to workbook
    messages_style = NamedStyle(name = "mensajes_style")
    messages_style.font = Font(name="Arial Narrow", size = 11)
    wb.add_named_style(messages_style)
    #Create date style and adding to workbook
    date_style = NamedStyle(name='date_style', number_format='DD/MM/YYYY')
    date_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(date_style)
    money_style = NamedStyle(name='money_style', number_format='$ #,##0.00')
    money_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(money_style)
    money_resumen_style = NamedStyle(name='money_resumen_style', number_format='$ #,##0.00')
    money_resumen_style.font = Font(name ='Calibri', size = 14, bold = True)
    wb.add_named_style(money_resumen_style)
    percent_style = NamedStyle(name='percent_style', number_format='0.00%')
    percent_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(percent_style)

    columns = ['Folio','Fecha Autorización','Proyecto','Subproyecto','Distrito','Proveedor','C. Pago',
               'Importe', 'Moneda','Tipo de cambio','Total en Pesos','Fecha Creación','Recibida']

    for col_num in range(len(columns)):
        (ws.cell(row = row_num, column = col_num+1, value=columns[col_num])).style = head_style
        ws.column_dimensions[get_column_letter(col_num + 1)].width = 16
        if col_num == 5: #Columna del proveedor
            ws.column_dimensions[get_column_letter(col_num + 1)].width = 30
        if col_num == 2:
            ws.column_dimensions[get_column_letter(col_num + 1)].width = 20

    columna_max = len(columns)+2

    # Agregar los mensajes
    ws.cell(column = columna_max, row = 1, value='{Reporte Creado Automáticamente por SAVIA 2.0. UH}').style = messages_style
    ws.cell(column = columna_max, row = 2, value='{Software desarrollado por Vordcab S.A. de C.V.}').style = messages_style
    ws.column_dimensions[get_column_letter(columna_max)].width = 30

    # Agregar los encabezados de las nuevas columnas debajo de los mensajes
    ws.cell(row=3, column = columna_max, value="Total de OC's").style = head_style
    ws.cell(row=4, column = columna_max, value="Sumatoria de Pagos Pendientes").style = head_style
   

    # Asumiendo que las filas de datos comienzan en la fila 2 y terminan en row_num
    ws.cell(row=3, column=columna_max + 1, value=f"=COUNTA(A:A)-1").style = body_style
    ws.cell(row=4, column=columna_max + 1, value=f"=SUM(K:K)").style = money_resumen_style
  
    
   
    
    for compra in compras:
        row_num = row_num + 1    
        #productos = ArticuloComprado.objects.filter(oc = compra)

        # Unir los nombres de los productos en una sola cadena separada por comas
        #productos_texto = ', '.join([producto.nombre for producto in productos])
        # Manejar autorizado_at_2
        if compra.autorizado_at_2 and isinstance(compra.autorizado_at_2, datetime):
        # Si autorizado_at_2 es timezone-aware, conviértelo a timezone-naive
            autorizado_at_2_naive = compra.autorizado_at_2.astimezone(pytz.utc).replace(tzinfo=None)
        else:
            autorizado_at_2_naive = ''
        
        # Manejar created_at
        if compra.created_at and isinstance(compra.created_at, datetime):
        # Si created_at es timezone-aware, conviértelo a timezone-naive
            created_at_naive = compra.created_at.astimezone(pytz.utc).replace(tzinfo=None)
        else:
            created_at_naive = ''

        recibida = "Recibida" if compra.entrada_completa else "No Recibida"

        row = [
            compra.folio,
            autorizado_at_2_naive,
            compra.req.orden.proyecto.nombre,
            compra.req.orden.subproyecto.nombre,
            compra.req.orden.distrito.nombre,
            compra.proveedor.nombre.razon_social,
            compra.cond_de_pago.nombre,
            compra.costo_plus_adicionales,
            compra.moneda.nombre,
            compra.tipo_de_cambio if compra.tipo_de_cambio else '',
            f'=IF(J{row_num}="",H{row_num},H{row_num}*J{row_num})',  # Calcula total en pesos usando la fórmula de Excel
            created_at_naive,
            recibida,
        ]

    
        for col_num in range(len(row)):
            (ws.cell(row = row_num, column = col_num+1, value=str(row[col_num]))).style = body_style
            if col_num == 1 or col_num == 11:
                (ws.cell(row = row_num, column = col_num+1, value=row[col_num])).style = date_style
            if col_num == 7 or col_num == 9 or col_num == 10:
                (ws.cell(row = row_num, column = col_num+1, value=row[col_num])).style = money_style
       
    
    sheet = wb['Sheet']
    wb.remove(sheet)
    wb.save(response)
    response.set_cookie('descarga_iniciada', 'true', max_age=20)  # La cookie expira en 20 segundos
    return(response)

def convert_excel_matriz_tiempo_proceso(compras):
    response= HttpResponse(content_type = "application/ms-excel")
    response['Content-Disposition'] = 'attachment; filename = Tiempos_proceso_sol-oc' + str(dt.date.today())+'.xlsx'
    wb = Workbook()
    ws = wb.create_sheet(title='Compras Autorizadas')
    #Comenzar en la fila 1
    row_num = 1

    #Create heading style and adding to workbook | Crear el estilo del encabezado y agregarlo al Workbook
    head_style = NamedStyle(name = "head_style")
    head_style.font = Font(name = 'Arial', color = '00FFFFFF', bold = True, size = 11)
    head_style.fill = PatternFill("solid", fgColor = '00003366')
    wb.add_named_style(head_style)
    #Create body style and adding to workbook
    body_style = NamedStyle(name = "body_style")
    body_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(body_style)
    #Create messages style and adding to workbook
    messages_style = NamedStyle(name = "mensajes_style")
    messages_style.font = Font(name="Arial Narrow", size = 11)
    wb.add_named_style(messages_style)
    #Create date style and adding to workbook
    date_style = NamedStyle(name='date_style', number_format='DD/MM/YYYY')
    date_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(date_style)
    money_style = NamedStyle(name='money_style', number_format='$ #,##0.00')
    money_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(money_style)
    money_resumen_style = NamedStyle(name='money_resumen_style', number_format='$ #,##0.00')
    money_resumen_style.font = Font(name ='Calibri', size = 14, bold = True)
    wb.add_named_style(money_resumen_style)
    percent_style = NamedStyle(name='percent_style', number_format='0.00%')
    percent_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(percent_style)

    columns = ['Folio OC','Folio Req','Folio Sol','Distrito','Fecha Creación Sol','Fecha Autorización Sol', 'Fecha Creación Req',
               'Fecha Autorización Req','Fecha Creación OC','Fecha Autorización OC','Fecha Autorización OC 2','Tiempo Autorización Sol (horas)',
               'Tiempo Proceso Req (horas)', 'Tiempo Autorización Req (horas)', 'Tiempo Proceso OC (horas)', 'Tiempo Proceso OC Autorización 1 (horas)',
               'Tiempo OC Autorización 2 (horas)', 'Total',
               ]

    for col_num in range(len(columns)):
        (ws.cell(row = row_num, column = col_num+1, value=columns[col_num])).style = head_style
        ws.column_dimensions[get_column_letter(col_num + 1)].width = 16
        if col_num == 5: #Columna del proveedor
            ws.column_dimensions[get_column_letter(col_num + 1)].width = 30
        if col_num == 2:
            ws.column_dimensions[get_column_letter(col_num + 1)].width = 20

    columna_max = len(columns)+2

    # Agregar los mensajes
    ws.cell(column = columna_max, row = 1, value='{Reporte Creado Automáticamente por SAVIA 2.0. UH}').style = messages_style
    ws.cell(column = columna_max, row = 2, value='{Software desarrollado por Vordcab S.A. de C.V.}').style = messages_style
    ws.column_dimensions[get_column_letter(columna_max)].width = 30

    # Agregar los encabezados de las nuevas columnas debajo de los mensajes
    ws.cell(row=3, column = columna_max, value="Total de OC's").style = head_style
    #ws.cell(row=4, column = columna_max, value="Sumatoria de Pagos Pendientes").style = head_style
   

    # Asumiendo que las filas de datos comienzan en la fila 2 y terminan en row_num
    ws.cell(row=3, column=columna_max + 1, value=f"=COUNTA(A:A)-1").style = body_style
    #ws.cell(row=4, column=columna_max + 1, value=f"=SUM(R:R)").style = money_resumen_style
    
    for compra in compras:
        row_num = row_num + 1    
       
        if compra.autorizado_at_2 and isinstance(compra.autorizado_at_2, datetime):
        # Si autorizado_at_2 es timezone-aware, conviértelo a timezone-naive
            autorizado_at_2_naive = compra.autorizado_at_2.astimezone(pytz.utc).replace(tzinfo=None)
        else:
            autorizado_at_2_naive = ''
        
        # Manejar created_at
        if compra.created_at and isinstance(compra.created_at, datetime):
        # Si created_at es timezone-aware, conviértelo a timezone-naive
            created_at_naive = compra.created_at.astimezone(pytz.utc).replace(tzinfo=None)
        else:
            created_at_naive = ''

        fecha_creacion_orden = (
            localtime(compra.req.orden.created_at).date()
            if compra.req.orden and compra.req.orden.created_at
            else ''
)
        row = [
            compra.folio,
            compra.req.folio,
            compra.req.orden.folio,
            compra.req.orden.distrito.nombre,
            fecha_creacion_orden,
            compra.req.orden.approved_at.date() if compra.req.orden.approved_at  else '',
            compra.req.created_at.date() if compra.req.created_at else '',
            compra.req.approved_at,
            created_at_naive.date(),
            compra.autorizado_at.date() if compra.autorizado_at else '',
            autorizado_at_2_naive.date(),
        ]

    
        for col_num in range(len(row)):
            (ws.cell(row = row_num, column = col_num+1, value=str(row[col_num]))).style = body_style
            if col_num in [4, 5, 6, 7, 8, 9, 10,11]:
                (ws.cell(row = row_num, column = col_num+1, value=row[col_num])).style = date_style
        
        tiempo_solicitud = ws.cell(row=row_num, column=12, value=f"=F{row_num}-E{row_num}")
        tiempo_solicitud.style = body_style  # o usa money_style si corresponde
        tiempo_req_sol = ws.cell(row=row_num, column=13, value=f"=G{row_num}-F{row_num}")
        tiempo_req_sol.style = body_style  # o usa money_style si corresponde
        tiempo_autorizacion_req = ws.cell(row=row_num, column=14, value=f"=H{row_num}-G{row_num}")
        tiempo_autorizacion_req.style = body_style  # o usa money_style si corresponde
        tiempo_oc_req = ws.cell(row=row_num, column=15, value=f"=I{row_num}-H{row_num}")
        tiempo_oc_req.style = body_style  # o usa money_style si corresponde
        tiempo_oc_autorizacion_1 = ws.cell(row=row_num, column=16, value=f"=J{row_num}-I{row_num}")
        tiempo_oc_autorizacion_1.style = body_style  # o usa money_style si corresponde
        tiempo_oc_autorizacion_2 = ws.cell(row=row_num, column=17,  value=f"=K{row_num}-J{row_num}")    
        tiempo_total = ws.cell(row=row_num, column=18, value=f"=SUM(L{row_num}:Q{row_num})")
        tiempo_total.style = body_style  # o money_style si aplica

    
    
    sheet = wb['Sheet']
    wb.remove(sheet)
    ws_resumen = wb.create_sheet(title="Resumen")
    ws_resumen.column_dimensions['A'].width = 30  # o el número que necesites
    # Encabezados
    headers = ["Tiempo Sol - Autorización", "Tiempo Almacén (Req.)", "Tiempo Autorización Req",
            "Tiempo Compras (OC)", "OC Autorización Suppte", "OC Autorización Gerente", "Total"]
    ws_resumen.append(["Etapa", "Promedio (días)"])  # encabezado de la tabla
    for i, titulo in enumerate(headers, start=1):
        col_letra = chr(76 + i - 1)  # L=76 en ASCII
        col_index = 12 + i - 1       # de la columna L (12) a la R (18)
        formula = f"=AVERAGE('{ws.title}'!{col_letra}2:{col_letra}{row_num})"
        ws_resumen.append([titulo, formula])

    # Crear el gráfico de barras
    chart = BarChart()
    chart.title = "Promedio de tiempos por etapa"
    chart.y_axis.title = "Días"
    chart.x_axis.title = "Etapas"
    chart.width = 20
    chart.height = 15

    data = Reference(ws_resumen, min_col=2, min_row=2, max_row=8)  # valores
    cats = Reference(ws_resumen, min_col=1, min_row=2, max_row=8)  # categorías
    chart.add_data(data, titles_from_data=False)
    chart.set_categories(cats)

    # Insertar el gráfico en la hoja
    ws_resumen.add_chart(chart, "D2")

    wb.save(response)
    response.set_cookie('descarga_iniciada', 'true', max_age=20)  # La cookie expira en 20 segundos
    return(response)


def convert_excel_matriz_compras_tesoreria(compras, incluir_monto_sia=False):
    response= HttpResponse(content_type = "application/ms-excel")
    response['Content-Disposition'] = 'attachment; filename = Pendientes_de_pago_' + str(dt.date.today())+'.xlsx'
    wb = Workbook()
    ws = wb.create_sheet(title='Compras Autorizadas')
    #Comenzar en la fila 1
    row_num = 1

    #Create heading style and adding to workbook | Crear el estilo del encabezado y agregarlo al Workbook
    head_style = NamedStyle(name = "head_style")
    head_style.font = Font(name = 'Arial', color = '00FFFFFF', bold = True, size = 11)
    head_style.fill = PatternFill("solid", fgColor = '00003366')
    wb.add_named_style(head_style)
    #Create body style and adding to workbook
    body_style = NamedStyle(name = "body_style")
    body_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(body_style)
    #Create messages style and adding to workbook
    messages_style = NamedStyle(name = "mensajes_style")
    messages_style.font = Font(name="Arial Narrow", size = 11)
    wb.add_named_style(messages_style)
    #Create date style and adding to workbook
    date_style = NamedStyle(name='date_style', number_format='DD/MM/YYYY')
    date_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(date_style)
    money_style = NamedStyle(name='money_style', number_format='$ #,##0.00')
    money_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(money_style)
    money_resumen_style = NamedStyle(name='money_resumen_style', number_format='$ #,##0.00')
    money_resumen_style.font = Font(name ='Calibri', size = 14, bold = True)
    wb.add_named_style(money_resumen_style)
    percent_style = NamedStyle(name='percent_style', number_format='0.00%')
    percent_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(percent_style)
    number_style = NamedStyle(name='number_style',number_format ='##0')
    number_style.font = Font(name ='Calibri', size = 10)

    columns = ['Año','Prioridad','Folio OC','Fecha Creación','Fecha Autorización OC','Proyecto','Subproyecto','Distrito',
               'Proveedor','Producto','Banco', 'Cuenta Bancaria','Clabe','Convenio','Referencia','Moneda','Tipo de cambio','Importe','Total en Pesos','Importe Pagado',
               'Importe Restante','C. Pago', 'Días de Crédito','Recibida','Fecha Entrada','Factura','Folio UUID', 'Fecha Timbrado','Tipo Item']

    if incluir_monto_sia:
        columns.insert(18, 'Monto autorizado por SIA')

    for col_num in range(len(columns)):
        (ws.cell(row = row_num, column = col_num+1, value=columns[col_num])).style = head_style
        ws.column_dimensions[get_column_letter(col_num + 1)].width = 16
        if col_num == 5: #Columna del proveedor
            ws.column_dimensions[get_column_letter(col_num + 1)].width = 30
        if col_num == 2:
            ws.column_dimensions[get_column_letter(col_num + 1)].width = 20

    columna_max = len(columns)+2

    # Agregar los mensajes
    ws.cell(column = columna_max, row = 1, value='{Reporte Creado Automáticamente por SAVIA 2.1}').style = messages_style
    ws.cell(column = columna_max, row = 2, value='{Software desarrollado por Vordcab S.A. de C.V.}').style = messages_style
    ws.column_dimensions[get_column_letter(columna_max)].width = 30

    # Agregar los encabezados de las nuevas columnas debajo de los mensajes
    ws.cell(row=3, column = columna_max, value="Total de OC's").style = head_style
    ws.cell(row=4, column = columna_max, value="Sumatoria de Pagos Pendientes").style = head_style
   

    # Asumiendo que las filas de datos comienzan en la fila 2 y terminan en row_num
    ws.cell(row=3, column=columna_max + 1, value=f"=COUNTA(A:A)-1").style = body_style
    ws.cell(row=4, column=columna_max + 1, value=f"=SUM(U:U)").style = money_resumen_style
  
    
   
    
    for compra in compras:
        row_num = row_num + 1    
        productos = ArticuloComprado.objects.filter(oc = compra)
        ultima_fecha_entrada = compra.vale_entrada.filter(entrada_date__isnull=False).order_by('-entrada_date').values_list('entrada_date', flat=True).first()
        if ultima_fecha_entrada:
            ultima_fecha_entrada_naive = ultima_fecha_entrada.replace(tzinfo=None)
        else:
            ultima_fecha_entrada_naive = None

        # Unir los nombres de los productos en una sola cadena separada por comas
        productos_texto = ', '.join([producto.producto.producto.articulos.producto.producto.nombre for producto in productos])
        # Manejar autorizado_at_2
        if compra.autorizado_at_2 and isinstance(compra.autorizado_at_2, datetime):
        # Si autorizado_at_2 es timezone-aware, conviértelo a timezone-naive
            autorizado_at_2_naive = compra.autorizado_at_2.astimezone(pytz.utc).replace(tzinfo=None)
            año = autorizado_at_2_naive.year
        else:
            autorizado_at_2_naive = ''
            año = ''

        if compra.tipo_prioridad:
            prioridad = compra.tipo_prioridad
        else:
            prioridad = '' 
        # Manejar created_at
        if compra.created_at and isinstance(compra.created_at, datetime):
        # Si created_at es timezone-aware, conviértelo a timezone-naive
            created_at_naive = compra.created_at.astimezone(pytz.utc).replace(tzinfo=None)
        else:
            created_at_naive = ''

        if compra.facturas.filter(factura_xml__isnull=False).exists():
            tiene_facturas = 'Sí'
            uuids = compra.facturas.filter(factura_xml__isnull=False, uuid__isnull=False).values_list('uuid', flat=True)
            uuid_string = "///".join(uuids)
            fechas_timbrado = compra.facturas.filter(factura_xml__isnull=False, fecha_timbrado__isnull=False).values_list('fecha_timbrado', flat=True)
            fecha_timbrado_string = ">>>".join([fecha.strftime("%d/%m/%Y") for fecha in fechas_timbrado])
        else:
            tiene_facturas = 'No'
            uuid_string = ''  # O None, según lo que necesites
            fecha_timbrado_string = ''

         
        # Determinar el tipo de producto para la columna de tipo_producto
        todos_servicios = all(articulo.producto.producto.articulos.producto.producto.servicio for articulo in productos)
        ningun_servicio = all(not articulo.producto.producto.articulos.producto.producto.servicio for articulo in productos)
        
        if todos_servicios:
            tipo_producto = "SERVICIOS"
        elif ningun_servicio:
            tipo_producto = "PRODUCTOS"
        else:
            tipo_producto = "PRODUCTO/SERVICIOS"

        recibida = "Recibida" if compra.entrada_completa else "No Recibida"
        if incluir_monto_sia:
            formula_restante = f'=T{row_num}-U{row_num}'
        else:
            formula_restante = f'=S{row_num}-T{row_num}'

        row = [
            año,                                  #0
            prioridad,                            #1
            compra.folio,                         #2
            created_at_naive,                     #3
            autorizado_at_2_naive,                #4
            compra.req.orden.proyecto.nombre,     #5
            compra.req.orden.subproyecto.nombre,  #6
            compra.req.orden.distrito.nombre,     #7
            compra.proveedor.nombre.razon_social, #8
            productos_texto,                      #9
            compra.proveedor.banco.nombre,        #10
            compra.proveedor.cuenta,              #11
            compra.proveedor.clabe,               #12
            compra.proveedor.convenio if compra.proveedor.convenio else '', #13
            compra.proveedor.referencia if compra.proveedor.referencia else '',  #14
            compra.moneda.nombre,                 #15
            compra.tipo_de_cambio if compra.tipo_de_cambio else '', #16
            compra.costo_plus_adicionales,                          #17
               # Nueva columna
            
            # Calcula total en pesos usando la fórmula de Excel
            f'=IF(Q{row_num}="",R{row_num},R{row_num}*Q{row_num})', 
            compra.monto_pagado,
            formula_restante,  # Calcula el restante usando la fórmula de Excel
            compra.cond_de_pago.nombre,
            compra.dias_de_credito if compra.dias_de_credito else '',
            recibida,
            ultima_fecha_entrada_naive or '',
            tiene_facturas,
            uuid_string,
            fecha_timbrado_string,
            tipo_producto,
        ]
        if incluir_monto_sia:
            row.insert(18,compra.parcial or 0)

    
        for col_num in range(len(row)):
            if incluir_monto_sia:
                date_columns = [3, 4, 25]
                money_columns = [17, 18, 19, 20, 21]
            else:
                date_columns = [3, 4, 24]
                money_columns = [17, 18, 19, 20]
            (ws.cell(row = row_num, column = col_num + 1, value=str(row[col_num]))).style = body_style
            if col_num in [0,2]:
                (ws.cell(row= row_num, column = col_num  +1, value=row[col_num])).style = number_style
            if col_num in date_columns:
                (ws.cell(row = row_num, column = col_num + 1, value=row[col_num])).style = date_style
            if col_num in money_columns:
                (ws.cell(row = row_num, column = col_num + 1, value=row[col_num])).style = money_style
       
    
    sheet = wb['Sheet']
    wb.remove(sheet)
    wb.save(response)
    response.set_cookie('descarga_iniciada', 'true', max_age=20)  # La cookie expira en 20 segundos
    return(response)


def convert_excel_matriz_pagos(pagos):
    response= HttpResponse(content_type = "application/ms-excel")
    response['Content-Disposition'] = 'attachment; filename = Matriz_pagos_' + str(dt.date.today())+'.xlsx'
    wb = Workbook()
    ws = wb.create_sheet(title='Pagos')
    #Comenzar en la fila 1
    row_num = 1

    # Función para manejar los IDs de las compras, gastos o viáticos
    def get_transaction_id(pago):
        if pago.oc:
            return 'Compra'
        elif pago.gasto:
            if pago.tipo and pago.tipo.nombre == 'ABONO':
                return 'Gasto - ' + str(pago.tipo.nombre)
            if pago.gasto.tipo:
                return 'Gasto - ' + str(pago.gasto.tipo.tipo)
            else:
                return 'Gasto'
        elif pago.viatico:
            return 'Viático'
       

    #Create heading style and adding to workbook | Crear el estilo del encabezado y agregarlo al Workbook
    head_style = NamedStyle(name = "head_style")
    head_style.font = Font(name = 'Arial', color = '00FFFFFF', bold = True, size = 11)
    head_style.fill = PatternFill("solid", fgColor = '00003366')
    wb.add_named_style(head_style)
    #Create body style and adding to workbook
    body_style = NamedStyle(name = "body_style")
    body_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(body_style)
    #Create messages style and adding to workbook
    messages_style = NamedStyle(name = "mensajes_style")
    messages_style.font = Font(name="Arial Narrow", size = 11)
    wb.add_named_style(messages_style)
    #Create date style and adding to workbook
    date_style = NamedStyle(name='date_style', number_format='DD/MM/YYYY')
    date_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(date_style)
    money_style = NamedStyle(name='money_style', number_format='$ #,##0.00')
    money_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(money_style)
    money_resumen_style = NamedStyle(name='money_resumen_style', number_format='$ #,##0.00')
    money_resumen_style.font = Font(name ='Calibri', size = 14, bold = True)
    wb.add_named_style(money_resumen_style)
    percent_style = NamedStyle(name='percent_style', number_format='0.00%')
    percent_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(percent_style)

    columns = ['Distrito','Folio','Tipo','Solicitado','Autorizado','Fecha Creación','Fecha Autorización','Proyecto','Subproyecto','Proveedor/Colaborador',
               'Producto/Concepto','Importe', 'Moneda','Tipo de cambio', 'Total en Pesos','Fecha de pago','Envío a CD','Hora Envío a CD', 'Tiene Facturas','Cuenta','Comprador']

    for col_num in range(len(columns)):
        (ws.cell(row = row_num, column = col_num+1, value=columns[col_num])).style = head_style
        ws.column_dimensions[get_column_letter(col_num + 1)].width = 16
        if col_num == 5:
            ws.column_dimensions[get_column_letter(col_num + 1)].width = 25

    columna_max = len(columns)+2

    # Agregar los mensajes
    ws.cell(column = columna_max, row = 1, value='{Reporte Creado Automáticamente por SAVIA 2.1}').style = messages_style
    ws.cell(column = columna_max, row = 2, value='{Software desarrollado por Grupo Vordcab S.A. de C.V.}').style = messages_style
    ws.column_dimensions[get_column_letter(columna_max)].width = 30

    # Agregar los encabezados de las nuevas columnas debajo de los mensajes
    ws.cell(row=3, column = columna_max, value="Total de Pagos").style = head_style
    ws.cell(row=4, column = columna_max, value="Sumatoria de Pagos").style = head_style
   

    # Asumiendo que las filas de datos comienzan en la fila 2 y terminan en row_num
    ws.cell(row=3, column=columna_max + 1, value=f"=COUNTA(A:A)-1").style = body_style
    ws.cell(row=4, column=columna_max + 1, value=f"=SUM(O:O)").style = money_resumen_style
  

   # Aquí debes extraer el conjunto completo de pagos en lugar de solo ciertos valores
    
    for pago in pagos:
        row_num += 1
        # Define los valores de las columnas basándote en el tipo de pago
        cuenta = pago.cuenta.cuenta if pago.cuenta else ''
        if pago.oc:
            articulos_compra = ArticuloComprado.objects.filter(oc=pago.oc)
            solicitado = pago.oc.req.orden.staff.staff.staff.first_name + ' ' + pago.oc.req.orden.staff.staff.staff.last_name if pago.oc else ''
            distrito = pago.oc.req.orden.distrito.nombre
            proveedor = pago.oc.proveedor
            #facturas_completas = pago.oc.facturas_completas
            cuenta_moneda = pago.cuenta.moneda.nombre if pago.cuenta else None
           
            proyectos = pago.oc.req.orden.proyecto.nombre if pago.oc else ''
            subproyectos = pago.oc.req.orden.subproyecto.nombre if pago.oc else ''
            autorizado = pago.oc.oc_autorizada_por2.staff.staff.first_name + ' ' + pago.oc.oc_autorizada_por2.staff.staff.last_name if pago.oc.oc_autorizada_por2 else ''
            fecha_creacion = pago.oc.created_at.replace(tzinfo=None)
            fecha_autorizacion = (
                pago.oc.autorizado_at_2.replace(tzinfo=None)
                if pago.oc.autorizado_at_2 else ''
            )
            folio = "OC" + str(pago.oc.folio)
            productos = set()
            for articulo in articulos_compra:
                if articulo.producto:
                    productos.add(str(articulo.producto.producto.articulos.producto.producto.nombre))
            productos = ', '.join(productos)


            if pago.oc.facturas.filter(factura_xml__isnull=False).exists():
                tiene_facturas = 'Sí'
            else:
                tiene_facturas = 'No'

            if cuenta_moneda == 'PESOS':
                tipo_de_cambio = ''
            elif cuenta_moneda == 'DOLARES':
                 tipo_de_cambio = pago.tipo_de_cambio or pago.oc.tipo_de_cambio or 17
            else:
                tipo_de_cambio = ''  # default si no se cumplen las condiciones anteriores
        elif pago.gasto:
            distrito = pago.gasto.distrito.nombre
            solicitado = pago.gasto.staff.staff.staff.first_name + ' ' + pago.gasto.staff.staff.staff.last_name
            fecha_creacion = pago.gasto.created_at.replace(tzinfo=None)
            folio = "G" + str(pago.gasto.folio)
            fecha_autorizacion = (
                pago.gasto.approbado_fecha2.replace(tzinfo=None)
                if pago.gasto.approbado_fecha2 else ''
            )
            if pago.gasto.colaborador:
                proveedor = pago.gasto.colaborador.staff.staff.first_name + ' ' + pago.gasto.colaborador.staff.staff.last_name
            else:
                proveedor = pago.gasto.staff.staff.staff.first_name + ' ' + pago.gasto.staff.staff.staff.last_name
            
            articulos_gasto = Articulo_Gasto.objects.filter(gasto=pago.gasto)
            if pago.gasto.distrito.nombre == 'MATRIZ':
                autorizado = pago.gasto.superintendente.staff.staff.first_name + ' ' + pago.gasto.superintendente.staff.staff.last_name if pago.gasto.superintendente else ''
            else:
                autorizado = pago.gasto.autorizado_por2.staff.staff.first_name + ' ' + pago.gasto.autorizado_por2.staff.staff.last_name if pago.gasto.autorizado_por2 else ''
            proyectos = set()
            subproyectos = set()
            productos = set()

            for articulo in articulos_gasto:
                if articulo.proyecto:
                    proyectos.add(str(articulo.proyecto.nombre))
                if articulo.subproyecto:
                    subproyectos.add(str(articulo.subproyecto.nombre))
                if articulo.producto:
                    productos.add(str(articulo.producto.nombre))
            proyectos = ', '.join(proyectos)
            subproyectos = ', '.join(subproyectos)
            productos = ', '.join(productos)
            #facturas_completas = pago.gasto.facturas_completas
            tipo_de_cambio = '' # Asume que no se requiere tipo de cambio para gastos
            if pago.gasto.facturas.exists():
                
                tiene_facturas = 'Sí'
            else:
                tiene_facturas = 'No'

           
            
        elif pago.viatico:
            folio = "V" + str(pago.viatico.folio)
            articulos_viatico = Concepto_Viatico.objects.filter(viatico=pago.viatico)
            proyectos = pago.viatico.proyecto.nombre if pago.viatico else ''
            subproyectos = pago.viatico.subproyecto.nombre if pago.viatico else ''
            distrito = pago.viatico.distrito.nombre
            fecha_creacion = pago.viatico.created_at.replace(tzinfo=None)
            fecha_autorizacion = (
                pago.viatico.approved_at.replace(tzinfo=None)
                if pago.viatico and pago.viatico.approved_at
                else ''
            )
            autorizado = pago.viatico.gerente.staff.staff.first_name + ' ' + pago.viatico.gerente.staff.staff.last_name if pago.viatico.gerente else ''
            if pago.viatico.colaborador:
                proveedor = pago.viatico.colaborador.staff.staff.first_name + ' ' + pago.viatico.colaborador.staff.staff.last_name
            else:
                proveedor = pago.viatico.staff.staff.staff.first_name + ' ' + pago.viatico.staff.staff.staff.last_name
            solicitado = pago.viatico.staff.staff.staff.first_name + ' ' + pago.viatico.staff.staff.staff.last_name
            #facturas_completas = pago.viatico.facturas_completas
            tipo_de_cambio = '' # Asume que no se requiere tipo de cambio para viáticos
            
            if pago.viatico.facturas.exists():
                tiene_facturas = 'Sí'
            else:
                tiene_facturas = 'No'
            productos = set()
            for articulo in articulos_viatico:
                if articulo.producto:
                    productos.add(str(articulo.producto.nombre))
            productos = ', '.join(productos)
        else:
            proveedor = None
            #facturas_completas = None
            tipo_de_cambio = ''

        if pago.fecha_control_documentos:
            fecha_original = pago.fecha_control_documentos
            print("Original:", pago.fecha_control_documentos)

            if (fecha_original.hour == 0 and fecha_original.minute == 0 and fecha_original.second == 0):
                fecha_envio = fecha_original.date()
                hora_envio = ''
            else:
                # Registro nuevo con fecha y hora
                fecha_local = timezone.localtime(fecha_original)
                fecha_envio = fecha_local.date()
                hora_envio = fecha_local.time().replace(tzinfo=None)
        else:
            fecha_envio = ""
            hora_envio = ""
        comprador = (pago.oc.creada_por.staff.staff.first_name + ' ' + pago.oc.creada_por.staff.staff.last_name) if pago.oc else "NA"

        row = [
            distrito,
            folio,
            get_transaction_id(pago),
            solicitado,
            autorizado,
            fecha_creacion,
            fecha_autorizacion,
            proyectos,
            subproyectos,
            proveedor,
            productos,
            pago.monto,
            pago.oc.moneda.nombre if pago.oc else 'PESOS',  # Modificación aquí
            tipo_de_cambio,
            f'=IF(N{row_num}="",L{row_num},L{row_num}*N{row_num})',  # Calcula total en pesos usando la fórmula de Excel
            pago.pagado_date.replace(tzinfo=None),
            fecha_envio,
            hora_envio, 
            tiene_facturas,
            cuenta,
            comprador,
        ]

    
        for col_num in range(len(row)):
            (ws.cell(row = row_num, column = col_num+1, value=str(row[col_num]))).style = body_style
            if col_num in (5, 6, 15, 16):
                (ws.cell(row = row_num, column = col_num+1, value=row[col_num])).style = date_style
            if col_num in (17,):
                celda = ws.cell(row = row_num, column=col_num+1, value = row[col_num])
                celda.number_format='HH:MM'
            if col_num in (11, 13, 14):
                (ws.cell(row = row_num, column = col_num+1, value=row[col_num])).style = money_style
       
    
    sheet = wb['Sheet']
    wb.remove(sheet)
    response.set_cookie('descarga_iniciada', 'true', max_age=20)  # La cookie expira en 20 segundos
    wb.save(response)

    return(response)





logger = logging.getLogger(__name__)


def convert_excel_matriz_pagos_xlsxwriter(pagos,  devoluciones_oc=None,):

    inicio_total = time.perf_counter()
    inicio_filas = time.perf_counter()

    output = io.BytesIO()

    workbook = xlsxwriter.Workbook(
        output,
        {
            'in_memory': True,
            'strings_to_urls': False,
        }
    )

    ws = workbook.add_worksheet('Pagos')

    # =====================================================
    # 1. ESTILOS
    # =====================================================

    head_style = workbook.add_format({
        'bold': True,
        'font_color': '#FFFFFF',
        'bg_color': '#333366',
        'font_name': 'Arial',
        'font_size': 11,
    })

    body_style = workbook.add_format({
        'font_name': 'Calibri',
        'font_size': 10,
    })

    date_style = workbook.add_format({
        'num_format': 'dd/mm/yyyy',
        'font_name': 'Calibri',
        'font_size': 10,
    })

    time_style = workbook.add_format({
        'num_format': 'hh:mm',
        'font_name': 'Calibri',
        'font_size': 10,
    })

    money_style = workbook.add_format({
        'num_format': '$ #,##0.00',
        'font_name': 'Calibri',
        'font_size': 10,
    })

    money_resumen_style = workbook.add_format({
        'num_format': '$ #,##0.00',
        'font_name': 'Calibri',
        'font_size': 14,
        'bold': True,
    })

    messages_style = workbook.add_format({
        'font_name': 'Arial Narrow',
        'font_size': 11,
    })

    # =====================================================
    # 2. FUNCIONES AUXILIARES
    # =====================================================

    def fecha_excel(valor):
        if isinstance(valor, dt.datetime):
            if timezone.is_aware(valor):
                return timezone.make_naive(
                    valor,
                    timezone.get_current_timezone()
                )
        return valor

    def nombre_persona(persona):
        if persona is None:
            return ''

        return (
            f'{persona.first_name or ""} '
            f'{persona.last_name or ""}'
        ).strip()

    def get_transaction_id(pago):

        if pago.oc_id:
            return 'Compra'

        elif pago.gasto_id:

            if pago.tipo and pago.tipo.nombre == 'ABONO':
                return 'Gasto - ABONO'

            if pago.gasto.tipo:
                return f'Gasto - {pago.gasto.tipo.tipo}'

            return 'Gasto'

        elif pago.viatico_id:
            return 'Viático'

        return ''

    # =====================================================
    # 3. ENCABEZADOS
    # =====================================================

    columns = [
        'Distrito',
        'Folio',
        'Tipo',
        'Solicitado',
        'Autorizado',
        'Fecha Creación',
        'Fecha Autorización',
        'Proyecto',
        'Subproyecto',
        'Proveedor/Colaborador',
        'Producto/Concepto',
        'Importe',
        'Moneda',
        'Tipo de cambio',
        'Total en Pesos',
        'Fecha de pago',
        'Envío a CD',
        'Hora Envío a CD',
        'Tiene Facturas',
        'Cuenta',
        'Comprador',
        'Correcciones'
    ]

    for col_num, columna in enumerate(columns):
        ws.write(0, col_num, columna, head_style)
        ws.set_column(col_num, col_num, 16)

    ws.set_column('F:F', 25)
    ws.set_column('H:K', 24)
    ws.set_column('L:O', 18)
    ws.set_column('T:U', 22)
    ws.set_column('V:V', 28)

    ws.freeze_panes(1, 0)

    # =====================================================
    # 4. DATOS INFORMATIVOS
    # =====================================================

    columna_resumen = len(columns) + 2

    ws.write(0, columna_resumen,'Reporte Creado Automáticamente por SAVIA 2.1', messages_style)

    ws.write(1, columna_resumen,'Software desarrollado por Grupo Vordcab S.A. de C.V.', messages_style)

    ws.set_column(columna_resumen, columna_resumen, 35)

    ws.write(2, columna_resumen, 'Total de Pagos', head_style)
    ws.write(3, columna_resumen, 'Sumatoria de Pagos', head_style)

    # =====================================================
    # 5. RECORRER PAGOS
    # =====================================================

    total_pagos = 0

    for row_num, pago in enumerate(pagos.iterator(chunk_size=500),start=1):

        total_pagos += 1

        # Variables generales
        distrito = ''
        folio = ''
        solicitado = ''
        autorizado = ''
        fecha_creacion = None
        fecha_autorizacion = None
        proyectos = ''
        subproyectos = ''
        proveedor = ''
        productos = ''
        moneda = 'PESOS'
        tipo_de_cambio = ''
        tiene_facturas = 'No'
        comprador = 'NA'
        cantidad_devoluciones = 0  # NUEVA LÍNEA

        cuenta = (pago.cuenta.cuenta if pago.cuenta_id and pago.cuenta else '')

        # ================================================
        # ORDEN DE COMPRA
        # ================================================

        if pago.oc_id:

            compra = pago.oc
            orden = compra.req.orden
            cantidad_devoluciones = devoluciones_oc.get(compra.id, 0,)

            folio = f'OC{compra.folio}'
            distrito = orden.distrito.nombre

            solicitado = nombre_persona(orden.staff.staff.staff)
            autorizado = (nombre_persona(compra.oc_autorizada_por2.staff.staff) if compra.oc_autorizada_por2 else '')
            fecha_creacion = fecha_excel(compra.created_at)

            fecha_autorizacion = fecha_excel(compra.autorizado_at_2)

            proyectos = (orden.proyecto.nombre if orden.proyecto else '')

            subproyectos = (orden.subproyecto.nombre if orden.subproyecto else '')

            proveedor = str(compra.proveedor)

            # Mantenemos la consulta original.
            articulos_compra = ArticuloComprado.objects.filter(oc=compra)

            productos_set = set()

            for articulo in articulos_compra:

                if articulo.producto:
                    productos_set.add(str(articulo.producto.producto.articulos.producto.producto.nombre))

            productos = ', '.join(productos_set)

            tiene_facturas = ('Sí' if compra.facturas.filter(factura_xml__isnull=False).exists() else 'No')

            moneda = (compra.moneda.nombre if compra.moneda else 'PESOS')

            cuenta_moneda = (pago.cuenta.moneda.nombre if pago.cuenta and pago.cuenta.moneda else None)

            if cuenta_moneda == 'DOLARES':
                tipo_de_cambio = (pago.tipo_de_cambio or compra.tipo_de_cambio or 17)

            comprador = nombre_persona(compra.creada_por.staff.staff)

        # ================================================
        # GASTO
        # ================================================

        elif pago.gasto_id:

            gasto = pago.gasto

            folio = f'G{gasto.folio}'
            distrito = gasto.distrito.nombre

            solicitado = nombre_persona(gasto.staff.staff.staff)

            fecha_creacion = fecha_excel(gasto.created_at)

            fecha_autorizacion = fecha_excel(gasto.approbado_fecha2)

            if gasto.colaborador:
                proveedor = nombre_persona(gasto.colaborador.staff.staff)
            else:
                proveedor = solicitado

            if distrito == 'MATRIZ':
                autorizado = (
                    nombre_persona(gasto.superintendente.staff.staff) if gasto.superintendente else '')
            else:
                autorizado = (
                    nombre_persona(gasto.autorizado_por2.staff.staff) if gasto.autorizado_por2 else '')

            articulos_gasto = Articulo_Gasto.objects.filter(gasto=gasto)

            proyectos_set = set()
            subproyectos_set = set()
            productos_set = set()

            for articulo in articulos_gasto:

                if articulo.proyecto:
                    proyectos_set.add(str(articulo.proyecto.nombre))

                if articulo.subproyecto:
                    subproyectos_set.add(str(articulo.subproyecto.nombre))

                if articulo.producto:
                    productos_set.add(str(articulo.producto.nombre))

            proyectos = ', '.join(proyectos_set)
            subproyectos = ', '.join(subproyectos_set)
            productos = ', '.join(productos_set)

            tiene_facturas = ('Sí' if gasto.facturas.exists() else 'No')

        # ================================================
        # VIÁTICO
        # ================================================

        elif pago.viatico_id:

            viatico = pago.viatico

            folio = f'V{viatico.folio}'
            distrito = viatico.distrito.nombre

            fecha_creacion = fecha_excel(viatico.created_at)

            fecha_autorizacion = fecha_excel(viatico.approved_at)

            proyectos = (viatico.proyecto.nombre if viatico.proyecto else '')

            subproyectos = (viatico.subproyecto.nombre if viatico.subproyecto else '')

            solicitado = nombre_persona(viatico.staff.staff.staff)

            autorizado = (
                nombre_persona(viatico.gerente.staff.staff) if viatico.gerente else '')

            if viatico.colaborador:
                proveedor = nombre_persona(viatico.colaborador.staff.staff)
            else:
                proveedor = solicitado

            articulos_viatico = Concepto_Viatico.objects.filter(viatico=viatico)

            productos_set = set()

            for articulo in articulos_viatico:

                if articulo.producto:
                    productos_set.add(
                        str(articulo.producto.nombre)
                    )

            productos = ', '.join(productos_set)

            tiene_facturas = ('Sí' if viatico.facturas.exists() else 'No')

        # ================================================
        # FECHA Y HORA DE ENVÍO A CD
        # ================================================

        fecha_envio = None
        hora_envio = None

        if pago.fecha_control_documentos:

            fecha_original = fecha_excel(
                pago.fecha_control_documentos
            )

            if isinstance(fecha_original, dt.datetime):

                fecha_envio = fecha_original.date()

                if fecha_original.time() != dt.time(0, 0):
                    hora_envio = fecha_original.time()

            else:
                fecha_envio = fecha_original

        # ================================================
        # CONSTRUIR FILA
        # ================================================

        row = [
            distrito,
            folio,
            get_transaction_id(pago),
            solicitado,
            autorizado,
            fecha_creacion,
            fecha_autorizacion,
            proyectos,
            subproyectos,
            proveedor,
            productos,
            pago.monto,
            moneda,
            tipo_de_cambio,
            None,  # Fórmula total en pesos
            fecha_excel(pago.pagado_date),
            fecha_envio,
            hora_envio,
            tiene_facturas,
            cuenta,
            comprador,
            cantidad_devoluciones,
        ]

        # ================================================
        # ESCRIBIR CELDAS
        # ================================================

        for col_num, cell_value in enumerate(row):

            if col_num == 14:
                continue

            formato = body_style

            if col_num in (5, 6, 15, 16):
                formato = date_style

            elif col_num == 17:
                formato = time_style

            elif col_num in (11, 13):
                formato = money_style

            ws.write(row_num, col_num, cell_value, formato)

        # Total en pesos - columna O
        excel_row = row_num + 1

        ws.write_formula(row_num, 14,(f'=IF(N{excel_row}="",L{excel_row},L{excel_row}*N{excel_row})'),money_style)

        # Métricas cada 500 registros
        if total_pagos % 500 == 0:
            logger.info('XLSXWRITER PAGOS | Filas=%s | Tiempo=%.2f s', total_pagos, time.perf_counter() - inicio_filas)

    # =====================================================
    # 6. RESUMEN
    # =====================================================

    ws.write_number(2, columna_resumen + 1, total_pagos, body_style)

    ultima_fila = total_pagos + 1

    ws.write_formula(3,columna_resumen + 1,(f'=SUM(O2:O{ultima_fila})' if total_pagos else '=0'), money_resumen_style)

    tiempo_procesamiento = (time.perf_counter() - inicio_filas)

    inicio_guardado = time.perf_counter()

    workbook.close()

    tiempo_guardado = (time.perf_counter() - inicio_guardado)

    output.seek(0)

    response = HttpResponse(output.getvalue(),content_type=('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'))

    response['Content-Disposition'] = (f'attachment; filename="Matriz_pagos_{dt.date.today()}_xlsxwriter.xlsx"')
    response.set_cookie('descarga_iniciada', 'true', max_age=20)
    logger.info('XLSXWRITER PAGOS | Registros=%s | Procesamiento=%.2f s | Guardado=%.2f s | Total=%.2f s', total_pagos, tiempo_procesamiento, tiempo_guardado,
        time.perf_counter() - inicio_total)

    output.close()

    return response


def mass_payment_view(request):
    if request.method == 'POST':
        request.session['compras_ids'] = request.POST.getlist('compra_id')
        return redirect('layout_pagos')  # No pasamos 'ids' porque usaremos la sesión

@perfil_seleccionado_required
def layout_pagos(request):
    compras_ids = request.session.get('compras_ids', [])
    compras_ids = [int(id) for id in compras_ids if str(id).isdigit()]
    compras = Compra.objects.filter(id__in=compras_ids)
    cuentas_disponibles = Cuenta.objects.all()

    if request.method == 'POST':
        try:
            root = ET.Element('Document', {
                'xmlns:xsi': 'http://www.w3.org/2001/XMLSchema-instance',
                'xmlns': 'urn:iso:std:iso:20022:tech:xsd:pain.001.001.03'
            })

            cstmr_cdt_trf_initn = ET.SubElement(root, 'CstmrCdtTrfInitn')
            grp_hdr = ET.SubElement(cstmr_cdt_trf_initn, 'GrpHdr')
            now_local = datetime.now()
            ET.SubElement(grp_hdr, 'MsgId').text = 'AUTO' +  now_local.strftime('%Y%m%d%H%M%S')
            ET.SubElement(grp_hdr, 'CreDtTm').text = now_local.isoformat()
            ET.SubElement(grp_hdr, 'NbOfTxs').text = str(len(compras))

            initg_pty = ET.SubElement(grp_hdr, 'InitgPty')
            id_ = ET.SubElement(initg_pty, 'Id')
            org_id = ET.SubElement(id_, 'OrgId')
            othr = ET.SubElement(org_id, 'Othr')
            ET.SubElement(othr, 'Id').text = 'VORDCA00H2H'
            
            for count, compra in enumerate(compras, start=1):
                cuenta_pago_id = request.POST.get(f'cuenta_{count}')
                cuenta_pago = cuentas_disponibles.get(id=cuenta_pago_id)

                
            
                monto = float(request.POST.get(f'monto_{count}', '0'))
                

                pmt_inf = ET.SubElement(cstmr_cdt_trf_initn, 'PmtInf')
                ET.SubElement(pmt_inf, 'PmtInfId').text = f'Pmt-{compra.id}'
                ET.SubElement(pmt_inf, 'PmtMtd').text = 'TRF'

                pmt_tp_inf = ET.SubElement(pmt_inf, 'PmtTpInf')
                svc_lvl = ET.SubElement(pmt_tp_inf, 'SvcLvl')
                ET.SubElement(svc_lvl, 'Cd').text = 'URGP'

                ET.SubElement(pmt_inf, 'ReqdExctnDt').text = now_local.strftime('%Y-%m-%d')

                dbtr = ET.SubElement(pmt_inf, 'Dbtr')
                dbtr_id = ET.SubElement(dbtr, 'Id')
                dbtr_org_id = ET.SubElement(dbtr_id, 'OrgId')
                dbtr_othr = ET.SubElement(dbtr_org_id, 'Othr')
                ET.SubElement(dbtr_othr, 'Id').text = '123456789'

                dbtr_acct = ET.SubElement(pmt_inf, 'DbtrAcct')
                dbtr_acct_id = ET.SubElement(dbtr_acct, 'Id')
                dbtr_acct_othr = ET.SubElement(dbtr_acct_id, 'Othr')
                ET.SubElement(dbtr_acct_othr, 'Id').text = str(cuenta_pago.cuenta)
                
                #ET.SubElement(dbtr_acct, 'Ccy').text = compra.moneda.nombre

                dbtr_agt = ET.SubElement(pmt_inf, 'DbtrAgt')
                fin_instn_id = ET.SubElement(dbtr_agt, 'FinInstnId')
                ET.SubElement(fin_instn_id, 'BIC').text = 'BCMRMXMM'

                cdt_trf_tx_inf = ET.SubElement(pmt_inf, 'CdtTrfTxInf')

                pmt_id = ET.SubElement(cdt_trf_tx_inf, 'PmtId')
                instr_id = f'INST-{compra.id}'
                ET.SubElement(pmt_id, 'InstrId').text = instr_id
                ET.SubElement(pmt_id, 'EndToEndId').text = instr_id

                amt = ET.SubElement(cdt_trf_tx_inf, 'Amt')
                if compra.moneda.nombre == "PESOS":
                    moneda = "MXN"
                ET.SubElement(amt, 'InstdAmt', Ccy=moneda).text = f"{monto:.2f}"

                ET.SubElement(cdt_trf_tx_inf, 'ChrgBr').text = 'DEBT'

                cdtr_agt = ET.SubElement(cdt_trf_tx_inf, 'CdtrAgt')
                fin_instn_id_cdtr = ET.SubElement(cdtr_agt, 'FinInstnId')
                bic_banco_receptor = compra.proveedor.banco.bic if compra.proveedor.banco.bic else 'BICDESCONOCIDO'
                ET.SubElement(fin_instn_id_cdtr, 'BIC').text = bic_banco_receptor

                cdtr = ET.SubElement(cdt_trf_tx_inf, 'Cdtr')
                ET.SubElement(cdtr, 'Nm').text = compra.proveedor.nombre.razon_social

                PstlAdr = ET.SubElement(cdtr,'PstlAdr')
                ET.SubElement(PstlAdr, 'StrtNm').text = compra.proveedor.domicilio
                if compra.proveedor.estado:
                    ET.SubElement(PstlAdr, 'TwnNm').text = compra.proveedor.estado.nombre
                if compra.proveedor.nombre.extranjero == False:
                    ET.SubElement(PstlAdr, 'Ctry').text = 'MX'
                else:
                    ET.SubElement(PstlAdr, 'Ctry').text = 'EX'

                cdtr_id = ET.SubElement(cdtr, 'Id')
                cdtr_org_id = ET.SubElement(cdtr_id, 'OrgId')
                cdtr_othr = ET.SubElement(cdtr_org_id, 'Othr')
                ET.SubElement(cdtr_othr, 'Id').text = compra.proveedor.nombre.rfc


                cdtr_acct = ET.SubElement(cdt_trf_tx_inf, 'CdtrAcct')
                cdtr_acct_id = ET.SubElement(cdtr_acct, 'Id')
                cdtr_acct_othr = ET.SubElement(cdtr_acct_id, 'Othr')
                ET.SubElement(cdtr_acct_othr, 'Id').text = str(compra.proveedor.cuenta)

                rmt_inf = ET.SubElement(cdt_trf_tx_inf, 'RmtInf')
                ET.SubElement(rmt_inf, 'Ustrd').text = f"F-{compra.folio}"

            xml_bytes = ET.tostring(root, encoding='utf-8', method='xml')
            #logging.info("XML generado (primeros 500 caracteres):")
            #logging.info(xml_bytes.decode()[:500])
            # Generar secuencial único (persistente en un archivo)
            secuencial_file = '/home/savia/pagos_xml/secuencial.txt'

            # Leer el último secuencial
            if not os.path.exists(secuencial_file):
                ultimo_secuencial = 0
            else:
                with open(secuencial_file, 'r') as f:
                    ultimo_secuencial = int(f.read().strip())

            # Incrementar
            nuevo_secuencial = (ultimo_secuencial + 1) % 1000  # Máximo 3 dígitos: 000-999

            # Guardar el nuevo secuencial para la próxima vez
            with open(secuencial_file, 'w') as f:
                f.write(str(nuevo_secuencial))

            # Formatear a 3 dígitos
            secuencia = '{:03d}'.format(nuevo_secuencial)
            bei = 'VORDCA00H2H'
            country = 'MX'
            #print(country)
            fecha_actual = datetime.now().strftime('%Y%m%d')
            #print(fecha_actual)
            extension = 'CAN'
            nombre_base = f'{bei}_{country}_{fecha_actual}{secuencia}'
            nombre_final = f'{nombre_base}.{extension}' 
            #print(nombre_final)
            # Guardar XML en disco
            xml_path = '/home/savia/pagos_xml/temporal.xml'
            with open(xml_path, 'wb') as f:
                f.write(xml_bytes)
            logging.info(f'Archivo XML generado: {xml_path}')

            # Encriptar el archivo XML con GPG
            encrypted_path = f'/home/savia/pagos_encrypted/{nombre_final}'
            #print(encrypted_path)
            
            subprocess.run([
                '/usr/bin/gpg', '--yes', '--batch', '--trust-model', 'always',
                '--output', encrypted_path,
                '--encrypt', '--sign', 
                '--recipient', 'gruvor1i', 
                '--local-user', 'A5B3FE060FE7283919E6B10732C9AA4231DB66B8',  # clave privada GPG
                xml_path
            ], check=True)
            logging.info(f'Archivo encriptado: {encrypted_path}')
            # 5. Enviar por SFTP

            host = os.getenv("BBVA_SFTP_HOST")
            port = int(os.getenv("BBVA_PORT"))
            username = os.getenv("BBVA_UP")
            password = os.getenv("BBVA_PP")
            remote_path = '/'

            transport = paramiko.Transport((host, port))
            transport.connect(username=username, password=password)
            sftp = paramiko.SFTPClient.from_transport(transport)
            sftp.chdir(remote_path)
            sftp.put(encrypted_path, 'pagos.xml.gpg')
            sftp.close()
            transport.close()
            logging.info(f'Archivo enviado a BBVA SFTP ({host}:{port}{remote_path})')

            messages.success(request, 'Archivo encriptado y enviado por SFTP a BBVA correctamente.')
            return redirect('compras-autorizadas')  # Cambiar por el nombre real de tu vista
        except Exception as e:
            import traceback
            error_trace = traceback.format_exc()

            # Mostrar en pantalla
            messages.error(request, f"❌ Ocurrió un error al ejecutar GPG.")
            messages.error(request, f"🔧 STDOUT: {e.stdout}")
            messages.error(request, f"💥 STDERR: {e.stderr}")
            logger = logging.getLogger('pagos_sftp')
            logger.error("Error al firmar y cifrar el XML con GPG", exc_info=True)
            return redirect('compras-autorizadas')


    context = {
        'compras': compras,
        'cuentas_disponibles': cuentas_disponibles,
    }

    return render(request, 'tesoreria/layout_pagos.html', context)


def descargar_respuestas_bbva():
    host = os.getenv("BBVA_SFTP_HOST")
    port = int(os.getenv("BBVA_PORT"))
    username = os.getenv("BBVA_UG")   
    password = os.getenv("BBVA_PG")     
    remote_path = '/'                 
    local_path = '/home/savia/pagos_respuestas/'

    os.makedirs(local_path, exist_ok=True)

    try:
        transport = paramiko.Transport((host, port))
        transport.connect(username=username, password=password)
        sftp = paramiko.SFTPClient.from_transport(transport)
        sftp.chdir(remote_path)

        archivos = sftp.listdir()
        logging.info(f'Se encontraron {len(archivos)} archivo(s) en {remote_path}.')

        logging.info("📂 Listado completo del directorio remoto:")
        for entry in sftp.listdir_attr(remote_path):
            tipo = '📁 Carpeta' if str(entry.longname).startswith('d') else '📄 Archivo'
            logging.info(f"{tipo}: {entry.filename}")

        for archivo in archivos:
            remote_file = f"{remote_path}{archivo}" if not remote_path.endswith('/') else f"{remote_path}{archivo}"
            local_file = os.path.join(local_path, archivo)

            sftp.get(remote_file, local_file)
            logging.info(f'Archivo encontrado en SFTP: {archivo}')
            logging.info(f'Archivo descargado: {archivo} → {local_file}')

            # Si es archivo .pgp, desencriptarlo
            if archivo.endswith('.pgp') or archivo.endswith('.gpg'):
                desencriptar_pgp(local_file)

        sftp.close()
        transport.close()
        logging.info('Conexión cerrada correctamente después de descargar archivos.')

    except Exception as e:
        logging.error(f'Error al descargar archivos desde BBVA: {str(e)}')

def es_respuesta_bbva(path_xml):
    try:
        tree = ET.parse(path_xml)
        root = tree.getroot()
        claves = ['respuesta', 'ack', 'estatus', 'resultado', 'codigo']
        return any(clave in root.tag.lower() for clave in claves)
    except Exception as e:
        logging.warning(f"No se pudo analizar {path_xml} como XML: {str(e)}")
        return False

def desencriptar_pgp(archivo_pgp):
    global desencriptados, errores
    archivo_xml = archivo_pgp.replace('.pgp', '.xml').replace('.gpg', '.xml')
    if os.path.exists(archivo_xml):
        logging.info(f"Archivo ya desencriptado: {archivo_xml}")
        return
    try:
        logging.info(f"Desencriptando {archivo_pgp}...")
        result = subprocess.run(
            ['gpg', '--batch', '--yes', '--output', archivo_xml, '--decrypt', archivo_pgp],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True
        )
        logging.info(f"Desencriptado exitosamente: {archivo_xml}")
        desencriptados += 1
        if es_respuesta_bbva(archivo_xml):
            logging.info(f"✅ Archivo identificado como respuesta BBVA: {archivo_xml}")
        else:
            logging.info(f"ℹ️ Archivo desencriptado pero no parece respuesta BBVA: {archivo_xml}")
    except subprocess.CalledProcessError as e:
        logging.error(f"Error desencriptando {archivo_pgp}: {e.stderr.decode()}")
        errores += 1
    
def update_comentario_control(request):
    data= json.loads(request.body)
    pk = data["pago_id"]
    dato = data["dato"]
    tipo = data["tipo"]
    pago = Pago.objects.get(id=pk)
    if tipo == "comentario": 
        pago.comentario = dato
    if tipo == "hora":
        pago.pagado_hora = dato
    pago.save()
    # Construye un objeto de respuesta que incluya el dato y el tipo.
    response_data = {
        'dato': dato,
        'tipo': tipo
    }

    return JsonResponse(response_data, safe=False)




def escanear_sftp_recursivo(sftp, remote_path, local_path):
    global descargados, errores
    os.makedirs(local_path, exist_ok=True)
    logging.info(f"📁 Visitando carpeta: {remote_path}")

    try:
        for item in sftp.listdir_attr(remote_path):
            remote_item_path = os.path.join(remote_path, item.filename)
            local_item_path = os.path.join(local_path, item.filename)

            if str(item.longname).startswith('d'):
                escanear_sftp_recursivo(sftp, remote_item_path, local_item_path)
            else:
                logging.info(f"📄 Archivo encontrado: {remote_item_path}")
                try:
                    sftp.get(remote_item_path, local_item_path)
                    logging.info(f"Archivo descargado: {remote_item_path} → {local_item_path}")
                    descargados += 1
                    if item.filename.endswith(('.pgp', '.gpg')):
                        desencriptar_pgp(local_item_path)
                except Exception as e:
                    logging.error(f"Error descargando {remote_item_path}: {str(e)}")
                    errores += 1
    except IOError as e:
        logging.warning(f"No se pudo acceder a {remote_path}: {str(e)}")
        errores += 1


def escanear_todo_bbva():
    global descargados, desencriptados, errores
    descargados = 0
    desencriptados = 0
    errores = 0

    host = os.getenv("BBVA_SFTP_HOST")
    port = int(os.getenv("BBVA_PORT"))
    username = os.getenv("BBVA_UG")   
    password = os.getenv("BBVA_PG")     
    remote_root = '/'                 
    local_root = '/home/savia/pagos_respuestas/'

    try:
        transport = paramiko.Transport((host, port))
        transport.connect(username=username, password=password)
        sftp = paramiko.SFTPClient.from_transport(transport)
        logging.info(f"🔍 Iniciando escaneo completo en SFTP desde: {remote_root}")

        escanear_sftp_recursivo(sftp, remote_root, local_root)

        sftp.close()
        transport.close()
        logging.info("✅ Escaneo completo finalizado correctamente.")
        logging.info(f"📦 Archivos descargados: {descargados}")
        logging.info(f"🔐 Archivos desencriptados: {desencriptados}")
        logging.info(f"❌ Errores durante el proceso: {errores}")

    except Exception as e:
        logging.error(f"❌ Error en escaneo de SFTP: {str(e)}")
        
def convert_excel_control_bancos(cuenta_id, pagos, saldo_inicial_objeto,  start_date_str=None):
    # Paso 1: determinar la fecha de inicio real
    cuenta =  Cuenta.objects.get(id = cuenta_id)
    start_date = None

    if start_date_str:
        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        except ValueError:
            pass  # fecha inválida o malformada

    if not start_date and saldo_inicial_objeto:
        start_date = saldo_inicial_objeto.fecha_inicial

    if not start_date and pagos.exists():
        start_date = pagos.order_by('pagado_real').first().pagado_real

    # Paso 2: calcular el saldo inicial ajustado
    if saldo_inicial_objeto is None:
        saldo_inicial = 0
        fecha_saldo_inicial = "No definido"
    else:
        saldo_inicial = saldo_inicial_objeto.monto_inicial
        fecha_saldo_inicial = saldo_inicial_objeto.fecha_inicial

        if start_date and start_date > saldo_inicial_objeto.fecha_inicial:
            #pagos intermedios se refiere a los pagos que están entre la fecha del saldo inicial de la cuenta y la fecha de inicio que se va a usar para el reporte. 
            pagos_intermedios = Pago.objects.filter(
                cuenta=cuenta,
                hecho=True,
                pagado_real__gte=saldo_inicial_objeto.fecha_inicial,
                pagado_real__lt=start_date,
                eliminado=False
            )
            print('pagos_intermedios_count:', pagos_intermedios.count())

            total_abonos = sum(
                p.monto
                for p in pagos_intermedios
                if not p.spei_devuelto
                and p.tipo is not None
                and p.tipo.nombre == "ABONO"
            )

            total_cargos = sum(
                p.monto
                for p in pagos_intermedios
                if not p.spei_devuelto
                and (
                    p.tipo is None
                    or p.tipo.nombre == "CARGO"
                    or p.tipo.nombre == "TRANSFERENCIA"
                )
            )
            print('saldo_inicial', saldo_inicial)
            print('total_abonos:', total_abonos)
            print('total_cargos:', total_cargos)
            saldo_inicial += total_abonos - total_cargos
            fecha_saldo_inicial = start_date
    print(start_date)
    #print(saldo_inicial_objeto.fecha_inicial)
    pagos = pagos.order_by('pagado_real', 'pagado_hora')
    static_path = settings.STATIC_ROOT
    img_path2 = os.path.join(static_path, 'images', 'logo_vordcab.jpg')
    # Crea un objeto BytesIO para guardar el archivo Excel
    output = BytesIO()

    # Crea un libro de trabajo y añade una hoja
    workbook = xlsxwriter.Workbook(output, {'in_memory': True})
    worksheet = workbook.add_worksheet("Matriz_Compras")
     # Ajustar la altura de las filas 1 y 2
   
     
    date_format = workbook.add_format({'num_format': 'dd/mm/yyyy'})
    # Define los estilos
    head_style = workbook.add_format({'bold': True, 'font_color': 'FFFFFF', 'bg_color': '#16324F', 'font_name': 'Arial', 'font_size': 11})
    body_style = workbook.add_format({'font_name': 'Calibri', 'font_size': 10})
    money_style = workbook.add_format({'num_format': '$ #,##0.00', 'font_name': 'Calibri', 'font_size': 10})
    date_style = workbook.add_format({'num_format': 'dd/mm/yyyy', 'font_name': 'Calibri', 'font_size': 10})
    percent_style = workbook.add_format({'num_format': '0.00%', 'font_name': 'Calibri', 'font_size': 10})
    messages_style = workbook.add_format({'font_name':'Arial Narrow', 'font_size':11})
    header_format = workbook.add_format({'bold': True, 'align': 'center', 'valign': 'vcenter', 'border': 1})
    cell_format = workbook.add_format({'align': 'center', 'valign': 'vcenter', 'border': 1})
    d_cell_format = workbook.add_format({'num_format': 'dd/mm/yyyy','align': 'center', 'valign': 'vcenter', 'border': 1})
    title_format = workbook.add_format({'font_name': 'Calibri', 'font_size': 18, 'bold': True, 'align': 'center', 'valign': 'vcenter', 'border': 1})
    vordcab_format = workbook.add_format({'font_color': 'FFFFFF', 'bg_color': '#16324F','font_name': 'Calibri', 'font_size': 18, 'bold': True, 'align': 'center', 'valign': 'vcenter', 'border': 1})
    h_money_style = workbook.add_format({'num_format': '$ #,##0.00', 'font_name': 'Calibri', 'font_size': 10, 'bold': True, 'align': 'center', 'valign': 'vcenter', 'border': 1})
    # Ajustar el ancho de las columnas
    worksheet.set_column('A:A', 20)  # Fecha
    #worksheet.set_column('B:B', 20)  # Empresa
    worksheet.set_column('B:B', 35)  # Empresa/Proveedor
    worksheet.set_column('C:C', 25)  # Cuenta
    worksheet.set_column('D:D', 30)  # Concepto/Servicio
    worksheet.set_column('E:E', 25)  # Contrato
    worksheet.set_column('F:F', 25)  # Sector
    worksheet.set_column('G:G', 20)  # Distrito
    worksheet.set_column('H:H', 20)  # Monto
    worksheet.set_column('I:I', 20)  # Saldo
    worksheet.set_column('J:J', 20)  # Saldo
    # worksheet.set_column('K:K', 20)  # Saldo

    worksheet.set_row(0, 40)  # Fila 1 (índice 0) con altura 40
    worksheet.set_row(1, 30)  # Fila 2 (índice 1) con altura 30

    # Insertar el logo en la hoja de trabajo
    worksheet.insert_image('A1', img_path2, {'x_scale': 1, 'y_scale': 1})

    # Agregar y fusionar celdas para el encabezado
    worksheet.write('I1', 'Preparado Por:', header_format)
    worksheet.write('I2', 'SUBD FIN', cell_format)
    worksheet.write('J1', 'Aprobación', header_format)
    worksheet.write('J2', 'DG', cell_format)

    worksheet.merge_range('C1:H2', 'CONTROL DE BANCOS', title_format)
    worksheet.merge_range('A3:B3', 'Número de documento', header_format)
    worksheet.merge_range('A4:B4', 'SEOV-TES-N4-01.03', cell_format)
    
    worksheet.merge_range('C3:D3', 'Clasificación del documento', header_format)
    worksheet.merge_range('C4:D4', 'Controlado', cell_format)
    worksheet.merge_range('E3:F3', 'Nivel del documento', header_format)
    worksheet.merge_range('E4:F4', 'N5', cell_format)
    
    worksheet.write('G3', 'Revisión No.', header_format)
    worksheet.write('G4', '000', cell_format)
    worksheet.write('H3', 'Fecha de emisión', header_format)
    worksheet.write('H4', '12/09/2022', d_cell_format)
    worksheet.merge_range('I3:J3', 'Fecha Revisión', header_format)
    worksheet.merge_range('I4:J4', '', cell_format)
    #worksheet.write('I3', 'Fecha de emisión', header_format)
    
    worksheet.merge_range('A5:J8', 'GRUPO VORDCAB, S.A. DE C.V.', vordcab_format)
  
    if not pagos.exists():
        worksheet.merge_range('A9:B9', 'INSTITUCIÓN BANCARIA: NO HAY PAGOS DISPONIBLES', header_format)
    else:
        worksheet.merge_range('A9:B9', 'INSTITUCIÓN BANCARIA: '+ str(cuenta.banco.nombre), header_format)
   
    
    worksheet.merge_range('A10:B10', 'CUENTA BANCARIA: '+ str(cuenta.cuenta), header_format)
    worksheet.merge_range('A11:B11', 'DISTRITO: ' + str(cuenta.encargado.distritos), header_format)
    worksheet.merge_range('A12:B12', 'RESPONSABLE DE CUENTA: ' + str(cuenta.encargado.staff.staff.first_name)+ ' '+ str(cuenta.encargado.staff.staff.last_name), header_format)

    worksheet.write('H9', 'PERIODO:', header_format)
    #worksheet.write('I9', 'MES', cell_format)
    #worksheet.write('J9', 'AÑO', cell_format)
   
    
    worksheet.write('I10', 'SALDO INICIAL' , header_format)
    worksheet.write('G10', 'Fecha Saldo Inicial')
    worksheet.write('H10', fecha_saldo_inicial, date_style)
    worksheet.write('J10', saldo_inicial, h_money_style)
    worksheet.write('I11', 'SALDO FINAL', header_format)

    columns = ['Fecha','Empresa/Colaborador','Folio','Concepto/Servicio','Proyecto','Subproyecto','Distrito','Cargo','Abono','Saldo','Comentario Pago','Activo Fijo']

    columna_max = len(columns)+2

    #worksheet.write(0, columna_max - 1, 'Reporte Creado Automáticamente por SAVIA Vordcab. UH', messages_style)
    #worksheet.write(1, columna_max - 1, 'Software desarrollado por Grupo Vordcab S.A. de C.V.', messages_style)
    worksheet.set_column(columna_max - 1, columna_max, 30)  # Ajusta el ancho de las columnas nuevas
    
    for col_num, header in enumerate(columns):
        worksheet.write(12, col_num, header, head_style)

    folios_unicos = set()  # Mantener un conjunto de folios únicos

    row_num = 13
    for pago in pagos:
        proveedor = pago.detalles_comprobante.get('titular_cuenta_2','No disponible') 
        print('proveedor:',proveedor)
        fecha = pago.pagado_real
        empresa = pago.cuenta.empresa.nombre
        if proveedor == "No disponible":
            if hasattr(pago, 'oc') and pago.oc :
                proveedor = pago.oc.proveedor.nombre.razon_social
            elif hasattr(pago, 'gasto') and pago.gasto:
                if pago.gasto.colaborador:
                    proveedor = f"{pago.gasto.colaborador.staff.staff.first_name} {pago.gasto.colaborador.staff.staff.last_name}"
                else:
                    proveedor = f"{pago.gasto.staff.staff.staff.first_name} {pago.gasto.staff.staff.staff.last_name}"
            elif hasattr(pago, 'viatico') and pago.viatico:
                if pago.viatico.colaborador:
                    proveedor = f"{pago.viatico.colaborador.staff.staff.first_name} {pago.viatico.colaborador.staff.staff.last_name}"
                else:
                    proveedor = f"{pago.viatico.staff.staff.staff.first_name} {pago.viatico.staff.staff.staff.last_name}"
            elif pago.empresa_beneficiario:
                proveedor = pago.empresa_beneficiario
        #else:
        #    if pago.tesorero:
        #        proveedor = pago.detalles_comprobante.get('titular_cuenta_2', 'No disponible') 
        #    else:
        #        proveedor = "No disponible"

        cuenta = pago.cuenta.cuenta
        concepto_servicio = pago.detalles_comprobante.get('motivo_pago')
        #if motivo and motivo != 'No disponible':
            # usar motivo
        #    print(motivo)
        #else:
        #    print("No hay motivo de pago disponible")
      
        
        if hasattr(pago, 'oc') and pago.oc:
            folio = f"OC{pago.oc.folio}"
            contrato = pago.oc.req.orden.proyecto.nombre
            sector = pago.oc.req.orden.subproyecto.nombre
            activo = pago.oc.req.orden.activo.eco_unidad if pago.oc.req.orden.activo else ''
        elif hasattr(pago, 'gasto') and pago.gasto:
            folio = f"G{pago.gasto.folio}"
            activo = ''
            articulos_gasto = Articulo_Gasto.objects.filter(gasto=pago.gasto)
            proyectos = set()
            subproyectos = set()
            for articulo in articulos_gasto:
                if articulo.proyecto:
                    proyectos.add(str(articulo.proyecto.nombre))
                if articulo.subproyecto:
                    subproyectos.add(str(articulo.subproyecto.nombre))
            contrato = ', '.join(proyectos)
            sector = ', '.join(subproyectos)
       
            
        elif hasattr(pago, 'viatico') and pago.viatico:
            folio = f"V{pago.viatico.folio}"
            contrato = pago.viatico.proyecto.nombre
            sector = pago.viatico.subproyecto.nombre
            activo = ''
        else:
            concepto_servicio = str(pago.tipo)
            folio = f'NA - {pago.tipo.nombre}'
            contrato = ''
            sector = ''
            activo = ''
       

        # Determinar contrato y sector
       
        if hasattr(pago, 'oc') and pago.oc:
           
            productos = pago.oc.articulocomprado_set.all()

            nombres = [
                producto.producto.producto.articulos.producto.producto.nombre
                for producto in productos
                if producto.producto
            ]

            comentarios = ', '.join(nombres).upper() if nombres else 'NO HAY COMENTARIOS DISPONIBLES'
        elif hasattr(pago, 'viatico') and pago.viatico:            
            comentarios = f"{pago.viatico.lugar_partida}-{pago.viatico.lugar_comision} | {pago.viatico.comentario_general}"
        elif hasattr(pago, 'gasto') and pago.gasto:
            
            if pago.gasto.comentario:
                comentarios = pago.gasto.comentario.strip().upper()
            else:
                comentarios_articulos = [
                    (a.comentario or '').strip().upper()
                    for a in articulos_gasto if a.comentario
                ]
                comentarios = ', '.join(comentarios_articulos) if comentarios_articulos else 'NO HAY COMENTARIOS DISPONIBLES'
        else:
            comentarios = pago.comentario
            

        if pago.comentario:
            comentario_pago = pago.comentario
        else:
            comentario_pago = 'NO HAY COMENTARIOS DISPONIBLES'

        if pago.spei_devuelto:
            comentarios = f"SPEI DEVUELTO - {comentarios or ''}"

        distrito = pago.oc.req.orden.distrito.nombre if hasattr(pago, 'oc') and pago.oc else (pago.gasto.distrito.nombre if hasattr(pago, 'gasto') and pago.gasto else (pago.viatico.distrito.nombre if hasattr(pago, 'viatico') and pago.viatico else (pago.distrito.nombre if pago.distrito else '')))
        cargo = ''
        abono = ''
        if pago.spei_devuelto:
            # El dinero salió y regresó a la misma cuenta.
            cargo = pago.monto
            abono = pago.monto

        elif (
            pago.tipo is None
            or pago.tipo.nombre == "CARGO"
            or pago.tipo.nombre == "TRANSFERENCIA"
        ):
            cargo = pago.monto

        elif pago.tipo.nombre == "ABONO":
            abono = pago.monto
        
   

        # Escribir los datos en el archivo Excel
        worksheet.write(row_num, 0, fecha.strftime('%d/%m/%Y') if fecha else '', date_style)
        worksheet.write(row_num, 1, empresa)
        worksheet.write(row_num, 1, proveedor)
        worksheet.write(row_num, 2, folio)
        worksheet.write(row_num, 3, comentarios)

        worksheet.write(row_num, 4, contrato)
        worksheet.write(row_num, 5, sector)
        worksheet.write(row_num, 6, distrito)
        worksheet.write(row_num, 7, cargo, money_style)
        worksheet.write(row_num, 8, abono, money_style)
        worksheet.write(row_num, 10, comentario_pago)
        worksheet.write(row_num, 11, activo)  # Ajusta la altura de la fila para comentarios largos
        # Saldo en la columna 9 (índice 9 = columna J)
        if row_num <= 12:
            # Primera fila de saldo, usa saldo inicial
            # Ya está escrito en J13
            pass
        elif row_num == 13:
            # Fila 14: saldo inicial en J10 - cargo actual + abono actual
            fila_actual_excel = row_num + 1  # Excel indexa desde 1
            celda_saldo_inicial = 'J10'
            celda_cargo_actual = f'H{fila_actual_excel}'
            celda_abono_actual = f'I{fila_actual_excel}'

            formula_saldo = f'={celda_saldo_inicial} - {celda_cargo_actual} + {celda_abono_actual}'
            worksheet.write_formula(row_num, 9, formula_saldo, money_style)

        else:
            # Desde la fila 14 en adelante, calcula el saldo dinámico
            fila_actual_excel = row_num + 1  # Excel indexa desde 1
            fila_anterior_excel = fila_actual_excel - 1

            # Celdas relevantes
            celda_saldo_anterior = f'J{fila_anterior_excel}'
            celda_cargo_actual = f'H{fila_actual_excel}'
            celda_abono_actual = f'I{fila_actual_excel}'

            # Fórmula: saldo anterior - cargo + abono
            formula_saldo = f'={celda_saldo_anterior} - {celda_cargo_actual} + {celda_abono_actual}'
            worksheet.write_formula(row_num, 9, formula_saldo, money_style)

        
        row_num += 1

    last_filled_row = row_num
    worksheet.write_formula('J11', f'J{last_filled_row}', h_money_style)
    #worksheet.write_formula('I9', f'={last_filled_cell}', h_money_style)
    worksheet.write_formula('I9', 'A14', date_style)
    worksheet.write_formula('J9', f'A{last_filled_row}', date_style)
     # Agregar el marco general desde A1 hasta J12
    border_format = workbook.add_format({
        'top': 1,
        'bottom': 1,
        'left': 1,
        'right': 1
    })
    

    # Aplicar el borde derecho
    #for row in range(12):
        #worksheet.write(row, 9, '', border_format)
   
    workbook.close()

    # Construye la respuesta
    output.seek(0)

    response = HttpResponse(
        output.read(), 
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
    response['Content-Disposition'] = f'attachment; filename=Control_Bancos_{dt.date.today()}.xlsx'
      # Establecer una cookie para indicar que la descarga ha iniciado
    response.set_cookie('descarga_iniciada', 'true', max_age=20)  # La cookie expira en 20 segundos
    output.close()
    return response


def cfdi_compras(request, pk):
    factura = Facturas.objects.get(id=pk)
    data = factura.emisor

    # Verificar y asignar un valor predeterminado para impuestos si es None
    if data['impuestos'] is None:
        data['impuestos'] = 0.0

    # Verificar y asignar un valor predeterminado para total si es None
    if data['total'] is None:
        data['total'] = 0.0

    # Verificar y asignar un valor predeterminado para subtotal si es None
    if data['subtotal'] is None:
        data['subtotal'] = 0.0

    if data.get('iva_retenido') is None:
        data['iva_retenido'] = 0.0

    if data.get('isr_retenido') is None:
        data['isr_retenido'] = 0.0
        
    prussian_blue = Color(0.0859375,0.1953125,0.30859375)
    if not data:
        return HttpResponse("Error al parsear el archivo XML", status=400)

    buffer = io.BytesIO()

    titulo_style = ParagraphStyle('Titulo', fontName='Helvetica-Bold', fontSize=12, textColor=prussian_blue)
    section_style = ParagraphStyle('Section', fontName='Helvetica-Bold',fontSize=10, spaceAfter=4)
    body_style = ParagraphStyle('Body', fontName='Helvetica', fontSize=8, leading=10)
    small_style = ParagraphStyle('Small', fontName='Helvetica', fontSize=6, leading=8)
    cell_style = ParagraphStyle('Cell', fontName='Helvetica', fontSize=6, leading=7, wordWrap='CJK')
    cell_hdr_style = ParagraphStyle('CellHdr', fontName='Helvetica-Bold', fontSize=6, leading=7, textColor=colors.white)
    total_lbl = ParagraphStyle('TotalLbl', fontName='Helvetica-Bold', fontSize=8, textColor=colors.white, alignment=TA_RIGHT)
    total_val = ParagraphStyle('TotVal', fontName='Helvetica', fontSize=8, textColor=colors.white, alignment=TA_RIGHT)

    qr_data = (
        f"https://verificacfdi.facturaelectronica.sat.gob.mx/default.aspx"
        f"?id={data['uuid']}&re={data['rfc_emisor']}&rr={data['rfc_receptor']}"
        f"&tt={data['total']}&fe={data['sello_cfd'][-8:]}"
    )

    qr_img = qrcode.make(qr_data)
    qr_buf = io.BytesIO()
    qr_img.save(qr_buf, format='PNG') 
    qr_buf.seek(0)

    story = []

    story.append(Paragraph("FACTURA GENERADA POR SAVIA 2.1", titulo_style))
    story.append(Spacer(1,8))

    emisor_block = [
        Paragraph("Datos del Emisor", section_style),
        Paragraph(f"RFC: {data['rfc_emisor']}", body_style),
        Paragraph(f"Nombre: {data['nombre_emisor']}", body_style),
        Paragraph(f"Regimen Fiscal: {data['regimen_fiscal_emisor']}", body_style),
        Paragraph(f"Lugar de Expedicion: {data['lugar_expedicion']}", body_style),
        Paragraph(f"Fecha y hora de expedicion: {data['fecha']}", body_style),
        Paragraph(f"Moneda: {data['moneda']}", body_style),
        Paragraph(f"Forma de Pago: {data['forma_pago']}", body_style),
    ]

    receptor_block = [
        Paragraph("Datos del Receptor:", section_style),
        Paragraph(f"RFC: {data['rfc_receptor']}", body_style),
        Paragraph(f"Nombre: {data['nombre_receptor']}", body_style),
        Paragraph(f"Régimen Fiscal: {data['regimen_fiscal_receptor']}", body_style),
        Paragraph(f"Código Postal: {data['codigo_postal']}", body_style),
        Paragraph(f"Uso del CFDI: {data['uso_cfdi']}", body_style),
    ]

    header_tbl = Table([[emisor_block, receptor_block, ""]], colWidths=[7.5 * cm, 7.5 * cm, 3.0 * cm],)
    header_tbl.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
    ]))

    story.append(header_tbl)
    story.append(Spacer(1, 12))

    tabla_data= [[
        Paragraph("CANT", cell_hdr_style),
        Paragraph("CLAVE", cell_hdr_style),
        Paragraph("CONCEPTO", cell_hdr_style),
        Paragraph("U DE M", cell_hdr_style),
        Paragraph("P.U", cell_hdr_style),
        Paragraph("IMPORTE", cell_hdr_style),
        Paragraph("IMPUESTO", cell_hdr_style),
        Paragraph("TIPO TASA", cell_hdr_style),
    ]]

    for item in data ['resultados']:
        cantidad = float(item['cantidad'])
        valor_unitario = float(item['precio'])
        importe = float(item['importe'])
        impuesto = item['impuesto']
        tasa = item['tasa_cuota']
        impuesto = 0.0 if impuesto == 'N/A' else float(impuesto)
        tasa = 0.0 if tasa == 'N/A' else float(tasa)

        tabla_data.append([
            f"{cantidad:.2f}",
            item['clave'],
            Paragraph(item['descripcion'], cell_style),
            Paragraph(item['unidad'], cell_style),
            f"{valor_unitario:,.2f}",
            f"{importe:,.2f}",
            f"{impuesto:,.2f}",
            f"{tasa:.2f}",
        ])

    conceptos_tbl = Table(
        tabla_data,
        colWidths=[1.0 * cm, 1.5 * cm, 8.5 * cm, 1.5 * cm, 2 * cm, 2 * cm, 1.5 * cm, 1.5 * cm ],
        repeatRows=1,
        splitByRow=1,
    )

    conceptos_tbl.setStyle(TableStyle([
        ('INNERGRID', (0, 0), (-1, -1), 0.25, colors.black),
        ('BOX', (0, 0), (-1, -1), 0.25, colors.black),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BACKGROUND', (0, 0), (-1, 0), prussian_blue),
        ('FONTSIZE', (0, 0), (-1, -1), 7),
    ]))

    story.append(conceptos_tbl)
    story.append(Spacer(1, 12))

    total_letras = num2words(float(data['total']), lang='es', to='currency', currency='MXN')
    importe_para = Paragraph(f"<b>Importe con letra: </b> {total_letras}", body_style)

    totales_rows = [
        [Paragraph("Subtotal: ", total_lbl), Paragraph(f"{float(data['subtotal']):,.2f}", total_val)],
        [Paragraph("Impuestos trasladados: ", total_lbl), Paragraph(f"{float(data['impuestos']):,.2f}", total_val)],
    ]

    if float(data['iva_retenido']) > 0:
        totales_rows.append([
            Paragraph("Impuestos retenidos: ", total_lbl),
            Paragraph(f"{float(data['iva_retenido']):,.2f}", total_val),
        ])

    if float(data['isr_retenido']) > 0:
        totales_rows.append([
            Paragraph("ISR: ", total_lbl),
            Paragraph(f"{float(data['isr_retenido']):,.2f}", total_val),
        ])

    totales_rows.append([
        Paragraph("Total:", total_lbl),
        Paragraph(f"{float(data['total']):,.2f}", total_val),
    ])

    totales_tbl = Table(totales_rows, colWidths=[5.5 * cm, 3.0 * cm])
    totales_tbl.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), prussian_blue),
        ('BOX', (0, 0), (-1, -1), 0.5, prussian_blue),
        ('ALIGN', (0, 0), (-1, -1), 'RIGHT'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))

    bloque_totales = Table([[importe_para, totales_tbl]], colWidths=[9.0 * cm, 8.5 * cm])
    bloque_totales.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
    ]))

    story.append(KeepTogether([bloque_totales]))
    story.append(Spacer(1, 15))

    otros_detalles = [
        [Paragraph("Folio Fiscal", cell_hdr_style),
         Paragraph("Fecha y Hora de Certificación", cell_hdr_style),
         Paragraph("No. Certificado Digital", cell_hdr_style),
         Paragraph("Metodo de Pago", cell_hdr_style)],
        [Paragraph(str(data['uuid']), cell_style),
         Paragraph(str(data['fecha_timbrado']), cell_style),
         Paragraph(str(data['no_certificado']), cell_style),
         Paragraph(str(data['metodo_pago']), cell_style)],
    ]

    detalles_tbl = Table(otros_detalles, colWidths=[5.0 * cm, 5.5 * cm, 4.5 * cm, 4.0 * cm])
    detalles_tbl.setStyle(TableStyle([
        ('INNERGRID', (0, 0), (-1, -1), 0.25, colors.black),
        ('BOX', (0, 0), (-1, -1), 0.25, colors.black),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BACKGROUND', (0, 0), (-1, 0), prussian_blue),
        ('FONTSIZE', (0, 0), (-1, 0), 8),
    ]))

    story.append(detalles_tbl)
    story.append(Spacer(1, 6))

    story.append(HRFlowable(width="100%", thickness=0.5, color=colors.black))
    story.append(Spacer(1, 3))

    sellos_paragraphs = [
        Paragraph("ESTE DOCUMENTO ES UNA REPRESENTACIÓN IMPRESA DE UN CFDI v4.0", small_style),
        Spacer(1, 3),
        Paragraph(f"<b>Sello Digital del CFDI: </b> {data['sello_cfd']}", small_style),
        Spacer(1, 3),
        Paragraph(f"<b>Sello del SAT: </b> {data['sello_sat']}", small_style),
        Spacer(1, 3),
        Paragraph(f"<b>No. serie CSD SAT: </b> {data['no_certificado']}", small_style),
        Spacer(1, 3),
        Paragraph(f"<b>Cadena Original del complemento de certificación digital del SAT: </b> {data['cadena_original']}", small_style),
    ]

    qr_image = Image(qr_buf, width=2.5 * cm, height=2.5 * cm)

    sellos_tbl = Table(
        [[sellos_paragraphs, qr_image]],
        colWidths=[15.5 * cm, 3.5 * cm]
    )
    sellos_tbl.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'BOTTOM'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
    ]))

    
    story.append(KeepTogether([sellos_tbl]))

    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        leftMargin=30, rightMargin=30, topMargin=40, bottomMargin=40,
    )

    doc.build(story)
    buffer.seek(0)
    return buffer


    # # Verificar y asignar un valor predeterminado para impuestos si es None
    # if data['impuestos'] is None:
    #     data['impuestos'] = 0.0

    # # Verificar y asignar un valor predeterminado para total si es None
    # if data['total'] is None:
    #     data['total'] = 0.0

    # # Verificar y asignar un valor predeterminado para subtotal si es None
    # if data['subtotal'] is None:
    #     data['subtotal'] = 0.0

    # if data.get('iva_retenido') is None:
    #     data['iva_retenido'] = 0.0

    # if data.get('isr_retenido') is None:
    #     data['isr_retenido']

    # prussian_blue = Color(0.0859375,0.1953125,0.30859375)
    # if not data:
    #     return HttpResponse("Error al parsear el archivo XML", status=400)

    # buffer = io.BytesIO()
    # c = canvas.Canvas(buffer, pagesize=letter)
    # width, height = letter
    
    # # Generar código QR
    # qr_data = f"https://verificacfdi.facturaelectronica.sat.gob.mx/default.aspx?id={data['uuid']}&re={data['rfc_emisor']}&rr={data['rfc_receptor']}&tt={data['total']}&fe={data['sello_cfd'][-8:]}"
    # qr_img = qrcode.make(qr_data)
    
    # with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as temp_file:
    #     qr_img.save(temp_file)
    #     temp_file.seek(0)
    #     qr_x = 500
    #     qr_y = height - 700
    #     qr_size = 2.75 * cm
    #     c.drawImage(temp_file.name, qr_x, qr_y, qr_size, qr_size)

    # # Título
    # c.setFillColor(prussian_blue)
    # c.setFont("Helvetica-Bold", 10)
    # c.drawString(30, height - 40, "FACTURA GENERADA POR SAVIA 2.1")

    # # Datos del Emisor
    # c.setFillColor(black)
    # c.setFont("Helvetica-Bold", 12)
    # c.drawString(30, height - 80, "Datos del Emisor:")
    
    # c.setFont("Helvetica", 8)
    # alineado_x = 30
    # alineado_y = height - 100
    # alineado_y2 = alineado_y
    # line_height = 12

    # c.drawString(alineado_x, alineado_y, f"RFC: {data['rfc_emisor']}")
    # alineado_y -= line_height
    # c.drawString(alineado_x, alineado_y, f"Nombre: {data['nombre_emisor']}")
    # alineado_y -= line_height
    # c.drawString(alineado_x, alineado_y, f"Régimen Fiscal: {data['regimen_fiscal_emisor']}")
    # alineado_y -= line_height
    # c.drawString(alineado_x, alineado_y, f"Lugar de Expedición: {data['lugar_expedicion']}")
    # alineado_y -= line_height
    # c.drawString(alineado_x, alineado_y, f"Fecha y hora de expedición: {data['fecha']}")
    # alineado_y -= line_height
    # c.drawString(alineado_x, alineado_y, f"Moneda: {data['moneda']}")
    # alineado_y -= line_height
    # c.drawString(alineado_x, alineado_y, f"Forma de Pago: {data['forma_pago']}")

    # # Datos del Receptor
    # alineado_y -= 2 * line_height
    # c.setFont("Helvetica-Bold", 12)
    # c.drawString(alineado_x + 350, height - 80, "Datos del Receptor:")
    
    # c.setFont("Helvetica", 8)
    # alineado_y -= line_height
    # c.drawString(alineado_x + 350, alineado_y2, f"RFC: {data['rfc_receptor']}")
    # alineado_y2 -= line_height
    # c.drawString(alineado_x + 350, alineado_y2, f"Nombre: {data['nombre_receptor']}")
    # alineado_y2 -= line_height
    # c.drawString(alineado_x + 350, alineado_y2, f"Régimen Fiscal: {data['regimen_fiscal_receptor']}")
    # alineado_y2 -= line_height
    # c.drawString(alineado_x + 350, alineado_y2, f"Régimen Fiscal: {data['codigo_postal']}")
    # alineado_y2 -= line_height
    # c.drawString(alineado_x + 350, alineado_y2, f"Uso del CFDI: {data['uso_cfdi']}")

    # # Conceptos (Tabla)
    # alineado_y -= line_height
    # # Configuración del estilo para los párrafos
    # styles = getSampleStyleSheet()
    # styleN = styles['Normal']
    # styleN.wordWrap = 'CJK'  # Ajusta automáticamente el texto
    # # Crear un estilo personalizado
    # custom_style = ParagraphStyle(
    #     'CustomStyle',
    #     parent=styleN,
    #     fontSize=6,  # Ajusta el tamaño del texto aquí
    #     leading=7,   # Ajusta el interlineado aquí si es necesario
    # )

    # # Preparamos los datos de la tabla
    # table_data = [["CANT", "CLAVE", "CONCEPTO", "U DE M", "P.U.", "IMPORTE", "IMPUESTO", "TIPO TASA"]]
    # for item in data['resultados']:
    #     descripcion = item['descripcion']
    #     cantidad = float(item['cantidad'])
    #     unidad = item['unidad']
    #     valor_unitario = float(item['precio'])
    #     importe = float(item['importe'])
    #     # Verificar y convertir solo si el valor no es 'N/A'
    #      # Inicializar las variables impuesto y tasa
    #     impuesto = item['impuesto']
    #     tasa = item['tasa_cuota']
    #     if impuesto != 'N/A':
    #         impuesto = float(impuesto)
    #     else:
    #         impuesto = 0.0  # o cualquier valor predeterminado que consideres adecuado
        
    #     if tasa != 'N/A':
    #         tasa = float(tasa)
    #     else:
    #         tasa = 0.0  # o cualquier valor predeterminado que consideres adecuado
    #     clave = item['clave']
    #      # Crear un párrafo para la descripción
    #     descripcion_paragraph = Paragraph(descripcion, custom_style)
    #     unidad_paragraph = Paragraph(unidad, custom_style)
    #     table_data.append([
    #         f"{cantidad:.2f}",
    #         clave,
    #         descripcion_paragraph,
    #         unidad_paragraph,
    #         f"{valor_unitario:,.2f}",
    #         f"{importe:,.2f}",
    #         f"{impuesto:,.2f}",
    #         f"{tasa:.2f}",
    #     ])

    # # Crear la tabla
    # table = Table(table_data, colWidths=[1.0 * cm, 1.5 * cm, 8.5 * cm, 1.5 * cm, 2 * cm, 2 * cm, 1.5 * cm, 1.5 * cm, 1.5 * cm])
    # table.setStyle(TableStyle([
    #     ('INNERGRID', (0, 0), (-1, -1), 0.25, colors.black),
    #     ('BOX', (0, 0), (-1, -1), 0.25, colors.black),
    #     ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    #     ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
    #     ('FONTSIZE', (0, 0), (-1, 0), 6),
    #     ('BACKGROUND', (0, 0), (-1, 0), prussian_blue),
    #     ('TEXTCOLOR', (0, 1), (-1, -1), colors.black),
    #     ('FONTSIZE', (0, 1), (-1, -1), 7),
    # ]))

    # # Guardar la tabla en el PDF
    # table.wrapOn(c, width, height)
    # table.drawOn(c, alineado_x, alineado_y - len(table_data) * line_height)

    # # Ajustar el alineado_y para seguir escribiendo debajo de la tabla
    # alineado_y -= len(table_data) * line_height + 2 * line_height

    # # Totales
    # c.setFont("Helvetica-Bold", 12)
   
    # c.setFont("Helvetica", 10)
    # alineado_y -= line_height

    #  # Importe con letra
    # alineado_y -= 2 * line_height
    # c.drawString(alineado_x, alineado_y, "Importe con Letra:")
    # total_letras = num2words(float(data['total']), lang='es', to='currency', currency='MXN')
    # c.drawString(alineado_x, alineado_y - 10, total_letras)
    # #c.drawRightString(alineado_x, alineado_y , f"{data['importe_con_letra']}")
    # # REC (Dist del eje Y, Dist del eje X, LARGO DEL RECT, ANCHO DEL RECT)
    # c.setFillColor(prussian_blue)
    # c.rect(alineado_x + 390 ,alineado_y - 50,110,62, fill=True, stroke=False) #Barra azul superior | Subtotal
    # c.setFillColor(white)
    # c.drawRightString(alineado_x + 500, alineado_y , f"Subtotal:")
    # c.setFillColor(black)
    # c.drawRightString(alineado_x + 555, alineado_y, f"{float(data['subtotal']):,.2f}")
    # alineado_y -= line_height
    # c.setFillColor(white)
    # c.drawRightString(alineado_x + 500, alineado_y, f"Impuestos trasladados:")
    # c.setFillColor(black)
    # c.drawRightString(alineado_x + 555, alineado_y, f"{float(data['impuestos']):,.2f}")
    # alineado_y -= line_height
    # if data['iva_retenido'] > 0:
    #     c.setFillColor(white)
    #     c.drawRightString(alineado_x + 500, alineado_y, f"Impuestos retenidos:")
    #     c.setFillColor(black)
    #     c.drawRightString(alineado_x + 555, alineado_y, f"{float(data['iva_retenido']):,.2f}")
    #     alineado_y -= line_height
    # if data['isr_retenido'] > 0:
    #     c.setFillColor(white)
    #     c.drawRightString(alineado_x + 500, alineado_y, f"ISR:")
    #     c.setFillColor(black)
    #     c.drawRightString(alineado_x + 555, alineado_y, f"{float(data['isr_retenido']):,.2f}")
    #     alineado_y -= line_height
    # c.setFillColor(white)
    # c.drawRightString(alineado_x + 500, alineado_y, f"Total:")
    # c.setFillColor(black)
    # c.drawRightString(alineado_x + 555, alineado_y, f"{float(data['total']):,.2f}")
    # # Otros detalles
    

    # otros_detalles = [
    #     ["Folio Fiscal", "Fecha y Hora de Certificación", "No. Certificado Digital", "Método de Pago"],
    #     [data['uuid'], data['fecha_timbrado'], data['no_certificado'], data['metodo_pago']]
    # ]
    # detalles_table = Table(otros_detalles, colWidths=[5 * cm, 5 * cm, 4.5 * cm, 4.5 * cm])
    # detalles_table.setStyle(TableStyle([
    #     ('INNERGRID', (0, 0), (-1, -1), 0.25, colors.black),
    #     ('BOX', (0, 0), (-1, -1), 0.25, colors.black),
    #     ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    #     ('BACKGROUND', (0, 0), (-1, 0), prussian_blue),
    #     ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
    #     ('FONTSIZE', (0, 0), (-1, 0), 8),
    #     ('TEXTCOLOR', (0, 1), (-1, -1), colors.black),
    #     ('FONTSIZE', (0, 1), (-1, -1), 6),
    # ]))

    # # Guardar la tabla de detalles en el PDF
    # detalles_table.wrapOn(c, width, height)
    # detalles_table.drawOn(c, alineado_x, 180)
    # alineado_y -= 4 * line_height
    #  # Utilizar Paragraph para las líneas largas
    # styles = getSampleStyleSheet()
    # styleN = styles["BodyText"]
    # styleN.fontSize = 6
    # c.setFont("Helvetica", 6)
    # c.line(30,177,580,177)
    # c.drawString(alineado_x, 170, f"ESTE DOCUMENTO ES UNA REPRESENTACIÓN IMPRESA DE UN CFDI v4.0")
    
    # # Reducir el ancho de los párrafos
    # reduced_width = width * 0.7  # Ajusta este valor según sea necesario

    # sello_cfd_paragraph = Paragraph(f"Sello Digital del CFDI: {data['sello_cfd']}", styleN)
    # sello_cfd_paragraph.wrapOn(c,  reduced_width, line_height * 4)
    # sello_cfd_paragraph.drawOn(c, alineado_x, 130)
    # alineado_y -= line_height * 5
    
    # sello_sat_paragraph = Paragraph(f"Sello del SAT: {data['sello_sat']}", styleN)
    # sello_sat_paragraph.wrapOn(c,  reduced_width, line_height * 4)
    # sello_sat_paragraph.drawOn(c, alineado_x, 90)
    # alineado_y -= line_height * 3
    # c.drawString(alineado_x, 40, f"No. serie CSD SAT {data['no_certificadoSAT']}")

    # sello_cfd_paragraph = Paragraph(f"Cadena Original del complemento de certificación digital del SAT: {data['cadena_original']}", styleN)
    # sello_cfd_paragraph.wrapOn(c,  reduced_width, line_height * 4)
    # sello_cfd_paragraph.drawOn(c, alineado_x, 50)
    # alineado_y -= line_height * 5
    
   

    # c.showPage()
    # c.save()

    # buffer.seek(0)
    # return buffer

# def generar_cfdi(request, pk):
#     #
#     buffer = cfdi_compras(None, pk)
#     # Crear la respuesta HTTP con el PDF
#     factura = Facturas.objects.get(id=pk)
#     folio_fiscal = factura.emisor.get('uuid', f'factura_{factura.id}')
#     return HttpResponse(buffer, content_type='application/pdf', headers={
#         'Content-Disposition': f'attachment; filename="{folio_fiscal}.pdf"'
#     })
    # Crear la respuesta HTTP con el PDF
    #folio_fiscal = data['uuid']
def crear_pdf_cfdi_buffer(factura):
    buffer = cfdi_compras(None, factura.id)

    with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp_file:
        tmp_file.write(buffer.read())
        return tmp_file.name

def generar_qr(data):
    # URL del acceso al servicio
    url = "https://verificacfdi.facturaelectronica.sat.gob.mx/default.aspx"
    
    # Construcción de la cadena de datos para el QR
    qr_data = f"{url}?id={data['uuid']}&re={data['rfc_emisor']}&rr={data['rfc_receptor']}&tt={float(data['total']):.6f}&fe={data['sello_cfd'][-8:]}"
    
    # Generar el código QR
    qr = qrcode.make(qr_data)
    
    # Guardar el QR como imagen temporal
    qr_img = io.BytesIO()
    qr.save(qr_img, format='PNG')
    qr_img.seek(0)
    
    return qr_img



def convert_excel_gasto(gastos):
    response= HttpResponse(content_type = "application/ms-excel")
    response['Content-Disposition'] = 'attachment; filename = Gastos_' + str(dt.date.today())+'.xlsx'
    wb = Workbook()
    ws = wb.create_sheet(title='Gastos')
    #Comenzar en la fila 1
    row_num = 1

    #Create heading style and adding to workbook | Crear el estilo del encabezado y agregarlo al Workbook
    head_style = NamedStyle(name = "head_style")
    head_style.font = Font(name = 'Arial', color = '00FFFFFF', bold = True, size = 11)
    head_style.fill = PatternFill("solid", fgColor = '00003366')
    wb.add_named_style(head_style)
    #Create body style and adding to workbook
    body_style = NamedStyle(name = "body_style")
    body_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(body_style)
    #Create messages style and adding to workbook
    messages_style = NamedStyle(name = "mensajes_style")
    messages_style.font = Font(name="Arial Narrow", size = 11)
    wb.add_named_style(messages_style)
    #Create date style and adding to workbook
    date_style = NamedStyle(name='date_style', number_format='DD/MM/YYYY')
    date_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(date_style)
    money_style = NamedStyle(name='money_style', number_format='$ #,##0.00')
    money_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(money_style)
    money_resumen_style = NamedStyle(name='money_resumen_style', number_format='$ #,##0.00')
    money_resumen_style.font = Font(name ='Calibri', size = 14, bold = True)
    wb.add_named_style(money_resumen_style)
    percent_style = NamedStyle(name='percent_style', number_format='0.00%')
    percent_style.font = Font(name ='Calibri', size = 10)
    wb.add_named_style(percent_style)

    columns = ['Folio','Fecha Autorización','Distrito','Proyectos','Subproyectos','Colaborador','Solicitado para',
               'Importe','Fecha Creación','Status','Autorizado por','Facturas','Status Pago']

    for col_num in range(len(columns)):
        (ws.cell(row = row_num, column = col_num+1, value=columns[col_num])).style = head_style
        ws.column_dimensions[get_column_letter(col_num + 1)].width = 16
        if col_num == 5: #Columna del proveedor
            ws.column_dimensions[get_column_letter(col_num + 1)].width = 30
        if col_num == 2:
            ws.column_dimensions[get_column_letter(col_num + 1)].width = 20

    columna_max = len(columns)+2

    # Agregar los mensajes
    ws.cell(column = columna_max, row = 1, value='{Reporte Creado Automáticamente por SAVIA 2.0. UH}').style = messages_style
    ws.cell(column = columna_max, row = 2, value='{Software desarrollado por Vordcab S.A. de C.V.}').style = messages_style
    ws.column_dimensions[get_column_letter(columna_max)].width = 30

    # Agregar los encabezados de las nuevas columnas debajo de los mensajes
    ws.cell(row=3, column = columna_max, value="Total de Gastos").style = head_style
    ws.cell(row=4, column = columna_max, value="Sumatoria de Pagos Pendientes").style = head_style
   

    # Asumiendo que las filas de datos comienzan en la fila 2 y terminan en row_num
    ws.cell(row=3, column=columna_max + 1, value=f"=COUNTA(A:A)-1").style = body_style
    ws.cell(row=4, column=columna_max + 1, value=f"=SUM(F:F)").style = money_resumen_style
  

   
    
    for gasto in gastos:
        row_num = row_num + 1    
        
        # Manejar autorizado_at_2
        if gasto.approbado_fecha2 and isinstance(gasto.approbado_fecha2, datetime):
        # Si autorizado_at_2 es timezone-aware, conviértelo a timezone-naive
            autorizado_at_2_naive = gasto.approbado_fecha2.astimezone(pytz.utc).replace(tzinfo=None)
        else:
            autorizado_at_2_naive = ''
        
        # Manejar created_at
        if gasto.created_at and isinstance(gasto.created_at, datetime):
        # Si created_at es timezone-aware, conviértelo a timezone-naive
           created_at_naive = gasto.created_at.astimezone(pytz.utc).replace(tzinfo=None)
        else:
            created_at_naive = ''

        if gasto.pagada:
            pagada = "Con Pago"
        else:
            pagada = "Sin Pago"

        if gasto.facturas.exists():
            facturas = "Con Facturas"
        else:
            facturas = "Sin Facturas"
        
        if gasto.autorizar2:
            status = "Autorizado"
            
            if gasto.distrito.nombre == "MATRIZ":
                autorizado_por = str(gasto.superintendente.staff.staff.first_name) + ' ' + str(gasto.superintendente.staff.staff.last_name)
            elif gasto.autorizado_por2:
                autorizado_por = str(gasto.autorizado_por2.staff.staff.first_name) + ' ' + str(gasto.autorizado_por2.staff.staff.last_name)
            else:
                autorizado_por = "NR"
        elif gasto.autorizar2 == False:
            status = "Cancelado"
            if gasto.distrito.nombre == "MATRIZ":
                autorizado_por = str(gasto.superintendente.staff.staff.first_name) + ' ' + str(gasto.superintendente.staff.staff.last_name)
            elif gasto.autorizado_por2:
                autorizado_por = str(gasto.autorizado_por2.staff.staff.first_name) + ' ' + str(gasto.autorizado_por2.staff.staff.last_name)
            else:
                autorizado_por = "NR"
        elif gasto.autorizar:
            autorizado_por =str(gasto.superintendente.staff.staff.first_name) + ' ' + str(gasto.superintendente.staff.staff.last_name)
            status = "Autorizado | Falta una autorización"
            if gasto.facturas:
                facturas = gasto.facturas.exists()
            else:
                facturas = False
        elif gasto.autorizar == False:
            status = "Cancelado"
            autorizado_por = str(gasto.superintendente.staff.staff.last_name)
        else:
            autorizado_por = "Faltan autorizaciones"
            status = "Faltan autorizaciones"

        proyectos = set()
        subproyectos = set()
        articulos_gasto = Articulo_Gasto.objects.filter(gasto=gasto)
        for articulo in articulos_gasto:
            if articulo.proyecto:
                proyectos.add(str(articulo.proyecto.nombre))
            if articulo.subproyecto:
                subproyectos.add(str(articulo.subproyecto.nombre))

        proyectos_str = ', '.join(proyectos)
        subproyectos_str = ', '.join(subproyectos)

        row = [
            gasto.folio,
            autorizado_at_2_naive,
            gasto.distrito.nombre,
            proyectos_str,
            subproyectos_str,
            gasto.staff.staff.staff.first_name + ' ' + gasto.staff.staff.staff.last_name,
            gasto.colaborador.staff.staff.first_name + ' '  + gasto.colaborador.staff.staff.last_name if gasto.colaborador else '',
            gasto.get_total_solicitud,
            created_at_naive,
            status,
            autorizado_por,
            facturas,
            pagada
            #f'=IF(I{row_num}="",G{row_num},I{row_num}*G{row_num})',  # Calcula total en pesos usando la fórmula de Excel
            #created_at_naive,
        ]

    
        for col_num in range(len(row)):
            (ws.cell(row = row_num, column = col_num+1, value=str(row[col_num]))).style = body_style
            if col_num ==1 or col_num == 6:
                (ws.cell(row = row_num, column = col_num+1, value=row[col_num])).style = date_style
            if col_num == 5:
                (ws.cell(row = row_num, column = col_num+1, value=row[col_num])).style = money_style
       
    
    sheet = wb['Sheet']
    wb.remove(sheet)
    wb.save(response)

    return(response)


def generar_acuse_recibo(usuario, gastos_enviar, tipo):
      #Configuration of the PDF object
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)

    styles = getSampleStyleSheet()
    normal_style = styles['Normal']
    custom_style = ParagraphStyle(
        name='CustomStyle',
        parent=normal_style,
        fontSize=10,
        alignment=1,  # Alineación centrada (0 = izquierda, 1 = centro, 2 = derecha)
    )
    #Azul Vordcab
    prussian_blue = Color(0.0859375,0.1953125,0.30859375)
    rojo = Color(0.59375, 0.05859375, 0.05859375)
    #Encabezado
    c.setFillColor(black)
    c.setLineWidth(.2)
    c.setFont('Helvetica',8)
    caja_iso = 760
    #Elaborar caja
    #c.line(caja_iso,500,caja_iso,720)



    #Encabezado
    c.drawString(420,caja_iso,'Preparado por:')
    c.drawString(420,caja_iso-10,'S2')
    c.drawString(520,caja_iso,'Aprobación')
    c.drawString(520,caja_iso-10,'---')
    c.drawString(150,caja_iso-20,'Número de documento')
    c.drawString(160,caja_iso-30,'--------')
    c.drawString(245,caja_iso-20,'Clasificación del documento')
    c.drawString(275,caja_iso-30,'--------')
    c.drawString(355,caja_iso-20,'Nivel del documento')
    c.drawString(380,caja_iso-30, '--------')
    c.drawString(440,caja_iso-20,'Revisión No.')
    c.drawString(452,caja_iso-30,'000')
    c.drawString(510,caja_iso-20,'Fecha de Emisión')
    c.drawString(525,caja_iso-30,'04/2024')

    caja_proveedor = caja_iso - 65
    c.setFont('Helvetica',12)
    c.setFillColor(prussian_blue)
    # REC (Dist del eje Y, Dist del eje X, LARGO DEL RECT, ANCHO DEL RECT)
    c.rect(150,750,250,20, fill=True, stroke=False) #Barra azul superior Solicitud
    c.rect(20,caja_proveedor - 8,565,20, fill=True, stroke=False) #Barra azul superior Proveedor | Detalle
    c.rect(20,615,565,2, fill=True, stroke=False) #Linea posterior horizontal
    c.setFillColor(white)
    c.setLineWidth(.2)
    c.setFont('Helvetica-Bold',14)
    if tipo == 'gasto':
        c.drawCentredString(280,755,'Acuse de Recibo Gastos')
    if tipo == 'viatico':
        c.drawCentredString(280,755,'Acuse de Recibo Viáticos')
    c.setLineWidth(.3) #Grosor
    c.line(20,caja_proveedor-8,20,615) #Eje Y donde empieza, Eje X donde empieza, donde termina eje y,donde termina eje x (LINEA 1 contorno)
    c.line(584,caja_proveedor-8,584,615) #Linea 2 contorno
    c.drawInlineImage('static/images/logo_vordcab.jpg',45,730, 3 * cm, 1.5 * cm) #Imagen vortec

    c.setFillColor(white)
    c.setFont('Helvetica-Bold',11)
    #c.drawString(120,caja_proveedor,'Infor')
    c.drawString(300,caja_proveedor, 'Detalles')
    inicio_central = 300
    #c.line(inicio_central,caja_proveedor-25,inicio_central,520) #Linea Central de caja Proveedor | Detalle
    c.setFillColor(black)
    c.setFont('Helvetica',9)
    c.drawString(30,caja_proveedor-20,'Presentó:')
    c.drawString(30,caja_proveedor-40,'Distrito:')
    c.drawString(30,caja_proveedor-60,'Fecha:')
    # Segunda columna del encabezado
    #c.drawString(30,caja_proveedor-80,'Empresa')


    folios_str = ', '.join(str(g.folio) for g in gastos_enviar)
    fecha_hoy = datetime.today().strftime("%d/%m/%Y")
    c.setFont('Helvetica-Bold',12)
    c.drawString(300,caja_proveedor-20,'FOLIOS:')
    c.setFillColor(rojo)
    c.setFont('Helvetica-Bold',12)
    c.drawString(350,caja_proveedor-20, folios_str)

    c.setFillColor(black)
    c.setFont('Helvetica',9)
    c.drawString(100,caja_proveedor-20, usuario.staff.staff.first_name+' '+ usuario.staff.staff.last_name)
    c.drawString(100,caja_proveedor-40, usuario.distritos.nombre)
    c.drawString(100,caja_proveedor-60, fecha_hoy)

    # --- Tabla de resumen de gastos ---
    tabla_gastos_data = [['Folio', 'Monto Solicitado', 'Monto Comprobado', 'Diferencia']]
    for gasto in gastos_enviar:
        if tipo == 'gasto':
            monto = gasto.get_total_solicitud
            comprobado = gasto.suma_total_facturas if hasattr(gasto, 'suma_total_facturas') else Decimal('0.00')
        if tipo == 'viatico':
            monto = gasto.get_total
            comprobado = gasto.suma_total_facturas if hasattr(gasto, 'suma_total_facturas') else Decimal('0.00')
        diferencia = comprobado - monto
        color = colors.black
        if diferencia > 0:
            color = colors.green
        elif diferencia < 0:
            color = colors.red

        tabla_gastos_data.append([
            str(gasto.folio),
            f"${monto:,.2f}",
            f"${comprobado:,.2f}",
            Paragraph(f"${diferencia:,.2f}", ParagraphStyle('diff', textColor=color, alignment=TA_RIGHT))
        ])

    # Crear la tabla
    tabla = Table(tabla_gastos_data, colWidths=[3*cm, 4*cm, 4*cm, 5*cm])
    tabla.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.grey),
        ('TEXTCOLOR', (0,0), (-1,0), colors.whitesmoke),
        ('ALIGN', (1,1), (-1,-1), 'RIGHT'),
        ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
        ('FONTSIZE', (0,0), (-1,-1), 9),
        ('GRID', (0,0), (-1,-1), 0.5, colors.black),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
    ]))

    # Posición de la tabla
    tabla.wrapOn(c, 500, 200)
    tabla.drawOn(c, 80, 500)  # Ajusta esta posición si necesitas moverla más arriba/abajo


    c.setFont("Helvetica", 10)
    c.drawString(100, 280, "Nombre y firma de quien recibe:")
    c.line(100, 245, 500, 245)

    c.drawString(100, 230, "Fecha de recepción:")
    c.line(100, 205, 300, 205)

    c.drawString(100, 190, "Comentarios u observaciones:")
    c.rect(100, 100, 400, 80)  # cuadro para observaciones (de 300 a 380)

    # Línea final del documento (opcional)
    c.setFont("Helvetica-Oblique", 8)
    c.drawCentredString(300, 80, "Este acuse de recibo corresponde a la comprobación de gastos generada por SAVIA 2.0.")
    c.showPage()
    c.save()

    buffer.seek(0)
    return buffer


def subir_estado_cuenta(request, pk):
    pk_profile = request.session.get('selected_profile_id')
    perfil = Profile.objects.get(id = pk_profile)
    cuenta = get_object_or_404(Cuenta, id=pk)

    if request.method == "POST":
        form = EstadoCuentaForm(request.POST, request.FILES)
        if form.is_valid():
            estado = form.save(commit=False)
            estado.cuenta = cuenta

            # Ajusta esta línea si tu Profile no es request.user.profile
            estado.subido_por = perfil

            estado.save()
            messages.success(request, "Estado de cuenta cargado correctamente.")
            return redirect('estados-cuenta', cuenta_id=pk)
    else:
        form = EstadoCuentaForm()

    context = {
        "form": form,
        "cuenta": cuenta,
    }

    return render(request, "tesoreria/subir_estado_cuenta.html", context)

@perfil_seleccionado_required
def estados_cuenta(request, cuenta_id):
    cuenta = get_object_or_404(Cuenta, pk=cuenta_id)
    estados = EstadoCuenta.objects.filter(cuenta=cuenta).select_related("cuenta").order_by("-periodo", "-id")

    myfilter = Estado_Cuenta_Filter(request.GET, queryset=estados)
    gastos = myfilter.qs
    #myfilter = Estado_Cuenta_Filter(request.GET,queryset=EstadoCuenta.objects.filter(cuenta=cuenta).select_related("cuenta"))
    estados = myfilter.qs.order_by("-periodo", "-id")
    
    
   

    context = {
        "cuenta": cuenta,
        "estados": estados,
        "myfilter": myfilter,
    }
    return render(request, "tesoreria/estados_cuenta.html", context)


@perfil_seleccionado_required
@require_POST
def marcar_spei_devuelto(request, pk):
    usuario = Profile.objects.get(id=request.session.get('selected_profile_id'))
    print('Está entrando a marcar_spei_devuelto')
  

    if not (usuario.tipo.tesoreria or usuario.tipo.finanzas):
        messages.error(request,'No cuentas con permisos para realizar esta operación.')
        return redirect('matriz-pagos')

    fecha_ingresada = request.POST.get('fecha_spei_devuelto')

    if fecha_ingresada:
        fecha_spei_devuelto = parse_datetime(fecha_ingresada)

        if fecha_spei_devuelto is None:
            messages.error(
                request,
                'La fecha de devolución proporcionada no es válida.'
            )
            return redirect('matriz-pagos')

        # datetime-local envía una fecha sin zona horaria.
        if timezone.is_naive(fecha_spei_devuelto):
            fecha_spei_devuelto = timezone.make_aware(
                fecha_spei_devuelto,
                timezone.get_current_timezone()
            )
    else:
        fecha_spei_devuelto = timezone.now()



    with transaction.atomic():
        candidato = get_object_or_404(Pago.objects.only('oc_id'), id=pk, eliminado=False)
        if candidato.oc_id:
            get_object_or_404(Compra.objects.select_for_update(), id=candidato.oc_id)
        pago = get_object_or_404(Pago.objects.select_for_update(), id=pk, eliminado=False)
        if not pago.hecho:
            messages.warning(request,'El movimiento todavía no se encuentra realizado.')
            return redirect('matriz-pagos')

        if pago.spei_devuelto:
            messages.warning(request,'Este movimiento ya está marcado como SPEI devuelto.')
            return redirect('matriz-pagos')

        pago.spei_devuelto = True
        pago.fecha_spei_devuelto = timezone.now()

        pago.save(update_fields=['spei_devuelto','fecha_spei_devuelto',])

        # Regresar el documento relacionado a no pagado
        if pago.oc:
            pago.oc.pagada = False
            pago.oc.para_pago = True
            pago.oc.save(update_fields=['pagada','para_pago'])

        elif pago.gasto:
            pago.gasto.pagada = False
            pago.gasto.para_pago = True
            pago.gasto.save(update_fields=['pagada','para_pago'])

        elif pago.viatico:
            pago.viatico.pagada = False
            pago.viatico.para_pago = True
            pago.viatico.save(update_fields=['pagada','para_pago'])

    # notificar_spei_devuelto(pago)

    messages.success(request,'El movimiento fue marcado como SPEI devuelto.')

    siguiente = request.POST.get('next')

    if siguiente:
        return redirect(siguiente)

    return redirect('matriz-pagos')




SAT_ENDPOINT = "https://consultaqr.facturaelectronica.sat.gob.mx/ConsultaCFDIService.svc"


def consultar_estatus_sat(rfc_emisor, rfc_receptor, total, uuid):
    try:

        # Total fiscal del CFDI
        total_formateado = f"{float(total):.6f}"

        expresion_impresa = (
            f"?re={rfc_emisor}"
            f"&rr={rfc_receptor}"
            f"&tt={total_formateado}"
            f"&id={uuid}"
        )

        # MUY IMPORTANTE:
        # escapar & como &amp; para que el SOAP sea XML válido
        expresion_xml = escape(expresion_impresa)

        soap_envelope = f"""<?xml version="1.0" encoding="utf-8"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
    <s:Body>
        <Consulta xmlns="http://tempuri.org/">
            <expresionImpresa>{expresion_xml}</expresionImpresa>
        </Consulta>
    </s:Body>
</s:Envelope>"""

        headers = {
            "Content-Type": "text/xml; charset=utf-8",
            "SOAPAction": (
                '"http://tempuri.org/'
                'IConsultaCFDIService/Consulta"'
            ),
        }

        response = requests.post(
            SAT_ENDPOINT,
            data=soap_envelope.encode("utf-8"),
            headers=headers,
            timeout=30,
        )

        # Para depuración
        if response.status_code != 200:
            print(
                f"\nError SAT UUID {uuid}"
            )
            print(
                f"HTTP: {response.status_code}"
            )
            print(
                f"Respuesta SAT:\n{response.text[:1000]}"
            )

            return f"Error SAT HTTP {response.status_code}"

        root = ET.fromstring(response.content)

        namespaces = {
            "s": (
                "http://schemas.xmlsoap.org/"
                "soap/envelope/"
            ),
            "a": (
                "http://schemas.datacontract.org/"
                "2004/07/"
                "Sat.Cfdi.Negocio."
                "ConsultaCfdi.Servicio"
            ),
        }

        estado = root.find(
            ".//a:Estado",
            namespaces,
        )

        if (
            estado is not None
            and estado.text
        ):
            return estado.text.strip()

        # Fallback por si cambia el namespace
        for elemento in root.iter():

            if (
                elemento.tag.endswith("Estado")
                and elemento.text
            ):
                return elemento.text.strip()

        return "Sin estado"

    except requests.exceptions.Timeout:
        print(
            f"Timeout SAT UUID {uuid}"
        )
        return "Error SAT - Timeout"

    except requests.exceptions.RequestException as error:
        print(
            f"Error conexión SAT UUID {uuid}: "
            f"{error}"
        )
        return "Error SAT"

    except ET.ParseError as error:
        print(
            f"Error XML respuesta SAT UUID {uuid}: "
            f"{error}"
        )
        return "Error SAT - XML inválido"

    except Exception as error:
        print(
            f"Error UUID {uuid}: {error}"
        )
        return "Error SAT"

    

@perfil_seleccionado_required
@tipo_usuario_requerido('tesoreria', 'finanzas')
def subir_factura_pdf(request, pk):
    factura = get_object_or_404(Facturas, id=pk)

    # Doble validación en servidor: aunque el template no muestre el botón,
    # bloqueamos la ruta si la OC no tiene artículos ACTIVO.
    if not factura.oc or not factura.oc.tiene_articulos_activo:
        return HttpResponse("No aplica", status=403)

    form = FacturaPDFForm(instance=factura)

    if request.method == "POST":
        form = FacturaPDFForm(request.POST, request.FILES, instance=factura)
        if form.is_valid():
            form.save()
            return HttpResponse(status=204)

    context = {
        "factura": factura,
        "form": form,
    }

    return render(request, "tesoreria/subir_factura_pdf.html", context)

@perfil_seleccionado_required
def matriz_ajustes_proveedor(request):

    pk_perfil = request.session.get('selected_profile_id')
    usuario = Profile.objects.get(id=pk_perfil)
    almacenes_distritos = set(usuario.almacen.values_list('distrito__id', flat=True))

    ajustes = AjusteProveedor.objects.filter( oc__req__orden__distrito__in=almacenes_distritos).select_related(
        'oc',
        'oc__proveedor',
        'nc',
        'creado_por',
        'aprobado_por',
        'pago',
    ).order_by('-id')

    # ================================================
    # INDICADORES
    # ================================================

    pendientes = ajustes.filter(esta_aprobado__isnull=True).count()
    aprobados = ajustes.filter(esta_aprobado=True).count()
    rechazados = ajustes.filter(esta_aprobado=False).count()

    # ================================================
    # FILTROS
    # ================================================

    tipo = request.GET.get('tipo', '')
    estado = request.GET.get('estado', '')
    folio = request.GET.get('folio', '')

    if tipo:
        ajustes = ajustes.filter(tipo=tipo)

    if estado == 'PENDIENTE':
        ajustes = ajustes.filter(esta_aprobado__isnull=True)

    elif estado == 'APROBADO':
        ajustes = ajustes.filter(esta_aprobado=True)

    elif estado == 'RECHAZADO':
        ajustes = ajustes.filter(esta_aprobado=False)

    if folio:
        ajustes = ajustes.filter(oc__folio__icontains=folio)

    context = {
        'usuario': usuario,
        'ajustes': ajustes,
        'pendientes': pendientes,
        'aprobados': aprobados,
        'rechazados': rechazados,
        'tipo': tipo,
        'estado': estado,
        'folio': folio,
    }

    return render(request, 'tesoreria/matriz_ajustes_proveedor.html', context)

@perfil_seleccionado_required
@tipo_usuario_requerido('tesoreria')
@tipo_usuario_requerido('supervisor')
def matriz_regularizaciones(request):

    pk_perfil = request.session.get('selected_profile_id')
    usuario = get_object_or_404(Profile, id=pk_perfil)

    almacenes_distritos = usuario.almacen.values_list('distrito_id', flat=True)

    regularizaciones = AjusteProveedor.objects.filter(origen__in=AjusteProveedor.ORIGENES_REGULARIZACION, nc__tipo_nc__nombre__iexact='Administrativa', nc__completo=True,
                                                      oc__req__orden__distrito__in=almacenes_distritos
    ).select_related(
        'oc',
        'oc__proveedor',
        'oc__moneda',
        'oc__req__orden__distrito',
        'nc',
        'creado_por__staff__staff',
        'aprobado_por__staff__staff'
    ).order_by('-id')

    # 1. INDICADORES

    pendientes = regularizaciones.filter(esta_aprobado__isnull=True).count()

    aprobadas = regularizaciones.filter(esta_aprobado=True).count()

    rechazadas = regularizaciones.filter(esta_aprobado=False).count()

    # ===================================================
    # 2. FILTROS
    # ===================================================

    estado = request.GET.get('estado', 'PENDIENTE')
    folio = request.GET.get('folio', '').strip()

    if estado == 'PENDIENTE':

        regularizaciones = regularizaciones.filter(esta_aprobado__isnull=True)

    elif estado == 'APROBADO':

        regularizaciones = regularizaciones.filter(esta_aprobado=True)

    elif estado == 'RECHAZADO':

        regularizaciones = regularizaciones.filter(esta_aprobado=False)

    if folio:

        regularizaciones = regularizaciones.filter(oc__folio__icontains=folio)

    # ===================================================
    # 3. PAGINACIÓN
    # ===================================================

    paginator = Paginator(regularizaciones, 25)

    regularizaciones_list = paginator.get_page(request.GET.get('page'))

   
    # 4. CONTEXTO
   

    context = {
        'usuario': usuario,
        'regularizaciones': regularizaciones_list,
        'pendientes': pendientes,
        'aprobadas': aprobadas,
        'rechazadas': rechazadas,
        'estado': estado,
        'folio': folio,
    }

    return render(request,'tesoreria/matriz_regularizaciones.html', context)

@perfil_seleccionado_required
@tipo_usuario_requerido('tesoreria')
@tipo_usuario_requerido('supervisor')
@require_POST
@transaction.atomic
def autorizar_regularizacion(request, pk):

    pk_perfil = request.session.get('selected_profile_id')
    usuario = get_object_or_404(Profile, id=pk_perfil)

    almacenes_distritos = usuario.almacen.values_list('distrito_id', flat=True)

    regularizaciones = AjusteProveedor.objects.filter(
        origen__in=AjusteProveedor.ORIGENES_REGULARIZACION,
        nc__tipo_nc__nombre__iexact='Administrativa',
        nc__completo=True,
        oc__req__orden__distrito__in=almacenes_distritos
    )

    ajuste = get_object_or_404(regularizaciones, id=pk)

    # Bloquear primero la OC, igual que en compras_pagos.

    compra = get_object_or_404(Compra.objects.select_for_update(), id=ajuste.oc_id)

    ajuste = get_object_or_404(regularizaciones.select_for_update(), id=pk, oc=compra)

    # 1. EVITAR AUTORIZACIONES DUPLICADAS

    if ajuste.esta_aprobado is not None:

        messages.warning(request, 'Esta regularización ya fue atendida.')

        return redirect('matriz-regularizaciones')

    # 2. OBTENER DECISIÓN

    accion = request.POST.get('accion')

    if accion == 'autorizar':

        ajuste.esta_aprobado = True

    elif accion == 'rechazar':

        ajuste.esta_aprobado = False

    else:

        messages.error(request,'La acción seleccionada no es válida.')

        return redirect('matriz-regularizaciones')


    # 3. REGISTRAR DECISIÓN

    ajuste.aprobado_por = usuario
    ajuste.aprobado_en = timezone.now()
    ajuste.save(update_fields=['esta_aprobado', 'aprobado_por', 'aprobado_en'])

    # 4. NOTIFICAR RESULTADO

    if ajuste.esta_aprobado:

        messages.success(request,f'La regularización AJ-{ajuste.id} fue autorizada. Se habilitó un excedente de ${ajuste.monto:,.2f} {compra.moneda.nombre} para la OC {compra.folio}.')

    else:

        messages.warning(request,f'La regularización AJ-{ajuste.id} fue rechazada.')

    return redirect('matriz-regularizaciones')

@perfil_seleccionado_required
@transaction.atomic
def validar_devolucion_proveedor(request, pk):

    pk_usuario = request.session.get('selected_profile_id')
    usuario = get_object_or_404(Profile, id=pk_usuario)

    almacenes_distritos = set(usuario.almacen.values_list('distrito__id', flat=True))
    ajustes = AjusteProveedor.objects.filter(
        tipo='DEVOLUCION', oc__req__orden__distrito__in=almacenes_distritos,
    )
    candidato = get_object_or_404(ajustes, id=pk)
    oc = get_object_or_404(Compra.objects.select_for_update(), id=candidato.oc_id)
    ajuste = get_object_or_404(AjusteProveedor.objects.select_for_update(), id=pk, oc=oc, tipo='DEVOLUCION')

    if ajuste.es_regularizacion:
        if ajuste.pago_id or ajuste.esta_aprobado is False:
            messages.info(request, 'Este ajuste ya fue atendido.')
            return redirect('matriz-ajustes-proveedor')
        if not usuario.tipo.tesoreria or ajuste.esta_aprobado is not True:
            messages.warning(request, 'La devolucion administrativa requiere autorizacion de Superintendencia y validacion por Tesoreria.')
            return redirect('matriz-ajustes-proveedor')
    elif ajuste.esta_aprobado is not None:
        messages.info(request, 'Este ajuste ya fue atendido.')
        return redirect('matriz-ajustes-proveedor')

    importe_devolucion = ajuste.monto_recuperable

    tipo = Tipo_Pago.objects.get(nombre='ABONO')

  
    # CUENTAS BANCARIAS

    cuentas = Cuenta.objects.filter(distrito__in=almacenes_distritos, status=True)

    if ajuste.es_regularizacion:
        cuentas = cuentas.filter(moneda=oc.moneda)

    elif oc.moneda.nombre == 'PESOS':

        cuentas = cuentas.filter(moneda__nombre='PESOS')

    elif oc.moneda.nombre == 'DOLARES':

        cuentas = cuentas.all()

    elif oc.moneda.nombre == 'REAIS':

        cuentas = cuentas.filter(moneda__nombre='REAIS')


    cuentas_para_select2 = [
        {
            'id': cuenta.id,
            'text': str(cuenta.cuenta) + ' ' + str(cuenta.moneda),
            'moneda': str(cuenta.moneda),
        }
        for cuenta in cuentas
    ]

    form = DevolucionProveedorForm(initial={'pagado_real': date.today(), 'comentario': f'Devolución AJ-{ajuste.id} OC{oc.folio}',})

    form.fields['cuenta'].queryset = cuentas

    if request.method == 'POST':

        form = DevolucionProveedorForm(request.POST, request.FILES)

        form.fields['cuenta'].queryset = cuentas

        if form.is_valid():
            if ajuste.es_regularizacion:
                if importe_devolucion <= 0:
                    messages.warning(request, 'No hay excedente bancario disponible para devolver.')
                    return redirect('matriz-ajustes-proveedor')
                try:
                    confirmado = Decimal(request.POST.get('importe_confirmado', '0'))
                except InvalidOperation:
                    confirmado = Decimal('0')
                if not confirmado.is_finite() or confirmado != importe_devolucion:
                    messages.warning(request, 'El importe disponible cambio. Revisa el importe antes de confirmar.')
                    return redirect('validar-devolucion-proveedor', pk=pk)

            pago = form.save(commit=False)

            pago.tesorero = usuario
            pago.oc = oc
            pago.tipo = tipo
            pago.monto = importe_devolucion
            pago.distrito = oc.req.orden.distrito
            pago.empresa_beneficiario = oc.proveedor.nombre.razon_social
            pago.pagado_date = date.today()
            pago.hecho = True
            
            # Copiar el soporte del ajuste si Tesorería
            # no proporciona un nuevo comprobante.

            if not pago.comprobante_pago and ajuste.comprobante_pdf:

                with ajuste.comprobante_pdf.open('rb') as f:

                    filename = os.path.basename(ajuste.comprobante_pdf.name)

                    pago.comprobante_pago.save(filename, ContentFile(f.read()), save=False)

            pago.save()

            # Actualizar el ajuste

            ajuste.pago = pago
            if ajuste.es_regularizacion:
                # Conservar el autorizador de la regularizacion; el abono guarda su tesorero.
                ajuste.save(update_fields=['pago'])
            else:
                ajuste.esta_aprobado = True
                ajuste.aprobado_por = usuario
                ajuste.aprobado_en = timezone.now()
                ajuste.save(update_fields=['pago', 'esta_aprobado', 'aprobado_por', 'aprobado_en'])

            messages.success(request, f'Devolución AJ-{ajuste.id} aprobada y abono registrado correctamente.')

            return redirect('matriz-ajustes-proveedor')

    context = {
        'usuario': usuario,
        'ajuste': ajuste,
        'importe_devolucion': importe_devolucion,
        'compra': oc,
        'form': form,
        'cuentas_para_select2': cuentas_para_select2,
    }

    return render(request, 'tesoreria/validar_devolucion_proveedor.html', context)


@perfil_seleccionado_required
@transaction.atomic
def validar_saldo_favor_proveedor(request, pk):

    pk_usuario = request.session.get('selected_profile_id')
    usuario = get_object_or_404(Profile, id=pk_usuario)
    almacenes_distritos = set(usuario.almacen.values_list('distrito__id', flat=True))

   
    # Incorporar aquí la misma definición de almacenes_distritos
    # utilizada en validar_devolucion_proveedor.

    ajuste = get_object_or_404(AjusteProveedor.objects.select_for_update(), id=pk, tipo='SALDO_FAVOR', oc__req__orden__distrito__in=almacenes_distritos)

    compra = ajuste.oc

    if ajuste.es_regularizacion:
        messages.info(request, 'El ajuste administrativo se autoriza en Regularizacion de pagos.')
        return redirect('matriz-ajustes-proveedor')

    if ajuste.esta_aprobado is not None:

        messages.info(request, 'Este ajuste ya fue atendido.')

        return redirect('matriz-ajustes-proveedor')

    form = SaldoFavorProveedorForm(instance=ajuste)

    if request.method == 'POST':

        form = SaldoFavorProveedorForm(request.POST, request.FILES, instance=ajuste)

        if form.is_valid():

            ajuste = form.save(commit=False)

            ajuste.esta_aprobado = True
            ajuste.aprobado_por = usuario
            ajuste.aprobado_en = timezone.now()

            ajuste.save()

            messages.success(request,f'Nota de crédito AJ-{ajuste.id} aprobada correctamente.')

            return redirect('matriz-ajustes-proveedor')

    context = {
        'usuario': usuario,
        'ajuste': ajuste,
        'compra': compra,
        'form': form,
    }

    return render(request, 'tesoreria/validar_saldo_favor_proveedor.html', context)

@perfil_seleccionado_required
@tipo_usuario_requerido('tesoreria')
@require_POST
@transaction.atomic
def aplicar_credito(request, pk, credito_id):

    pk_usuario = request.session.get('selected_profile_id')
    usuario = get_object_or_404(Profile, id=pk_usuario)
    almacenes_distritos = set(usuario.almacen.values_list('distrito__id', flat=True))

    # Utilizar aquí la definición de almacenes_distritos
    # que tenemos en nuestra matriz de Tesorería.

    compras = Compra.objects.filter(req__orden__distrito__in=almacenes_distritos)
    destino = get_object_or_404(compras, id=pk)
    creditos = AjusteProveedor.objects.filter(
        tipo='SALDO_FAVOR', esta_aprobado=True,
        oc__proveedor_id=destino.proveedor_id,
        oc__moneda_id=destino.moneda_id,
        oc__req__orden__distrito__in=almacenes_distritos,
    )
    candidato = get_object_or_404(creditos, id=credito_id)
    # Orden de bloqueo estable para aplicaciones cruzadas entre dos OCs.
    bloqueadas = {}
    for compra_id in sorted({pk, candidato.oc_id}):
        get_object_or_404(Compra.objects.select_for_update(), id=compra_id)
        bloqueadas[compra_id] = get_object_or_404(compras, id=compra_id)
    compra = bloqueadas[pk]
    origen = bloqueadas[candidato.oc_id]
    credito = get_object_or_404(
        AjusteProveedor.objects.select_for_update(), id=credito_id, oc=origen,
        tipo='SALDO_FAVOR', esta_aprobado=True,
    )
    if origen.proveedor_id != compra.proveedor_id or origen.moneda_id != compra.moneda_id:
        messages.warning(request, 'El credito ya no corresponde al proveedor o moneda de la OC.')
        return redirect('compras-pagos', pk=compra.id)

    # =========================================
    # OBTENER MONTO A APLICAR
    # =========================================

    try:
        monto_credito = Decimal(
            request.POST.get('monto_credito', '0')
        )

    except InvalidOperation:

        messages.warning(request, 'El monto no es válido.')
        return redirect('compras-pagos', pk=compra.id)

    # =========================================
    # CALCULAR REMANENTE
    # =========================================

    monto_pagado = compra.monto_pagado or Decimal('0.00')

    monto_creditos_aplicados = compra.monto_creditos_aplicados

    monto_liquidado = monto_pagado + monto_creditos_aplicados

    remanente = compra.costo_plus_adicionales - monto_liquidado

    # =========================================
    # VALIDACIONES
    # =========================================

    if compra.pagada or credito.oc_id == compra.id:

        messages.warning(request, 'No es posible aplicar el crédito a esta OC.')

        return redirect('compras-pagos', pk=compra.id)

    if not monto_credito.is_finite() or monto_credito <= 0:

        messages.warning(request, 'El monto debe ser mayor a cero.')

        return redirect('compras-pagos', pk=compra.id)

    if monto_credito.as_tuple().exponent < -4:

        messages.warning(
            request,
            'El monto no puede tener más de cuatro decimales.'
        )

        return redirect('compras-pagos', pk=compra.id)

    if monto_credito > credito.saldo_disponible:

        messages.warning(request, 'El monto supera el saldo disponible del crédito.')

        return redirect('compras-pagos', pk=compra.id)

    if monto_credito > remanente:

        messages.warning(request, 'El crédito supera el remanente de la OC.')

        return redirect('compras-pagos', pk=compra.id)

    # =========================================
    # REGISTRAR APLICACIÓN
    # =========================================

    AplicacionCredito.objects.create(
        ajuste=credito,
        oc=compra,
        monto=monto_credito,
        aplicado_por=usuario
    )

    # =========================================
    # ACTUALIZAR LIQUIDACIÓN DE LA OC
    # =========================================

    monto_liquidado += monto_credito

    if monto_liquidado >= compra.costo_plus_adicionales:

        compra.pagada = True
        compra.para_pago = False

        compra.save(update_fields=['pagada','para_pago'])

    messages.success(
        request,
        f'Se aplicó correctamente un crédito de '
        f'${monto_credito:,.2f} a la OC{compra.folio}.'
    )

    return redirect('compras-pagos', pk=compra.id)

@perfil_seleccionado_required
def rechazar_ajuste_proveedor(request, pk):

    return redirect('matriz-ajustes-proveedor')


@perfil_seleccionado_required
def ver_complemento_pdf(request, pk):
    complemento = get_object_or_404(Complemento_Pago, id=pk)

    buffer = generar_pdf_complemento(complemento, save=False)
    if not buffer:
        raise Http404(
            'No fue posible generar la representación impresa del complemento.'
        )

    response = FileResponse(buffer, content_type='application/pdf')
    response['Content-Disposition'] = (
        f'inline; filename="complemento_{complemento.id}.pdf"'
    )
    return response






def _cfdi_dec(valor, default='0'):
    if isinstance(valor, Decimal):
        return valor
    try:
        if valor is None or str(valor).strip().upper() in {'', 'N/A', 'NA', 'NONE'}:
            return Decimal(default)
        return Decimal(str(valor))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _cfdi_fmt4(valor):
    return f"{_cfdi_dec(valor):,.2f}"


def _cfdi_tag(elem):
    return elem.tag.split('}')[-1]


def _cfdi_find(parent, nombre):
    if parent is None:
        return None
    for hijo in parent.iter():
        if _cfdi_tag(hijo) == nombre:
            return hijo
    return None


def _cfdi_child(parent, nombre):
    if parent is None:
        return None
    for hijo in parent:
        if _cfdi_tag(hijo) == nombre:
            return hijo
    return None


def _cfdi_leer_xml_bytes(archivo_xml):
    if archivo_xml is None:
        raise ValueError('La factura no tiene un archivo XML asociado.')

    if hasattr(archivo_xml, 'open'):
        try:
            archivo_xml.open('rb')
            contenido = archivo_xml.read()
        finally:
            try:
                archivo_xml.close()
            except Exception:
                pass
        return contenido

    if hasattr(archivo_xml, 'read'):
        try:
            archivo_xml.seek(0)
        except Exception:
            pass
        return archivo_xml.read()

    with open(str(archivo_xml), 'rb') as f:
        return f.read()


def _cfdi_obtener_archivo_xml(factura):
    for attr in ('factura_xml', 'archivo_xml', 'xml'):
        archivo = getattr(factura, attr, None)
        if archivo:
            return archivo

    cfdi = getattr(factura, 'cfdi_boveda_compra', None)
    if cfdi and getattr(cfdi, 'archivo_xml', None):
        return cfdi.archivo_xml

    raise ValueError('La factura no tiene un XML almacenado (factura_xml).')


def preparar_datos_pdf_tesoreria(factura):
    archivo_xml = _cfdi_obtener_archivo_xml(factura)
    contenido = _cfdi_leer_xml_bytes(archivo_xml)

    try:
        raiz = ET.fromstring(contenido)
    except Exception as error:
        raise ValueError(f'No fue posible leer el XML: {error}')

    # --- Conceptos ---
    conceptos_xml = _cfdi_child(raiz, 'Conceptos')
    resultados = []

    if conceptos_xml is not None:
        for concepto in conceptos_xml:
            if _cfdi_tag(concepto) != 'Concepto':
                continue

            impuestos_concepto = _cfdi_child(concepto, 'Impuestos')
            traslados = _cfdi_child(impuestos_concepto, 'Traslados')

            importe_impuesto = Decimal('0')
            tasas = []
            es_exento = False

            if traslados is not None:
                for traslado in traslados:
                    if _cfdi_tag(traslado) != 'Traslado':
                        continue
                    tipo_factor = (traslado.get('TipoFactor') or '').upper()
                    if tipo_factor == 'EXENTO':
                        es_exento = True
                        continue
                    importe_impuesto += _cfdi_dec(traslado.get('Importe'))
                    tasa = traslado.get('TasaOCuota')
                    if tasa:
                        tasas.append(tasa)

            if es_exento and not tasas:
                tasa_cuota = 'EXENTO'
            elif tasas:
                tasa_cuota = ', '.join(tasas)
            else:
                tasa_cuota = '0'

            resultados.append({
                'descripcion': concepto.get('Descripcion') or '',
                'cantidad': concepto.get('Cantidad') or '0',
                'precio': concepto.get('ValorUnitario') or '0',
                'importe': concepto.get('Importe') or '0',
                'unidad': concepto.get('Unidad') or concepto.get('ClaveUnidad') or '',
                'clave': concepto.get('ClaveProdServ') or '',
                'impuesto': str(importe_impuesto),
                'tasa_cuota': tasa_cuota,
            })

    # --- Impuestos y retenciones ---
    impuestos_xml = _cfdi_child(raiz, 'Impuestos')
    retenciones_xml = _cfdi_child(impuestos_xml, 'Retenciones')

    iva_retenido = Decimal('0')
    isr_retenido = Decimal('0')

    if retenciones_xml is not None:
        for retencion in retenciones_xml:
            if _cfdi_tag(retencion) != 'Retencion':
                continue
            tipo_impuesto = retencion.get('Impuesto')
            importe_retencion = _cfdi_dec(retencion.get('Importe'))
            if tipo_impuesto == '001':      # ISR
                isr_retenido += importe_retencion
            elif tipo_impuesto == '002':    # IVA
                iva_retenido += importe_retencion

    imp_trasladados_total = Decimal('0')
    if impuestos_xml is not None:
        imp_trasladados_total = _cfdi_dec(impuestos_xml.get('TotalImpuestosTrasladados'))
        if imp_trasladados_total == 0:
            imp_trasladados_total = sum(
                (_cfdi_dec(r['impuesto']) for r in resultados),
                Decimal('0')
            )

    # --- Emisor / Receptor ---
    emisor = _cfdi_child(raiz, 'Emisor')
    receptor = _cfdi_child(raiz, 'Receptor')

    # --- Timbre ---
    timbre = _cfdi_find(raiz, 'TimbreFiscalDigital')
    sello_cfd = ''
    sello_sat = ''
    certificado_sat = ''
    uuid = ''
    fecha_timbrado = ''

    if timbre is not None:
        sello_cfd = timbre.get('SelloCFD') or ''
        sello_sat = timbre.get('SelloSAT') or ''
        certificado_sat = timbre.get('NoCertificadoSAT') or ''
        uuid = timbre.get('UUID') or ''
        fecha_timbrado = timbre.get('FechaTimbrado') or ''

    return {
        'uuid': uuid or getattr(factura, 'uuid', '') or '',
        'folio': raiz.get('Folio') or getattr(factura, 'folio', '') or 'N/A',
        'rfc_emisor': (emisor.get('Rfc') or '') if emisor is not None else (getattr(factura, 'rfc_emisor', '') or ''),
        'nombre_emisor': (emisor.get('Nombre') or '') if emisor is not None else '',
        'regimen_fiscal_emisor': (emisor.get('RegimenFiscal') or '') if emisor is not None else '',
        'rfc_receptor': (receptor.get('Rfc') or '') if receptor is not None else '',
        'nombre_receptor': (receptor.get('Nombre') or '') if receptor is not None else '',
        'regimen_fiscal_receptor': (receptor.get('RegimenFiscalReceptor') or '') if receptor is not None else '',
        'codigo_postal': (receptor.get('DomicilioFiscalReceptor') or '') if receptor is not None else '',
        'uso_cfdi': (receptor.get('UsoCFDI') or '') if receptor is not None else '',
        'subtotal': _cfdi_dec(raiz.get('SubTotal')),
        'impuestos': imp_trasladados_total,
        'total': _cfdi_dec(raiz.get('Total')),
        'moneda': raiz.get('Moneda') or '',
        'forma_pago': raiz.get('FormaPago') or '',
        'metodo_pago': raiz.get('MetodoPago') or '',
        'lugar_expedicion': raiz.get('LugarExpedicion') or '',
        'fecha': raiz.get('Fecha') or '',
        'fecha_timbrado': fecha_timbrado,
        'resultados': resultados,
        'iva_retenido': iva_retenido,
        'isr_retenido': isr_retenido,
        'sello_cfd': sello_cfd or raiz.get('Sello') or '',
        'sello_sat': sello_sat,
        'no_certificado': raiz.get('NoCertificado') or '',
        'no_certificadoSAT': certificado_sat,
        'cadena_original': '',
    }


def cfdi_pdf(factura):
    data = preparar_datos_pdf_tesoreria(factura)

    prussian_blue = Color(0.0859375, 0.1953125, 0.30859375)
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter

    total_dec = _cfdi_dec(data.get('total'))
    subtotal_dec = _cfdi_dec(data.get('subtotal'))
    impuestos_dec = _cfdi_dec(data.get('impuestos'))
    iva_retenido = _cfdi_dec(data.get('iva_retenido'))
    isr_retenido = _cfdi_dec(data.get('isr_retenido'))

    uuid = str(data.get('uuid') or '')
    rfc_emisor = str(data.get('rfc_emisor') or '')
    rfc_receptor = str(data.get('rfc_receptor') or '')
    sello_cfd = str(data.get('sello_cfd') or '')

    # QR
    qr_data = (
        "https://verificacfdi.facturaelectronica.sat.gob.mx/default.aspx"
        f"?id={uuid}&re={rfc_emisor}&rr={rfc_receptor}"
        f"&tt={total_dec:.4f}&fe={sello_cfd[-8:]}"
    )
    qr_img = qrcode.make(qr_data)

    with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as temp_file:
        qr_img.save(temp_file)
        temp_file.seek(0)
        c.drawImage(temp_file.name, 500, height - 700, 2.75 * cm, 2.75 * cm)

    c.setFillColor(prussian_blue)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(30, height - 40, "FACTURA GENERADA POR SAVIA 2.0")

    c.setFillColor(black)
    c.setFont("Helvetica-Bold", 12)
    c.drawString(30, height - 80, "Datos del Emisor:")

    c.setFont("Helvetica", 8)
    x = 30
    y = height - 100
    y2 = y
    lh = 12

    c.drawString(x, y, f"Folio: {data.get('folio') or ''}"); y -= lh
    c.drawString(x, y, f"RFC: {rfc_emisor}"); y -= lh
    c.drawString(x, y, f"Nombre: {data.get('nombre_emisor') or ''}"); y -= lh
    c.drawString(x, y, f"Régimen Fiscal: {data.get('regimen_fiscal_emisor') or ''}"); y -= lh
    c.drawString(x, y, f"Lugar de Expedición: {data.get('lugar_expedicion') or ''}"); y -= lh
    c.drawString(x, y, f"Fecha y hora de expedición: {data.get('fecha') or ''}"); y -= lh
    c.drawString(x, y, f"Moneda: {data.get('moneda') or ''}"); y -= lh
    c.drawString(x, y, f"Forma de Pago: {data.get('forma_pago') or ''}")

    c.setFont("Helvetica-Bold", 12)
    c.drawString(x + 350, height - 80, "Datos del Receptor:")

    c.setFont("Helvetica", 8)
    c.drawString(x + 350, y2, f"RFC: {rfc_receptor}"); y2 -= lh
    c.drawString(x + 350, y2, f"Nombre: {data.get('nombre_receptor') or ''}"); y2 -= lh
    c.drawString(x + 350, y2, f"Régimen Fiscal: {data.get('regimen_fiscal_receptor') or ''}"); y2 -= lh
    c.drawString(x + 350, y2, f"C.P.: {data.get('codigo_postal') or ''}"); y2 -= lh
    c.drawString(x + 350, y2, f"Uso del CFDI: {data.get('uso_cfdi') or ''}")

    y -= 2 * lh
    styles = getSampleStyleSheet()
    custom_style = ParagraphStyle(
        'CustomStyle',
        parent=styles['Normal'],
        fontSize=6,
        leading=7,
        wordWrap='CJK',
    )

    # 8 columnas
    table_data = [["CANT", "CLAVE", "CONCEPTO", "U DE M", "P.U.", "IMPORTE", "IMPUESTO", "TIPO TASA"]]

    for item in (data.get('resultados') or []):
        descripcion = str(item.get('descripcion') or '')
        cantidad = _cfdi_dec(item.get('cantidad'))
        unidad = str(item.get('unidad') or '')
        valor_unitario = _cfdi_dec(item.get('precio'))
        importe = _cfdi_dec(item.get('importe'))
        impuesto = _cfdi_dec(item.get('impuesto'))
        clave = str(item.get('clave') or '')

        tasa_raw = str(item.get('tasa_cuota') or '').strip().upper()
        if tasa_raw == 'EXENTO':
            tasa_texto = 'Exento'
        elif tasa_raw in {'', '0', 'N/A', 'NA', 'NONE'}:
            tasa_texto = '0.0000'
        else:
            partes = [p.strip() for p in tasa_raw.split(',') if p.strip()]
            tasa_texto = ', '.join(_cfdi_fmt4(p) for p in partes)

        table_data.append([
            f"{cantidad:.4f}",             # 1.00 -> 1.0000
            clave,
            Paragraph(descripcion, custom_style),
            Paragraph(unidad, custom_style),
            _cfdi_fmt4(valor_unitario),    
            _cfdi_fmt4(importe),           
            _cfdi_fmt4(impuesto),          
            tasa_texto,                    
        ])

    table = Table(
        table_data,
        colWidths=[1.2 * cm, 1.6 * cm, 7.8 * cm, 1.4 * cm, 1.8 * cm, 1.8 * cm, 1.6 * cm, 1.4 * cm],
    )
    table.setStyle(TableStyle([
        ('INNERGRID', (0, 0), (-1, -1), 0.25, colors.black),
        ('BOX', (0, 0), (-1, -1), 0.25, colors.black),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTSIZE', (0, 0), (-1, 0), 6),
        ('BACKGROUND', (0, 0), (-1, 0), prussian_blue),
        ('TEXTCOLOR', (0, 1), (-1, -1), colors.black),
        ('FONTSIZE', (0, 1), (-1, -1), 7),
    ]))

    table.wrapOn(c, width, height)
    table.drawOn(c, x, y - len(table_data) * lh)
    y -= len(table_data) * lh + 2 * lh

    # Totales
    c.setFont("Helvetica", 10)
    y -= lh
    y -= 2 * lh
    c.drawString(x, y, "Importe con Letra:")
    try:
        total_letras = num2words(total_dec, lang='es', to='currency', currency='MXN')
    except Exception:
        total_letras = str(total_dec)
    c.drawString(x, y - 10, total_letras)

    c.setFillColor(prussian_blue)
    c.rect(x + 390, y - 50, 110, 62, fill=True, stroke=False)

    c.setFillColor(white)
    c.drawRightString(x + 500, y, "Subtotal:")
    c.setFillColor(black)
    c.drawRightString(x + 555, y, _cfdi_fmt4(subtotal_dec))
    y -= lh

    c.setFillColor(white)
    c.drawRightString(x + 500, y, "Impuestos trasladados:")
    c.setFillColor(black)
    c.drawRightString(x + 555, y, _cfdi_fmt4(impuestos_dec))
    y -= lh

    if iva_retenido > 0:
        c.setFillColor(white)
        c.drawRightString(x + 500, y, "IVA retenido:")
        c.setFillColor(black)
        c.drawRightString(x + 555, y, _cfdi_fmt4(iva_retenido))
        y -= lh

    if isr_retenido > 0:
        c.setFillColor(white)
        c.drawRightString(x + 500, y, "ISR retenido:")
        c.setFillColor(black)
        c.drawRightString(x + 555, y, _cfdi_fmt4(isr_retenido))
        y -= lh

    c.setFillColor(white)
    c.drawRightString(x + 500, y, "Total:")
    c.setFillColor(black)
    c.drawRightString(x + 555, y, _cfdi_fmt4(total_dec))

    # Todo a str() para evitar TypeError con datetime/None en ReportLab
    otros_detalles = [
        ["Folio Fiscal", "Fecha y Hora de Certificación", "No. Certificado Digital", "Método de Pago"],
        [
            str(data.get('uuid') or ''),
            str(data.get('fecha_timbrado') or ''),
            str(data.get('no_certificado') or ''),
            str(data.get('metodo_pago') or ''),
        ],
    ]
    detalles_table = Table(otros_detalles, colWidths=[5 * cm, 5 * cm, 4.5 * cm, 4.5 * cm])
    detalles_table.setStyle(TableStyle([
        ('INNERGRID', (0, 0), (-1, -1), 0.25, colors.black),
        ('BOX', (0, 0), (-1, -1), 0.25, colors.black),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BACKGROUND', (0, 0), (-1, 0), prussian_blue),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTSIZE', (0, 0), (-1, 0), 8),
        ('TEXTCOLOR', (0, 1), (-1, -1), colors.black),
        ('FONTSIZE', (0, 1), (-1, -1), 6),
    ]))
    detalles_table.wrapOn(c, width, height)
    detalles_table.drawOn(c, x, 180)

    styleN = styles["BodyText"]
    styleN.fontSize = 6
    c.setFont("Helvetica", 6)
    c.line(30, 177, 580, 177)
    c.drawString(x, 170, "ESTE DOCUMENTO ES UNA REPRESENTACIÓN IMPRESA DE UN CFDI v4.0")

    reduced_width = width * 0.7

    p_sello = Paragraph(f"Sello Digital del CFDI: {sello_cfd}", styleN)
    p_sello.wrapOn(c, reduced_width, lh * 4)
    p_sello.drawOn(c, x, 130)

    p_sat = Paragraph(f"Sello del SAT: {data.get('sello_sat') or ''}", styleN)
    p_sat.wrapOn(c, reduced_width, lh * 4)
    p_sat.drawOn(c, x, 90)

    c.drawString(x, 40, f"No. serie CSD SAT {data.get('no_certificadoSAT') or ''}")

    p_cad = Paragraph(
        f"Cadena Original del complemento de certificación digital del SAT: {data.get('cadena_original') or ''}",
        styleN,
    )
    p_cad.wrapOn(c, reduced_width, lh * 4)
    p_cad.drawOn(c, x, 50)

    c.showPage()
    c.save()
    buffer.seek(0)
    return buffer


@perfil_seleccionado_required
def generar_cfdi(request, pk):

    factura = Facturas.objects.filter(id=pk).first()
    if not factura:
        from boveda_xml.models import CFDI
        factura = CFDI.objects.filter(id=pk).first()
    if not factura:
        return HttpResponse('No se encontró la factura solicitada.', status=404)

    try:
        buffer = cfdi_pdf(factura)
    except (ValueError, ErrorDatosPDF) as error:
        return HttpResponse(str(error), status=400)
    except Exception as error:
        logging.exception("Error generando representación CFDI pk=%s", pk)
        return HttpResponse(f"Error al generar la representación: {error}", status=400)

    uuid = getattr(factura, 'uuid', '') or f'factura_{pk}'
    response = FileResponse(buffer, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="{uuid}.pdf"'
    return response