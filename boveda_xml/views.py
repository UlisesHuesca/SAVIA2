from django.http import FileResponse, HttpResponse
from django.shortcuts import render,  get_object_or_404, redirect
from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.paginator import Paginator
from django.core.files import File
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_http_methods, require_POST
from io import StringIO

from decimal import Decimal, InvalidOperation
from .filters import CFDIFilter
from .forms import CargaMasivaXMLForm
from .models import CFDI
from .services.parser_cfdi import CFDIError, parsear_cfdi
from .services.datos_pdf import preparar_datos_pdf, preparar_datos_pdf_pago, ErrorDatosPDF
from .services.notificaciones import notificar_carga_xml

from user.decorators import perfil_seleccionado_required
from dashboard.models import Profile
from compras.models import Compra
from tesoreria.models import Facturas
from tesoreria.views import guardar_factura, consultar_estatus_sat
from gastos.models import Factura
from viaticos.models import Viaticos_Factura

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
from user.decorators import perfil_seleccionado_required

import qrcode
import tempfile
import io
import logging

from num2words import num2words

from pathlib import PurePosixPath
from zipfile import ZipFile, BadZipFile

from datetime import timedelta, datetime, time



logger = logging.getLogger(__name__)


def _to_float(valor, default=0.0):
    if valor is None:
        return default
    if isinstance(valor, (int, float, Decimal)):
        return float(valor)
    texto = str(valor).strip().replace(',', '')
    if texto == '' or texto.upper() in {'N/A', 'NA', 'EXENTO', 'NONE', 'NULL'}:
        return default
    try:
        return float(texto)
    except (ValueError, TypeError):
        return default


def _dec(valor, default='0'):
    if isinstance(valor, Decimal):
        return valor
    try:
        if valor is None or str(valor).strip().upper() in {'', 'N/A', 'NA', 'NONE'}:
            return Decimal(default)
        return Decimal(str(valor))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _fmt4(valor):
    """Siempre 4 decimales, ej: 1.0000, 16,455.7000"""
    return f"{_dec(valor):,.4f}"


@perfil_seleccionado_required
def lista_cfdi(request):
    pk_profile =request.session.get('selected_profile_id')
    perfil = Profile.objects.select_related("tipo").get(pk=pk_profile)

    acceso_completo = (perfil.tipo.tesoreria or perfil.tipo.compras or perfil.tipo.finanzas)
    uuid = request.GET.get("uuid", "").strip()

    if acceso_completo:
        queryset = (CFDI.objects
                .select_related('subido_por')
                .all()
                .order_by('-fecha_timbrado', '-fecha_subido')
            )
        

        if uuid:
            queryset = queryset.filter(uuid__iexact=uuid)

         # Los usuarios completos conservan todos los filtros
        filtro = CFDIFilter(
            request.GET or None,
            queryset=queryset,
        )

        queryset = filtro.qs

    else:
        # Sin registros hasta realizar una búsqueda
        queryset = CFDI.objects.none()

        if uuid:
            queryset = (
                CFDI.objects
                .select_related('subido_por')
                .filter(uuid__iexact=uuid)
                .order_by('-fecha_timbrado', '-fecha_subido')
            )

        # No aplicar filtros adicionales para estos usuarios
        filtro = None

   
    paginator = Paginator(queryset, 25)
    pagina = paginator.get_page(request.GET.get('page'))

    parametros = request.GET.copy()
    parametros.pop('page', None)

    salida_vinculacion = request.session.pop("vincular_cfdi_salida", None)

    context = {
        'filtro': filtro,
        'pagina': pagina,
        'form_carga': CargaMasivaXMLForm(),
        'querystring': parametros.urlencode(),
        'acceso_completo': acceso_completo,
        'uuid': uuid,
        'vincular_cfdi_salida': salida_vinculacion,
    }

    return render(request,'boveda_xml/lista_cfdi.html',context,)


MAX_XML_POR_ZIP = 4500
MAX_TAMANIO_XML = 15 * 1024 * 1024
MAX_TAMANIO_ZIP_DESCOMPRIMIDO = 500 * 1024 * 1024


def obtener_xml_desde_archivo(archivo):
    """
    Recibe un XML o ZIP y devuelve XML individuales.

    Los ZIP se procesan en memoria, sin extraer archivos
    físicamente en el servidor.
    """

    nombre_archivo = archivo.name.lower()

    if nombre_archivo.endswith('.xml'):
        archivo.seek(0)
        yield archivo
        return

    if not nombre_archivo.endswith('.zip'):
        raise CFDIError('Solo se permiten archivos XML o ZIP.')

    try:
        archivo.seek(0)

        with ZipFile(archivo, 'r') as archivo_zip:
            integrantes_xml = [
                integrante
                for integrante in archivo_zip.infolist()
                if (
                    not integrante.is_dir()
                    and integrante.filename.lower().endswith('.xml')
                )
            ]

            if not integrantes_xml:
                raise CFDIError('El archivo ZIP no contiene archivos XML.')

            if len(integrantes_xml) > MAX_XML_POR_ZIP:
                raise CFDIError(f'El archivo ZIP contiene más de {MAX_XML_POR_ZIP} XML.')

            tamanio_total = sum(integrante.file_size for integrante in integrantes_xml)

            if tamanio_total > MAX_TAMANIO_ZIP_DESCOMPRIMIDO:
                raise CFDIError('El contenido descomprimido del ZIP excede el tamaño permitido.')

            for integrante in integrantes_xml:
                if integrante.flag_bits & 0x1:
                    raise CFDIError(f'El archivo {integrante.filename} está protegido con contraseña.')

                if integrante.file_size > MAX_TAMANIO_XML:
                    raise CFDIError(
                        f'El XML {integrante.filename} excede el tamaño permitido.')

                with archivo_zip.open(integrante, 'r') as xml_zip:
                    contenido = xml_zip.read(
                        MAX_TAMANIO_XML + 1
                    )

                if len(contenido) > MAX_TAMANIO_XML:
                    raise CFDIError(f'El XML {integrante.filename} excede el tamaño permitido.')

                ruta_normalizada = (integrante.filename.replace('\\', '/'))

                nombre_xml = PurePosixPath(ruta_normalizada).name

                yield ContentFile(contenido, name=nombre_xml,)

    except BadZipFile:
        raise CFDIError('El archivo ZIP está dañado o no es válido.')


