import os
from unittest.mock import patch

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from . import test_bi_salidas as fixtures


@override_settings(ROOT_URLCONF="api.urls", ALLOWED_HOSTS=["vordcab.local", "yerod.local"])
class CatalogoTests(TestCase):
    setUp = fixtures.BI.setUp

    def consulta(self, **headers):
        return self.client.get(reverse("bi_catalogo"), **{**self.headers, **headers})

    def test_contrato(self):
        with CaptureQueriesContext(connection) as queries:
            r = self.consulta()
        self.assertEqual(r.status_code, 200)
        self.assertIn("no-store", r["Cache-Control"])
        for q in queries:
            self.assertTrue(q["sql"].strip().upper().startswith("SELECT"))
            self.assertNotIn("requisiciones_salidas", q["sql"].lower())
        d = r.json()
        self.assertEqual(d["contrato"], "catalogo_bi.v1")
        conjunto = d["modulos"][0]["conjuntos"][0]
        informe = self.client.get(fixtures.BI.url, fixtures.BI.params, **self.headers).json()
        self.assertEqual(conjunto["contrato"], informe["contrato"])
        ids = {m["id"] for m in conjunto["medidas"]}
        self.assertEqual(ids, {"partidas", "promedio_diario", "codigos", "nombres"})
        for m in conjunto["medidas"]:
            self.assertIn(m["campo"], informe["resumen_periodo"][0])
        for dim in conjunto["dimensiones"]:
            self.assertIn(dim["tabla"], informe)
            if dim["id"] != "periodo":
                self.assertEqual(dim["medidas"], ["partidas"])
        self.assertEqual(conjunto["filtros"]["periodo"]["max_dias"], 31)
        self.assertNotIn(os.environ["SAVIA_BI_TOKEN"], r.content.decode())

    def test_alcance(self):
        def nombres():
            datos = self.consulta().json()["modulos"][0]["conjuntos"][0]
            return [d["nombre"] for d in datos["filtros"]["distrito"]["opciones"]]
        self.assertEqual(nombres(), ["D1", "D2"])
        self.profile.almacen.remove(*self.profile.almacen.filter(distrito=self.b))
        self.assertEqual(nombres(), ["D1"])
        self.profile.almacen.clear()
        self.assertEqual(self.consulta().status_code, 403)

    def test_identidad(self):
        self.assertEqual(self.consulta(HTTP_AUTHORIZATION="").status_code, 401)
        self.assertEqual(self.consulta(HTTP_X_SAVIA_VISITOR="otro").status_code, 403)
        self.assertEqual(self.consulta(HTTP_HOST="yerod.local").status_code, 403)
        self.user.user_permissions.clear()
        self.assertEqual(self.consulta().status_code, 403)

    def test_solo_lectura(self):
        url = reverse("bi_catalogo")
        self.assertEqual(self.client.get(url, {"perfil": 1}, **self.headers).status_code, 400)
        for method in ("post", "put", "patch", "delete"):
            self.assertEqual(getattr(self.client, method)(url, **self.headers).status_code, 405)
        with patch.dict(os.environ, SAVIA_BI_ENABLED="0"):
            self.assertEqual(self.consulta().status_code, 404)
