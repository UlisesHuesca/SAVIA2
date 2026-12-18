from django.urls import path
from . import views
from django.conf import settings
from django.conf.urls.static import static


urlpatterns = [
    path('tesoreria/compras_por_pagar', views.compras_por_pagar, name='compras-por-pagar'),
    path('tesoreria/compras_autorizadas', views.compras_autorizadas, name='compras-autorizadas'),
    path('tesoreria/compras_autorizadas/pagos/<int:pk>/', views.compras_pagos, name='compras-pagos'),
    path('tesoreria/matriz_pagos/', views.matriz_pagos, name='matriz-pagos'),

    path('mis_comprobaciones_gasto/', views.mis_comprobaciones_gasto, name='mis-comprobaciones-gasto'),
    path('mis_comprobaciones_viatico/', views.mis_comprobaciones_viaticos, name='mis_comprobaciones_viaticos'),

    path('tesoreria/control_cuentas/', views.control_cuentas, name ='control-cuentas'),
    path('tesoreria/control_bancos/<int:pk>', views.control_bancos, name='control-bancos'),
    path('tesoreria/transferencia_cuentas/<int:pk>', views.transferencia_cuentas, name='transferencia-cuentas'),
    path('tesoreria/cargo_abono/<int:pk>', views.cargo_abono, name='cargo-abono'),
    path('tesoreria/cargo_abono_documento/<int:pk>', views.cargo_abono_documento, name='cargo-abono-documento'),
    path('tesoreria/saldo_inicial/<int:pk>', views.saldo_inicial, name='saldo-inicial'),
    path('tesoreria/matriz_facturas_nomodal/<int:pk>', views.matriz_facturas_nomodal, name='matriz-facturas-nomodal'),
    path('tesoreria/matriz_complementos/<int:pk>', views.matriz_complementos, name='matriz-complementos'),
    #path('tesoreria/factura_compra_edicion/<int:pk>',views.factura_compra_edicion,name='factura-compra-edicion' ),
    path('tesoreria/factura_nueva/<int:pk>', views.factura_nueva, name='factura-nueva'),
    path('tesoreria/complemento_nuevo/<int:pk>', views.complemento_nuevo, name='complemento-nuevo'),
    path('tesoreria/factura_eliminar/<int:pk>', views.factura_eliminar, name='factura-eliminar'),  
    path('tesoreria/complemento_eliminar/<int:pk>', views.complemento_eliminar, name='complemento-eliminar'),  
    path('tesoreria/matriz_mis_gastos/', views.mis_gastos, name='mis-gastos'),
    path('tesoreria/matriz_mis_viaticos/', views.mis_viaticos, name='mis-viaticos'),
    path('tesoreria/saldo_a_favor/<int:pk>', views.saldo_a_favor, name='saldo-a-favor'),
    path('tesoreria/edit_pago/<int:pk>', views.edit_pago, name='edit-pago'),  
    path('complemento/pdf/<int:pk>/',views.ver_complemento_pdf,name='ver-complemento-pdf'),
    path('tesoreria/edit_comprobante_pago/<int:pk>', views.edit_comprobante_pago, name='edit-comprobante-pago'),
    path('prellenar_formulario/',views.prellenar_formulario, name ='prellenar-formulario'),
    path('update_comentario_control/', views.update_comentario_control, name='update_comentario_control'),
    # La URL para el formulario de pagos masivos
    path('tesoreria/masivos/', views.mass_payment_view, name='vista_pagos_masivos'),
    path('tesoreria/layout_pagos/', views.layout_pagos, name='layout_pagos'),
    path('factura_cfdi/<int:pk>/', views.generar_cfdi, name='generar_cfdi'),
    path('mostrar-pdf/', views.mostrar_pdf, name='mostrar-pdf'),
    path('tesoreria/control_documentos/', views.control_documentos, name='control-documentos'),
    path('tesoreria/tiempo_proceso_autorizacion/', views.tiempo_proceso_autorizacion, name='tiempo-proceso-autorizacion'),
    path('actualizar_prioridad/', views.actualizar_prioridad, name='actualizar_prioridad'),
    path("cuentas/<int:pk>/estado-cuenta/subir/", views.subir_estado_cuenta, name="subir-estado-cuenta"),
    path("tesoreria/cuentas/<int:cuenta_id>/estados-cuenta/",views.estados_cuenta,name="estados-cuenta"),
    path('pago/eliminar/<int:pago_id>/', views.eliminar_pago, name='eliminar_pago'),
    path('pago/<int:pk>/marcar-spei-devuelto/',views.marcar_spei_devuelto,name='marcar-spei-devuelto'),
    path("factura/<int:pk>/subir-factura-pdf/",views.subir_factura_pdf,name="subir-factura-pdf",),
    path('matriz_ajustes_proveedor/', views.matriz_ajustes_proveedor, name='matriz-ajustes-proveedor'),
    # DEVOLUCIONES Y NOTAS DE CRÉDITO
    path('validar_devolucion_proveedor/<int:pk>/', views.validar_devolucion_proveedor, name='validar-devolucion-proveedor'),
    path('validar_saldo_favor_proveedor/<int:pk>/', views.validar_saldo_favor_proveedor, name='validar-saldo-favor-proveedor'),
    path('rechazar_ajuste_proveedor/<int:pk>/', views.rechazar_ajuste_proveedor, name='rechazar-ajuste-proveedor'),
    path('aplicar_credito/<int:pk>/<int:credito_id>/', views.aplicar_credito, name='aplicar-credito'),
    path('tesoreria/regularizaciones/', views.matriz_regularizaciones, name='matriz-regularizaciones'),
    path('tesoreria/regularizaciones/<int:pk>/autorizar/',views.autorizar_regularizacion, name='autorizar-regularizacion'),
    ]