from django.core.validators import FileExtensionValidator
import xml.etree.ElementTree as ET 
from datetime import datetime
from django.db import models
from django.utils import timezone



class CFDI(models.Model):

    TIPO_COMPROBANTE_CHOICES = [
        ('I', 'Ingreso'),
        ('E', 'Egreso'),
        ('P', 'Pago'),
        ('N', 'Nómina'),
        ('T', 'Traslado'),
    ]

    ESTATUS_CHOICES = [
        ('PENDIENTE', 'Pendiente de vincular'),
        ('VINCULADO', 'Vinculado'),
        ('CANCELADO', 'Cancelado en SAT'),
        ('NO_VINCULADO', 'No vinculado'),
    ]

    MOTIVO_RECHAZO_CHOICES = [
        ('SIN_DOCTOS', 'XML sin Documentos Relacionados'),
        ('SIN_FACTURA', 'Factura no encontrada'),
        ('SIN_PAGO_REGISTRADO', 'No hay pago registrado para las facturas'),
        ('FECHA_NO_COINCIDE', 'La fecha de pago no coincide'),
        ('ERROR_XML', 'Error al procesar el XML'),
    ]
    # Vinculación con los módulos operativos
    factura_compra = models.OneToOneField('tesoreria.Facturas',  on_delete=models.SET_NULL, related_name='cfdi_boveda_compra', null=True, blank=True, verbose_name='Factura de compra vinculada',)
    factura_gasto = models.OneToOneField('gastos.Factura', on_delete=models.SET_NULL, related_name='cfdi_boveda_gasto', null=True, blank=True, verbose_name='Factura de gasto vinculada',)
    factura_viatico = models.OneToOneField('viaticos.Viaticos_Factura', on_delete=models.SET_NULL, related_name='cfdi_boveda_viatico', null=True, blank=True, verbose_name='Factura de viático vinculada',)
    factura_pago = models.OneToOneField('tesoreria.Complemento_Pago', on_delete=models.SET_NULL, related_name='cfdi_boveda_pago', null=True,blank=True,verbose_name= 'Complemento de pago vinculado', )
    # Identificación fiscal
    uuid = models.CharField(max_length=36, unique=True, db_index=True, verbose_name='UUID',)
    version_cfdi = models.CharField(max_length=10, null=True, blank=True, verbose_name='Versión CFDI',)
    tipo_comprobante = models.CharField(max_length=1, choices=TIPO_COMPROBANTE_CHOICES, null=True, blank=True,verbose_name='Tipo de comprobante',)
    serie = models.CharField(max_length=30, null=True, blank=True,)
    folio = models.CharField(max_length=50, null=True, blank=True,db_index=True,)
    fecha_emision = models.DateTimeField(null=True, blank=True,)
    fecha_timbrado = models.DateTimeField(null=True,blank=True,db_index=True,)
    rfc_emisor = models.CharField(max_length=13,db_index=True,)
    nombre_emisor = models.CharField(max_length=300,null=True,blank=True,)
    regimen_fiscal_emisor = models.CharField(max_length=10,null=True,blank=True,)
    rfc_receptor = models.CharField(max_length=13,db_index=True,)
    nombre_receptor = models.CharField(max_length=300,null=True,blank=True,)
    regimen_fiscal_receptor = models.CharField(max_length=10,null=True,blank=True,)
    domicilio_fiscal_receptor = models.CharField(max_length=10,null=True,blank=True,)
    uso_cfdi = models.CharField(max_length=10,null=True,blank=True,)
    subtotal = models.DecimalField(max_digits=18,decimal_places=6,default=0,)
    impuestos_trasladados = models.DecimalField(max_digits=18,decimal_places=6,default=0,)
    impuestos_retenidos = models.DecimalField(max_digits=18,decimal_places=6,default=0,)
    total = models.DecimalField(max_digits=18,decimal_places=6,default=0,db_index=True,)
    moneda = models.CharField(max_length=10,null=True,blank=True,)
    tipo_cambio = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True,)
    forma_pago = models.CharField(max_length=10,null=True,blank=True,)
    metodo_pago = models.CharField(max_length=10,null=True,blank=True,)
    lugar_expedicion = models.CharField(max_length=10, null=True, blank=True,)
    # Archivos
    archivo_xml = models.FileField(upload_to='boveda_xml/xml/%Y/%m/',validators=[FileExtensionValidator(['xml'])],)
    # Control de SAVIA
    estatus = models.CharField(max_length=20, choices=ESTATUS_CHOICES, default='PENDIENTE',db_index=True,)
    estado_sat = models.CharField(max_length=50, null=True, blank=True,)
    fecha_validacion_sat = models.DateTimeField(null=True,blank=True,)
    subido_por = models.ForeignKey('user.Profile', on_delete=models.PROTECT,related_name='cfdi_boveda_subidos',)
    fecha_subido = models.DateTimeField(auto_now_add=True,db_index=True,)
    motivo_rechazo = models.CharField(max_length=30, choices=MOTIVO_RECHAZO_CHOICES, null=True,blank=True,db_index=True,verbose_name='Motivo de rechazo',)
    detalle_rechazo = models.TextField(null=True,blank=True,verbose_name='Detalle del rechazo',)
    fecha_rechazo = models.DateTimeField(null=True,blank=True,verbose_name='Fecha de rechazo',)

    class Meta:
        ordering = ['-fecha_timbrado', '-fecha_subido']
        verbose_name = 'CFDI'
        verbose_name_plural = 'CFDI'
        indexes = [
            models.Index(
                fields=['rfc_emisor', 'fecha_timbrado'],
                name='cfdi_emisor_fecha_idx',
            ),
            models.Index(
                fields=['rfc_receptor', 'fecha_timbrado'],
                name='cfdi_receptor_fecha_idx',
            ),
        ]

    def save(self, *args, **kwargs):
        if self.uuid:
            self.uuid = self.uuid.strip().upper()

        if self.rfc_emisor:
            self.rfc_emisor = self.rfc_emisor.strip().upper()

        if self.rfc_receptor:
            self.rfc_receptor = self.rfc_receptor.strip().upper()

        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.uuid} - {self.nombre_emisor}'

    @property
    def doctos_relacionados(self):
        if not self.archivo_xml:
            return []

        try:
            tree = ET.parse(self.archivo_xml.path)
            root = tree.getroot()
        except(ET.ParseError, FileNotFoundError, ValueError):
            return []

        tag = root.tag

        if 'cfd/3' in tag:
            ns = {
                'cfdi': 'http://www.sat.gob.mx/cfd/3',
                'pago': 'http://www.sat.gob.mx/Pagos',
            }
        elif 'cfd/4' in tag:
            ns = {
                'cfdi': 'http://www.sat.gob.mx/cfd/4',
                'pago': 'http://www.sat.gob.mx/Pagos20',
            }
        else:
            return []

        uuids = []

        for docto in root.findall(
            'cfdi:Complemento/pago:Pagos/pago:Pago/pago:DoctoRelacionado',
            ns,
        ):
            uuid = (docto.get('IdDocumento') or '').strip().upper()
            if uuid and uuid not in uuids: 
                uuids.append(uuid)
                
        return uuids

    @property
    def fechas_pago_xml(self):
        if not self.archivo_xml:
            return []
        try:
            tree = ET.parse(self.archivo_xml.path)
            root = tree.getroot()
        except(ET.ParseError, FileNotFoundError, ValueError, OSError):
            return []

        tag = root.tag

        if 'cfd/3' in tag:
            ns = {
                'cfdi': 'http://www.sat.gob.mx/cfd/3',
                'pago': 'http://www.sat.gob.mx/Pagos',
            }
        elif 'cfd/4' in tag:
            ns = {
                'cfdi': 'http://www.sat.gob.mx/cfd/4',
                'pago': 'http://www.sat.gob.mx/Pagos20',
            }
        else:
            return []

        fechas = []
        for pago in root.findall('cfdi:Complemento/pago:Pagos/pago:Pago',ns):
            fecha_str = pago.get('FechaPago')
            if not fecha_str:
                continue
            try:
                fecha = datetime.fromisoformat(fecha_str.replace('Z', '+00:00')).date()
            except (ValueError, TypeError):
                continue
            if fecha not in fechas:
                fechas.append(fecha)
        return fechas

# Create your models here.
