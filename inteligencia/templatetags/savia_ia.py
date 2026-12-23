from django import template
from inteligencia.autorizacion import configurado, perfil

register = template.Library()


@register.simple_tag
def permite_ia(request):
    try:
        return bool(configurado() and perfil(request.user, request.session.get("selected_profile_id")))
    except Exception:
        return False
