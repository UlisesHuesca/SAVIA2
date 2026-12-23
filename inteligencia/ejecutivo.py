"""Indicadores de SAVIA BI para una lectura voluntaria con OpenAI."""
import json
from collections import Counter
from datetime import date

import requests
from django.conf import settings
from django.core import signing

from .orquestador import tramos


def disponible():
    return bool(settings.SAVIA_IA_KEY and settings.SAVIA_IA_MODEL)


def porcentaje(n, total):
    return round(float(n * 100 / total), 2) if total else None


def segmento(filas):
    lineas = sum(r["lineas"] for r in filas)
    importe = sum(r["costo"] for r in filas)
    valoradas = lineas - sum(r["faltan"] for r in filas)
    return dict(lineas=lineas, lineas_valoradas=valoradas,
                importe_identificado_mxn=str(importe),
                mxn_por_linea_valorada=str(round(importe / valoradas, 2)) if valoradas else None)


def contraste(destino, principales, universo):
    # Misma base de líneas valoradas para los dos porcentajes.
    parte, base = segmento(principales), segmento(universo)
    destino["principales"] = parte
    destino["universo_comparable"] = base
    importe = sum(r["costo"] for r in universo)
    if importe and parte["lineas_valoradas"]:
        destino["porcentaje_costo_en_universo"] = porcentaje(
            sum(r["costo"] for r in principales), importe)
        destino["porcentaje_lineas_valoradas_en_universo"] = porcentaje(
            parte["lineas_valoradas"], base["lineas_valoradas"])


def indicadores(d, herramienta, medida):
    # Lista positiva. Nunca serializar filas, nombres, vales, avisos libres ni identificadores.
    rows = d["filas"]
    x = dict(herramienta=herramienta, medida=medida, inicio=d["inicio"], fin=d["fin"],
             lineas=d["lineas"], grupos=len(rows), advertencias=bool(d["avisos"]))
    total = d["lineas"]
    if medida == "costo":
        total = d["importe_conocido"]
        x.update(costo_identificado_mxn=str(total), lineas_sin_costo=len(d["excluidas"]))
    if not rows and not d.get("sin_asignar"):
        return x
    if herramienta in ("activos", "materiales"):
        candidatos = rows
        x.pop("grupos")
        if herramienta == "activos":
            x["activos_con_salidas"] = len(candidatos)
            aparte = d["sin_asignar"]
            sin = [r for r in aparte if not r["activo"]]
            servicios = [r for r in aparte if r["activo"]]
            for clave, grupo in (("sin_vinculo",sin), ("servicios_generales",servicios),
                                 ("sin_asignar",aparte)):
                n = sum(r["lineas"] for r in grupo)
                x[clave] = dict(lineas=n, porcentaje_lineas=porcentaje(n,d["lineas"]))
                if medida=="costo":
                    valor = sum(r["costo"] for r in grupo)
                    x[clave].update(costo_identificado_mxn=str(valor),
                        porcentaje_costo=porcentaje(valor,total), sin_valorar=sum(r["faltan"] for r in grupo))
        else:
            x["materiales_con_salidas"] = len(rows)
        if medida=="costo":
            universo = candidatos
            if herramienta == "activos":
                x["operacion_con_activo"] = segmento(universo)
                x["operacion_sin_asignar"] = segmento(aparte)
            candidatos = [r for r in candidatos if r["costo"]>0]
        top = candidatos[:3]
        if top:
            x.update(filas_principales=len(top), maximo=str(top[0][medida]),
                     empate_en_maximo=sum(r[medida]==top[0][medida] for r in candidatos)>1,
                     empate_en_corte=len(candidatos)>3 and candidatos[3][medida]==top[2][medida],
                     porcentaje_lineas_principales=porcentaje(sum(r["lineas"] for r in top),d["lineas"]))
            if medida=="costo":
                x["porcentaje_costo_principales"] = porcentaje(sum(r["costo"] for r in top), total)
                x["contraste"] = {}
                contraste(x["contraste"], top, universo)
    elif herramienta == "pareto":
        validos = [r for r in rows if "acum_"+medida in r]
        corte = [r for r in validos if r["corte_"+medida]]
        if corte:
            if medida == "costo":
                x["contraste"] = {}
                contraste(x["contraste"], corte, rows)
            x.update(materiales_elegibles=len(validos), materiales_corte=len(corte),
                     porcentaje_materiales=porcentaje(len(corte),len(validos)),
                     porcentaje_acumulado=porcentaje(corte[-1]["acum_"+medida],total))
    elif herramienta == "evolucion":
        fechas = tramos(date.fromisoformat(d["inicio"]), date.fromisoformat(d["fin"]), d["costos"])
        x["serie"] = [dict(desde=a.isoformat(), hasta=b.isoformat(), valor=str(r[medida]),
                           lineas=r["lineas"], sin_valorar=r.get("faltan",0))
                      for r,(a,b) in zip(rows,fechas,strict=True)]
    elif herramienta == "recurrencia":
        x["materiales_por_meses_con_salida"] = dict(Counter(r["meses"] for r in rows))
    elif herramienta == "cantidad":
        grupos = {}
        for r in rows:
            if r["unidad"] and r["cantidad"] is not None:
                grupos.setdefault(r["unidad"], []).append(r["cantidad"])
        x["unidades_distintas"] = len(grupos)
        x["sin_unidad"] = sum(not r["unidad"] for r in rows)
        x["lineas_unidad_catalogo"] = d["respaldo"]
        x["concentracion_por_unidad"] = [
            dict(materiales=len(v), porcentaje_del_mayor=porcentaje(max(v),sum(v)))
            for v in list(grupos.values())[:3]]
    return x


