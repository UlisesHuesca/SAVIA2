from django.db import models, transaction
from django.db.models import Sum
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, MinValueValidator
from django import template

from compras.models import Compra, Moneda, Banco
from user.models import Profile, Distrito, Banco, Empresa
from gastos.models import Solicitud_Gasto
from viaticos.models import Solicitud_Viatico



#from djmoney.models.fields import MoneyField
from simple_history.models import HistoricalRecords

import xml.etree.ElementTree as ET
from .liquidacion import distribuir_excedente, importe_bancario_en_moneda_oc
from .utils import encontrar_variables, extraer_texto_pdf_prop, extraer_texto_de_pdf
import os
from decimal import Decimal, InvalidOperation
from datetime import datetime

# Create your models here.



class Cuenta(models.Model):
    cuenta = models.CharField(max_length=16, null=True)
    clabe = models.CharField(max_length=22, null=True)
    distrito = models.ForeignKey(Distrito, on_delete = models.CASCADE, null=True)
    encargado = models.ForeignKey(Profile, on_delete = models.CASCADE, null=True, related_name='cuentas_encargado')
    banco = models.ForeignKey(Banco, on_delete = models.CASCADE, null=True)
    monto_inicial = models.DecimalField(max_digits=14,decimal_places=2, null=True, blank=True)
    saldo = models.DecimalField(max_digits=14,decimal_places=2, null=True, blank=True)
    moneda = models.ForeignKey(Moneda, on_delete=models.CASCADE, null=True, blank=True)
    status = models.BooleanField(default=True)
    descripcion = models.CharField(max_length=250, null=True, blank=True)
    empresa = models.ForeignKey(Empresa, on_delete= models.CASCADE, null=True)
    visor = models.ForeignKey(Profile, on_delete = models.CASCADE, null=True, related_name='cuentas_visor')
    visores = models.ManyToManyField(Profile, blank=True, related_name='cuentas_como_visor',)


    def __str__(self):
        return f'{self.id} - {self.cuenta} -{self.moneda}'
    
class Tipo_Pago(models.Model):
    nombre = models.CharField(max_length=20, null=True)

    def __str__(self):
        return f'{self.nombre}'

class Pago(models.Model):
    tesorero = models.ForeignKey(Profile, on_delete = models.CASCADE, null=True, related_name='Pago')
    folio = models.PositiveIntegerField(null=True)
    tipo = models.ForeignKey(Tipo_Pago, on_delete = models.CASCADE, null=True)
    oc = models.ForeignKey(Compra, on_delete = models.CASCADE, null=True, blank=True, related_name = 'pagos')
    gasto = models.ForeignKey(Solicitud_Gasto, on_delete = models.CASCADE, null=True, blank=True, related_name= 'pagosg')
    viatico = models.ForeignKey(Solicitud_Viatico, on_delete = models.CASCADE, null=True, blank=True, related_name = 'pagosv')
    cuenta = models.ForeignKey (Cuenta, on_delete = models.CASCADE, null=True)
    monto = models.DecimalField(max_digits=14,decimal_places=4, null=True, default=0)
    distrito = models.ForeignKey(Distrito, on_delete = models.CASCADE, null=True, blank=True)
    comentario = models.CharField(max_length=100, null=True, blank=True)
    pagado_date = models.DateTimeField(null=True, blank=True)
    pagado_real = models.DateField(null=True, blank=True)
    pagado_hora = models.TimeField(null=True, blank=True)
    hecho = models.BooleanField(null=True)
    tipo_de_cambio = models.DecimalField(max_digits=14,decimal_places=4, null=True, blank=True)
    comprobante_pago = models.FileField(null=True, upload_to='comprobante',validators=[FileExtensionValidator(['pdf'])])
    saldo = models.DecimalField(max_digits=14,decimal_places=4, null=True, default=0)
    indice = models.IntegerField(null=True, blank=True)  # Nuevo campo para el índice
    control_documentos = models.BooleanField(default=False)
    fecha_control_documentos = models.DateTimeField(null=True, blank=True)
    exhibit = models.ForeignKey('finanzas.Exhibit', on_delete=models.SET_NULL, null=True, blank=True, related_name='pagos')
    empresa_beneficiario = models.CharField(max_length=100, null=True, blank=True)
    eliminado = models.BooleanField(default=False)
    spei_devuelto = models.BooleanField(default=False)
    fecha_spei_devuelto = models.DateTimeField(null=True, blank=True)

    @property
    def get_facturas(self):
        facturas = self.facturas_set.all()
        return facturas

    @property
    def detalles_comprobante(self):
        # Extraer variables del PDF
        datos = encontrar_variables(extraer_texto_pdf_prop(self.comprobante_pago))

        # Ajustar titular_cuenta_2 según el tipo de pago
        if self.tipo is not None and self.tipo.nombre == "ABONO":
            try:
                # Obtener el pago anterior
                pago_proveniente = Pago.objects.get(id=self.id - 1)
                if pago_proveniente.tipo is not None and pago_proveniente.tipo.nombre == "TRANSFERENCIA":
                    datos['titular_cuenta_2'] = pago_proveniente.detalles_comprobante.get('titular_cuenta_2', 'No disponible')
                else:
                    # Evitar recursión infinita
                    datos['titular_cuenta_2'] = datos.get('titular_cuenta_2', 'No disponible')
            except Pago.DoesNotExist:
                datos['titular_cuenta_2'] = 'No disponible'

        return datos
    #def __str__(self):
     #   return f'{self.id} - {self.oc} - {self.cuenta}'

