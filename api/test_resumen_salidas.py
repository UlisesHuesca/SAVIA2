from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.db import DatabaseError
from django.test import TestCase, override_settings
from django.urls import resolve
from rest_framework.test import APIClient
from rest_framework.authtoken.models import Token

from dashboard.models import (ArticulosOrdenados, ArticulosparaSurtir,
                              Inventario, Order, Product)
from requisiciones.models import Salidas, ValeSalidas
from user.models import Distrito
from . import views


@override_settings(ROOT_URLCONF='api.urls')
class ResumenSalidasTests(TestCase):
    url = '/reporte-solicitudes/resumen/'
    dia = '2024-02-29'
    params = dict(fecha_inicio=dia, fecha_fin=dia)

    def setUp(self):
        self.client = APIClient()
        self.user = SimpleNamespace(is_authenticated=True, has_perm=Mock(return_value=True))
        self.client.force_authenticate(self.user)

    def test_seguridad(self):
        self.assertIs(resolve('/reporte-solicitudes/').func, views.reporte_solicitudes_api)
        self.assertEqual(APIClient().get(self.url, self.params).status_code, 401)
        for method in ('post', 'put', 'patch', 'delete'):
            self.assertEqual(getattr(self.client, method)(self.url).status_code, 405)
        self.user.has_perm.return_value = False
        self.assertEqual(self.client.get(self.url, self.params).status_code, 403)
        self.user.has_perm.assert_called_with('requisiciones.view_salidas')

    def test_token_lector(self):
        usuarios = get_user_model().objects
        usuarios.bulk_create([usuarios.model(username='lector_resumen_prueba')])
        lector = usuarios.get(username='lector_resumen_prueba')
        token = Token.objects.create(user=lector)
        cliente = APIClient()
        cliente.credentials(HTTP_AUTHORIZATION='Token ' + token.key)
        self.assertEqual(cliente.get(self.url, self.params).status_code, 403)
        permiso, _ = Permission.objects.get_or_create(
            content_type=ContentType.objects.get_for_model(Salidas),
            codename='view_salidas', defaults={'name': 'Ver salidas'})
        lector.user_permissions.add(permiso)
        self.assertEqual(cliente.get(self.url, self.params).status_code, 200)
        self.assertEqual(cliente.post(self.url, {}).status_code, 405)

    def test_rangos_validos(self):
        for inicio, fin in [('2024-02-29', '2024-03-01'),
                            ('2023-12-15', '2024-01-14'),
                            ('2024-01-01', '2024-01-31')]:
            params = dict(fecha_inicio=inicio, fecha_fin=fin)
            with self.subTest(inicio=inicio), self.assertNumQueries(1):
                r = self.client.get(self.url, params)
                self.assertEqual(r.status_code, 200)
                self.assertEqual((r.data['desde'], r.data['hasta']), (inicio, fin))
                self.assertEqual(r.data['total_lineas'], 0)
                self.assertEqual(r.data['cobertura'], 'completa')

    def test_excluye_hoy(self):
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo
        hoy = datetime.now(ZoneInfo('America/Mexico_City')).date()
        params = dict(fecha_inicio=str(hoy - timedelta(days=1)), fecha_fin=str(hoy))
        with self.assertNumQueries(0):
            self.assertEqual(self.client.get(self.url, params).status_code, 400)

    def test_permiso_rango(self):
        params = dict(fecha_inicio='2024-01-01', fecha_fin='2024-01-31')
        self.assertEqual(APIClient().get(self.url, params).status_code, 401)
        self.user.has_perm.return_value = False
        self.assertEqual(self.client.get(self.url, params).status_code, 403)
        self.user.has_perm.assert_called_with('requisiciones.view_salidas')

    def test_filtros(self):
        for params in [{}, {'fecha_inicio': self.dia}, dict(self.params, limit=5),
                       dict(self.params, last_id=1), dict(self.params, folio=''),
                       dict(self.params, folio='-1'), dict(self.params, folio='1.0'),
                       dict(fecha_inicio='2024-01-01', fecha_fin='2024-02-01'),
                       dict(self.params, fecha_fin='2024-02-28'),
                       dict(self.params, fecha_inicio='2024-2-1'),
                       dict(self.params, fecha_fin=[self.dia, self.dia]),
                       dict(self.params, fecha_inicio='2024-02-31'),
                       dict(fecha_inicio='2099-01-01', fecha_fin='2099-01-01'),
                       dict(self.params, folio=['1', '2'])]:
            with self.subTest(params=params), self.assertNumQueries(0):
                self.assertEqual(self.client.get(self.url, params).status_code, 400)

    def test_fallo(self):
        with patch.object(views, '_resumen_salidas', side_effect=DatabaseError('PRIVADO')):
            r = self.client.get(self.url, self.params)
        self.assertEqual(r.status_code, 503)
        self.assertNotIn('PRIVADO', str(r.data))
        self.assertNotIn('total_lineas', r.data)

    def test_vacio(self):
        with self.assertNumQueries(1):
            r = self.client.get(self.url, self.params)
        self.assertEqual(r.status_code, 200)
        self.assertIn('no-store', r['Cache-Control'])
        self.assertEqual(r.data['total_lineas'], 0)
        self.assertEqual(r.data['distritos_anonimos'], [])

    def test_versiones_y_permiso(self):
        for version in ('', '0', '3', '02', ['1', '2']):
            with self.subTest(version=version), self.assertNumQueries(0):
                r = self.client.get(self.url, dict(self.params, version=version))
                self.assertEqual(r.status_code, 400)
        params = dict(self.params, version='2')
        self.assertEqual(APIClient().get(self.url, params).status_code, 401)
        self.assertEqual(self.client.post(self.url + '?version=2', {}).status_code, 405)
        self.user.has_perm.return_value = False
        self.assertEqual(self.client.get(self.url, params).status_code, 403)
        self.user.has_perm.assert_called_with('requisiciones.view_salidas')

    def test_solo_materiales(self):
        def fila(modelo, **campos):
            obj = modelo.objects.bulk_create([modelo(**campos)])[0]
            return obj if obj.pk is not None else modelo.objects.latest('pk')

        def producto(codigo, nombre, servicio=False):
            p = fila(Product, codigo=codigo, nombre=nombre, servicio=servicio)
            inv = fila(Inventario, producto=p)
            art = fila(ArticulosOrdenados, producto=inv)
            return fila(ArticulosparaSurtir, articulos=art)

        def vale(dia, zona):
            orden = fila(Order, distrito=fila(Distrito, nombre=zona), folio=123)
            return fila(ValeSalidas, solicitud=orden, created_at=dia, folio=1, complete=True)

        a = vale(self.dia, 'PRIVADO A')
        b = vale('2024-03-01', 'PRIVADO B')
        servicio = producto('S001', 'PRIVADO SERVICIO', True)
        fila(Salidas, vale_salida=a, producto=servicio, complete=True)
        fila(Salidas, vale_salida=a, producto=None)
        for version in ('1', '2'):
            vacio = self.client.get(self.url, dict(self.params, version=version)).json()
            self.assertEqual(vacio['total_lineas'], 0)
            self.assertEqual(vacio['distritos_anonimos'], [])
            if version == '2':
                self.assertEqual(vacio['codigos_material_distintos'], 0)
                self.assertEqual(vacio['sin_codigo'], 0)

        x = producto('01', 'PRIVADO X')
        y = producto('1', ' PRIVADO X ')
        for v, prod in [(a, x), (b, x), (b, y), (a, producto(None, 'PRIVADO Y')),
                        (a, producto('Z', '  ')), (b, producto(' ', 'PRIVADO Y'))]:
            fila(Salidas, vale_salida=v, producto=prod, complete=False)

        params = dict(self.params, fecha_fin='2024-03-01', folio=123)
        anterior = self.client.get(self.url, params).json()
        self.assertEqual(anterior, self.client.get(self.url, dict(params, version='1')).json())
        self.assertNotIn('sin_codigo', anterior)
        self.assertNotIn('codigos_material_distintos', anterior)
        with self.assertNumQueries(1):
            r = self.client.get(self.url, dict(params, version='2'))
        self.assertEqual(r.status_code, 200)
        self.assertIn('no-store', r['Cache-Control'])
        self.assertEqual(r.json(), dict(anterior, codigos_material_distintos=3, sin_codigo=2))
        self.assertEqual(r.data['total_lineas'], 6)
        self.assertEqual(r.data['nombres_material_distintos'], 2)
        self.assertEqual(r.data['sin_material'], 1)
        self.assertEqual([g['lineas'] for g in r.data['distritos_anonimos']], [3, 3])
        self.assertNotIn('PRIVADO', str(r.data))
        self.assertNotIn('S001', str(r.data))
        diario = self.client.get(self.url, dict(self.params, version='2')).json()
        self.assertEqual(diario['total_lineas'], 3)
        self.assertEqual(diario['codigos_material_distintos'], 2)

    def test_conteos(self):
        # Evitar señales de negocio y métodos save del proyecto.
        def fila(modelo, **kwargs):
            obj = modelo(**kwargs)
            modelo.objects.bulk_create([obj])
            return obj if obj.pk is not None else modelo.objects.latest('pk')

        def vale(zona, dia=self.dia, folio=123, numero=1):
            distrito = fila(Distrito, nombre=zona) if zona else None
            orden = fila(Order, distrito=distrito, folio=folio)
            return fila(ValeSalidas, solicitud=orden, created_at=dia, folio=numero)

        def material(nombre):
            inv = fila(Inventario, producto=fila(Product, nombre=nombre))
            return fila(ArticulosparaSurtir, articulos=fila(ArticulosOrdenados, producto=inv))

        a, b = vale('PRIVADO A'), vale('PRIVADO B')
        p = material('PRIVADO X')
        lineas = [Salidas(vale_salida=a, producto=p) for _ in range(1000)]
        for v, prod in [(b, material(' PRIVADO X ')), (b, material('PRIVADO x')),
                        (vale(None, folio=124), material('')), (vale('BRASIL'), p),
                        (vale('A', numero=None), p), (vale('A', '2024-02-28'), p),
                        (vale('A', '2024-03-01'), p), (None, p)]:
            lineas.append(Salidas(vale_salida=v, producto=prod))
        Salidas.objects.bulk_create(lineas)
        # Los extremos pertenecen al rango. El material compartido cuenta una vez.
        params = dict(fecha_inicio='2024-02-28', fecha_fin='2024-03-01')
        with self.assertNumQueries(1):
            periodo = self.client.get(self.url, params)
        self.assertEqual(periodo.status_code, 200)
        self.assertEqual(periodo.data['total_lineas'], 1005)
        self.assertEqual(periodo.data['nombres_material_distintos'], 2)
        self.assertEqual(periodo.data['sin_distrito'], 1)
        self.assertEqual(periodo.data['sin_material'], 1)
        self.assertEqual([g['lineas'] for g in periodo.data['distritos_anonimos']], [1000, 2, 2])
        self.assertEqual(self.client.get(self.url, dict(params, folio=123))
                         .data['total_lineas'], 1004)
        # 31 días inclusivos. El 1 de marzo queda fuera.
        mes = self.client.get(self.url, dict(fecha_inicio='2024-01-30', fecha_fin=self.dia))
        self.assertEqual(mes.data['total_lineas'], 1004)

        with self.assertNumQueries(1):
            r = self.client.get(self.url, self.params)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), dict(
            desde=self.dia, hasta=self.dia, cobertura='completa',
            unidad='líneas de salida por producto', total_lineas=1003,
            nombres_material_distintos=2, sin_material=1, sin_distrito=1,
            distritos_anonimos=[dict(grupo='Distrito 1', lineas=1000),
                                dict(grupo='Distrito 2', lineas=2)]))
        self.assertEqual(self.client.get(self.url, dict(self.params, folio=123))
                         .data['total_lineas'], 1002)
