from decimal import Decimal, InvalidOperation

from defusedxml import ElementTree as ET


class ErrorDatosPDF(Exception):
    pass


def nombre_etiqueta(elemento):
    return elemento.tag.split('}')[-1]


def buscar_elemento(elemento, nombre):
    for hijo in elemento.iter():
        if nombre_etiqueta(hijo) == nombre:
            return hijo

    return None


def buscar_hijo_directo(elemento, nombre):
    if elemento is None:
        return None

    for hijo in elemento:
        if nombre_etiqueta(hijo) == nombre:
            return hijo

    return None


# def convertir_decimal(valor):
#     try:
#         return Decimal(str(valor or '0'))
#     except (InvalidOperation, TypeError, ValueError):
#         return Decimal('0')

def convertir_decimal(valor):
    if isinstance(valor, Decimal):
        return valor
    try:
        if valor is None or str(valor).strip().upper() in {'', 'N/A', 'NA', 'NONE'}:
            return Decimal('0')
        return Decimal(str(valor))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal('0')


# def extraer_detalles_pdf(archivo_xml):
#     try:
#         archivo_xml.open('rb')
#         archivo_xml.seek(0)
#         raiz = ET.parse(archivo_xml).getroot()

#     except (ET.ParseError, FileNotFoundError, OSError) as error:
#         raise ErrorDatosPDF(
#             f'No fue posible leer el XML: {error}'
#         )

#     finally:
#         try:
#             archivo_xml.close()
#         except Exception:
#             pass

#     # =========================================================
#     # CONCEPTOS
#     # =========================================================

#     conceptos_xml = buscar_hijo_directo(
#         raiz,
#         'Conceptos',
#     )

#     resultados = []

#     if conceptos_xml is not None:
#         for concepto in conceptos_xml:

#             if nombre_etiqueta(concepto) != 'Concepto':
#                 continue

#             impuestos_concepto = buscar_hijo_directo(
#                 concepto,
#                 'Impuestos',
#             )

#             traslados = buscar_hijo_directo(
#                 impuestos_concepto,
#                 'Traslados',
#             )

#             importe_impuesto = Decimal('0')
#             tasas = []

#             if traslados is not None:
#                 for traslado in traslados:

#                     if nombre_etiqueta(traslado) != 'Traslado':
#                         continue

#                     importe_impuesto += convertir_decimal(
#                         traslado.get('Importe')
#                     )

#                     tasa = traslado.get('TasaOCuota')

#                     if tasa:
#                         tasas.append(tasa)

#             resultados.append({
#                 'descripcion': (
#                     concepto.get('Descripcion') or ''
#                 ),
#                 'cantidad': (
#                     concepto.get('Cantidad') or '0'
#                 ),
#                 'precio': (
#                     concepto.get('ValorUnitario') or '0'
#                 ),
#                 'importe': (
#                     concepto.get('Importe') or '0'
#                 ),
#                 'unidad': (
#                     concepto.get('Unidad') or
#                     concepto.get('ClaveUnidad') or
#                     ''
#                 ),
#                 'clave': (
#                     concepto.get('ClaveProdServ') or ''
#                 ),
#                 'impuesto': str(importe_impuesto),
#                 'tasa_cuota': (
#                     ', '.join(tasas)
#                     if tasas
#                     else '0'
#                 ),
#             })

#     # =========================================================
#     # RETENCIONES GENERALES DEL COMPROBANTE
#     # =========================================================

#     impuestos_xml = buscar_hijo_directo(
#         raiz,
#         'Impuestos',
#     )

#     retenciones_xml = buscar_hijo_directo(
#         impuestos_xml,
#         'Retenciones',
#     )

#     iva_retenido = Decimal('0')
#     isr_retenido = Decimal('0')

#     if retenciones_xml is not None:
#         for retencion in retenciones_xml:

#             if nombre_etiqueta(retencion) != 'Retencion':
#                 continue

#             tipo_impuesto = retencion.get('Impuesto')

#             importe_retencion = convertir_decimal(
#                 retencion.get('Importe')
#             )

#             # 001 = ISR
#             if tipo_impuesto == '001':
#                 isr_retenido += importe_retencion

#             # 002 = IVA
#             elif tipo_impuesto == '002':
#                 iva_retenido += importe_retencion

#     # =========================================================
#     # TIMBRE FISCAL
#     # =========================================================

#     timbre = buscar_elemento(
#         raiz,
#         'TimbreFiscalDigital',
#     )