def firmar(datos, args, token):
    return signing.dumps(indicadores(datos, *args[:2]), salt="bi.lectura."+token, compress=True)


def recuperar(fichas, token, costos):
    if type(fichas) is not list or not 1 <= len(fichas) <= 4:
        raise ValueError
    salida = []
    for i, firma in enumerate(fichas, 1):
        if type(firma) is not str or not firma.isascii() or len(firma)>7000:
            raise ValueError
        x = signing.loads(firma, salt="bi.lectura."+token, max_age=3600)
        if x["medida"]=="costo" and not costos:
            raise PermissionError
        salida.append(dict(tarjeta=i, **x))
    return salida


INSTRUCCIONES = """Actúa como ingeniero industrial que asesora a responsables de almacén, mantenimiento y compras.
Escribe en español de México, directo y sin jerga informática. El lector decide dónde dedicar
tiempo y recursos. Empieza con la decisión que más importa y explica en menos de 100 palabras
qué contraste la justifica. Distingue hipótesis de hechos. Si hay varias perspectivas compatibles,
relaciónalas. Nunca enumeres tarjetas, campos, filas, empates ni advertencias en la prosa.
Los números de las tarjetas van solo en tarjetas, para enlazar la evidencia.

Ofrece de una a tres decisiones distintas, ordenadas por relevancia. Una buena basta.
En accion indica un paso operativo realizable y quién podría ejecutarlo. En evidencia usa
una o dos cifras con su base y explica la implicación. En seguimiento identifica el indicador
y qué resultado permitiría elegir entre dos cursos de acción. No inventes umbrales.
No aconsejes revisar datos, completar precios, validar máximos, comprobar porcentajes,
clasificar registros o auditar vales. Si solo hay una perspectiva, no fuerces comparaciones.
Reserva limitacion para una frase breve sobre el alcance de la decisión o la valoración parcial.
Si faltan precios, usa el término costo identificado. Nunca valores faltantes en cero.

Criterios de negocio según la información disponible:
- Activos. Distingue el gasto del almacén de lo atribuible a equipos. Sin asignar incluye
sin_vinculo y servicios_generales. No es un activo ni prueba un error. Cuando domina, explica
cuánto puede abordar una estrategia centrada en equipos. Para el resto sugiere segmentar por
familia de material o tipo de trabajo antes de decidir compras. Para equipos considera consumo
por hora operada o por intervención antes de proponer mantenimiento. No deduzcas fallas.
- Costos. En contraste, el universo comparable son solo activos específicos en Activos y todos
los materiales en Materiales o Pareto. Contrasta participación en costo y participación en líneas
valoradas para distinguir concentración económica de movimiento. El costo medio por línea
depende de la mezcla y de las cantidades, no equivale al precio unitario ni mide eficiencia.
Los principales son hasta tres por medida, salvo Pareto donde son los del corte completo.
- Pareto. Usa el tamaño del conjunto que concentra el gasto para elegir una estrategia de
abastecimiento focalizada o por familias. No confundas el 80 % de costo con el 80 % de líneas.
- Evolución. Distingue picos aislados de cambios sostenidos solo en intervalos comparables y
completos. Una serie corta no demuestra estacionalidad. Líneas no son unidades ni viajes.
- Recurrencia. Distingue demanda repetida de esporádica. Para decidir reposición considera
plazo de entrega, criticidad y existencias. No fijes compras con la frecuencia solamente.
- Cantidades. Interpreta la concentración dentro de cada unidad anónima sin sumar unidades.
Nunca sumes gráficos, supongas que dos rankings contienen los mismos elementos ni mezcles
periodos distintos. Usa solo los agregados recibidos, sin inventar causas, nombres, metas,
ahorros, proyecciones ni cifras. Si no hay base para decidir, plantea un estudio operativo
acotado y el criterio que permitiría decidir. Texto plano, sin Markdown."""