class Facturas(models.Model):
    oc = models.ForeignKey(Compra, on_delete = models.CASCADE, null=True, related_name='facturas')
    subido_por = models.ForeignKey(Profile, on_delete = models.CASCADE, null=True, related_name='uploaded_by')
    fecha_subido = models.DateField(null=True, blank=True)
    hora_subido = models.TimeField(null=True, blank=True)
    comentario = models.CharField(max_length=100, null=True, blank=True)
    hecho = models.BooleanField(default=False)
    factura_pdf = models.FileField(blank=True, null=True, upload_to='facturas',validators=[FileExtensionValidator(['pdf'])])
    factura_xml = models.FileField(blank=True, null=True, upload_to='xml', validators=[FileExtensionValidator(['xml'])])
    uuid = models.CharField(max_length=36, blank=True, null=True, unique = True, db_index=True) #unique = True
    fecha_timbrado = models.DateTimeField(null=True,blank=True)
    autorizada = models.BooleanField(null=True, default=None)
    autorizada_por = models.ForeignKey(Profile, on_delete = models.CASCADE, null=True, related_name='autorizado_factura_compra')
    autorizada_el = models.DateTimeField(null=True)
    estado_sat = models.CharField(max_length=50, null=True, blank=True)
    fecha_validacion_sat = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f'id:{self.id} oc:{self.oc}'
    
    @property   
    def emisor(self):
        if not self.factura_xml:
            print(f"Error: {self.id} no tiene un archivo asociado.")
            return None
        
        try:
            print(self.id)
            tree = ET.parse(self.factura_xml.path)
            root = tree.getroot()  # Si tiene éxito, obtener la raíz
        except (ET.ParseError, FileNotFoundError) as e:
            print(f"Error al parsear el archivo XML:{self.id}: {e}")
            return None  # Salir de la función si ocurre un error
        # Manejo adicional del error
        #tree = ET.parse(self.archivo_xml.path)
        root = tree.getroot()
        version = root.tag
        print(version)
        ns = {}
        prefix = ''  # Asegúrate de definir prefix inicialmente
        if 'http://www.sat.gob.mx/cfd/3' in version:
            ns = {
                'cfdi': 'http://www.sat.gob.mx/cfd/3',
                'tfd': 'http://www.sat.gob.mx/TimbreFiscalDigital',
                'if': 'https://www.interfactura.com/Schemas/Documentos',
                }
            prefix = 'cfdi'
        elif 'http://www.sat.gob.mx/EstadoDeCuentaCombustible12' in version:
            ns = {
                'cfdi': 'http://www.sat.gob.mx/cfd/4', 
                'ecc12': 'http://www.sat.gob.mx/EstadoDeCuentaCombustible12', 
                'tfd': 'http://www.sat.gob.mx/TimbreFiscalDigital'
                }
            prefix = 'ecc12'  
        elif 'http://www.sat.gob.mx/cfd/4' in version:
            ns = {
                'cfdi': 'http://www.sat.gob.mx/cfd/4', 
                'tfd': 'http://www.sat.gob.mx/TimbreFiscalDigital', 
                'if': 'https://www.interfactura.com/Schemas/Documentos',
                }
            prefix = 'cfdi'
        #elif 'GCG_EInvoiceCFDIReport_MX.Report' in version:
            # Esquema GCG_EInvoiceCFDIReport_MX.Report
        #    ns = {}  # No necesita un espacio de nombres específico
        #    prefix = 'gcg'  # Prefijo ficticio para manejar este caso
        else:
            print(f"Versión del documento XML no reconocida: {self.id}")
            return None

        #print(prefix)
        emisor = root.find(f'cfdi:Emisor', ns)
        receptor = root.find(f'cfdi:Receptor', ns)
        conceptos = root.find(f'{prefix}:Conceptos', ns)
        impuestos = root.find(f'{prefix}:Impuestos', ns)
        complemento = root.find(f'cfdi:Complemento', ns)
        addenda = root.find(f'{prefix}:Addenda', ns)
         # Extraer la cadena original
        cadena_original = None
        if addenda is not None:
            factura_interfactura = addenda.find('if:FacturaInterfactura', ns)
            if factura_interfactura is not None:
                encabezado = factura_interfactura.find('if:Encabezado', ns)
                if encabezado is not None:
                    cadena_original = encabezado.get('cadenaOriginal', 'Cadena original no disponible')
        
        impuestos_total = 0.0
        iva_retenido = 0.0
        isr_retenido = 0.0
        resultados = []
        if prefix == 'cfdi':
            conceptos = root.find(f'{prefix}:Conceptos', ns)
            for concepto in conceptos.findall(f'{prefix}:Concepto', ns):
                descripcion = concepto.get('Descripcion')
                cantidad = concepto.get('Cantidad')
                precio = concepto.get('ValorUnitario')
                importe = concepto.get('Importe')
                unidad = concepto.get('Unidad') or concepto.get('ClaveUnidad')
                clave = concepto.get('ClaveProdServ')
                impuesto = concepto.find(f'{prefix}:Impuestos/{prefix}:Traslados/{prefix}:Traslado', ns)
                impuesto_valor = impuesto.get('Importe') if impuesto is not None else 'N/A'
                tipo_factor = impuesto.get('TipoFactor') if impuesto is not None else 'N/A'
                tasa_cuota = impuesto.get('TasaOCuota') if impuesto is not None else 'N/A'
                resultados.append({
                    'descripcion': descripcion,
                    'cantidad': cantidad,
                    'precio': precio,
                    'clave': clave,
                    'importe': importe,
                    'unidad': unidad,
                    'impuesto': impuesto_valor,
                    'tipo_factor': tipo_factor,
                    'tasa_cuota': tasa_cuota,
                })
            total = root.get('Total')
            subtotal = root.get('SubTotal')
            impuestos_total = impuestos.get('TotalImpuestosTrasladados') if impuestos is not None else None
            # Procesar retenciones
            retenciones = impuestos.find(f'{prefix}:Retenciones', ns) if impuestos is not None else None
            if retenciones is not None:
                for retencion in retenciones.findall(f'{prefix}:Retencion', ns):
                    impuesto_tipo = retencion.get('Impuesto')
                    retencion_valor = retencion.get('Importe', '0')
                    if impuesto_tipo == '002':
                        iva_retenido = float(retencion_valor)
                    elif impuesto_tipo == '001':
                        isr_retenido = float(retencion_valor)
                
        elif prefix == 'ecc12':
            estado_cuenta = complemento.find('ecc12:EstadoDeCuentaCombustible', ns)
            conceptos = estado_cuenta.find('ecc12:Conceptos', ns)
            for concepto in conceptos.findall(f'{prefix}:ConceptoEstadoDeCuentaCombustible', ns):
                descripcion = concepto.get('NombreCombustible')
                cantidad = concepto.get('Cantidad')
                precio = concepto.get('ValorUnitario')
                importe = concepto.get('Importe')
                unidad = concepto.get('TipoCombustible')
                clave = concepto.get('Identificador')
                impuesto = concepto.find(f'{prefix}:Traslados/{prefix}:Traslado', ns)
                impuesto_valor = impuesto.get('Importe') if impuesto is not None else 'N/A'
                tipo_factor = impuesto.get('Impuesto') if impuesto is not None else 'N/A'
                tasa_cuota = impuesto.get('TasaOCuota') if impuesto is not None else 'N/A'
                resultados.append({
                    'descripcion': descripcion,
                    'cantidad': cantidad,
                    'precio': precio,
                    'clave': clave,
                    'importe': importe,
                    'unidad': unidad,
                    'impuesto': impuesto_valor,
                    'tipo_factor': tipo_factor,
                    'tasa_cuota': tasa_cuota,
                })
                if impuesto_valor != 'N/A':
                    impuestos_total += float(impuesto_valor)
           
            total = estado_cuenta.get('Total')
            subtotal = estado_cuenta.get('SubTotal')
           
        #elif prefix == 'gcg':
            # Extraer UUID del nodo Tablix5, en el atributo Textbox61
        #    uuid = root.find(".//Tablix5").attrib.get("Textbox61", "UUID no encontrado")
        #    total = root.find(".//Report").attrib.get("Textbox52", "Total no encontrado")
        #    for detalle in root.findall(".//Details5"):
        #        descripcion = detalle.attrib.get("Textbox133", "Descripción no encontrada")
        #        monto = detalle.attrib.get("Textbox79", "Monto no encontrado")
        #        impuestos.append({'descripcion': descripcion, 'monto': monto})

        rfc_emisor = emisor.get('Rfc')
        nombre_emisor = emisor.get('Nombre')
        regimen_fiscal_emisor = emisor.get('RegimenFiscal')
        moneda = root.get('Moneda')
        
        
        rfc_receptor = receptor.get('Rfc')
        nombre_receptor = receptor.get('Nombre')
        regimen_fiscal_receptor = receptor.get('RegimenFiscalReceptor')
        domicilio_fiscal_receptor = receptor.get('DomicilioFiscalReceptor')
        uso_cfdi = receptor.get('UsoCFDI')
        
       
        
        # Extraer la cadena original
        #cadena_original = encabezado.get('cadenaOriginal', 'Cadena original no disponible') or None

        # Datos adicionales del complemento
        uuid, sello_cfd, sello_sat, fecha_timbrado, no_certificadoSAT = '', '', '', '',''
        if complemento is not None:
            timbre_fiscal = complemento.find('tfd:TimbreFiscalDigital', ns)
            #print(timbre_fiscal)
            if timbre_fiscal is not None:
                uuid = timbre_fiscal.get('UUID')
                sello_cfd = timbre_fiscal.get('SelloCFD')
                sello_sat = timbre_fiscal.get('SelloSAT')
                fecha_timbrado = timbre_fiscal.get('FechaTimbrado')
                no_certificadoSAT = timbre_fiscal.get('NoCertificadoSAT')

        fecha = root.get('Fecha')
        lugar_expedicion = root.get('LugarExpedicion')
        folio = root.get('Folio')
        no_certificado = root.get('NoCertificado')
        

        # Campos adicionales opcionales con valores predeterminados
        forma_pago = root.get('FormaPago', 'Por definir')
        metodo_pago = root.get('MetodoPago', 'Por definir')

        return {
            'no_certificadoSAT':no_certificadoSAT,
            'cadena_original': cadena_original,
            'uso_cfdi': uso_cfdi,
            'rfc_emisor': rfc_emisor,
            'nombre_emisor': nombre_emisor,
            'regimen_fiscal_emisor': regimen_fiscal_emisor,
            'rfc_receptor': rfc_receptor,
            'nombre_receptor': nombre_receptor,
            'regimen_fiscal_receptor':regimen_fiscal_receptor,
            'codigo_postal':domicilio_fiscal_receptor,
            'total': total,
            'subtotal': subtotal,
            'impuestos': impuestos_total,
            'iva_retenido': iva_retenido,
            'isr_retenido': isr_retenido,
            'fecha': fecha,
            'moneda': moneda,
            'lugar_expedicion': lugar_expedicion,
            'folio': folio,
            'no_certificado': no_certificado,
            'uuid': uuid,
            'sello_cfd': sello_cfd,
            'sello_sat': sello_sat,
            'fecha_timbrado': fecha_timbrado,
            'resultados': resultados,
            'forma_pago': forma_pago,
            'metodo_pago': metodo_pago
        }

