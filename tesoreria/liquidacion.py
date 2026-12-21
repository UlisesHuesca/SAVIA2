from decimal import Decimal, ROUND_DOWN


def evaluar_liquidacion_pago(costo_oc, total_bancario, creditos_aplicados, tolerancia, ajustes_administrativos=Decimal('0.00')):
    """
    Determina si se admite el registro del pago
    y si la obligación comercial está liquidada.

    Todos los montos deben estar expresados
    en la moneda de la OC.
    """

    total_liquidado = total_bancario + creditos_aplicados

    limite_autorizado = costo_oc + ajustes_administrativos

    if ajustes_administrativos > 0:
        # El excedente administrativo no puede superar
        # el monto expresamente autorizado.
        admite_pago = total_liquidado <= limite_autorizado
    else:
        # Comportamiento original.
        admite_pago = total_liquidado <= costo_oc + tolerancia

    oc_liquidada = (admite_pago and total_liquidado >= costo_oc - tolerancia)

    return admite_pago, oc_liquidada

CERO = Decimal('0')
UNIDAD_REGISTRO = Decimal('0.0001')


def importe_bancario_en_moneda_oc(monto, moneda_cuenta, moneda_oc, tipo_de_cambio):
    if monto is None or monto <= 0 or not moneda_cuenta or not moneda_oc:
        return None
    if moneda_cuenta == moneda_oc:
        return monto
    if moneda_oc == 'DOLARES' and moneda_cuenta == 'PESOS' and tipo_de_cambio and tipo_de_cambio > 0:
        return monto / tipo_de_cambio
    return None


def distribuir_excedente(costo, pagos, creditos_entrada, abonos, aplicados, ajustes):
    """Asigna saldo por folio de ajuste, descontando primero todo lo recuperado.

    ajustes: pares (id, monto aprobado) en orden de prioridad.
    aplicados: importes no cancelados por ajuste origen, incluso si ese
    ajuste ya no es candidato para nuevas recuperaciones.
    """
    obligacion = max(CERO, costo - creditos_entrada)
    bolsa = max(CERO, pagos - obligacion - abonos - sum(aplicados.values(), CERO))
    resultado = {}
    for ajuste_id, autorizado in ajustes:
        pendiente = max(CERO, autorizado - aplicados.get(ajuste_id, CERO))
        saldo = min(bolsa, pendiente).quantize(UNIDAD_REGISTRO, rounding=ROUND_DOWN)
        resultado[ajuste_id] = saldo
        bolsa -= saldo
    return resultado
