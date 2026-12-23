from django.conf import settings
from django.db import models


class TableroFavorito(models.Model):
    usuario = models.OneToOneField(settings.AUTH_USER_MODEL, primary_key=True,
                                   on_delete=models.CASCADE, related_name="+")
    tarjetas = models.TextField()
