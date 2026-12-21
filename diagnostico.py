"""Ejecutar dentro de Django con una conexión de lectura autorizada."""
from collections import Counter
from datetime import date
from getpass import getpass
from json import dumps

from django.db import connections
from django.db.models import BooleanField, Case, F, Q, Value, When
from requisiciones.models import Salidas
from user.models import Profile

INICIO, FIN = date(2026, 12, 14), date(2026, 12, 18)
PRODUCTO = 'producto__articulos__producto__producto__'


def solo_select(execute, sql, params, many, context):
    if many or not sql.lstrip().upper().startswith('SELECT '):
        raise RuntimeError('Operación fuera del diagnóstico')
    return execute(sql, params, many, context)


def bandera(condicion):
    return Case(When(condicion, then=Value(True)), default=Value(False),
                output_field=BooleanField())


def diagnosticar(perfil_id, alias='default'):
    # Un SELECT para el perfil. El segundo compara ambas poblaciones
    # en la misma lectura de Salidas, sin unir colecciones de detalle.
    with connections[alias].execute_wrapper(solo_select):
        perfil = Profile.objects.using(alias).select_related('tipo').get(pk=perfil_id)
        if not perfil.tipo or not perfil.tipo.nombre:
            raise ValueError('Perfil sin tipo')
        if perfil.tipo.nombre in ('Control', 'Admin'):
            ids = perfil.almacen.using(alias).exclude(distrito_id=None).values('distrito_id')
            alcance = Q(vale_salida__solicitud__distrito_id__in=ids)
        else:
            if perfil.distritos_id is None:
                raise ValueError('Perfil sin distrito')
            alcance = Q(vale_salida__solicitud__distrito_id=perfil.distritos_id)
        filas = (Salidas.objects.using(alias).order_by()
                 .filter(vale_salida__created_at__gte=INICIO, vale_salida__created_at__lte=FIN)
                 .values('complete', 'cancelada',
                         dia=F('vale_salida__created_at'),
                         vale_completo=F('vale_salida__complete'),
                         vale_cancelado=F('vale_salida__cancelada'),
                         sin_folio=bandera(Q(vale_salida__folio__isnull=True)),
                         excluido=bandera(Q(vale_salida__solicitud__distrito__nombre__in=[
                             'BRASIL', 'ALTAMIRA ALTERNATIVO', 'VH SECTOR 6', 'Yerod'])),
                         autorizado=bandera(alcance),
                         servicio=F(PRODUCTO+'servicio'),
                         nombre=F(PRODUCTO+'nombre'), codigo=F(PRODUCTO+'codigo')))
        return comparar(filas.iterator(chunk_size=512))


def comparar(filas):
    conteos = Counter()
    motivos, estados, fechas = Counter(), Counter(), Counter()
    unicos = {k: [set(), set()] for k in ('nombre', 'codigo')}
    for f in filas:
        fuera_api = []
        fuera_excel = []
        if f['sin_folio']:
            fuera_api.append('vale_sin_folio')
        if f['excluido']:
            fuera_api.append('distrito_excluido')
        if not f['autorizado']:
            fuera_excel.append('fuera_del_perfil')
        if f['vale_completo'] is not True:
            fuera_excel.append('vale_no_completo')
        if f['servicio'] is not False:
            fuera_excel.append('servicio' if f['servicio'] else 'producto_o_servicio_nulo')
        api, excel = not fuera_api, not fuera_excel
        if not (api or excel):
            continue
        for campo, conjuntos in unicos.items():
            valor = (f[campo] or '').strip()
            if valor:
                if api:
                    conjuntos[0].add(valor)
                if excel:
                    conjuntos[1].add(valor)
        if api:
            conteos['api'] += 1
            if f['complete'] is not True:
                conteos['api_salida_no_completa'] += 1
            if f['vale_completo'] is not True:
                conteos['api_vale_no_completo'] += 1
        if excel:
            conteos['excel'] += 1
        if api and excel:
            conteos['ambas'] += 1
            continue
        lado = 'solo_api' if api else 'solo_excel'
        conteos[lado] += 1
        motivos[lado+' / '+' + '.join(fuera_excel or fuera_api)] += 1
        fechas[lado+' / '+f['dia'].isoformat()] += 1
        for campo in ('complete', 'cancelada', 'vale_cancelado'):
            estados[f"{lado} / {campo}={f[campo]}"] += 1

    def resumen(a, b):
        return dict(api=a, excel_estimado=b, diferencia=a-b)

    salida = dict(periodo=[INICIO.isoformat(), FIN.isoformat()],
                  lineas=resumen(conteos['api'], conteos['excel']),
                  comunes=conteos['ambas'], solo_api=conteos['solo_api'],
                  solo_excel=conteos['solo_excel'],
                  motivos_combinados=dict(motivos), diferencias_por_fecha=dict(fechas),
                  estados_de_diferencias=dict(estados),
                  api_si_salida_complete=conteos['api']-conteos['api_salida_no_completa'],
                  api_si_vale_complete=conteos['api']-conteos['api_vale_no_completo'])
    for campo, (a, b) in unicos.items():
        salida[campo+'_distinto'] = dict(**resumen(len(a), len(b)),
                                        solo_api=len(a-b), solo_excel=len(b-a))
    return salida


def ejecutar():
    try:
        perfil = int(getpass('ID local del perfil usado para descargar (entrada oculta): '))
        if perfil < 1:
            raise ValueError
        resultado = diagnosticar(perfil)
    except Profile.DoesNotExist:
        print('Perfil inexistente. No se consultaron salidas.')
    except Exception:
        print('Diagnóstico interrumpido. Verifica el perfil, la conexión y los permisos.')
    else:
        print(dumps(resultado, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    ejecutar()