#     sello_cfd = ''
#     sello_sat = ''
#     certificado_sat = ''

#     if timbre is not None:
#         sello_cfd = timbre.get('SelloCFD') or ''
#         sello_sat = timbre.get('SelloSAT') or ''
#         certificado_sat = (
#             timbre.get('NoCertificadoSAT') or ''
#         )

#     # =========================================================
#     # RESULTADO
#     # =========================================================

#     return {
#         'folio': raiz.get('Folio') or 'N/A',

#         'resultados': resultados,

#         'iva_retenido': iva_retenido,
#         'isr_retenido': isr_retenido,

#         'sello_cfd': (
#             sello_cfd or
#             raiz.get('Sello') or
#             ''
#         ),
#         'sello_sat': sello_sat,
#         'no_certificado': (
#             raiz.get('NoCertificado') or ''
#         ),
#         'no_certificadoSAT': certificado_sat,
#         'cadena_original': '',
#     }

def extraer_detalles_pdf(archivo_xml):
    try:
        archivo_xml.open('rb')
        archivo_xml.seek(0)
        raiz = ET.parse(archivo_xml).getroot()
    except (ET.ParseError, FileNotFoundError, OSError, AttributeError) as error:
        raise ErrorDatosPDF(f'No fue posible leer el XML: {error}')
    finally:
        try:
            archivo_xml.close()
        except Exception:
            pass

    # ---------------- Emisor / Receptor ----------------
    emisor = buscar_hijo_directo(raiz, 'Emisor')
    receptor = buscar_hijo_directo(raiz, 'Receptor')

    # ---------------- Conceptos ----------------
    conceptos_xml = buscar_hijo_directo(raiz, 'Conceptos')
    resultados = []

    if conceptos_xml is not None:
        for concepto in conceptos_xml:
            if nombre_etiqueta(concepto) != 'Concepto':
                continue

            impuestos_concepto = buscar_hijo_directo(concepto, 'Impuestos')
            traslados = buscar_hijo_directo(impuestos_concepto, 'Traslados')

            importe_impuesto = Decimal('0')
            tasas = []
            es_exento = False

            if traslados is not None:
                for traslado in traslados:
                    if nombre_etiqueta(traslado) != 'Traslado':
                        continue
                    tipo_factor = (traslado.get('TipoFactor') or '').upper()
                    if tipo_factor == 'EXENTO':
                        es_exento = True
                        continue
                    importe_impuesto += convertir_decimal(traslado.get('Importe'))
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

    # ---------------- Impuestos generales / Retenciones ----------------
    impuestos_xml = buscar_hijo_directo(raiz, 'Impuestos')
    retenciones_xml = buscar_hijo_directo(impuestos_xml, 'Retenciones')

    iva_retenido = Decimal('0')
    isr_retenido = Decimal('0')

    if retenciones_xml is not None:
        for retencion in retenciones_xml:
            if nombre_etiqueta(retencion) != 'Retencion':
                continue
            tipo_impuesto = retencion.get('Impuesto')
            importe_retencion = convertir_decimal(retencion.get('Importe'))
            if tipo_impuesto == '001':      # ISR
                isr_retenido += importe_retencion
            elif tipo_impuesto == '002':    # IVA
                iva_retenido += importe_retencion

    # Totales de impuestos desde el comprobante (con fallback si no viene TotalImpuestosTrasladados)
    imp_trasladados_total = Decimal('0')
    imp_retenidos_total = Decimal('0')
    if impuestos_xml is not None:
        imp_trasladados_total = convertir_decimal(impuestos_xml.get('TotalImpuestosTrasladados'))
        imp_retenidos_total = convertir_decimal(impuestos_xml.get('TotalImpuestosRetenidos'))
        if imp_trasladados_total == 0 and imp_retenidos_total == 0:
            # fallback: sumar conceptos
            imp_trasladados_total = sum(
                (convertir_decimal(r['impuesto']) for r in resultados),
                Decimal('0')
            )

    # ---------------- Timbre ----------------
    timbre = buscar_elemento(raiz, 'TimbreFiscalDigital')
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
        'uuid': uuid,
        'version_cfdi': raiz.get('Version') or '',
        'tipo_comprobante': raiz.get('TipoDeComprobante') or '',
        'serie': raiz.get('Serie') or '',
        'folio': raiz.get('Folio') or 'N/A',
        'fecha_emision': raiz.get('Fecha') or '',
        'fecha_timbrado': fecha_timbrado,

        'rfc_emisor': (emisor.get('Rfc') or '') if emisor is not None else '',
        'nombre_emisor': (emisor.get('Nombre') or '') if emisor is not None else '',
        'regimen_fiscal_emisor': (emisor.get('RegimenFiscal') or '') if emisor is not None else '',

        'rfc_receptor': (receptor.get('Rfc') or '') if receptor is not None else '',
        'nombre_receptor': (receptor.get('Nombre') or '') if receptor is not None else '',
        'regimen_fiscal_receptor': (receptor.get('RegimenFiscalReceptor') or '') if receptor is not None else '',
        'domicilio_fiscal_receptor': (receptor.get('DomicilioFiscalReceptor') or '') if receptor is not None else '',
        'uso_cfdi': (receptor.get('UsoCFDI') or '') if receptor is not None else '',

        'subtotal': convertir_decimal(raiz.get('SubTotal')),
        'impuestos_trasladados': imp_trasladados_total,
        'impuestos_retenidos': imp_retenidos_total,
        'total': convertir_decimal(raiz.get('Total')),
        'moneda': raiz.get('Moneda') or '',
        'tipo_cambio': raiz.get('TipoCambio') or '',
        'forma_pago': raiz.get('FormaPago') or '',
        'metodo_pago': raiz.get('MetodoPago') or '',
        'lugar_expedicion': raiz.get('LugarExpedicion') or '',

        'resultados': resultados,

        'iva_retenido': iva_retenido,
        'isr_retenido': isr_retenido,

        'sello_cfd': sello_cfd or raiz.get('Sello') or '',
        'sello_sat': sello_sat,
        'no_certificado': raiz.get('NoCertificado') or '',
        'no_certificadoSAT': certificado_sat,
        'cadena_original': '',
    }

