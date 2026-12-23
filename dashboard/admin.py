from django.contrib import admin
from django import forms
from simple_history.admin import SimpleHistoryAdmin
from .models import Product, Order, Familia, Unidad, Subfamilia, Marca, Inventario, ArticulosOrdenados, ArticulosparaSurtir, Products_Batch, Tipo_Orden, Inventario_Batch, Activo, Estatus_Activo
from .models import Producto_Calidad, Requerimiento_Calidad, Tipo_Requerimiento, PriceRefChange, Tipo_Activo
from compras.models import Proveedor_Batch
# Esta línea es para cambiarle el nombre al sitio administrador por default (Django administration)
admin.site.site_header = 'SAVIA 2.0 | Administración'


# Esta es la configuración para que sucedan dos cosas una que se muestre en forma tabular en 'administration' que nos salgan filtros
class ProductAdmin(admin.ModelAdmin):
    list_display = ('id','nombre','familia', 'codigo')
    list_filter = ('familia',)
    search_fields = ['id','nombre']

class Tipo_Activo_Admin(admin.ModelAdmin):
    list_display = ('id','nombre',)
    list_filter = ('nombre',)
    search_fields = ['nombre']

class Estatus_Activo_Admin(admin.ModelAdmin):
    list_display = ('id','nombre',)
   


class InventarioAdmin(SimpleHistoryAdmin):
    list_display = ('id','producto','cantidad','cantidad_apartada','price','minimo','distrito')
    list_filter = ('producto',)
    history_list_display = ('status')
    search_fields = ['producto__nombre']
    raw_id_fields = ('producto',) 

class ActivoAdmin(admin.ModelAdmin):
    list_display = ('id','eco_unidad','tipo_activo','serie','cuenta_contable','factura_interna','completo','estatus')
    search_fields = ['eco_unidad']
    raw_id_fields = ('activo','responsable','modified_by','creado_por','entrada_articulo')

class ArticulosOrdenadosAdmin(admin.ModelAdmin):
    list_display = ('id','orden','producto','cantidad')
    search_fields = ['producto__producto__nombre', 'producto__producto__codigo','orden__folio']
    raw_id_fields = ('producto','orden',) 

class ArticulosparaSurtirAdminForm(forms.ModelForm):
    class Meta:
        model = ArticulosparaSurtir
        fields = "__all__"

    def clean(self):
        datos = super().clean()
        articulo = datos.get("articulos")
        cantidad = datos.get("cantidad")
        requisitar = datos.get("cantidad_requisitar")
        if (articulo and articulo.orden.tipo.tipo == "normal"
                and cantidad is not None and requisitar is not None
                and set(self.changed_data) & {"articulos", "cantidad", "cantidad_requisitar", "surtir", "requisitar"}):
            from requisiciones.saldos_surtimiento import saldo_demanda

            restante = articulo.cantidad
            if self.instance.pk:
                restante -= self.instance.articulos.cantidad - saldo_demanda(self.instance)
            if cantidad < 0 or requisitar < 0 or cantidad + requisitar > restante:
                raise forms.ValidationError(
                    "El apartado y la cantidad por requisitar exceden el saldo de la solicitud. "
                    "Concilia el inventario y los movimientos antes de cambiar estas cantidades."
                )
            if datos.get("surtir") and articulo.producto.producto.servicio:
                raise forms.ValidationError("Los servicios no se surten desde almacén.")
        return datos


class ArticulosparaSurtirAdmin(admin.ModelAdmin):
    form = ArticulosparaSurtirAdminForm
    list_display = ('id','articulos','cantidad', 'surtir','requisitar','cantidad_requisitar','salida','precio','seleccionado','seleccionado_salida')
    search_fields = ['articulos__orden__folio','articulos__producto__producto__nombre','articulos__orden__distrito__nombre']
    raw_id_fields = ('articulos','seleccionado_por')

class OrderAdmin(admin.ModelAdmin):
    list_display = ('id','folio','staff','proyecto','subproyecto','tipo','approved_at','requisitado','requisitar')
    search_fields = ['folio','distrito__nombre']
    raw_id_fields = ('staff','proyecto','subproyecto','superintendente','supervisor','activo',)


class SubfamiliaAdmin(admin.ModelAdmin):
    list_display = ('id','nombre','familia')

class MarcaAdmin(admin.ModelAdmin):
    search_fields = ['nombre']

class PrecioRefAdmin(admin.ModelAdmin):
    list_display = ('id','product','solicitado_en')
    raw_id_fields = ('product','solicitado_por','autorizado_por')
# Register your models here.
admin.site.register(Familia)

admin.site.register(Subfamilia,SubfamiliaAdmin)

admin.site.register(Unidad)

admin.site.register(Product, ProductAdmin)

admin.site.register(Order, OrderAdmin)

admin.site.register(Marca, MarcaAdmin)

admin.site.register(Inventario, InventarioAdmin)

admin.site.register(ArticulosOrdenados, ArticulosOrdenadosAdmin)

admin.site.register(ArticulosparaSurtir, ArticulosparaSurtirAdmin)

admin.site.register(Products_Batch)

admin.site.register(Inventario_Batch)

admin.site.register(Proveedor_Batch)

admin.site.register(Tipo_Orden)

admin.site.register(Activo, ActivoAdmin)

admin.site.register(Estatus_Activo, Estatus_Activo_Admin)

admin.site.register(Producto_Calidad)

admin.site.register(Requerimiento_Calidad)

admin.site.register(Tipo_Requerimiento)

admin.site.register(PriceRefChange, PrecioRefAdmin)

admin.site.register(Tipo_Activo, Tipo_Activo_Admin)