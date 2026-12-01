# boveda_xml/services/notificaciones.py
import socket

from django.conf import settings
from django.core.mail import EmailMessage, BadHeaderError
from django.db.models import Q
from django.utils import timezone

from smtplib import SMTPException

from user.models import Profile
from user.logger_config import get_custom_logger

logger = get_custom_logger(__name__)


def _nombre_y_correo_de_perfil(perfil):
    try:
        staff = perfil.staff.staff
    except AttributeError:
        return 'Usuario SAVIA', None

    nombre = f"{(staff.first_name or '').strip()} {(staff.last_name or '').strip()}".strip()
    if not nombre:
        nombre = 'Usuario SAVIA'

    correo = (getattr(staff, 'email', None) or '').strip() or None
    return nombre, correo


def notificar_carga_xml(cantidad, perfil_que_subio):
    if cantidad <= 0:
        return False, None

    nombre_subio, _ = _nombre_y_correo_de_perfil(perfil_que_subio)
    fecha = timezone.localtime().strftime('%d/%m/%Y %H:%M')

    enviados = 0
    errores = []

    perfiles = (
        Profile.objects
        .filter(
            Q(tipo__nombre__iexact='TESORERIA')
            | Q(tipo__nombre__iexact='ADQUISICIONES')
        )
        .select_related('staff__staff', 'tipo')
    )
    
    for perfil in perfiles:
        nombre_destino, correo_destino = _nombre_y_correo_de_perfil(perfil)
    
        if not correo_destino:
            logger.warning(
                'Carga XML: perfil sin correo (id=%s, tipo=%s)',
                perfil.id, getattr(perfil.tipo, 'nombre', '—')
            )
            continue
    
        correo_html = f"""
        <p>Estimado(a) {nombre_destino}:</p>
        <p>Estás recibiendo este correo porque se han cargado nuevos comprobantes fiscales (XML) en la Bóveda SAVIA.</p>
        <p><b>XML cargados:</b> {cantidad}<br>
        <b>Fecha de carga:</b> {fecha}<br>
        <b>Cargado por:</b> {nombre_subio}</p>
        <p>Ingresa a la Bóveda XML en SAVIA para revisarlos y relacionarlos según corresponda.</p>
        <p><i>Este mensaje ha sido automáticamente generado por SAVIA VORDCAB.</i></p>
        """
    
        try:
            email = EmailMessage(
                f'Bóveda SAVIA – {cantidad} nuevo(s) XML cargado(s)',
                correo_html,
                settings.DEFAULT_FROM_EMAIL,
                [correo_destino],
            )
            email.content_subtype = "html"
            email.send()
            enviados += 1
        except (BadHeaderError, SMTPException, socket.gaierror) as e:
            logger.exception(
                'Error al enviar notificación de carga XML a %s', correo_destino
            )
            errores.append(f'{correo_destino}: {e}')
    
    if errores:
        return enviados > 0, '; '.join(errores)
    
    return enviados > 0, None