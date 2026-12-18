from decimal import Decimal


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