def evaluar_liquidacion_pago(costo_oc, total_bancario, creditos_aplicados, tolerancia):
    """Indica si cabe el pago y si liquida la OC, en la moneda de la orden."""
    total_liquidado = total_bancario + creditos_aplicados
    admite_pago = total_liquidado <= costo_oc + tolerancia
    oc_liquidada = admite_pago and abs(costo_oc - total_liquidado) <= tolerancia
    return admite_pago, oc_liquidada
