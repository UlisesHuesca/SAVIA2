from django import forms
from .models import Pago, Facturas, Cuenta
from compras.models import Compra
from gastos.models import Solicitud_Gasto
from viaticos.models import Solicitud_Viatico
from tesoreria.models import Comprobante_saldo_favor, Saldo_Cuenta, EstadoCuenta, AjusteProveedor

class PagoForm(forms.ModelForm):
    class Meta:
        model = Pago
        fields = ['monto','comprobante_pago','tipo_de_cambio','cuenta','pagado_real','pagado_hora']
    
    def __init__(self,*args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['cuenta'].queryset = Cuenta.objects.none()

        if 'cuenta' in self.data:
            try:
                seleccion_actual = int(self.data.get('cuenta'))
                # Lógica para determinar el nuevo queryset basado en la selección actual
                self.fields['cuenta'].queryset = Cuenta.objects.filter(id= seleccion_actual)
            except (ValueError, TypeError):
                pass  # Manejo de errores en caso de entrada no válida

class Facturas_Form(forms.ModelForm):
    class Meta:
        model = Facturas
        fields = ['factura_pdf','factura_xml','comentario']

class Facturas_Completas_Form(forms.ModelForm):
    class Meta:
        model = Compra
        fields = ['facturas_completas']

class FacturaPDFForm(forms.ModelForm):
    class Meta:
        model = Facturas
        fields = ["factura_pdf"]
        widgets = {
            "factura_pdf": forms.ClearableFileInput(attrs={"accept": "application/pdf"}),
        }

    def clean_factura_pdf(self):
        archivo = self.cleaned_data.get("factura_pdf")
        if archivo and not archivo.name.lower().endswith(".pdf"):
            raise forms.ValidationError("El archivo debe ser un PDF.")
        return archivo

class Facturas_Gastos_Form(forms.ModelForm):
    class Meta:
        model = Solicitud_Gasto
        fields = ['facturas_completas']

class Facturas_Viaticos_Form(forms.ModelForm):
    class Meta:
        model = Solicitud_Viatico
        fields = ['facturas_completas']

class Saldo_Form(forms.ModelForm):
    class Meta:
        model = Comprobante_saldo_favor
        fields = ['comprobante_pdf','comprobante_xml','comentario']

class CompraSaldo_Form(forms.ModelForm):
    class Meta:
        model = Compra
        fields = ['saldo_a_favor']

class ComprobanteForm(forms.ModelForm):
    class Meta:
        model = Pago
        fields = ['comprobante_pago']


class TxtForm(forms.ModelForm):
    class Meta:
        model = Pago
        fields = ['monto','cuenta']
    

class Cargo_Abono_Form(forms.ModelForm):
    class Meta:
        model = Pago
        fields = ['monto','cuenta','pagado_real', 'comentario', 'comprobante_pago']
        #fields = ['monto','cuenta','pagado_real','comprobante_pago','tipo_de_cambio',] los fields del pago normal
    
    def __init__(self,*args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['cuenta'].queryset = Cuenta.objects.none()

        if 'cuenta' in self.data:
            try:
                seleccion_actual = int(self.data.get('cuenta'))
                # Lógica para determinar el nuevo queryset basado en la selección actual
                self.fields['cuenta'].queryset = Cuenta.objects.filter(id= seleccion_actual)
            except (ValueError, TypeError):
                pass  # Manejo de errores en caso de entrada no válida   #def __init__(self,*args, **kwargs):

class Cargo_Abono_Tipo_Form(forms.ModelForm):
    class Meta:
        model = Pago
        fields = ['monto','pagado_real', 'tipo', 'comentario','comprobante_pago','empresa_beneficiario','distrito',]
        #fields = ['monto','cuenta','pagado_real','comprobante_pago','tipo_de_cambio',] los fields del pago normal
    
class Cargo_Abono_No_Documento_Form(forms.ModelForm):
    class Meta:
        model = Pago
        fields = ['monto','pagado_real', 'tipo', 'comentario','empresa_beneficiario','distrito']
        #fields = ['monto','cuenta','pagado_real','comprobante_pago','tipo_de_cambio',] los fields del pago normal   

class Saldo_Inicial_Form(forms.ModelForm):
    class Meta:
        model = Saldo_Cuenta
        fields = ['monto_inicial','comentario','fecha_inicial'] #Quito cuenta porque estaría relacionada con el pk de la cuenta que estamos viendo
    

class Transferencia_Form(forms.ModelForm):
    class Meta:
        model = Pago
        fields = ['cuenta']

class UploadFileForm(forms.Form):
    factura_pdf = forms.FileField(required=False)
    factura_xml = forms.FileField(required=False)

class UploadComplementoForm(forms.Form):
    complemento_pdf = forms.FileField(required=False)
    complemento_xml = forms.FileField(required=False)

class EstadoCuentaForm(forms.ModelForm):
    periodo = forms.DateField(
        widget=forms.DateInput(
            attrs={
                "type": "month",
                "class": "form-control",
                "placeholder": "MM-YYYY",
            },
            format="%Y-%m",
        ),
        input_formats=["%Y-%m"],
        required=True,
        help_text="Selecciona mes y año",
        label="Periodo",
    )

    class Meta:
        model = EstadoCuenta
        fields = ['archivo_pdf','comentario','periodo','tipo']

    def clean_periodo(self):
        """
        Convierte YYYY-MM → YYYY-MM-01
        """
        periodo = self.cleaned_data["periodo"]
        return periodo.replace(day=1)

class AjusteProveedorForm(forms.ModelForm):

    class Meta:
        model = AjusteProveedor

        fields = ['oc', 'nc', 'origen', 'tipo', 'monto', 'motivo', 'comprobante_pdf',]

        widgets = {
            'oc': forms.Select(attrs={
                'class': 'form-select'
            }),
            'nc': forms.Select(attrs={
                'class': 'form-select'
            }),
            'origen': forms.Select(attrs={
                'class': 'form-select'
            }),
            'tipo': forms.Select(attrs={
                'class': 'form-select'
            }),
            'monto': forms.NumberInput(attrs={
                'class': 'form-control',
                'step': '0.0001'
            }),
            'motivo': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3
            }),
            'comprobante_pdf': forms.ClearableFileInput(attrs={
                'class': 'form-control',
                'accept': '.pdf'
            }),
        }

    def clean(self):

        cleaned_data = super().clean()

        origen = cleaned_data.get('origen')
        nc = cleaned_data.get('nc')

        if origen == 'NO_CONFORMIDAD' and not nc:

            self.add_error(
                'nc',
                'Debes seleccionar una No Conformidad.'
            )

        return cleaned_data

