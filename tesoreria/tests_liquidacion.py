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