def procesar_archivo_xml(archivo, usuario, uuids_del_lote,):
    resultado = {
        'archivo': archivo.name,
        'uuid': None,
        'estatus': 'RECHAZADO',
        'mensaje': '',
    }

    try:
        archivo.seek(0)
        datos = parsear_cfdi(archivo)

        uuid = datos['uuid']
        resultado['uuid'] = uuid

        if uuid in uuids_del_lote:
            raise CFDIError('El UUID está repetido dentro del mismo lote.')

        uuids_del_lote.add(uuid)

        if CFDI.objects.filter(uuid=uuid).exists():
            raise CFDIError('El UUID ya se encuentra almacenado en la bóveda.')

        fecha_timbrado = datos['fecha_timbrado']

        if fecha_timbrado is None:
            raise CFDIError('El CFDI no contiene fecha de timbrado.')

        archivo.seek(0)

        try:
            with transaction.atomic():
                CFDI.objects.create(archivo_xml=archivo, subido_por=usuario, **datos,)

        except IntegrityError:
            raise CFDIError(
                'El UUID ya fue cargado por otro usuario.'
            )

        resultado['estatus'] = 'GUARDADO'
        resultado['mensaje'] = ('XML guardado correctamente.')

    except CFDIError as error:
        resultado['mensaje'] = str(error)

    except Exception as error:
        resultado['mensaje'] = (f'Ocurrió un error inesperado: {error}')

    return resultado

@perfil_seleccionado_required
def carga_masiva_xml(request):
    if request.method != 'POST':
        return redirect('boveda_xml:lista_cfdi')

    pk_profile = request.session.get('selected_profile_id')

    usuario = get_object_or_404(Profile,id=pk_profile,)

    form = CargaMasivaXMLForm(request.POST,request.FILES,)

    if not form.is_valid():
        queryset = (CFDI.objects.select_related('subido_por').all().order_by('-fecha_timbrado','-fecha_subido',))

        filtro = CFDIFilter(request.GET or None, queryset=queryset,)
        paginator = Paginator(filtro.qs,25,)

        context = {
            'filtro': filtro,
            'pagina': paginator.get_page(1),
            'form_carga': form,
            'querystring': '',
        }

        return render(request,'boveda_xml/lista_cfdi.html',context,)

    archivos = form.cleaned_data['archivos_xml']

    resultados = []
    uuids_del_lote = set()

    guardados = 0
    rechazados = 0

    for archivo_cargado in archivos:
        try:
            archivos_xml = obtener_xml_desde_archivo(
                archivo_cargado
            )

            for archivo_xml in archivos_xml:
                resultado = procesar_archivo_xml(
                    archivo=archivo_xml,
                    usuario=usuario,
                    uuids_del_lote=uuids_del_lote,
                )

                resultados.append(resultado)

                if resultado['estatus'] == 'GUARDADO':
                    guardados += 1
                else:
                    rechazados += 1

        except CFDIError as error:
            resultados.append({
                'archivo': archivo_cargado.name,
                'uuid': None,
                'estatus': 'RECHAZADO',
                'mensaje': str(error),
            })

            rechazados += 1

        except Exception as error:
            resultados.append({
                'archivo': archivo_cargado.name,
                'uuid': None,
                'estatus': 'RECHAZADO',
                'mensaje': (
                    'No fue posible procesar el archivo: '
                    f'{error}'
                ),
            })

            rechazados += 1

    if guardados:
        messages.success(request, f'Se guardaron correctamente {guardados} XML.')
        enviado, error = notificar_carga_xml(guardados, usuario)
        if error:
            messages.success(
                request,
                f'{usuario.staff.staff.first_name}, se cargaron {guardados} XML '
                f'correctamente pero el correo de notificación no fue enviado: {error}'
            )
        elif not enviado:
            messages.warning(
                request,
                f'Se cargaron {guardados} XML pero no se encontraron correos '
                f'configurados para TESORERIA / ADQUISICIONES.'
            )

    if rechazados:
        messages.warning(request, f'Se rechazaron {rechazados} XML.',)

    context = {
        'resultados': resultados,
        'guardados': guardados,
        'rechazados': rechazados,
        'total_archivos': len(resultados),
    }

    return render(request,'boveda_xml/resultado_carga.html',context,)