class Comprobante_saldo_favor(models.Model):
    oc = models.ForeignKey(Compra, on_delete = models.CASCADE, null=True)
    subido_por = models.ForeignKey(Profile, on_delete = models.CASCADE, null=True)
    fecha_subido = models.DateField(null=True, blank=True)
    hora_subido = models.TimeField(null=True, blank=True)
    comentario = models.CharField(max_length=100, null=True, blank=True)
    hecho = models.BooleanField(default=False)
    comprobante_pdf = models.FileField(blank=True, null=True, upload_to='saldo_pdf',validators=[FileExtensionValidator(['pdf'])])
    comprobante_xml = models.FileField(blank=True, null=True, upload_to='saldo_xml', validators=[FileExtensionValidator(['xml'])])

    def __str__(self):
        return f'id:{self.id} oc:{self.oc}'
    
class Saldo_Cuenta(models.Model):
    cuenta = models.ForeignKey (Cuenta, on_delete = models.CASCADE, null=True)
    updated = models.DateField(null=True, blank=True)
    fecha_inicial = models.DateField(null=True)
    updated_by = models.ForeignKey(Profile, on_delete = models.CASCADE, null=True)
    monto_inicial = models.DecimalField(max_digits=14,decimal_places=4, null=True, default=0)
    comentario = models.CharField(max_length=100, null=True, blank=True)
    hecho = models.BooleanField(default=False)
    history = HistoricalRecords(history_change_reason_field=models.TextField(null=True))

    def __str__(self):
        return f'id:{self.cuenta}'
    