def _obtener_archivo_xml(factura):
    """Sirve tanto para CFDI (archivo_xml) como para Facturas (factura_xml)."""
    archivo = getattr(factura, 'archivo_xml', None)
    if not archivo:
        archivo = getattr(factura, 'factura_xml', None)
    if not archivo and hasattr(factura, 'cfdi_boveda_compra'):
        try:
            cfdi = factura.cfdi_boveda_compra
            if cfdi:
                archivo = cfdi.archivo_xml
        except Exception:
            pass
    if not archivo:
        raise ErrorDatosPDF('La factura no tiene un archivo XML asociado.')
    return archivo

def _val(obj, attr, fallback=''):
    val = getattr(obj, attr, None)
    if val not in (None, ''):
        return val
    return fallback

# # def preparar_datos_pdf(factura):
#     detalles = extraer_detalles_pdf(factura.archivo_xml)

#     data = {
#         # Datos almacenados
#         'uuid': factura.uuid,
#         'folio': detalles.get('folio', 'N/A'),
#         'rfc_emisor': factura.rfc_emisor,
#         'nombre_emisor': factura.nombre_emisor or '',
#         'regimen_fiscal_emisor': (
#             factura.regimen_fiscal_emisor or ''
#         ),
#         'rfc_receptor': factura.rfc_receptor,
#         'nombre_receptor': factura.nombre_receptor or '',
#         'regimen_fiscal_receptor': (
#             factura.regimen_fiscal_receptor or ''
#         ),
#         'codigo_postal': (
#             factura.domicilio_fiscal_receptor or ''
#         ),
#         'uso_cfdi': factura.uso_cfdi or '',
#         'total': factura.total or Decimal('0'),
#         'subtotal': factura.subtotal or Decimal('0'),
#         'impuestos': (
#             factura.impuestos_trasladados or Decimal('0')
#         ),
#         'impuestos_retenidos': (
#             factura.impuestos_retenidos or Decimal('0')
#         ),
#         'fecha': factura.fecha_emision,
#         'fecha_timbrado': factura.fecha_timbrado,
#         'moneda': factura.moneda or '',
#         'lugar_expedicion': factura.lugar_expedicion or '',
#         'forma_pago': factura.forma_pago or '',
#         'metodo_pago': factura.metodo_pago or '',
#         # Datos extraídos del XML
#         **detalles,
#     }

#     return data

