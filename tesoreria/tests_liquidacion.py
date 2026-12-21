from decimal import Decimal
from unittest import TestCase

from .liquidacion import evaluar_liquidacion_pago


class LiquidacionPagoTests(TestCase):
    def evaluar(self, nuevo_pago, credito):
        return evaluar_liquidacion_pago(
            Decimal("10000.00"),
            Decimal("7000.00") + Decimal(nuevo_pago),
            Decimal(credito),
            Decimal("0.20"),
        )

    def test_credito_y_transferencia_final_liquidan_la_oc(self):
        self.assertEqual(self.evaluar("2000.00", "1000.00"), (True, True))

    def test_pago_y_credito_insuficientes(self):
        self.assertEqual(self.evaluar("1500.00", "1000.00"), (True, False))

    def test_no_admite_transferencia_que_excede_remanente(self):
        self.assertEqual(self.evaluar("2500.00", "1000.00"), (False, False))

    def test_oc_sin_credito(self):
        self.assertEqual(self.evaluar("3000.00", "0.00"), (True, True))
        self.assertEqual(self.evaluar("2000.00", "0.00"), (True, False))

    def test_respeta_tolerancia(self):
        self.assertEqual(self.evaluar("1999.80", "1000.00"), (True, True))
        self.assertEqual(self.evaluar("2000.20", "1000.00"), (True, True))
        self.assertEqual(self.evaluar("2000.21", "1000.00"), (False, False))



class RegularizacionPagoTests(TestCase):
    def test_limite_administrativo_exacto(self):
        def evaluar(banco, ajuste):
            return evaluar_liquidacion_pago(
                Decimal('6000'), Decimal(banco), Decimal('0'), Decimal('0.20'), Decimal(ajuste),
            )
        self.assertEqual(evaluar('7000', '1000'), (True, True))
        self.assertEqual(evaluar('7000.01', '1000'), (False, False))
        self.assertEqual(evaluar('6400', '0'), (False, False))

    def test_sin_pago_no_hay_saldo_aunque_exista_credito_entrante(self):
        from .liquidacion import distribuir_excedente
        self.assertEqual(distribuir_excedente(
            Decimal('6000'), Decimal('0'), Decimal('7000'), Decimal('0'), {}, [(1, Decimal('1000'))],
        ), {1: Decimal('0')})

    def test_saldo_compartido_descuenta_abono_y_credito_aplicado(self):
        from .liquidacion import distribuir_excedente
        self.assertEqual(distribuir_excedente(
            Decimal('6000'), Decimal('6400'), Decimal('0'), Decimal('150'),
            {1: Decimal('25')}, [(1, Decimal('200')), (2, Decimal('1000'))],
        ), {1: Decimal('175'), 2: Decimal('50')})

    def test_conversion_usa_tc_del_movimiento(self):
        from .liquidacion import importe_bancario_en_moneda_oc
        self.assertEqual(importe_bancario_en_moneda_oc(Decimal('2000'), 'PESOS', 'DOLARES', Decimal('20')), Decimal('100'))
        self.assertIsNone(importe_bancario_en_moneda_oc(Decimal('2000'), 'PESOS', 'DOLARES', None))
        self.assertIsNone(importe_bancario_en_moneda_oc(Decimal('2000'), 'REAIS', 'DOLARES', Decimal('20')))