class Complemento_Pago(models.Model):
    #factura = models.ForeignKey(Facturas, on_delete = models.CASCADE, null=True, related_name='complemento')
    facturas = models.ManyToManyField(Facturas, related_name='complementos', blank=True)
    subido_por = models.ForeignKey(Profile, on_delete = models.CASCADE, null=True, related_name='complemento_subido_por')
    fecha_subido = models.DateField(null=True, blank=True)
    hora_subido = models.TimeField(null=True, blank=True)
    comentario = models.CharField(max_length=100, null=True, blank=True)
    hecho = models.BooleanField(default=False)
    complemento_pdf = models.FileField(blank=True, null=True, upload_to='complementos_pdf',validators=[FileExtensionValidator(['pdf'])])
    complemento_xml = models.FileField(blank=True, null=True, upload_to='complementos_xml', validators=[FileExtensionValidator(['xml'])])
    uuid = models.CharField(max_length=36, blank=True, null=True, unique = True, db_index=True) #unique = True
    fecha_timbrado = models.DateTimeField(null=True,blank=True)
    validado = models.BooleanField(null=True, default=None)
    validado_por = models.ForeignKey(Profile, on_delete = models.CASCADE, null=True, related_name='validado_complemento')
    validado_fecha = models.DateTimeField(null=True)

    
    @property
    def emisor(self):
        if not self.complemento_xml:
            print(f"Error: {self.id} no tiene un archivo asociado.")
            return None

        try:
            print(self.id)
            tree = ET.parse(self.complemento_xml.path)
            root = tree.getroot()
        except (ET.ParseError, FileNotFoundError) as e:
            print(f"Error al parsear el archivo XML: {self.id}: {e}")
            return None

        # Definir los espacios de nombres según la versión
        ns = {
            'cfdi': 'http://www.sat.gob.mx/cfd/4',
            'tfd': 'http://www.sat.gob.mx/TimbreFiscalDigital',
            'pago20': 'http://www.sat.gob.mx/Pagos20'
        }

        # Extraer información del emisor y receptor
        emisor = root.find('cfdi:Emisor', ns)
        receptor = root.find('cfdi:Receptor', ns)

        if emisor is None or receptor is None:
            print(f"Error: No se encontraron los nodos Emisor/Receptor en {self.id}")
            return None

        rfc_emisor = emisor.get('Rfc')
        nombre_emisor = emisor.get('Nombre')
        regimen_fiscal_emisor = emisor.get('RegimenFiscal')

        rfc_receptor = receptor.get('Rfc')
        nombre_receptor = receptor.get('Nombre')
        regimen_fiscal_receptor = receptor.get('RegimenFiscalReceptor')
        domicilio_fiscal_receptor = receptor.get('DomicilioFiscalReceptor')
        uso_cfdi = receptor.get('UsoCFDI')

        # Extraer información general
        total = root.get('Total')
        subtotal = root.get('SubTotal')
        moneda = root.get('Moneda')
        fecha = root.get('Fecha')
        lugar_expedicion = root.get('LugarExpedicion')
        folio = root.get('Folio')
        no_certificado = root.get('NoCertificado')
        forma_pago = root.get('FormaPago', 'Por definir')
        metodo_pago = root.get('MetodoPago', 'Por definir')

        # Extraer UUID y otros datos del Timbre Fiscal
        complemento = root.find('cfdi:Complemento', ns)
        uuid, sello_cfd, sello_sat, fecha_timbrado, no_certificadoSAT = '', '', '', '', ''
        fecha_pago = []
        monto_total_pagos = Decimal('0.00')
        imp_saldo_ant = Decimal('0.00')
        imp_pagado = Decimal('0.00')
        # Extraer información del complemento de pagos

        fechas_pago = []
        doctos_ids = []

        monto_total_pagos = Decimal('0.00')
        imp_saldo_ant = Decimal('0.00')
        imp_pagado = Decimal('0.00')

        if complemento is not None:
            pagos = complemento.find('pago20:Pagos', ns)

            if pagos is not None:
                # Puede existir más de un nodo Pago
                for pago in pagos.findall('pago20:Pago', ns):

                    # Obtener y formatear FechaPago
                    fecha_pago_xml = pago.get('FechaPago')

                    if fecha_pago_xml:
                        try:
                            fecha_formateada = datetime.fromisoformat(
                                fecha_pago_xml.replace('Z', '+00:00')
                            ).strftime('%d/%m/%Y')

                            if fecha_formateada not in fechas_pago:
                                fechas_pago.append(fecha_formateada)

                        except (TypeError, ValueError):
                            fechas_pago.append(fecha_pago_xml)

                    # Sumar Monto de cada nodo Pago
                    try:
                        monto_total_pagos += Decimal(
                            pago.get('Monto', '0') or '0'
                        )
                    except InvalidOperation:
                        pass

                    # Datos de las facturas relacionadas
                    doctos_relacionados = pago.findall(
                        'pago20:DoctoRelacionado',
                        ns
                    )

                    for docto in doctos_relacionados:
                        docto_id = docto.get('IdDocumento')

                        if docto_id and docto_id not in doctos_ids:
                            doctos_ids.append(docto_id)

                        try:
                            imp_saldo_ant += Decimal(
                                docto.get('ImpSaldoAnt', '0') or '0'
                            )
                        except InvalidOperation:
                            pass

                        try:
                            imp_pagado += Decimal(
                                docto.get('ImpPagado', '0') or '0'
                            )
                        except InvalidOperation:
                            pass

        fecha_pago = (
            ', '.join(fechas_pago)
            if fechas_pago
            else 'No disponible'
        )

        docto_relacionado_id = (
            ', '.join(doctos_ids)
            if doctos_ids
            else 'No disponible'
        )
        # Extraer conceptos
        conceptos = root.findall('cfdi:Conceptos/cfdi:Concepto', ns)
        resultados = []
        for concepto in conceptos:
            resultados.append({
                'descripcion': concepto.get('Descripcion'),
                'cantidad': concepto.get('Cantidad'),
                'precio': concepto.get('ValorUnitario'),
                'clave': concepto.get('ClaveProdServ'),
                'importe': concepto.get('Importe'),
                'unidad': concepto.get('ClaveUnidad'),
                'impuesto': concepto.find('cfdi:Impuestos/cfdi:Traslados/cfdi:Traslado', ns).get('Importe', 'N/A') if concepto.find('cfdi:Impuestos/cfdi:Traslados/cfdi:Traslado', ns) else 'N/A',
                'tipo_factor': concepto.find('cfdi:Impuestos/cfdi:Traslados/cfdi:Traslado', ns).get('TipoFactor', 'N/A') if concepto.find('cfdi:Impuestos/cfdi:Traslados/cfdi:Traslado', ns) else 'N/A',
                'tasa_cuota': concepto.find('cfdi:Impuestos/cfdi:Traslados/cfdi:Traslado', ns).get('TasaOCuota', 'N/A') if concepto.find('cfdi:Impuestos/cfdi:Traslados/cfdi:Traslado', ns) else 'N/A',
            })

        return {
            'no_certificadoSAT': no_certificadoSAT,
            'uso_cfdi': uso_cfdi,
            'rfc_emisor': rfc_emisor,
            'nombre_emisor': nombre_emisor,
            'regimen_fiscal_emisor': regimen_fiscal_emisor,
            'rfc_receptor': rfc_receptor,
            'nombre_receptor': nombre_receptor,
            'regimen_fiscal_receptor': regimen_fiscal_receptor,
            'codigo_postal': domicilio_fiscal_receptor,
            'total': total,
            'subtotal': subtotal,
            'fecha': fecha,
            'moneda': moneda,
            'lugar_expedicion': lugar_expedicion,
            'folio': folio,
            'no_certificado': no_certificado,
            'uuid': uuid,
            'sello_cfd': sello_cfd,
            'sello_sat': sello_sat,
            'fecha_timbrado': fecha_timbrado,
            'doctos_relacionados_uuids': doctos_ids,
            'resultados': resultados,
            'forma_pago': forma_pago,
            'metodo_pago': metodo_pago,
            'fecha_pago': fecha_pago,
            'monto_total_pagos': monto_total_pagos,
            'imp_saldo_ant': imp_saldo_ant, 
            'imp_pagado': imp_pagado,
            'docto_relacionado_id': docto_relacionado_id,
            'doctos_relacionados_uuids': doctos_ids,
            'fecha_pago': fecha_pago,
            'monto_total_pagos': monto_total_pagos,
            'imp_saldo_ant': imp_saldo_ant,
            'imp_pagado': imp_pagado,
        }



