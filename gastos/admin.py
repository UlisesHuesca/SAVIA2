from django.contrib import admin
from .models import Solicitud_Gasto, Articulo_Gasto, Tipo_Gasto, Entrada_Gasto_Ajuste, Conceptos_Entradas, Factura, Porcentaje_iva, ValeRosa, TipoArchivoSoporte, ArchivoSoporte
from .models import CodigoSATPermitido
# Register your models here.
class Solicitud_Gasto_Admin(admin.ModelAdmin):
    list_display = ('id','created_at','folio','staff','colaborador', 'superintendente','pagada','tipo')
    raw_id_fields = ('staff','colaborador','superintendente','proveedor','autorizado_por2','manda_pago','persona_cierre','verificacion_facturas') 
    search_fields = ('folio','id','staff__staff__staff__first_name')

class Conceptos_Entradas_Admin(admin.ModelAdmin):
    list_display =('id', 'concepto_material', 'entrada',)
    raw_id_fields = ('concepto_material',)


class Articulo_Gasto_Admin(admin.ModelAdmin):
    list_display =('id','gasto','staff','proyecto', 'subproyecto','producto','comentario','created_at', 'validacion')
    raw_id_fields = ('gasto','staff','producto','proyecto','subproyecto')
    search_fields = ('gasto__folio','producto__nombre')

class Entrada_Gasto_Ajuste_Admin(admin.ModelAdmin):
    list_display =('id','gasto','almacenista','completo')
    raw_id_fields = ('gasto','almacenista')

class Factura_Admin(admin.ModelAdmin):
    list_display = ('id','solicitud_gasto', 'fecha_subida', 'archivo_pdf', 'archivo_xml','uuid','hecho','autorizada')   
    raw_id_fields = ('solicitud_gasto',) 
    search_fields = ('id','solicitud_gasto__id', 'solicitud_gasto__folio','uuid')

class Tipo_Admin(admin.ModelAdmin):
    list_display = ('id','tipo', 'familia')   
    search_fields = ('id','familia')

class Vale_Rosa_Admin(admin.ModelAdmin):
    raw_id_fields = ('creado_por','aprobado_por') 
    list_display = ('id','gasto','viatico', 'creado_por','aprobado_por','esta_aprobado','color')   

class CodigoSATPermitidoAdmin(admin.ModelAdmin):
    list_display = ("codigo","concepto","gasto","viatico",)
    list_filter = ("gasto", "viatico")
    search_fields = ("codigo", "concepto")
    list_editable = ("gasto", "viatico")
    list_per_page = 50

admin.site.register(Solicitud_Gasto, Solicitud_Gasto_Admin)

admin.site.register(Articulo_Gasto, Articulo_Gasto_Admin)

admin.site.register(Tipo_Gasto, Tipo_Admin)

admin.site.register(Entrada_Gasto_Ajuste, Entrada_Gasto_Ajuste_Admin)

admin.site.register(Conceptos_Entradas, Conceptos_Entradas_Admin)

admin.site.register(Factura, Factura_Admin)

admin.site.register(Porcentaje_iva)

admin.site.register(ValeRosa, Vale_Rosa_Admin)

admin.site.register(TipoArchivoSoporte)

admin.site.register(ArchivoSoporte)

admin.site.register(CodigoSATPermitido, CodigoSATPermitidoAdmin)