import os
from secrets import token_urlsafe
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.db import connection, DatabaseError
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from dashboard.models import ArticulosOrdenados, ArticulosparaSurtir, Inventario, Order, Product
from requisiciones.models import Salidas, ValeSalidas
from user.models import Almacen, CustomUser, Distrito, Profile, Tipo_perfil


def row(model, **values):
    obj = model(**values)
    model.objects.bulk_create([obj])
    return obj if obj.pk is not None else model.objects.latest("pk")


@override_settings(ROOT_URLCONF="api.urls", ALLOWED_HOSTS=["vordcab.local", "yerod.local"])
class BI(TestCase):
    url = "/bi/v1/salidas-materiales/"
    params = dict(fecha_inicio="2024-11-01", fecha_fin="2024-11-30")

    def setUp(self):
        self.user = row(get_user_model(), username="bi-test")
        ContentType.objects.clear_cache()
        perm, _ = Permission.objects.get_or_create(
            content_type=ContentType.objects.get_for_model(Salidas),
            codename="view_salidas", defaults={"name": "Leer"})
        self.user.user_permissions.add(perm)
        self.a, self.b, self.y = [row(Distrito, nombre=n) for n in ("D1", "D2", "Yerod")]
        self.profile = row(Profile, staff=row(CustomUser, staff=self.user),
                           tipo=row(Tipo_perfil, nombre="Control"), distritos=self.a, st_activo=True)
        self.profile.almacen.add(*(row(Almacen, distrito=d) for d in (self.a, self.b, self.y)))
        token = token_urlsafe(32)
        env = patch.dict(os.environ, SAVIA_BI_ENABLED="1", SAVIA_BI_TOKEN=token,
                         SAVIA_BI_USER_ID=str(self.user.pk), SAVIA_BI_PROFILE_ID=str(self.profile.pk),
                         SAVIA_BI_OWNER="visitor")
        env.start()
        self.addCleanup(env.stop)
        self.client = APIClient()
        self.headers = dict(HTTP_HOST="vordcab.local", HTTP_AUTHORIZATION="Bearer " + token,
                            HTTP_X_SAVIA_VISITOR="visitor", secure=True)

    def get(self, params=None, **kwargs):
        return self.client.get(self.url, self.params if params is None else params,
                               **{**self.headers, **kwargs})

    def add(self, zone, code, name, count=1, day="2024-11-01", service=False, folio=1):
        product = row(Product, codigo=code, nombre=name, servicio=service)
        inv = row(Inventario, producto=product)
        item = row(ArticulosparaSurtir, articulos=row(ArticulosOrdenados, producto=inv))
        vale = row(ValeSalidas, solicitud=row(Order, distrito=zone, folio=1),
                   folio=folio, created_at=day, complete=True)
        Salidas.objects.bulk_create([Salidas(vale_salida=vale, producto=item, complete=True)
                                     for _ in range(count)])

    def test_read_only(self):
        self.add(self.a, "C2", "Tubo")
        self.add(self.b, "", "Placa", 2, "2024-11-30")
        self.add(self.b, "C4", "", day="2024-11-30")
        self.add(self.y, "X", "Privado")
        self.add(self.a, "S", "Privado", service=True)
        self.add(self.a, "F", "Privado", folio=None)
        self.add(self.a, "D", "Privado", day="2024-12-01")
        with CaptureQueriesContext(connection) as queries:
            r = self.get()
        self.assertEqual(r.status_code, 200)
        self.assertTrue(queries and all(q["sql"].lstrip().upper().startswith("SELECT") for q in queries))
        self.assertIn("no-store", r["Cache-Control"])
        self.assertNotIn(b"Privado", r.content)
        data = r.json()
        self.assertEqual(data["resumen_periodo"], [dict(total_lineas=4, dias_calendario=30,
            codigos_material_distintos=2, nombres_material_distintos=2, distritos=2,
            sin_codigo=2, sin_nombre=1, sin_distrito=0)])
        self.assertEqual([v["lineas"] for v in data["salidas_diarias"]], [1]+[0]*28+[3])
        self.assertEqual([v["lineas"] for v in data["salidas_distrito"]], [1, 3])
        self.assertEqual([v["lineas"] for v in data["ranking_materiales"]], [2, 1, 1])
        self.assertEqual(self.get(dict(self.params, distrito=str(self.a.pk))).json()
                         ["resumen_periodo"][0]["total_lineas"], 1)

    def test_access(self):
        for kwargs, status in [
            (dict(secure=False), 401), (dict(HTTP_HOST="yerod.local"), 403),
            (dict(HTTP_AUTHORIZATION=""), 401), (dict(HTTP_AUTHORIZATION="Bearer wrong"), 401),
            (dict(HTTP_X_SAVIA_VISITOR=""), 403), (dict(HTTP_X_SAVIA_VISITOR="other"), 403),
        ]:
            self.assertEqual(self.get(**kwargs).status_code, status)
        for method in ("post", "put", "patch", "delete", "head", "options"):
            self.assertEqual(getattr(self.client, method)(self.url, **self.headers).status_code, 405)
        os.environ["SAVIA_BI_ENABLED"] = "0"
        self.assertEqual(self.get().status_code, 404)

    def test_revocation(self):
        self.assertEqual(self.get(dict(self.params, distrito=self.y.pk)).status_code, 403)
        self.profile.almacen.clear()
        self.assertEqual(self.get().status_code, 403)
        self.profile.almacen.add(row(Almacen, distrito=self.a))
        self.assertEqual(self.get(dict(self.params, distrito=self.b.pk)).status_code, 403)
        self.assertEqual(self.get().status_code, 200)
        self.user.user_permissions.clear()
        self.assertEqual(self.get().status_code, 403)

    def test_profile(self):
        for changes in [dict(sustituto=self.profile.staff), dict(sustituto=None, st_activo=False),
                        dict(st_activo=True, staff=None)]:
            Profile.objects.filter(pk=self.profile.pk).update(**changes)
            self.assertEqual(self.get().status_code, 403)

    def test_ranges(self):
        for params in [{}, dict(self.params, fecha_fin="2024-12-02"),
                       dict(self.params, fecha_fin="2024-10-31"), dict(self.params, perfil=1),
                       dict(self.params, distrito=["1", "2"]), dict(self.params, fecha_fin="invalid")]:
            self.assertEqual(self.get(params).status_code, 400)
        self.assertEqual(len(self.get(dict(self.params, fecha_fin="2024-12-01")).json()["salidas_diarias"]), 31)
        self.assertEqual(self.get().json()["ranking_materiales"], [])

    def test_top(self):
        for i in range(12):
            self.add(self.a, str(i), "Tubo")
        data = self.get().json()
        self.assertEqual(len(data["ranking_materiales"]), 10)
        self.assertEqual(data["resumen_periodo"][0]["nombres_material_distintos"], 1)

    def test_unavailable(self):
        with patch("api.bi_salidas.report", side_effect=DatabaseError("privado")):
            response = self.get()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b"privado", response.content)