class EstadoCuenta(models.Model):
    class TipoEstado(models.TextChoices):
        SIMPLIFICADO = 'SIMPLIFICADO', 'Simplificado'
        MENSUAL = 'MENSUAL', 'Mensual'
    cuenta = models.ForeignKey (Cuenta, on_delete = models.CASCADE, null=True)
    periodo = models.DateField(null=True)
    archivo_pdf = models.FileField(blank=True, null=True, upload_to='estado_cuenta_pdf',validators=[FileExtensionValidator(['pdf'])])
    subido_por = models.ForeignKey(Profile, on_delete = models.CASCADE, null=True, related_name='estado_cuenta_subido_por')
    created_at = models.DateTimeField(auto_now_add=True)
    comentario = models.CharField(max_length=100, null=True, blank=True)
    tipo = models.CharField(max_length=20, choices=TipoEstado.choices, default=TipoEstado.SIMPLIFICADO, blank=True)  # Nuevo campo para el tipo de estado de cuenta
   
    #def __str__(self):
    #    return f'id:{self.id} cuenta:{self.cuenta}'

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["cuenta", "periodo", "tipo"],
                name="uq_estado_cuenta_cuenta_periodo_tipo",
            )
        ]

    def __str__(self):
        tipo = self.get_tipo_display() if self.tipo else "Sin tipo"
        return f"id:{self.id} cuenta:{self.cuenta} tipo:{tipo} periodo:{self.periodo}"

    def delete(self, *args, **kwargs):
        # Borra también el archivo físico del storage
        if self.archivo_pdf:
            self.archivo_pdf.delete(save=False)
        return super().delete(*args, **kwargs)

    def save(self, *args, **kwargs):
        with transaction.atomic():
            if self.tipo and self.cuenta_id and self.periodo:
                # Si suben uno nuevo, elimina el anterior de la misma cuenta+periodo+tipo
                (EstadoCuenta.objects
                    .select_for_update()
                    .filter(
                        cuenta_id=self.cuenta_id,
                        periodo=self.periodo,
                        tipo=self.tipo,
                    )
                    .exclude(pk=self.pk)
                    .delete())

            super().save(*args, **kwargs)


