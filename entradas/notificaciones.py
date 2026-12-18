import logging

from django.conf import settings
from django.contrib import messages
from django.core.mail import EmailMessage
from django.urls import reverse

logger = logging.getLogger(__name__)


def notificar_nc_comprador(request, nc, ajuste=None):

    try:

        compra = nc.oc
        comprador = compra.creada_por.staff.staff

        destinatario = (comprador.email or '').strip()

        es_administrativa = bool(nc.tipo_nc_id and (nc.tipo_nc.nombre or '').strip().lower() == 'administrativa')

        url_nc = request.build_absolute_uri(reverse('cierre-nc', kwargs={'pk': nc.id}))

        nombre_comprador = comprador.get_full_name()

        # ===============================================
        # 1. NO CONFORMIDAD ADMINISTRATIVA
        # ===============================================

        if es_administrativa and ajuste:

            asunto = (
                f'SAVIA | NC administrativa #{nc.id} '
                f'| OC {compra.folio}'
            )

            cuerpo = (
                f'Estimado {nombre_comprador},\n\n'

                f'Se ha registrado una No Conformidad administrativa '
                f'relacionada con una orden de compra a tu cargo.\n\n'

                f'No Conformidad: NC-{nc.id}\n'
                f'Orden de compra: OC-{compra.folio}\n'
                f'Requisición: {compra.req.folio}\n'
                f'Proveedor: {compra.proveedor.nombre}\n'
                f'Regularización: AJ-{ajuste.id}\n'
                f'Origen: {ajuste.get_origen_display()}\n'
                f'Importe: ${ajuste.monto:,.4f} {compra.moneda.nombre}\n'
                f'Motivo: {ajuste.motivo}\n\n'

                f'Como comprador responsable, deberás gestionar '
                f'con el proveedor la recuperación del importe y '
                f'definir alguna de las siguientes resoluciones:\n\n'

                f'- Devolución monetaria.\n'
                f'- Saldo a favor.\n\n'

                f'Puedes iniciar esta gestión independientemente '
                f'de la autorización de la regularización por parte '
                f'de la Superintendencia de Tesorería.\n\n'

                f'Consultar No Conformidad:\n'
                f'{url_nc}\n\n'

                f'Este mensaje ha sido generado automáticamente '
                f'por SAVIA.'
            )

        # 2. NO CONFORMIDAD OPERATIVA
        else:

            asunto = (f'SAVIA | No Conformidad #{nc.id} | OC {compra.folio}')

            cuerpo = (
                f'Estimado {nombre_comprador},\n\n'

                f'Se ha registrado una No Conformidad relacionada '
                f'con una orden de compra a tu cargo.\n\n'

                f'No Conformidad: NC-{nc.id}\n'
                f'Orden de compra: OC-{compra.folio}\n'
                f'Requisición: {compra.req.folio}\n'
                f'Proveedor: {compra.proveedor.nombre}\n'
                f'Tipo de NC: {nc.tipo_nc}\n'
                f'Motivo: {nc.comentario}\n\n'

                f'Deberás dar seguimiento a la incidencia '
                f'y gestionar su resolución con el proveedor.\n\n'

                f'Consultar No Conformidad:\n'
                f'{url_nc}\n\n'

                f'Este mensaje ha sido generado automáticamente '
                f'por SAVIA 2.1'
            )

        # ===============================================
        # 3. ENVÍO DE CORREO
        # ===============================================

        email = EmailMessage(
            subject=asunto,
            body=cuerpo,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[destinatario]
        )

        email.send()

    except Exception:

        logger.exception('Error notificando al comprador de la NC %s',nc.id)

        messages.warning(request,'La No Conformidad fue registrada correctamente, pero no fue posible notificar al comprador.')