class AjusteProveedorAdministrativoForm(AjusteProveedorForm):

    class Meta(AjusteProveedorForm.Meta):

        fields = ['monto', 'motivo', 'comprobante_pdf',]

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        self.fields['monto'].widget.attrs.update({
            'placeholder': '0.00',
            'min': '0.0001',
        })

        self.fields['motivo'].widget.attrs.update({
            'placeholder': (
                'Describa el motivo por el cual se realizó '
                'un pago excedente al proveedor...'
            ),
            'rows': 4,
        })


class DevolucionProveedorForm(forms.ModelForm):

    class Meta:
        model = Pago

        fields = ['cuenta', 'pagado_real', 'comentario', 'comprobante_pago',]

        widgets = {
            'cuenta': forms.Select(attrs={
                'class': 'form-select',
            }),
            'pagado_real': forms.DateInput(attrs={
                'class': 'form-control',
                'type': 'date',
            }),
            'comentario': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
            }),
            'comprobante_pago': forms.ClearableFileInput(attrs={
                'class': 'form-control',
                'accept': '.pdf',
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['cuenta'].required = True
        self.fields['pagado_real'].required = True
        self.fields['comprobante_pago'].required = False
        self.fields['comentario'].required = False

class SaldoFavorProveedorForm(forms.ModelForm):

    class Meta:
        model = AjusteProveedor

        fields = ['comentarios', 'comprobante_pdf',]

        widgets = {
            'comentarios': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Comentarios de Tesorería',
            }),

            'comprobante_pdf': forms.ClearableFileInput(attrs={
                'class': 'form-control',
                'accept': '.pdf',
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['comentarios'].required = False
        self.fields['comprobante_pdf'].required = False