def preparar_datos_pdf(factura):
    archivo_xml = _obtener_archivo_xml(factura)
    detalles = extraer_detalles_pdf(archivo_xml)

    data = {
        'uuid': _val(factura, 'uuid', detalles.get('uuid', '')),
        'folio': _val(factura, 'folio', detalles.get('folio', 'N/A')),
        'rfc_emisor': _val(factura, 'rfc_emisor', detalles.get('rfc_emisor', '')),
        'nombre_emisor': _val(factura, 'nombre_emisor', detalles.get('nombre_emisor', '')),
        'regimen_fiscal_emisor': _val(
            factura, 'regimen_fiscal_emisor', detalles.get('regimen_fiscal_emisor', '')
        ),
        'rfc_receptor': _val(factura, 'rfc_receptor', detalles.get('rfc_receptor', '')),
        'nombre_receptor': _val(factura, 'nombre_receptor', detalles.get('nombre_receptor', '')),
        'regimen_fiscal_receptor': _val(
            factura, 'regimen_fiscal_receptor', detalles.get('regimen_fiscal_receptor', '')
        ),
        'codigo_postal': _val(
            factura, 'domicilio_fiscal_receptor', detalles.get('domicilio_fiscal_receptor', '')
        ),
        'uso_cfdi': _val(factura, 'uso_cfdi', detalles.get('uso_cfdi', '')),
        'total': _val(factura, 'total', detalles.get('total', Decimal('0'))),
        'subtotal': _val(factura, 'subtotal', detalles.get('subtotal', Decimal('0'))),
        'impuestos': _val(
            factura, 'impuestos_trasladados', detalles.get('impuestos_trasladados', Decimal('0'))
        ),
        'impuestos_retenidos': _val(
            factura, 'impuestos_retenidos', detalles.get('impuestos_retenidos', Decimal('0'))
        ),
        'fecha': _val(factura, 'fecha_emision', detalles.get('fecha_emision', '')),
        'fecha_timbrado': _val(factura, 'fecha_timbrado', detalles.get('fecha_timbrado', '')),
        'moneda': _val(factura, 'moneda', detalles.get('moneda', '')),
        'lugar_expedicion': _val(factura, 'lugar_expedicion', detalles.get('lugar_expedicion', '')),
        'forma_pago': _val(factura, 'forma_pago', detalles.get('forma_pago', '')),
        'metodo_pago': _val(factura, 'metodo_pago', detalles.get('metodo_pago', '')),
        'tipo_comprobante': _val(factura, 'tipo_comprobante', detalles.get('tipo_comprobante', '')),

        'resultados': detalles.get('resultados', []),
        'iva_retenido': detalles.get('iva_retenido', Decimal('0')),
        'isr_retenido': detalles.get('isr_retenido', Decimal('0')),
        'sello_cfd': detalles.get('sello_cfd', ''),
        'sello_sat': detalles.get('sello_sat', ''),
        'no_certificado': detalles.get('no_certificado', ''),
        'no_certificadoSAT': detalles.get('no_certificadoSAT', ''),
        'cadena_original': detalles.get('cadena_original', ''),
    }
    return data


# Esta funcion simplemente la ocupo para evitar usar el generador de ingresos y egresos
def _es_cfdi_pago(raiz):
    return (raiz.get('TipoDeComprobante') or '') == 'P'

# Aqui solamente saco el impuesto correspondiente al pago en lugar de escrobir el mismo codigo 5 veces
def _extraer_traslados_retenciones(nodo_padre, tag_traslados, tag_retenciones,
                                   sufijo):

    traslados = []
    retenciones = []

    if nodo_padre is None:
        return {'traslados': traslados, 'retenciones': retenciones}

    traslados_xml = buscar_hijo_directo(nodo_padre, tag_traslados)
    if traslados_xml is not None:
        for t in traslados_xml:
            if not nombre_etiqueta(t).startswith('Traslado'):
                continue
            traslados.append({
                'base': t.get(f'Base{sufijo}') or '0',
                'impuesto': t.get(f'Impuesto{sufijo}') or '',
                'tipo_factor': t.get(f'TipoFactor{sufijo}') or '',
                'tasa_cuota': t.get(f'TasaOCuota{sufijo}') or '0',
                'importe': t.get(f'Importe{sufijo}') or '0',
            })

    retenciones_xml = buscar_hijo_directo(nodo_padre, tag_retenciones)
    if retenciones_xml is not None:
        for r in retenciones_xml:
            if not nombre_etiqueta(r).startswith('Retencion'):
                continue
            retenciones.append({
                'base': r.get(f'Base{sufijo}') or '0',
                'impuesto': r.get(f'Impuesto{sufijo}') or '',
                'tipo_factor': r.get(f'TipoFactor{sufijo}') or '',
                'tasa_cuota': r.get(f'TasaOCuota{sufijo}') or '0',
                'importe': r.get(f'Importe{sufijo}') or '0',
            })

    return {'traslados': traslados, 'retenciones': retenciones}


