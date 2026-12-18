from django import forms
from django.core.validators import FileExtensionValidator
from django.db.models import Q
from .models import Entrada, EntradaArticulo, Reporte_Calidad, No_Conformidad, NC_Articulo
from compras.models import ArticuloComprado

from decimal import Decimal

class EntradaArticuloForm(forms.ModelForm):
    class Meta:
        model = EntradaArticulo
        fields = ['cantidad','referencia']

class Reporte_CalidadForm(forms.ModelForm):
    autorizado = forms.BooleanField(required=False)
    class Meta:
        model = Reporte_Calidad
        fields = ['cantidad','comentarios','image','autorizado']

class NoConformidadForm(forms.ModelForm):
    class Meta:
        model = No_Conformidad
        fields = ['comentario','tipo_nc']

class NC_ArticuloForm(forms.ModelForm):
    class Meta:
        model = NC_Articulo
        fields = ['articulo_comprado','cantidad']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['articulo_comprado'].queryset = ArticuloComprado.objects.none()
        if 'articulo_comprado' in self.data:
            try:
                seleccion_actual = int(self.data.get('producto'))
                # Lógica para determinar el nuevo queryset basado en la selección actual
                self.fields['articulo_comprado'].queryset = ArticuloComprado.objects.filter(id= seleccion_actual)
            except (ValueError, TypeError):
                pass  # Manejo de errores en caso de entrada no válida

class Cierre_NCForm(forms.ModelForm):

    monto_ajuste = forms.DecimalField(required=False, max_digits=14, decimal_places=4, min_value=Decimal('0.0001'), label='Importe acordado con el proveedor',
        widget=forms.NumberInput(attrs={
            'class': 'form-control',
            'step': '0.0001',
            'placeholder': '0.00'
        })
    )
    motivo_ajuste = forms.CharField(required=False, label='Motivo de la recuperación', widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 3,
            'placeholder': 'Describe el acuerdo con el proveedor...'
        })
    )
    comprobante_ajuste = forms.FileField(required=False, label='Comprobante del ajuste', validators=[FileExtensionValidator(['pdf'])],
        widget=forms.ClearableFileInput(attrs={
            'class': 'form-control',
            'accept': '.pdf'
        })
    )

    class Meta:
        model = No_Conformidad
        fields = ['cierre']

        widgets = {
            'cierre': forms.Select(attrs={
                'class': 'form-select'
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['cierre'].required = True

        self.es_administrativa = bool(
            self.instance.tipo_nc_id
            and self.instance.tipo_nc.nombre.strip().lower() == 'administrativa'
        )

        if self.es_administrativa:

            # Limitar las resoluciones a las opciones financieras.

            self.fields['cierre'].queryset = (
                self.fields['cierre'].queryset.filter(
                    Q(nombre__iexact='regresar monto') |
                    Q(nombre__iexact='saldo a favor')
                )
            )

            # El ajuste ya contiene esta información.

            self.fields.pop('monto_ajuste', None)
            self.fields.pop('motivo_ajuste', None)
            self.fields.pop('comprobante_ajuste', None)

    def clean(self):
        cleaned_data = super().clean()

        cierre = cleaned_data.get('cierre')
        monto = cleaned_data.get('monto_ajuste')
        motivo = cleaned_data.get('motivo_ajuste')

        if not cierre:
            return cleaned_data

        nombre_cierre = str(cierre).strip().lower()

        cierres_financieros = [
            'regresar monto',
            'saldo a favor'
        ]

        if self.es_administrativa:

            if nombre_cierre not in cierres_financieros:

                self.add_error('cierre','Selecciona una resolución financiera.')

            return cleaned_data



        oc_pagada = (self.instance.oc_id and self.instance.oc.pagada)

        cierres_financieros = ['regresar monto', 'saldo a favor']

        requiere_ajuste = (oc_pagada and nombre_cierre in cierres_financieros)

        # =========================================
        # VALIDACIÓN DE RECUPERACIÓN FINANCIERA
        # =========================================

        if requiere_ajuste:

            if monto is None or monto <= 0:
                self.add_error('monto_ajuste', 'Debes indicar un importe mayor a cero.')

            if not motivo:
                self.add_error('motivo_ajuste', 'Debes indicar el motivo de la recuperación.')

        # =========================================
        # VALIDACIÓN DE CIERRES PERMITIDOS
        # =========================================

        if oc_pagada and nombre_cierre == 'material no entregado':

            self.add_error('cierre','La OC está totalmente pagada. Selecciona una resolución financiera o reactiva la entrada.')

        if not oc_pagada and nombre_cierre in cierres_financieros:

            self.add_error('cierre','Esta resolución financiera únicamente está disponible para OC totalmente pagadas.')

        return cleaned_data
