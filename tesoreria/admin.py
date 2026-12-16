from django.contrib import admin
from .models import (Cuenta, Pago, Facturas, Comprobante_saldo_favor, Tipo_Pago, Saldo_Cuenta, Complemento_Pago, AplicacionCredito,
                     EstadoCuenta, AjusteProveedor)
from user.models import Profile
from simple_history.admin import SimpleHistoryAdmin

class CuentaAdmin(admin.ModelAdmin):
    list_display = ('cuenta','banco','distrito','encargado','status')
    raw_id_fields = ('encargado','visor',)
    filter_horizontal = ('visores',)
    search_fields = ['cuenta','encargado__staff__staff__first_name']

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name == 'visores':
            kwargs['queryset'] = Profile.objects.order_by(
                'staff__staff__first_name',
                'staff__staff__last_name',
            )

        return super().formfield_for_manytomany(db_field, request, **kwargs,)

class PagoAdmin(admin.ModelAdmin):
    list_display = ('id','oc','gasto','viatico','tesorero','monto', 'hecho','tipo','cuenta','pagado_real','distrito','control_documentos')
    #list_filter = ('familia',)
    search_fields = ['id','hecho','oc__folio','viatico__folio', 'gasto__folio','cuenta__cuenta','monto']
    raw_id_fields = ('oc','gasto','viatico','tesorero',)


class FacturasAdmin(admin.ModelAdmin):
    search_fields = ['oc__folio','id','uuid']
    raw_id_fields = ('oc',)
    list_display = ('id','oc','factura_pdf')

class ComplementosAdmin(admin.ModelAdmin):
    search_fields = ['id','uuid','facturas__uuid']
    raw_id_fields = ('facturas','subido_por','validado_por')
    list_display = ('id','complemento_pdf','hecho')

class TipoPagoAdmin(admin.ModelAdmin):
    search_fields = ['nombre']
    list_display = ('id','nombre')

class Saldo_Cuenta_Admin(admin.ModelAdmin):
    search_fields = ['cuenta__cuenta']
    list_display = ('id','cuenta','monto_inicial','fecha_inicial')



# Register your models here.
admin.site.register(Cuenta, CuentaAdmin)

admin.site.register(Complemento_Pago, ComplementosAdmin)

admin.site.register(Facturas, FacturasAdmin)

admin.site.register(Pago, PagoAdmin)

admin.site.register(Comprobante_saldo_favor)

admin.site.register(Tipo_Pago, TipoPagoAdmin)

admin.site.register(Saldo_Cuenta, Saldo_Cuenta_Admin)

admin.site.register(EstadoCuenta)

#Nuevos estilos de registro en el admin
@admin.register(AjusteProveedor)
class AjusteProveedorAdmin(admin.ModelAdmin):

    list_display = ('id', 'oc', 'nc', 'origen', 'tipo', 'monto', 'esta_aprobado', 'creado_por', 'creado_en', 'aprobado_por', 'pago',)
    list_filter = ('origen', 'tipo','esta_aprobado', 'creado_en',)
    search_fields = ('oc__folio','nc__id','motivo',)
    raw_id_fields = ('oc','creado_por','cfdi','pago')
    ordering = ('-id',)

@admin.register(AplicacionCredito)
class AplicacionCreditoAdmin(SimpleHistoryAdmin):

    list_display = ('id','ajuste','oc','monto', 'aplicado_por', 'aplicado_en', 'cancelado',)
    list_filter = ('cancelado','aplicado_en',)
    search_fields = ('ajuste__oc__folio','oc__folio','comentario',)
    raw_id_fields = ('oc',)

    ordering = ('-id',)