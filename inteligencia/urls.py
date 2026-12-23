from django.urls import path
from . import views

app_name = "ia"
urlpatterns = [
    path("", views.chat, name="chat"),
    path("mensajes/", views.mensajes, name="mensajes"),
]