class AjusteProveedor(models.Model):

    ORIGENES_REGULARIZACION = (
        'ADMINISTRATIVO',  # Compatibilidad temporal
        'PAGO_EXCESO',
        'PAGO_DUPLICADO',
    )

    FILTROS_REGULARIZACION = {
        'origen__in': ORIGENES_REGULARIZACION,
        'nc__tipo_nc__nombre__iexact': 'Administrativa',
        'nc__completo': True,
    }

    ORIGEN_CHOICES = [
        ('NO_CONFORMIDAD', 'No Conformidad'),
        ('ADMINISTRATIVO', 'Ajuste administrativo'),
        ('REMANENTE_ANTICIPO', 'Remanente de anticipo'),
        ('PAGO_EXCESO', 'Pago en exceso'),
        ('PAGO_DUPLICADO', 'Pago duplicado'),
        ('DESCUENTO', 'Descuento posterior'),
        ('OTRO', 'Otro motivo'),
    ]

    TIPO_CHOICES = [
        ('DEVOLUCION', 'Devolución monetaria'),
        ('SALDO_FAVOR', 'Saldo a favor'),
    ]

    oc = models.ForeignKey('compras.Compra',on_delete=models.PROTECT, related_name='ajustes_proveedor')
    nc = models.ForeignKey('entradas.No_Conformidad', on_delete=models.PROTECT, null=True, blank=True, related_name='ajustes_proveedor')
    origen = models.CharField(max_length=25, choices=ORIGEN_CHOICES)
    tipo = models.CharField(max_length=20, choices=TIPO_CHOICES, null=True, blank=True)
    motivo = models.TextField()
    monto = models.DecimalField(max_digits=14, decimal_places=4, validators=[MinValueValidator(Decimal('0.0001'))])
    creado_por = models.ForeignKey(Profile, on_delete=models.PROTECT, related_name='ajustes_proveedor_creados')
    creado_en = models.DateTimeField( auto_now_add=True)
    aprobado_por = models.ForeignKey(Profile, on_delete=models.PROTECT, null=True, blank=True, related_name='ajustes_proveedor_aprobados')
    aprobado_en = models.DateTimeField(null=True, blank=True)
    esta_aprobado = models.BooleanField(null=True, default=None)
    comentarios = models.TextField(null=True, blank=True)
    comprobante_pdf = models.FileField(upload_to='ajustes_proveedores/', null=True, blank=True, validators=[FileExtensionValidator(['pdf'])])
    pago = models.OneToOneField('tesoreria.Pago', on_delete=models.PROTECT, null=True, blank=True, related_name='ajuste_proveedor')
    cfdi = models.OneToOneField('boveda_xml.CFDI', on_delete=models.PROTECT, null=True, blank=True, related_name='ajuste_proveedor')
    history = HistoricalRecords(history_change_reason_field=models.TextField(null=True))

    @property
    def proveedor(self):
        return self.oc.proveedor

    @property
    def moneda(self):
        return self.oc.moneda

    @property
    def distrito(self):
        return self.oc.req.orden.distrito

    @property
    def estado_autorizacion(self):
        if self.esta_aprobado is True:
            return 'APROBADO'
        elif self.esta_aprobado is False:
            return 'RECHAZADO'
        return 'PENDIENTE'

    @property
    def monto_aplicado(self):

        return self.aplicaciones.filter(
            cancelado=False
        ).aggregate(
            total=Sum('monto')
        )['total'] or Decimal('0.00')


    @property
    def es_regularizacion(self):
        return self.origen in self.ORIGENES_REGULARIZACION

    @classmethod
    def saldos_recuperables(cls, oc):
        cero = Decimal('0.00')
        # El monto almacenado en Compra no prueba un cargo bancario.
        if not oc.moneda_id:
            return {}
        moneda = oc.moneda.nombre
        pagos = abonos = cero
        movimientos = oc.pagos.filter(
            hecho=True, eliminado=False, spei_devuelto=False, monto__gt=0,
        ).select_related('cuenta__moneda', 'tipo')
        for pago in movimientos:
            importe = importe_bancario_en_moneda_oc(
                pago.monto, pago.cuenta.moneda.nombre if pago.cuenta and pago.cuenta.moneda else None,
                moneda, pago.tipo_de_cambio,
            )
            if pago.tipo and pago.tipo.nombre == 'ABONO':
                # Si no se puede valorar una recuperacion anterior, no liberar otra.
                if importe is None:
                    return {}
                abonos += importe
            elif importe is not None:
                pagos += importe

        costo = oc.costo_plus_adicionales
        if pagos <= cero or not oc.complete or costo is None or costo <= cero:
            return {}
        aplicados = dict(AplicacionCredito.objects.filter(
            ajuste__oc=oc, cancelado=False,
        ).order_by().values('ajuste_id').annotate(total=Sum('monto')).values_list('ajuste_id', 'total'))
        candidatos = cls.objects.filter(
            oc=oc, esta_aprobado=True, pago__isnull=True,
            tipo__in=('SALDO_FAVOR', 'DEVOLUCION'),
            **cls.FILTROS_REGULARIZACION,
        ).order_by('pk').values_list('pk', 'monto')
        return distribuir_excedente(costo, pagos, oc.monto_creditos_aplicados, abonos, aplicados, candidatos)

    @property
    def monto_recuperable(self):
        if self.es_regularizacion:
            return self.saldos_recuperables(self.oc).get(self.pk, Decimal('0.00'))
        return self.monto

    @property
    def saldo_disponible(self):

        if self.tipo == 'SALDO_FAVOR' and self.esta_aprobado:
            if self.es_regularizacion:
                return self.monto_recuperable

            return self.monto - self.monto_aplicado

        return Decimal('0.00')

    @property
    def estado_credito(self):

        if self.tipo != 'SALDO_FAVOR':
            return 'NO_APLICA'

        if self.esta_aprobado is not True:
            return 'NO_AUTORIZADO'

        if self.saldo_disponible <= 0:
            if self.es_regularizacion and self.monto_aplicado < self.monto:
                return 'SIN_EXCEDENTE'
            return 'AGOTADO'

        if self.monto_aplicado > 0:
            return 'PARCIAL'

        return 'DISPONIBLE'

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=models.Q(monto__gt=0),
                name='ajuste_proveedor_monto_positivo'
            ),
            models.CheckConstraint(
                check=(
                    ~models.Q(origen='NO_CONFORMIDAD') |
                    models.Q(nc__isnull=False)
                ),
                name='ajuste_proveedor_nc_requerida'
            ),
            models.CheckConstraint(
                check=(
                    models.Q(pago__isnull=True) |
                    models.Q(tipo='DEVOLUCION')
                ),
                name='ajuste_proveedor_pago_devolucion'
            ),
        ]

    def __str__(self):
        return (f'Ajuste #{self.id} | OC {self.oc.folio} | {self.get_tipo_display()}')


class AplicacionCredito(models.Model):

    ajuste = models.ForeignKey(AjusteProveedor, on_delete=models.PROTECT, related_name='aplicaciones')
    oc = models.ForeignKey('compras.Compra', on_delete=models.PROTECT, related_name='creditos_aplicados')
    monto = models.DecimalField(max_digits=14, decimal_places=4)
    aplicado_por = models.ForeignKey(Profile, on_delete=models.PROTECT, related_name='aplicaciones_credito')
    aplicado_en = models.DateTimeField(auto_now_add=True)
    comentario = models.TextField(null=True, blank=True)
    cancelado = models.BooleanField(default=False)
    history = HistoricalRecords()

    def __str__(self):
        return f'AJ-{self.ajuste_id} / OC{self.oc.folio}'

    class Meta:
        verbose_name = 'Aplicación de crédito'
        verbose_name_plural = 'Aplicaciones de crédito'
        ordering = ['-id']