# Aqui lo que hago es encontrar la factura apartir de DoctoRelacionado
def _extraer_docto_relacionado(docto):
    impuestos_dr_xml = buscar_hijo_directo(docto, 'ImpuestosDR')

    impuestos_dr = _extraer_traslados_retenciones(
        impuestos_dr_xml,
        'TrasladosDR',
        'RetencionesDR',
        'DR',
    )

    return {
        'id_documento': docto.get('IdDocumento') or '',
        'serie': docto.get('Serie') or '',
        'folio': docto.get('Folio') or '',
        'moneda': docto.get('MonedaDR') or '',
        'equivalencia': docto.get('EquivalenciaDR') or '1',
        'num_parcialidad': docto.get('NumParcialidad') or '0',
        'objeto_imp': docto.get('ObjetoImpDR') or '',
        'imp_saldo_ant': convertir_decimal(docto.get('ImpSaldoAnt')),
        'imp_pagado': convertir_decimal(docto.get('ImpPagado')),
        'imp_saldo_insoluto': convertir_decimal(docto.get('ImpSaldoInsoluto')),
        'impuestos_dr': impuestos_dr,
    }

# Como el nomnre lo dice solo saco la infou de el pago 
def _extraer_pago(pago):
    """Extrae un nodo pago20:Pago completo con sus DoctoRelacionado."""
    documentos = []
    for hijo in pago:
        if nombre_etiqueta(hijo) != 'DoctoRelacionado':
            continue
        documentos.append(_extraer_docto_relacionado(hijo))

    impuestos_p_xml = buscar_hijo_directo(pago, 'ImpuestosP')

    impuestos_p = _extraer_traslados_retenciones(
        impuestos_p_xml,
        'TrasladosP',
        'RetencionesP',
        'P',
    )

    return {
        'fecha_pago': pago.get('FechaPago') or '',
        'forma_pago': pago.get('FormaDePagoP') or '',
        'moneda': pago.get('MonedaP') or '',
        'monto': convertir_decimal(pago.get('Monto')),
        'tipo_cambio': pago.get('TipoCambioP') or '1',
        'documentos': documentos,
        'impuestos_p': impuestos_p,
    }

# Y aqui la sumatoria de lo anterior
def _extraer_totales_pago(pagos_xml):
    totales_xml = buscar_hijo_directo(pagos_xml, 'Totales')

    if totales_xml is None:
        return {}

    return {
        clave: valor
        for clave, valor in totales_xml.attrib.items()
    }

# Aqui con la ayuda de los helpers de arriba construimos un diccionario de datos de un PAGO ojo aca porque pues evidentemete
# esto solo funciona si es un pago
def extraer_datos_pago(archivo_xml):
    try:
        archivo_xml.open('rb')
        archivo_xml.seek(0)
        raiz = ET.parse(archivo_xml).getroot()

    except (ET.ParseError, FileNotFoundError, OSError) as error:
        raise ErrorDatosPDF(
            f'No fue posible leer el XML: {error}'
        )

    finally:
        try:
            archivo_xml.close()
        except Exception:
            pass

    if not _es_cfdi_pago(raiz):
        raise ErrorDatosPDF(
            'El XML no es un CFDI de Pago '
            f"(TipoDeComprobante='{raiz.get('TipoDeComprobante') or ''}')."
        )


    emisor = buscar_hijo_directo(raiz, 'Emisor')
    receptor = buscar_hijo_directo(raiz, 'Receptor')

    datos_emisor = {
        'rfc': (emisor.get('Rfc') or '') if emisor is not None else '',
        'nombre': (emisor.get('Nombre') or '') if emisor is not None else '',
        'regimen_fiscal': (
            emisor.get('RegimenFiscal') or ''
        ) if emisor is not None else '',
    }

    datos_receptor = {
        'rfc': (receptor.get('Rfc') or '') if receptor is not None else '',
        'nombre': (receptor.get('Nombre') or '') if receptor is not None else '',
        'regimen_fiscal': (
            receptor.get('RegimenFiscalReceptor') or ''
        ) if receptor is not None else '',
        'domicilio_fiscal': (
            receptor.get('DomicilioFiscalReceptor') or ''
        ) if receptor is not None else '',
        'uso_cfdi': (
            receptor.get('UsoCFDI') or ''
        ) if receptor is not None else '',
    }

    pagos_xml = buscar_elemento(raiz, 'Pagos')

    totales_pago = {}
    pagos = []

    if pagos_xml is not None:
        totales_pago = _extraer_totales_pago(pagos_xml)

        for pago_xml in pagos_xml:
            if nombre_etiqueta(pago_xml) != 'Pago':
                continue
            pagos.append(_extraer_pago(pago_xml))


    timbre = buscar_elemento(raiz, 'TimbreFiscalDigital')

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
        'uuid': uuid,
        'fecha': raiz.get('Fecha') or '',
        'fecha_timbrado': fecha_timbrado,
        'serie': raiz.get('Serie') or '',
        'folio': raiz.get('Folio') or '',
        'moneda': raiz.get('Moneda') or '',
        'lugar_expedicion': raiz.get('LugarExpedicion') or '',
        'exportacion': raiz.get('Exportacion') or '',

        'emisor': datos_emisor,
        'receptor': datos_receptor,

        'totales_pago': totales_pago,
        'pagos': pagos,

        'sello_cfd': sello_cfd or (raiz.get('Sello') or ''),
        'sello_sat': sello_sat,
        'no_certificado': raiz.get('NoCertificado') or '',
        'no_certificadoSAT': certificado_sat,
        'cadena_original': '',
    }