@require_http_methods(["GET", "POST"])
def relacionar_cfdi_compra(request, pk):
   
    # 1. PERFIL DEL USUARIO

    pk_profile = request.session.get("selected_profile_id")
    usuario = get_object_or_404(Profile, id=pk_profile)

    if usuario.tipo.nombre == "PROVEEDOR_EXTERNO":
        messages.error(request,"No tienes permisos para relacionar facturas.")
        return redirect("boveda_xml:lista_cfdi")

    # Complementar con la validación de permisos de Compras
    # y distritos autorizados del usuario.

    # 2. OBTENER CFDI

    cfdi = get_object_or_404(CFDI.objects.select_related("factura_compra"), pk=pk)

    rfc_emisor = (cfdi.rfc_emisor or "").strip().upper()

    if not rfc_emisor:
        messages.error(request,"El CFDI no tiene RFC emisor.")
        return redirect("boveda_xml:lista_cfdi")
  
    # 3. ÓRDENES DE COMPRA DEL PROVEEDOR
  
    compras_base = Compra.objects.filter(proveedor__nombre__rfc__iexact=rfc_emisor)
    
    # 4. CONSULTAR FACTURAS REGISTRADAS
 
    def obtener_registros_existentes():

        factura_compra = (Facturas.objects.select_related("oc").filter(uuid__iexact=cfdi.uuid).first())
        
        factura_gasto = (Factura.objects.filter(uuid__iexact=cfdi.uuid).first())

        factura_viatico = (Viaticos_Factura.objects.filter(uuid__iexact=cfdi.uuid).first())

        return factura_compra, factura_gasto, factura_viatico
    
    # 5. PROCESAR VINCULACIÓN
    
    if request.method == "POST":

        compra_id = request.POST.get("compra_id", "").strip()
        comentario = request.POST.get("comentario", "").strip()[:100]

        # Validar el ID recibido del formulario.
        if not compra_id.isdecimal():
            messages.error(request, "El identificador de la orden de compra no es válido.")
            return redirect("boveda_xml:relacionar-cfdi-compra", pk=pk)

        compra_id = int(compra_id)

        # Obtener la OC seleccionada.
        compra = get_object_or_404(
            compras_base.select_related("req", "req__orden", "req__orden__distrito", "proveedor", "proveedor__nombre",), pk=compra_id)

        # RFC receptor autorizado según la empresa.
        if compra.req.orden.distrito.nombre == "Yerod":
            rfc_esperados = {"OSY260827551"}
        else:
            rfc_esperados = {"GVO020226811", "SPP0605268G8",}

        rfc_receptor = (cfdi.rfc_receptor or "").strip().upper()

        if rfc_receptor not in rfc_esperados:
            messages.error(request, "El RFC receptor no corresponde a la empresa de la OC.")
            return redirect("boveda_xml:relacionar-cfdi-compra", pk=pk)

        if cfdi.tipo_comprobante == "P":
            messages.error(request, "No se permite relacionar complementos de pago.")
            return redirect("boveda_xml:relacionar-cfdi-compra", pk=pk)

        if not cfdi.archivo_xml:
            messages.error(request, "El CFDI no tiene un archivo XML almacenado.")
            return redirect("boveda_xml:relacionar-cfdi-compra", pk=pk)

       
        # 6. CREAR FACTURA Y ESTABLECER RELACIÓN
       
        with transaction.atomic():

            # Bloquear el CFDI durante la operación.
            cfdi = get_object_or_404(CFDI.objects.select_for_update(), pk=pk)

            factura_compra, factura_gasto, factura_viatico = (obtener_registros_existentes())

            # No permitir duplicados.
            if (cfdi.factura_compra_id or factura_compra is not None or factura_gasto is not None or factura_viatico is not None):
                messages.warning(request, "Este CFDI ya tiene una factura registrada.")

                return redirect("boveda_xml:relacionar-cfdi-compra", pk=pk)

            # Crear registro en Tesorería.
            factura = Facturas(oc=compra, hecho=False)
            

            nombre_archivo = (cfdi.archivo_xml.name.rsplit("/", 1)[-1])

            # Reutilizar el archivo XML almacenado en Bóveda.
            with cfdi.archivo_xml.open("rb") as origen:

                archivo = File(origen, name=nombre_archivo)

                guardar_factura(factura, archivo, nombre_archivo, cfdi.uuid, cfdi.fecha_timbrado, usuario, comentario)

            # Vincular CFDI con la factura creada.
            cfdi.factura_compra = factura
            cfdi.save(update_fields=["factura_compra"])

        messages.success(request, f"El CFDI {cfdi.uuid} se relacionó correctamente con la OC {compra.folio}.")

        return redirect("boveda_xml:lista_cfdi")


    # 7. BUSCAR ÓRDENES DE COMPRA

    buscar = request.GET.get("buscar", "").strip()

    compras = Compra.objects.none()

    if buscar:
        compras = (compras_base.filter(folio__icontains=buscar).select_related("req","req__orden","req__orden__distrito","proveedor","proveedor__nombre",).order_by("-id")[:30])


    # 8. CONTEXTO

    context = {
        "cfdi": cfdi,
        "compras": compras,
        "buscar": buscar,
    }

    return render(request, "boveda_xml/relacionar_cfdi_compra.html", context)



# # Create your views here.
# @perfil_seleccionado_required
# def generar_cfdi(request, pk):
#     factura = get_object_or_404(CFDI, id=pk)

#     try:
#         if (factura.tipo_comprobante or '').upper() == 'P':
#             buffer = cfdi_pdf_pago(factura)
#         else:
#             buffer = cfdi_pdf(factura)
#     except (ValueError, ErrorDatosPDF) as error:
#         return HttpResponse(str(error), status=400)

#     response = FileResponse(
#         buffer,
#         content_type='application/pdf',
#     )

#     response['Content-Disposition'] = (
#         f'inline; filename="{factura.uuid}.pdf"'
#     )

#     return response