def objeto(**props):
    return dict(type="object", properties=props, required=list(props), additionalProperties=False)


def analizar(fichas, meta):
    texto = {"type":"string"}
    refs = dict(type="array", items=dict(type="integer", enum=list(range(1,len(fichas)+1))))
    accion = objeto(accion=texto, evidencia=texto, seguimiento=texto, tarjetas=refs)
    schema = objeto(resumen=texto, recomendaciones=dict(type="array", items=accion), limitacion=texto)
    formato = dict(type="json_schema", name="analisis_almacen", strict=True, schema=schema)
    response = requests.post("https://api.openai.com/v1/responses",
        headers={"Authorization":"Bearer "+settings.SAVIA_IA_KEY},
        json=dict(model=settings.SAVIA_IA_MODEL, store=False, instructions=INSTRUCCIONES,
                  input=json.dumps(fichas,ensure_ascii=False), text=dict(format=formato),
                  max_output_tokens=3000), timeout=(5,60), allow_redirects=False)
    meta["http"] = response.status_code
    if response.status_code != 200:
        raise RuntimeError("Proveedor no disponible")
    body = response.json()
    meta["tokens"] = (body.get("usage") or {}).get("total_tokens")
    if body.get("status") != "completed":
        raise ValueError
    bloques = [p for m in body["output"] if m["type"]=="message" for p in m["content"]]
    if len(bloques)!=1 or bloques[0]["type"]!="output_text":
        raise ValueError
    result = json.loads(bloques[0]["text"])
    def frase(v):
        if not isinstance(v,str) or not v.strip() or len(v)>1600:
            raise ValueError
        return v.strip()
    acciones = result["recomendaciones"]
    if not isinstance(acciones,list) or not 1<=len(acciones)<=3:
        raise ValueError
    validadas = []
    for a in acciones:
        ids = a["tarjetas"]
        if not isinstance(ids,list) or not ids or not all(type(i) is int and 1<=i<=len(fichas) for i in ids):
            raise ValueError
        validadas.append(dict(accion=frase(a["accion"]), evidencia=frase(a["evidencia"]),
                              seguimiento=frase(a["seguimiento"]), tarjetas=sorted(set(ids))))
    return dict(resumen=frase(result["resumen"]), recomendaciones=validadas,
                limitacion=frase(result["limitacion"]))