# y ya de aqui lo mandamos a la vista (la informacion que se saco en el anterior ) pero ya bonita y formateada
def preparar_datos_pdf_pago(factura):
    detalles = extraer_datos_pago(factura.archivo_xml)

    pagos = detalles.get('pagos') or []
    primer_pago = pagos[0] if pagos else None

    documentos = (primer_pago or {}).get('documentos') or []
    primer_docto = documentos[0] if documentos else None

    totales = detalles.get('totales_pago') or {}

    resumen_pago = {}
    if primer_pago is not None:
        resumen_pago = {
            'fecha_pago': primer_pago.get('fecha_pago') or '',
            'forma_pago': primer_pago.get('forma_pago') or '',
            'moneda': primer_pago.get('moneda') or '',
            'monto': primer_pago.get('monto'),
            'tipo_cambio': primer_pago.get('tipo_cambio') or '1',
        }

    resumen_docto = {}
    if primer_docto is not None:
        resumen_docto = {
            'uuid_documento': primer_docto.get('id_documento') or '',
            'serie': primer_docto.get('serie') or '',
            'folio': primer_docto.get('folio') or '',
            'moneda': primer_docto.get('moneda') or '',
            'num_parcialidad': primer_docto.get('num_parcialidad') or '0',
            'imp_saldo_ant': primer_docto.get('imp_saldo_ant'),
            'imp_pagado': primer_docto.get('imp_pagado'),
            'imp_saldo_insoluto': primer_docto.get('imp_saldo_insoluto'),
        }

    data = {

        'uuid': factura.uuid,
        'folio': detalles.get('folio', 'N/A'),
        'rfc_emisor': factura.rfc_emisor,
        'nombre_emisor': factura.nombre_emisor or '',
        'regimen_fiscal_emisor': (
            factura.regimen_fiscal_emisor or ''
        ),
        'rfc_receptor': factura.rfc_receptor,
        'nombre_receptor': factura.nombre_receptor or '',
        'regimen_fiscal_receptor': (
            factura.regimen_fiscal_receptor or ''
        ),
        'codigo_postal': (
            factura.domicilio_fiscal_receptor or ''
        ),
        'uso_cfdi': factura.uso_cfdi or '',
        'fecha': factura.fecha_emision,
        'fecha_timbrado': factura.fecha_timbrado,
        'moneda': factura.moneda or '',
        'lugar_expedicion': factura.lugar_expedicion or '',

  
        'subtotal': Decimal('0'),
        'total': Decimal('0'),


        'tipo_comprobante': 'P',

        'monto_total_pagos': convertir_decimal(
            totales.get('MontoTotalPagos')
        ),
        'totales_pago': totales,  

        'pagos': pagos,            
        'pago': resumen_pago,     
        'documento': resumen_docto,  
        'sello_cfd': detalles.get('sello_cfd', ''),
        'sello_sat': detalles.get('sello_sat', ''),
        'no_certificado': detalles.get('no_certificado', ''),
        'no_certificadoSAT': detalles.get('no_certificadoSAT', ''),
        'cadena_original': '',

        'detalles_xml': detalles,
    }

    return data