@perfil_seleccionado_required
def generar_cfdi(request, pk):
    # Compatibilidad: si pk es Facturas.id (desde matriz_factura_no_modal) o CFDI.id
    factura = CFDI.objects.filter(factura_compra_id=pk).first()
    if factura is None:
        factura = CFDI.objects.filter(id=pk).first()
    if factura is None:
        # Último recurso: si es una Facturas sin vínculo en bóveda, se usa directo
        from tesoreria.models import Facturas
        factura = get_object_or_404(Facturas, id=pk)

    try:
        tipo = (getattr(factura, 'tipo_comprobante', '') or '').upper()
        if tipo == 'P':
            buffer = cfdi_pdf_pago(factura)
        else:
            buffer = cfdi_pdf(factura)
    except (ValueError, ErrorDatosPDF) as error:
        logger.warning('Error controlado generando CFDI %s: %s', pk, error)
        return HttpResponse(str(error), status=400)
    except Exception as error:
        logger.exception('Error inesperado generando CFDI %s', pk)
        return HttpResponse(f'No fue posible generar la representación: {error}', status=400)

    uuid = getattr(factura, 'uuid', '') or 'cfdi'
    response = FileResponse(buffer, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="{uuid}.pdf"'
    return response

# def cfdi_pdf(factura):
#     data = preparar_datos_pdf(factura)

#     if not data:
#         raise ValueError(
#             'No fue posible obtener la información del CFDI.'
#         )

#     prussian_blue = Color(0.0859375,0.1953125,0.30859375)
#     if not data:
#         return HttpResponse("Error al parsear el archivo XML", status=400)

#     buffer = io.BytesIO()
#     c = canvas.Canvas(buffer, pagesize=letter)
#     width, height = letter
    
#     # Generar código QR
#     qr_data = f"https://verificacfdi.facturaelectronica.sat.gob.mx/default.aspx?id={data['uuid']}&re={data['rfc_emisor']}&rr={data['rfc_receptor']}&tt={data['total']}&fe={data['sello_cfd'][-8:]}"
#     qr_img = qrcode.make(qr_data)
    
#     with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as temp_file:
#         qr_img.save(temp_file)
#         temp_file.seek(0)
#         qr_x = 500
#         qr_y = height - 700
#         qr_size = 2.75 * cm
#         c.drawImage(temp_file.name, qr_x, qr_y, qr_size, qr_size)

#     # Título
#     c.setFillColor(prussian_blue)
#     c.setFont("Helvetica-Bold", 10)
#     c.drawString(30, height - 40, "FACTURA GENERADA POR SAVIA 2.0")

#     # Datos del Emisor
#     c.setFillColor(black)
#     c.setFont("Helvetica-Bold", 12)
#     c.drawString(30, height - 80, "Datos del Emisor:")
    
#     c.setFont("Helvetica", 8)
#     alineado_x = 30
#     alineado_y = height - 100
#     alineado_y2 = alineado_y
#     line_height = 12

#     c.drawString(alineado_x, alineado_y, f"Folio: {data['folio']}")
#     alineado_y -= line_height
#     c.drawString(alineado_x, alineado_y, f"RFC: {data['rfc_emisor']}")
#     alineado_y -= line_height
#     c.drawString(alineado_x, alineado_y, f"Nombre: {data['nombre_emisor']}")
#     alineado_y -= line_height
#     c.drawString(alineado_x, alineado_y, f"Régimen Fiscal: {data['regimen_fiscal_emisor']}")
#     alineado_y -= line_height
#     c.drawString(alineado_x, alineado_y, f"Lugar de Expedición: {data['lugar_expedicion']}")
#     alineado_y -= line_height
#     c.drawString(alineado_x, alineado_y, f"Fecha y hora de expedición: {data['fecha']}")
#     alineado_y -= line_height
#     c.drawString(alineado_x, alineado_y, f"Moneda: {data['moneda']}")
#     alineado_y -= line_height
#     c.drawString(alineado_x, alineado_y, f"Forma de Pago: {data['forma_pago']}")

#     # Datos del Receptor
#     alineado_y -= 2 * line_height
#     c.setFont("Helvetica-Bold", 12)
#     c.drawString(alineado_x + 350, height - 80, "Datos del Receptor:")
    
#     c.setFont("Helvetica", 8)
#     alineado_y -= line_height
#     c.drawString(alineado_x + 350, alineado_y2, f"RFC: {data['rfc_receptor']}")
#     alineado_y2 -= line_height
#     c.drawString(alineado_x + 350, alineado_y2, f"Nombre: {data['nombre_receptor']}")
#     alineado_y2 -= line_height
#     c.drawString(alineado_x + 350, alineado_y2, f"Régimen Fiscal: {data['regimen_fiscal_receptor']}")
#     alineado_y2 -= line_height
#     c.drawString(alineado_x + 350, alineado_y2, f"Régimen Fiscal: {data['codigo_postal']}")
#     alineado_y2 -= line_height
#     c.drawString(alineado_x + 350, alineado_y2, f"Uso del CFDI: {data['uso_cfdi']}")
    

#     # Conceptos (Tabla)
#     alineado_y -= line_height
#     # Configuración del estilo para los párrafos
#     styles = getSampleStyleSheet()
#     styleN = styles['Normal']
#     styleN.wordWrap = 'CJK'  # Ajusta automáticamente el texto
#     # Crear un estilo personalizado
#     custom_style = ParagraphStyle(
#         'CustomStyle',
#         parent=styleN,
#         fontSize=6,  # Ajusta el tamaño del texto aquí
#         leading=7,   # Ajusta el interlineado aquí si es necesario
#     )

#     # Preparamos los datos de la tabla
#     table_data = [["CANT", "CLAVE", "CONCEPTO", "U DE M", "P.U.", "IMPORTE", "IMPUESTO", "TIPO TASA"]]
#     for item in data['resultados']:
#         descripcion = item['descripcion']
#         cantidad = float(item['cantidad'])
#         unidad = item['unidad']
#         valor_unitario = float(item['precio'])
#         importe = float(item['importe'])
#         # Verificar y convertir solo si el valor no es 'N/A'
#          # Inicializar las variables impuesto y tasa
#         impuesto = item['impuesto']
#         tasa = item['tasa_cuota']
#         if impuesto != 'N/A':
#             impuesto = float(impuesto)
#         else:
#             impuesto = 0.0  # o cualquier valor predeterminado que consideres adecuado
        
#         if tasa != 'N/A':
#             tasa = float(tasa)
#         else:
#             tasa = 0.0  # o cualquier valor predeterminado que consideres adecuado
#         clave = item['clave']
#          # Crear un párrafo para la descripción
#         descripcion_paragraph = Paragraph(descripcion, custom_style)
#         unidad_paragraph = Paragraph(unidad, custom_style)
#         table_data.append([
#             f"{cantidad:.2f}",
#             clave,
#             descripcion_paragraph,
#             unidad_paragraph,
#             f"{valor_unitario:,.2f}",
#             f"{importe:,.2f}",
#             f"{impuesto:,.2f}",
#             f"{tasa:.2f}",
#         ])

#     # Crear la tabla
#     table = Table(table_data, colWidths=[1.0 * cm, 1.5 * cm, 8.5 * cm, 1.5 * cm, 2 * cm, 2 * cm, 1.5 * cm, 1.5 * cm, 1.5 * cm])
#     table.setStyle(TableStyle([
#         ('INNERGRID', (0, 0), (-1, -1), 0.25, colors.black),
#         ('BOX', (0, 0), (-1, -1), 0.25, colors.black),
#         ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
#         ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
#         ('FONTSIZE', (0, 0), (-1, 0), 6),
#         ('BACKGROUND', (0, 0), (-1, 0), prussian_blue),
#         ('TEXTCOLOR', (0, 1), (-1, -1), colors.black),
#         ('FONTSIZE', (0, 1), (-1, -1), 7),
#     ]))

#     # Guardar la tabla en el PDF
#     table.wrapOn(c, width, height)
#     table.drawOn(c, alineado_x, alineado_y - len(table_data) * line_height)

#     # Ajustar el alineado_y para seguir escribiendo debajo de la tabla
#     alineado_y -= len(table_data) * line_height + 2 * line_height

#     # Totales
#     c.setFont("Helvetica-Bold", 12)
   
#     c.setFont("Helvetica", 10)
#     alineado_y -= line_height

#      # Importe con letra
#     alineado_y -= 2 * line_height
#     c.drawString(alineado_x, alineado_y, "Importe con Letra:")
#     total_letras = num2words(float(data['total']), lang='es', to='currency', currency='MXN')
#     c.drawString(alineado_x, alineado_y - 10, total_letras)
#     #c.drawRightString(alineado_x, alineado_y , f"{data['importe_con_letra']}")
#     # REC (Dist del eje Y, Dist del eje X, LARGO DEL RECT, ANCHO DEL RECT)
#     c.setFillColor(prussian_blue)
#     c.rect(alineado_x + 390 ,alineado_y - 50,110,62, fill=True, stroke=False) #Barra azul superior | Subtotal
#     c.setFillColor(white)
#     c.drawRightString(alineado_x + 500, alineado_y , f"Subtotal:")
#     c.setFillColor(black)
#     c.drawRightString(alineado_x + 555, alineado_y, f"{float(data['subtotal']):,.2f}")
#     alineado_y -= line_height
#     c.setFillColor(white)
#     c.drawRightString(alineado_x + 500, alineado_y, f"Impuestos trasladados:")
#     c.setFillColor(black)
#     c.drawRightString(alineado_x + 555, alineado_y, f"{float(data['impuestos']):,.2f}")
#     alineado_y -= line_height
  

#     iva_retenido = data.get('iva_retenido') or 0
#     isr_retenido = data.get('isr_retenido') or 0

#     # IVA retenido
#     if iva_retenido > 0:
#         c.setFillColor(white)
#         c.drawRightString(
#             alineado_x + 500,
#             alineado_y,
#             "IVA retenido:",
#         )

#         c.setFillColor(black)
#         c.drawRightString(
#             alineado_x + 555,
#             alineado_y,
#             f"{float(iva_retenido):,.2f}",
#         )

#         alineado_y -= line_height

#     # ISR retenido
#     if isr_retenido > 0:
#         c.setFillColor(white)
#         c.drawRightString(
#             alineado_x + 500,
#             alineado_y,
#             "ISR retenido:",
#         )

#         c.setFillColor(black)
#         c.drawRightString(
#             alineado_x + 555,
#             alineado_y,
#             f"{float(isr_retenido):,.2f}",
#         )

#         alineado_y -= line_height
#     c.setFillColor(white)
#     c.drawRightString(alineado_x + 500, alineado_y, f"Total:")
#     c.setFillColor(black)
#     c.drawRightString(alineado_x + 555, alineado_y, f"{float(data['total']):,.2f}")
#     # Otros detalles
    

#     otros_detalles = [
#         ["Folio Fiscal", "Fecha y Hora de Certificación", "No. Certificado Digital", "Método de Pago"],
#         [data['uuid'], data['fecha_timbrado'], data['no_certificado'], data['metodo_pago']]
#     ]
#     detalles_table = Table(otros_detalles, colWidths=[5 * cm, 5 * cm, 4.5 * cm, 4.5 * cm])
#     detalles_table.setStyle(TableStyle([
#         ('INNERGRID', (0, 0), (-1, -1), 0.25, colors.black),
#         ('BOX', (0, 0), (-1, -1), 0.25, colors.black),
#         ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
#         ('BACKGROUND', (0, 0), (-1, 0), prussian_blue),
#         ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
#         ('FONTSIZE', (0, 0), (-1, 0), 8),
#         ('TEXTCOLOR', (0, 1), (-1, -1), colors.black),
#         ('FONTSIZE', (0, 1), (-1, -1), 6),
#     ]))

#     # Guardar la tabla de detalles en el PDF
#     detalles_table.wrapOn(c, width, height)
#     detalles_table.drawOn(c, alineado_x, 180)
#     alineado_y -= 4 * line_height
#      # Utilizar Paragraph para las líneas largas
#     styles = getSampleStyleSheet()
#     styleN = styles["BodyText"]
#     styleN.fontSize = 6
#     c.setFont("Helvetica", 6)
#     c.line(30,177,580,177)
#     c.drawString(alineado_x, 170, f"ESTE DOCUMENTO ES UNA REPRESENTACIÓN IMPRESA DE UN CFDI v4.0")
    
#     # Reducir el ancho de los párrafos
#     reduced_width = width * 0.7  # Ajusta este valor según sea necesario

#     sello_cfd_paragraph = Paragraph(f"Sello Digital del CFDI: {data['sello_cfd']}", styleN)
#     sello_cfd_paragraph.wrapOn(c,  reduced_width, line_height * 4)
#     sello_cfd_paragraph.drawOn(c, alineado_x, 130)
#     alineado_y -= line_height * 5
    
#     sello_sat_paragraph = Paragraph(f"Sello del SAT: {data['sello_sat']}", styleN)
#     sello_sat_paragraph.wrapOn(c,  reduced_width, line_height * 4)
#     sello_sat_paragraph.drawOn(c, alineado_x, 90)
#     alineado_y -= line_height * 3
#     c.drawString(alineado_x, 40, f"No. serie CSD SAT {data['no_certificadoSAT']}")

#     sello_cfd_paragraph = Paragraph(f"Cadena Original del complemento de certificación digital del SAT: {data['cadena_original']}", styleN)
#     sello_cfd_paragraph.wrapOn(c,  reduced_width, line_height * 4)
#     sello_cfd_paragraph.drawOn(c, alineado_x, 50)
#     alineado_y -= line_height * 5
    
   

#     c.showPage()
#     c.save()

#     buffer.seek(0)
#     return buffer

def cfdi_pdf(factura):
    data = preparar_datos_pdf(factura)
    if not data:
        raise ValueError('No fue posible obtener la información del CFDI.')

    prussian_blue = Color(0.0859375, 0.1953125, 0.30859375)
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter

    total_dec = _dec(data.get('total'))
    subtotal_dec = _dec(data.get('subtotal'))
    impuestos_dec = _dec(data.get('impuestos'))
    iva_retenido = _dec(data.get('iva_retenido'))
    isr_retenido = _dec(data.get('isr_retenido'))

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
        qr_x = 500
        qr_y = height - 700
        qr_size = 2.75 * cm
        c.drawImage(temp_file.name, qr_x, qr_y, qr_size, qr_size)

    c.setFillColor(prussian_blue)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(30, height - 40, "FACTURA GENERADA POR SAVIA 2.0")

    c.setFillColor(black)
    c.setFont("Helvetica-Bold", 12)
    c.drawString(30, height - 80, "Datos del Emisor:")

    c.setFont("Helvetica", 8)
    alineado_x = 30
    alineado_y = height - 100
    alineado_y2 = alineado_y
    line_height = 12

    c.drawString(alineado_x, alineado_y, f"Folio: {data.get('folio') or ''}"); alineado_y -= line_height
    c.drawString(alineado_x, alineado_y, f"RFC: {rfc_emisor}"); alineado_y -= line_height
    c.drawString(alineado_x, alineado_y, f"Nombre: {data.get('nombre_emisor') or ''}"); alineado_y -= line_height
    c.drawString(alineado_x, alineado_y, f"Régimen Fiscal: {data.get('regimen_fiscal_emisor') or ''}"); alineado_y -= line_height
    c.drawString(alineado_x, alineado_y, f"Lugar de Expedición: {data.get('lugar_expedicion') or ''}"); alineado_y -= line_height
    c.drawString(alineado_x, alineado_y, f"Fecha y hora de expedición: {data.get('fecha') or ''}"); alineado_y -= line_height
    c.drawString(alineado_x, alineado_y, f"Moneda: {data.get('moneda') or ''}"); alineado_y -= line_height
    c.drawString(alineado_x, alineado_y, f"Forma de Pago: {data.get('forma_pago') or ''}")

    alineado_y -= 2 * line_height
    c.setFont("Helvetica-Bold", 12)
    c.drawString(alineado_x + 350, height - 80, "Datos del Receptor:")

    c.setFont("Helvetica", 8)
    alineado_y -= line_height
    c.drawString(alineado_x + 350, alineado_y2, f"RFC: {rfc_receptor}"); alineado_y2 -= line_height
    c.drawString(alineado_x + 350, alineado_y2, f"Nombre: {data.get('nombre_receptor') or ''}"); alineado_y2 -= line_height
    c.drawString(alineado_x + 350, alineado_y2, f"Régimen Fiscal: {data.get('regimen_fiscal_receptor') or ''}"); alineado_y2 -= line_height
    c.drawString(alineado_x + 350, alineado_y2, f"C.P.: {data.get('codigo_postal') or ''}"); alineado_y2 -= line_height
    c.drawString(alineado_x + 350, alineado_y2, f"Uso del CFDI: {data.get('uso_cfdi') or ''}")

    alineado_y -= line_height
    styles = getSampleStyleSheet()
    styleN = styles['Normal']
    styleN.wordWrap = 'CJK'
    custom_style = ParagraphStyle(
        'CustomStyle',
        parent=styleN,
        fontSize=6,
        leading=7,
    )

    # 8 columnas: CANT, CLAVE, CONCEPTO, U DE M, P.U., IMPORTE, IMPUESTO, TIPO TASA
    table_data = [["CANT", "CLAVE", "CONCEPTO", "U DE M", "P.U.", "IMPORTE", "IMPUESTO", "TIPO TASA"]]

    for item in (data.get('resultados') or []):
        descripcion = str(item.get('descripcion') or '')
        cantidad = _dec(item.get('cantidad'))
        unidad = str(item.get('unidad') or '')
        valor_unitario = _dec(item.get('precio'))
        importe = _dec(item.get('importe'))
        impuesto = _dec(item.get('impuesto'))
        clave = str(item.get('clave') or '')

        tasa_raw = str(item.get('tasa_cuota') or '').strip()
        if tasa_raw.upper() in {'EXENTO', 'N/A', 'NA', 'NONE', ''}:
            tasa_texto = 'Exento' if tasa_raw.upper() == 'EXENTO' else '0.0000'
        else:
            partes = [p.strip() for p in tasa_raw.split(',') if p.strip()]
            tasa_texto = ', '.join(_fmt4(p) for p in partes) if partes else '0.0000'

        descripcion_paragraph = Paragraph(descripcion, custom_style)
        unidad_paragraph = Paragraph(unidad, custom_style)

        table_data.append([
            f"{cantidad:.4f}",      # 1.00 -> 1.0000
            clave,
            descripcion_paragraph,
            unidad_paragraph,
            _fmt4(valor_unitario),  # 16,455.7000
            _fmt4(importe),         # 16,455.7000
            _fmt4(impuesto),        # 0.0000
            tasa_texto,             # Exento o 0.0125
        ])

    # 8 colWidths para 8 columnas (antes había 9 y por eso tronaba)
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
    table.drawOn(c, alineado_x, alineado_y - len(table_data) * line_height)
    alineado_y -= len(table_data) * line_height + 2 * line_height

    # Totales
    c.setFont("Helvetica", 10)
    alineado_y -= line_height

    alineado_y -= 2 * line_height
    c.drawString(alineado_x, alineado_y, "Importe con Letra:")
    try:
        total_letras = num2words(total_dec, lang='es', to='currency', currency='MXN')
    except Exception:
        total_letras = ''
    c.drawString(alineado_x, alineado_y - 10, total_letras)

    c.setFillColor(prussian_blue)
    c.rect(alineado_x + 390, alineado_y - 50, 110, 62, fill=True, stroke=False)

    c.setFillColor(white)
    c.drawRightString(alineado_x + 500, alineado_y, "Subtotal:")
    c.setFillColor(black)
    c.drawRightString(alineado_x + 555, alineado_y, _fmt4(subtotal_dec))
    alineado_y -= line_height

    c.setFillColor(white)
    c.drawRightString(alineado_x + 500, alineado_y, "Impuestos trasladados:")
    c.setFillColor(black)
    c.drawRightString(alineado_x + 555, alineado_y, _fmt4(impuestos_dec))
    alineado_y -= line_height

    if iva_retenido > 0:
        c.setFillColor(white)
        c.drawRightString(alineado_x + 500, alineado_y, "IVA retenido:")
        c.setFillColor(black)
        c.drawRightString(alineado_x + 555, alineado_y, _fmt4(iva_retenido))
        alineado_y -= line_height

    if isr_retenido > 0:
        c.setFillColor(white)
        c.drawRightString(alineado_x + 500, alineado_y, "ISR retenido:")
        c.setFillColor(black)
        c.drawRightString(alineado_x + 555, alineado_y, _fmt4(isr_retenido))
        alineado_y -= line_height

    c.setFillColor(white)
    c.drawRightString(alineado_x + 500, alineado_y, "Total:")
    c.setFillColor(black)
    c.drawRightString(alineado_x + 555, alineado_y, _fmt4(total_dec))

    # Otros detalles: TODO a str() para evitar TypeError/AttributeError con datetime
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
    detalles_table.drawOn(c, alineado_x, 180)

    alineado_y -= 4 * line_height
    styleN = styles["BodyText"]
    styleN.fontSize = 6
    c.setFont("Helvetica", 6)
    c.line(30, 177, 580, 177)
    c.drawString(alineado_x, 170, "ESTE DOCUMENTO ES UNA REPRESENTACIÓN IMPRESA DE UN CFDI v4.0")

    reduced_width = width * 0.7

    sello_cfd_paragraph = Paragraph(f"Sello Digital del CFDI: {sello_cfd}", styleN)
    sello_cfd_paragraph.wrapOn(c, reduced_width, line_height * 4)
    sello_cfd_paragraph.drawOn(c, alineado_x, 130)

    sello_sat_paragraph = Paragraph(f"Sello del SAT: {data.get('sello_sat') or ''}", styleN)
    sello_sat_paragraph.wrapOn(c, reduced_width, line_height * 4)
    sello_sat_paragraph.drawOn(c, alineado_x, 90)

    c.drawString(alineado_x, 40, f"No. serie CSD SAT {data.get('no_certificadoSAT') or ''}")

    cadena_paragraph = Paragraph(
        f"Cadena Original del complemento de certificación digital del SAT: {data.get('cadena_original') or ''}",
        styleN,
    )
    cadena_paragraph.wrapOn(c, reduced_width, line_height * 4)
    cadena_paragraph.drawOn(c, alineado_x, 50)

    c.showPage()
    c.save()
    buffer.seek(0)
    return buffer

def cfdi_pdf_pago(factura):
    data = preparar_datos_pdf_pago(factura)
    if not data:
        raise ValueError(
            'No fue posible obtener la información del CFDI de pago.'
        )

    prussian_blue = Color(0.0859375, 0.1953125, 0.30859375)

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter

    qr_data = (
        "https://verificacfdi.facturaelectronica.sat.gob.mx/default.aspx"
        f"?id={data['uuid']}"
        f"&re={data['rfc_emisor']}"
        f"&rr={data['rfc_receptor']}"
        f"&tt={data['monto_total_pagos']}"
        f"&fe={data['sello_cfd'][-8:]}"
    )
    qr_img = qrcode.make(qr_data)

    with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as temp_file:
        qr_img.save(temp_file)
        temp_file.seek(0)
        qr_x = 500
        qr_y = height - 700
        qr_size = 2.75 * cm
        c.drawImage(temp_file.name, qr_x, qr_y, qr_size, qr_size)

    c.setFillColor(prussian_blue)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(30, height - 40, "COMPLEMENTO DE PAGO - SAVIA 2.0")

    c.setFillColor(black)
    c.setFont("Helvetica-Bold", 12)
    c.drawString(30, height - 80, "Datos del Emisor:")

    c.setFont("Helvetica", 8)
    x = 30
    y = height - 100
    line_height = 12
    y2 = y

    c.drawString(x, y, f"Folio: {data['folio']}"); y -= line_height
    c.drawString(x, y, f"RFC: {data['rfc_emisor']}"); y -= line_height
    c.drawString(x, y, f"Nombre: {data['nombre_emisor']}"); y -= line_height
    c.drawString(x, y, f"Régimen Fiscal: {data['regimen_fiscal_emisor']}"); y -= line_height
    c.drawString(x, y, f"Lugar de Expedición: {data['lugar_expedicion']}"); y -= line_height
    c.drawString(x, y, f"Fecha y hora de expedición: {data['fecha']}"); y -= line_height

    c.setFont("Helvetica-Bold", 12)
    c.drawString(x + 350, height - 80, "Datos del Receptor:")
    c.setFont("Helvetica", 8)
    c.drawString(x + 350, y2, f"RFC: {data['rfc_receptor']}"); y2 -= line_height
    c.drawString(x + 350, y2, f"Nombre: {data['nombre_receptor']}"); y2 -= line_height
    c.drawString(x + 350, y2, f"Régimen Fiscal: {data['regimen_fiscal_receptor']}"); y2 -= line_height
    c.drawString(x + 350, y2, f"CP: {data['codigo_postal']}"); y2 -= line_height
    c.drawString(x + 350, y2, f"Uso del CFDI: {data['uso_cfdi']}")

    y -= 2 * line_height
    c.setFont("Helvetica-Bold", 12)
    c.drawString(x, y, "Datos del Pago:")
    c.setFont("Helvetica", 8)

    pago = data.get('pago') or {}

    y -= line_height
    c.drawString(x, y, f"Fecha de Pago: {pago.get('fecha_pago', '')}"); y -= line_height
    c.drawString(x, y, f"Forma de Pago: {pago.get('forma_pago', '')}"); y -= line_height
    c.drawString(x, y, f"Moneda: {pago.get('moneda', '')}"); y -= line_height
    c.drawString(x, y, f"Tipo de Cambio: {pago.get('tipo_cambio', '1')}"); y -= line_height
    c.drawString(x, y, f"Monto del Pago: {float(pago.get('monto') or 0):,.2f}"); y -= line_height
    c.drawString(x, y, f"Monto Total de Pagos: {float(data['monto_total_pagos']):,.2f}")

    y -= 2 * line_height
    c.setFont("Helvetica-Bold", 12)
    c.drawString(x, y, "Documentos Relacionados:")

    styles = getSampleStyleSheet()
    styleN = styles['Normal']
    styleN.wordWrap = 'CJK'
    custom_style = ParagraphStyle(
        'CustomStyle', parent=styleN, fontSize=6, leading=7,
    )

    doc_data = [[
        "UUID DOC", "SERIE-FOLIO", "PARC.",
        "MONEDA", "SALDO ANT.", "PAGADO", "SALDO INSOLUTO",
    ]]

    for pago_item in data.get('pagos') or []:
        for doc in pago_item.get('documentos') or []:
            doc_data.append([
                Paragraph(doc.get('id_documento', ''), custom_style),
                f"{doc.get('serie', '')}-{doc.get('folio', '')}",
                doc.get('num_parcialidad', '0'),
                doc.get('moneda', ''),
                f"{float(doc.get('imp_saldo_ant') or 0):,.2f}",
                f"{float(doc.get('imp_pagado') or 0):,.2f}",
                f"{float(doc.get('imp_saldo_insoluto') or 0):,.2f}",
            ])

    if len(doc_data) == 1:
        doc_data.append(["(sin documentos relacionados)", "", "", "", "", "", ""])

    doc_table = Table(
        doc_data,
        colWidths=[5.5*cm, 2.5*cm, 1.3*cm, 1.5*cm, 2.2*cm, 2.2*cm, 2.2*cm],
    )
    doc_table.setStyle(TableStyle([
        ('INNERGRID', (0, 0), (-1, -1), 0.25, colors.black),
        ('BOX', (0, 0), (-1, -1), 0.25, colors.black),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BACKGROUND', (0, 0), (-1, 0), prussian_blue),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTSIZE', (0, 0), (-1, 0), 7),
        ('FONTSIZE', (0, 1), (-1, -1), 7),
    ]))

    y -= line_height
    doc_table.wrapOn(c, width, height)
    doc_table.drawOn(c, x, y - len(doc_data) * line_height)
    y -= len(doc_data) * line_height + 2 * line_height

    c.setFont("Helvetica-Bold", 12)
    c.drawString(x, y, "Impuestos del Pago:")

    imp_data = [["IMPUESTO", "BASE", "TASA/CUOTA", "TIPO FACTOR", "IMPORTE"]]

    nombre_impuesto = {'001': 'ISR', '002': 'IVA', '003': 'IEPS'}

    for pago_item in data.get('pagos') or []:
        imp_p = pago_item.get('impuestos_p') or {}

        for t in imp_p.get('traslados') or []:
            imp_data.append([
                nombre_impuesto.get(t.get('impuesto'), t.get('impuesto', '')),
                f"{float(t.get('base') or 0):,.2f}",
                t.get('tasa_cuota', '0'),
                t.get('tipo_factor', ''),
                f"{float(t.get('importe') or 0):,.2f}",
            ])

        for r in imp_p.get('retenciones') or []:
            imp_data.append([
                nombre_impuesto.get(r.get('impuesto'), r.get('impuesto', '')),
                f"{float(r.get('base') or 0):,.2f}",
                r.get('tasa_cuota', '0'),
                r.get('tipo_factor', ''),
                f"-{float(r.get('importe') or 0):,.2f}",
            ])

    if len(imp_data) == 1:
        imp_data.append(["(sin impuestos en el pago)", "", "", "", ""])

    imp_table = Table(imp_data, colWidths=[2.5*cm, 3*cm, 3*cm, 3*cm, 3*cm])
    imp_table.setStyle(TableStyle([
        ('INNERGRID', (0, 0), (-1, -1), 0.25, colors.black),
        ('BOX', (0, 0), (-1, -1), 0.25, colors.black),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BACKGROUND', (0, 0), (-1, 0), prussian_blue),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTSIZE', (0, 0), (-1, 0), 7),
        ('FONTSIZE', (0, 1), (-1, -1), 7),
    ]))
    y -= line_height
    imp_table.wrapOn(c, width, height)
    imp_table.drawOn(c, x, y - len(imp_data) * line_height)
    y -= len(imp_data) * line_height + 2 * line_height

    c.setFillColor(prussian_blue)
    c.rect(x + 390, y - 30, 110, 42, fill=True, stroke=False)
    c.setFillColor(white)
    c.drawRightString(x + 500, y, "Monto Total Pagos:")
    c.setFillColor(black)
    c.drawRightString(x + 555, y, f"{float(data['monto_total_pagos']):,.2f}")

    otros_detalles = [
        ["Folio Fiscal", "Fecha y Hora de Certificación", "No. Certificado Digital"],
        [data['uuid'], str(data['fecha_timbrado']), data['no_certificado']],
    ]
    detalles_table = Table(otros_detalles, colWidths=[6*cm, 6*cm, 5*cm])
    detalles_table.setStyle(TableStyle([
        ('INNERGRID', (0, 0), (-1, -1), 0.25, colors.black),
        ('BOX', (0, 0), (-1, -1), 0.25, colors.black),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BACKGROUND', (0, 0), (-1, 0), prussian_blue),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTSIZE', (0, 0), (-1, 0), 8),
        ('FONTSIZE', (0, 1), (-1, -1), 6),
    ]))
    detalles_table.wrapOn(c, width, height)
    detalles_table.drawOn(c, x, 180)

    styles = getSampleStyleSheet()
    styleN = styles["BodyText"]
    styleN.fontSize = 6
    c.setFont("Helvetica", 6)
    c.line(30, 177, 580, 177)
    c.drawString(x, 170, "ESTE DOCUMENTO ES UNA REPRESENTACIÓN IMPRESA DE UN CFDI v4.0 (PAGO)")

    reduced_width = width * 0.7

    sello_cfd_paragraph = Paragraph(
        f"Sello Digital del CFDI: {data['sello_cfd']}", styleN,
    )
    sello_cfd_paragraph.wrapOn(c, reduced_width, line_height * 4)
    sello_cfd_paragraph.drawOn(c, x, 130)

    sello_sat_paragraph = Paragraph(
        f"Sello del SAT: {data['sello_sat']}", styleN,
    )
    sello_sat_paragraph.wrapOn(c, reduced_width, line_height * 4)
    sello_sat_paragraph.drawOn(c, x, 90)

    c.drawString(x, 40, f"No. serie CSD SAT {data['no_certificadoSAT']}")

    c.showPage()
    c.save()

    buffer.seek(0)
    
    return buffer


# Pruebas de vinculacion de pago 
@staff_member_required
def ejecutar_vinculacion_cdfi(request):
    if request.method != "POST":
        return redirect("boveda_xml:lista_cfdi")

    simular = request.POST.get("simular") == "1"
    buffer = StringIO()

    try:
        call_command("vincular_cfdi", simular=simular, verbose=True,stdout=buffer,stderr=buffer,)
        request.session["vincular_cfdi_salida"] = buffer.getvalue()
        messages.success(
            request, 
            "Prueba completada"
            if simular
            else "Vinculacion ejecutada correctamente",
        )
    except Exception as exception:
        messages.error(request, f"Error al ejecutar el comando {exception}")

    return redirect("boveda_xml:lista_cfdi")