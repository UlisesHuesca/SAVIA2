import os
import logging

from django.core.files.base import ContentFile


logger = logging.getLogger(__name__)


class _FacturaParaPDF:

    def __init__(self, complemento):
        from boveda_xml.services.datos_pdf import extraer_datos_pago

        self._archivo_xml = complemento.complemento_xml

        detalles = extraer_datos_pago(complemento.complemento_xml)
        emisor = detalles.get('emisor') or {}
        receptor = detalles.get('receptor') or {}

        self.uuid = detalles.get('uuid') or ''
        self.rfc_emisor = emisor.get('rfc') or ''
        self.nombre_emisor = emisor.get('nombre') or ''
        self.regimen_fiscal_emisor = emisor.get('regimen_fiscal') or ''
        self.rfc_receptor = receptor.get('rfc') or ''
        self.nombre_receptor = receptor.get('nombre') or ''
        self.regimen_fiscal_receptor = receptor.get('regimen_fiscal') or ''
        self.domicilio_fiscal_receptor = receptor.get('domicilio_fiscal') or ''
        self.uso_cfdi = receptor.get('uso_cfdi') or ''
        self.fecha_emision = detalles.get('fecha') or ''
        self.fecha_timbrado = detalles.get('fecha_timbrado') or ''
        self.moneda = detalles.get('moneda') or ''
        self.lugar_expedicion = detalles.get('lugar_expedicion') or ''

    @property
    def archivo_xml(self):
        return self._archivo_xml


def generar_pdf_complemento(complemento, force=False, save=True):

    if not complemento.complemento_xml:
        return False if save else None

    if save and complemento.complemento_pdf and not force:
        return False

    try:
        ruta_xml = complemento.complemento_xml.path
    except (ValueError, NotImplementedError, AttributeError):
        return False if save else None

    if not os.path.exists(ruta_xml):
        return False if save else None

    from boveda_xml.views import cfdi_pdf_pago

    try:
        adapter = _FacturaParaPDF(complemento)
        buffer = cfdi_pdf_pago(adapter)
    except Exception:
        logger.exception(
            'No se pudo generar el PDF del complemento %s',
            complemento.pk,
        )
        return False if save else None

    if not save:
        buffer.seek(0)
        return buffer

    base = os.path.splitext(os.path.basename(complemento.complemento_xml.name))[0]
    nombre_pdf = f'{base}.pdf'

    complemento.complemento_pdf.save(
        nombre_pdf,
        ContentFile(buffer.getvalue()),
        save=False,
    )
    complemento.save(update_fields=['complemento_pdf'])
    return True


def regenerar_pdf_complemento(complemento):
    return generar_pdf_complemento(complemento, force=True)