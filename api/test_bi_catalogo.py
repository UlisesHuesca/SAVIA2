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

    def test_costos(self):
        from requisiciones.models import Salidas
        def read(value):
            return self.client.get(fixtures.BI.url, dict(fixtures.BI.params, costos=value), **self.headers)
        self.assertEqual(read("1").status_code, 403)
        self.assertEqual(read(["1","1"]).status_code, 400)
        fixtures.BI.add(self, self.a, "C1", "Tubo")
        Salidas.objects.update(cantidad="2.50", precio="10.00", entrada=0)
        role = self.profile.tipo
        type(role).objects.filter(pk=role.pk).update(nombre="Admin", proveedor_externo=False)
        with self.settings(SAVIA_IA_PILOTO=[], SAVIA_IA_PERMISO_COSTOS=""):
            from inteligencia.autorizacion import perfil
            with self.assertRaises(PermissionError):
                perfil(self.user, self.profile.pk)
            self.assertContains(self.consulta(), "costo_fecha")
            with CaptureQueriesContext(connection) as queries:
                d = read("1").json()["costos"]
            self.assertTrue(all(q["sql"].strip().upper().startswith("SELECT") for q in queries))
            self.assertEqual(d["importe_conocido"], "25.00")
            self.assertEqual(d["dias"][0]["importe_conocido"], "25.00")
            self.assertIsNone(d["dias"][1]["importe_conocido"])
            self.assertNotIn("excluidas", d)
            with self.settings(SAVIA_IA_PERMISO_COSTOS="api.denegado"):
                self.assertEqual(read("1").status_code, 403)
                self.assertNotContains(self.consulta(), "costo_fecha")

    @override_settings(SAVIA_IA_PILOTO=[], SAVIA_IA_PERMISO_COSTOS="")
    def test_costos_perfil_y_distrito(self):
        role = self.profile.tipo
        roles = type(role).objects.filter(pk=role.pk)

        def read(zone):
            params = dict(fixtures.BI.params, costos="1", distrito=zone.pk)
            return self.client.get(fixtures.BI.url, params, **self.headers)

        self.assertNotContains(self.consulta(), "costo_fecha")
        roles.update(nombre="Subdirector_Administrativo", proveedor_externo=False)
        self.assertContains(self.consulta(), "costo_fecha")
        self.assertEqual(read(self.a).status_code, 200)
        self.assertEqual(read(self.b).status_code, 403)
        roles.update(nombre="Admin")
        self.assertEqual(read(self.y).status_code, 403)
        roles.update(proveedor_externo=True)
        self.assertNotContains(self.consulta(), "costo_fecha")
        self.assertEqual(read(self.a).status_code, 403)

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
        self.assertEqual(ids, {"partidas", "promedio_diario", "codigos", "nombres", "cantidad"})
        for m in conjunto["medidas"]:
            if m["id"] != "cantidad":
                self.assertIn(m["campo"], informe["resumen_periodo"][0])
        for dim in conjunto["dimensiones"]:
            self.assertIn(dim["tabla"], informe)
            if dim["id"] in ("fecha", "distrito"):
                self.assertEqual(dim["medidas"], ["partidas", "codigos", "nombres"])
            if dim["id"] == "fecha_unidad":
                self.assertEqual(dim["medidas"], ["cantidad"])
            if dim["id"] == "periodo":
                self.assertNotIn("cantidad", dim["medidas"])
        self.assertEqual(conjunto["filtros"]["periodo"]["max_dias"], 31)
        self.assertNotIn(os.environ["SAVIA_BI_TOKEN"], r.content.decode())

    def test_diversidad_y_cantidades(self):
        from dashboard.models import Product, Unidad
        from requisiciones.models import Salidas, ValeSalidas
        from decimal import Decimal

        for i, (code, unit, amount) in enumerate([("C1", "M", "2.25"), ("C2", "PZA", "5.00"),
                                                  ("C3", None, "9.00")]):
            fixtures.BI.add(self, self.a, code, "Tubo" if i < 2 else "")
            if unit:
                Product.objects.filter(codigo=code).update(unidad=fixtures.row(Unidad, nombre=unit))
            line = Salidas.objects.latest("pk")
            Salidas.objects.filter(pk=line.pk).update(cantidad=Decimal(amount))
            if i == 0:
                order = fixtures.row(fixtures.Order, distrito=self.b, folio=23)
                vale = fixtures.row(ValeSalidas, solicitud=order, created_at="2024-11-02", folio=2)
                fixtures.row(Salidas, vale_salida=vale, producto=line.producto, cantidad=Decimal("1.50"))
                fixtures.row(Salidas, vale_salida=line.vale_salida, producto=line.producto, cantidad=Decimal("0.25"))
        def read(**extra):
            return self.client.get(fixtures.BI.url, dict(fixtures.BI.params, **extra), **self.headers).json()
        d = read()
        self.assertEqual([x["codigos_material_distintos"] for x in d["salidas_diarias"][:3]], [3,1,0])
        self.assertEqual([x["nombres_material_distintos"] for x in d["salidas_distrito"]], [1,1])
        self.assertEqual(d["resumen_periodo"][0]["codigos_material_distintos"], 3)
        self.assertEqual(d["partidas_sin_unidad"], 1)
        self.assertEqual([x["valores"][:3] for x in d["cantidades_diarias"]],
                         [["2.50","1.50","0.00"],["5.00","0.00","0.00"]])
        b = read(distrito=self.b.pk)
        self.assertEqual([x["unidad"] for x in b["cantidades_diarias"]], ["M"])
        self.assertEqual(b["partidas_sin_unidad"], 0)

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
