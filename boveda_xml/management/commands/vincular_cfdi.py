import os
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from boveda_xml.models import CFDI
from tesoreria.models import Facturas, Complemento_Pago, Pago
from gastos.models import Factura
from viaticos.models import Viaticos_Factura


def normalizar_uuid(valor):
    return str(valor or "").strip().upper()


class Command(BaseCommand):

    help = "Relaciona CFDI de Bóveda con facturas existentes."

    def add_arguments(self, parser):
        parser.add_argument(
            "--simular",
            action="store_true",
            help="Identifica relaciones sin modificar la BD.",
        )
        parser.add_argument(
            "--verbose",
            action="store_true",
            help="Imprime el resultado de cada CFDI procesado .",
        )

    def handle(self, *args, **options):

        self.simular = options["simular"]
        self.verbose = options["verbose"]
        self.tamano_lote = 500

        self.modelos = [
            ("compras", "factura_compra", Facturas, "uuid"),
            ("gastos", "factura_gasto", Factura, "uuid"),
            ("viaticos", "factura_viatico", Viaticos_Factura, "uuid"),
        ]

        self.resultados = {
            "revisados": 0,
            "compras": 0,
            "gastos": 0,
            "viaticos": 0,
            "complementos_enlazados": 0,
            "complementos_enriquecidos": 0,
            "complementos_creados": 0,
            "rechazados": 0,
            "sin_coincidencia": 0,
            "conflictos": 0,
            "omitidos": 0,
            "errores": 0,
        }

        pendientes = (
            CFDI.objects
            .filter(
                factura_compra__isnull=True,
                factura_gasto__isnull=True,
                factura_viatico__isnull=True,
                factura_pago__isnull=True,
                estatus__in=['PENDIENTE', 'NO_VINCULADO'],
            )
            .exclude(uuid__isnull=True)
            .exclude(uuid="")
        )

        # total_pendientes = pendientes.count()

        self.stdout.write(
            f"Total CFDI en Bóveda: {CFDI.objects.count()}"
        )

        self.stdout.write(
            f"CFDI pendientes de vincular: {pendientes.count()}"
        )

        if self.simular:
            self.stdout.write(
                self.style.WARNING(
                    "MODO SIMULACIÓN - No se guardarán cambios."
                )
            )

        self.stdout.write(self.style.HTTP_INFO(
            "\n-- Procesamiento de los CFDI de Ingreso/Egreso/Nomina/Traslado ---"
        ))

        self._procesar_fase(pendientes.exclude(tipo_comprobante="P"))

        self.stdout.write(self.style.HTTP_INFO(
            "\n-- Procesamiento de los CFDI de Pago ---"
        ))

        self._procesar_fase(pendientes.filter(tipo_comprobante="P"))

        self._imprimir_resumen()

        # --------------------------------------------------
        # 2. Procesar todos los CFDI por lotes
        # --------------------------------------------------

        # ultimo_id = 0

        # while True:

        #     lote = list(
        #         pendientes
        #         .filter(pk__gt=ultimo_id)
        #         .order_by("pk")
        #         .values_list("pk", "uuid")[:tamano_lote]
        #     )

        #     if not lote:
        #         break

        #     ultimo_id = lote[-1][0]

        #     # UUID que buscaremos en los tres modelos.
        #     uuids = {
        #         normalizar_uuid(uuid)
        #         for _, uuid in lote
        #         if normalizar_uuid(uuid)
        #     }

        #     # Incluimos las representaciones originales
        #     # para evitar diferencias simples de formato.
        #     uuids_busqueda = set(uuids)

        #     for _, uuid in lote:
        #         if uuid:
        #             uuids_busqueda.add(str(uuid).strip())

        #     # ------------------------------------------------
        #     # 3. Buscar facturas existentes
        #     # ------------------------------------------------

        #     coincidencias = {}

        #     for modulo, campo, modelo, campo_uuid in modelos:

        #         facturas = (
        #             modelo.objects
        #             .filter(**{
        #                 f"{campo_uuid}__in": uuids_busqueda
        #             })
        #             .values_list("pk", campo_uuid)
        #         )

        #         for factura_id, uuid_factura in facturas:

        #             uuid_normalizado = normalizar_uuid(
        #                 uuid_factura
        #             )

        #             coincidencias.setdefault(
        #                 uuid_normalizado, []
        #             ).append(
        #                 (modulo, campo, factura_id)
        #             )

        #     # ------------------------------------------------
        #     # 4. Vincular CFDI
        #     # ------------------------------------------------

        #     for cfdi_id, uuid in lote:

        #         resultados["revisados"] += 1

        #         encontrados = coincidencias.get(
        #             normalizar_uuid(uuid), []
        #         )

        #         if not encontrados:
        #             resultados["sin_coincidencia"] += 1
        #             continue

        #         if len(encontrados) > 1:

        #             resultados["conflictos"] += 1

        #             self.stdout.write(
        #                 self.style.WARNING(
        #                     f"CONFLICTO UUID={uuid}: "
        #                     f"{len(encontrados)} coincidencias."
        #                 )
        #             )
        #             continue

        #         modulo, campo, factura_id = encontrados[0]

        #         try:

        #             with transaction.atomic():

        #                 # Bloqueo del CFDI para evitar
        #                 # dos vinculaciones simultáneas.
        #                 cfdi = (
        #                     CFDI.objects
        #                     .select_for_update()
        #                     .get(pk=cfdi_id)
        #                 )

        #                 # Revalidar las tres relaciones.
        #                 if (
        #                     cfdi.factura_compra_id is not None
        #                     or cfdi.factura_gasto_id is not None
        #                     or cfdi.factura_viatico_id is not None
        #                 ):
        #                     resultados["omitidos"] += 1
        #                     continue

        #                 # Verificar que la factura no esté
        #                 # vinculada con otro CFDI.
        #                 ocupada = (
        #                     CFDI.objects
        #                     .filter(**{campo: factura_id})
        #                     .exclude(pk=cfdi.pk)
        #                     .exists()
        #                 )

        #                 if ocupada:

        #                     resultados["conflictos"] += 1

        #                     self.stdout.write(
        #                         self.style.WARNING(
        #                             f"Factura ya ocupada: "
        #                             f"UUID={uuid}"
        #                         )
        #                     )
        #                     continue

        #                 if not simular:

        #                     setattr(
        #                         cfdi,
        #                         f"{campo}_id",
        #                         factura_id
        #                     )

        #                     cfdi.save(
        #                         update_fields=[campo]
        #                     )

        #             resultados[modulo] += 1

        #         except Exception as error:

        #             resultados["errores"] += 1

        #             self.stderr.write(
        #                 f"ERROR UUID={uuid}: {error}"
        #             )

        # # --------------------------------------------------
        # # 5. Resumen final
        # # --------------------------------------------------

        # self.stdout.write("")
        # self.stdout.write(
        #     self.style.SUCCESS(
        #         "======= VINCULACIÓN CFDI ======="
        #     )
        # )

        # self.stdout.write(
        #     f"Revisados: {resultados['revisados']}"
        # )

        # self.stdout.write(
        #     f"Compras: {resultados['compras']}"
        # )

        # self.stdout.write(
        #     f"Gastos: {resultados['gastos']}"
        # )

        # self.stdout.write(
        #     f"Viáticos: {resultados['viaticos']}"
        # )

        # self.stdout.write(
        #     f"Sin coincidencia: {resultados['sin_coincidencia']}"
        # )

        # self.stdout.write(
        #     f"Conflictos: {resultados['conflictos']}"
        # )

        # self.stdout.write(
        #     f"Omitidos durante ejecución: {resultados['omitidos']}"
        # )

        # self.stdout.write(
        #     f"Errores: {resultados['errores']}"
        # )

        # self.stdout.write(
        #     "================================"
        # )
    
    def _procesar_fase(self,queryset):
        ultimo_id = 0
        while True:
            lote = list(
                queryset.filter(pk__gt=ultimo_id).order_by("pk").values_list("pk", "uuid", "tipo_comprobante")[:self.tamano_lote]
            )
            if not lote:
                break

            ultimo_id = lote[-1][0]

            uuids_busqueda = set()
            for _, uuid, _ in lote:
                if uuid:
                    uuids_busqueda.add(str(uuid).strip())
                    uuids_busqueda.add(normalizar_uuid(uuid))

            coincidencias = {}
            for modulo, campo, modelo, campo_uuid in self.modelos:
                for fid, u in(
                    modelo.objects.filter(**{f"{campo_uuid}__in": uuids_busqueda}).values_list("pk", campo_uuid)
                ):
                    coincidencias.setdefault(normalizar_uuid(u),[]).append((modulo, campo, fid))

            complementos_por_uuid = {
                normalizar_uuid(u): pk 
                for u, pk in (
                    Complemento_Pago.objects.filter(uuid__in=uuids_busqueda).values_list("uuid", "pk")
                )
            }

            for cfdi_id, uuid, tipo in lote:
                self.resultados["revisados"] += 1
                uuid_norm = normalizar_uuid(uuid)

                if tipo == "P" or uuid_norm in complementos_por_uuid:
                    self._procesar_complemento(
                        cfdi_id, uuid, uuid_norm,
                        complementos_por_uuid,
                    )
                    continue

                self._procesar_factura_normal(
                    cfdi_id, uuid, uuid_norm, coincidencias,
                )

    def _procesar_factura_normal(self, cfdi_id, uuid, uuid_norm, coincidencias):
        encontrados = coincidencias.get(uuid_norm, [])

        if not encontrados:
            self.resultados["sin_coincidencia"] += 1
            self._log(f"UUID = {uuid}: sin_coincidencia")
            return

        if len(encontrados) > 1:
            self.resultados["conflictos"] += 1
            self.stdout.write(self.style.WARNING(
                f"CONFLICTO UUID={uuid}: {len(encontrados)} coincidencias."
            ))
            return

        modulo, campo, factura_id = encontrados[0]

        try:
            with transaction.atomic():
                cfdi = CFDI.objects.select_for_update().get(pk=cfdi_id)

                if any(getattr(cfdi, f"{f}_id", None) for f in (
                    "factura_compra", "factura_gasto",
                    "factura_viatico", "factura_pago",
                )):
                    self.resultados["omitidos"] += 1
                    self._log(f"UUID={uuid}: ya vinculado, se omitirá.")
                    return

                if(CFDI.objects.filter(**{campo: factura_id}).exclude(pk=cfdi.pk).exists()):
                    self.resultados["conflictos"] += 1
                    self.stdout.write(self.style.WARNING(
                        f"Factura ya ocupada : UUID={uuid} ({campo}={factura_id})"
                    ))
                    return

                if not self.simular:
                    setattr(cfdi, f"{campo}_id", factura_id)
                    cfdi.save(update_fields=[campo])

            self.resultados[modulo] += 1
            self._log(f"UUID={uuid} → {modulo} #{factura_id}")

        except Exception as error:
            self.resultados["errores"] += 1
            self.stderr.write(f"ERROR UUID={uuid}: {error}")


    def _procesar_complemento(self, cfdi_id, uuid, uuid_norm, complementos_por_uuid):
        try:
            cfdi = CFDI.objects.get(pk=cfdi_id)

            if cfdi.factura_pago_id is not None:
                self.resultados["omitidos"] += 1
                return

            existente_pk = complementos_por_uuid.get(uuid_norm)
            if existente_pk:
                self._vincular_complemento_existente(cfdi, existente_pk)
                return

            self._crear_y_vincular_complementos(cfdi)

        except Exception as error:
            self.resultados["errores"] += 1
            self.stderr.write(f"ERROR complemento UUID={uuid}: {error}")
            try:
                cfdi = CFDI.objects.get(pk=cfdi_id)
                self._rechazar(cfdi, 'ERROR_XML', f'Excepcion al procesar {error}')
            except Exception:
                pass

       
    def _vincular_complemento_existente(self, cfdi, existente_pk):
        with transaction.atomic():
            cfdi = CFDI.objects.select_for_update().get(pk=cfdi.pk)

            if cfdi.factura_pago_id is not None:
                self.resultados["omitidos"] += 1
                return

            if (CFDI.objects.filter(factura_pago_id=existente_pk).exclude(pk=cfdi.pk).exists()):
                self.resultados["conflictos"] += 1
                self.stdout.write(self.style.WARNING( f"Complemento ya ocupado por otro CFDI: UUID={cfdi.uuid}"))
                return

            if self.simular:
                self.resultados["complementos_enlazados"] += 1
                self._log(f"UUID={cfdi.uuid} (simulacion) → complemento #{existente_pk} existente")
                return

            cfdi.factura_pago_id = existente_pk
            self._marcar_vinculado(cfdi, update_extra=['factura_pago'])

            comp = Complemento_Pago.objects.get(pk=existente_pk)
            if comp.facturas.count() == 0:
                doctos = cfdi.doctos_relacionados
                facturas_ids = self._resolver_facturas(doctos)
                if facturas_ids:
                    comp.facturas.set(Facturas.objects.filter(pk__in=facturas_ids))
                    if not comp.hecho:
                        comp.hecho=True
                        comp.save(update_fields=["hecho"])
                    self.resultados["complementos_enriquecidos"] += 1
                    self._log(f"UUID={cfdi.uuid} → complemento #{existente_pk} (enriquecido)")
                    return
            self.resultados["complementos_enlazados"] += 1
            self._log(f"UUID={cfdi.uuid} → complemento #{existente_pk}")    

    def _crear_y_vincular_complementos(self, cfdi):
        doctos = cfdi.doctos_relacionados
        if not doctos: 
            self._rechazar(cfdi, 'SIN_DOCTOS', 'El XML no contiene Documentos Relacionados')
            return

        facturas_ids = self._resolver_facturas(doctos)
        if not facturas_ids:
            self._rechazar(cfdi, 'SIN_FACTURA', f'No se encontró Factura para los UUID: {doctos}')
            return

        facturas_qs = Facturas.objects.filter(pk__in=facturas_ids)

        fechas_xml = cfdi.fechas_pago_xml
        if not fechas_xml:
            self._rechazar(cfdi, 'ERROR_XML', 'No se pudo extraer FechaPago del XML')
            return

        oc_ids = [f.oc_id for f in facturas_qs if f.oc_id]
        pagos = (Pago.objects.filter(oc_id__in=oc_ids).exclude(pagado_real__isnull = True))

        if not pagos.exists():
            self._rechazar(cfdi, 'SIN_PAGO_REGISTRADO', f'No existe Pago con pagado_real para OC: {oc_ids}')
            return

        fechas_real = sorted({p.pagado_real for p in pagos})
        if not any(f in fechas_real for f in fechas_xml):
            self._rechazar(cfdi, 'FECHA_NO_COINCIDE', f'Fechas XML={fechas_xml}; Fechas Pago.pagado_real={fechas_real}')
            return

        with transaction.atomic():
            cfdi = CFDI.objects.select_for_update().get(pk=cfdi.pk)

            if cfdi.factura_pago_id is not None:
                self.resultados["omitidos"] += 1 
                return 

            if self.simular:
                self.resultados["complementos_creados"] += 1
                self._log(f"UUID={cfdi.uuid} (sim) → crear complemento" f"con facturas{sorted(facturas_ids)}")
                return

            comp = Complemento_Pago.objects.create(
                uuid=cfdi.uuid,
                fecha_timbrado=cfdi.fecha_timbrado,
                subido_por=cfdi.subido_por,
                fecha_subido=cfdi.fecha_subido.date() if cfdi.fecha_subido else None,
                hora_subido=cfdi.fecha_subido.time() if cfdi.fecha_subido else None,
                hecho=True,
            )

            if cfdi.archivo_xml:
                with cfdi.archivo_xml.open("rb") as src:
                    nombre = os.path.basename(cfdi.archivo_xml.name)
                    comp.complemento_xml.save(nombre, ContentFile(src.read()), save=False)
                
                comp.save(update_fields=["complemento_xml"])
            
            comp.facturas.set(facturas_qs)
            cfdi.factura_pago = comp
            self._marcar_vinculado(cfdi, update_extra=['factura_pago'])
            self.resultados["complementos_creados"] += 1
            self._log(f"UUID={cfdi.uuid} → complemento #{comp.pk} creado")


    def _resolver_facturas(self, doctos):
        facturas_ids = set()
        if not doctos:
            return facturas_ids
        
        for fid in (Facturas.objects.filter(uuid__in=doctos).values_list("pk", flat=True)):
            facturas_ids.add(fid)

        for fid in (CFDI.objects.filter(tipo_comprobante="I", uuid__in=doctos, factura_compra__isnull=False).values_list("factura_compra_id", flat=True)):
            if fid:
                facturas_ids.add(fid)
        return facturas_ids

    
    def _log(self, mensaje):
        if self.verbose:
            self.stdout.write(f" . {mensaje}")

    def _imprimir_resumen(self):
        r = self.resultados
        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS(
            "=========== VINCULACION CFDI=============="
        ))

        for etiqueta, clave in [
            ("Revisados", "revisados"),
            ("Compras", "compras"),
            ("Gastos", "gastos"),
            ("Viaticos", "viaticos"),
            ("Complementos enlazados", "complementos_enlazados"),
            ("Complementos enriquecidos", "complementos_enriquecidos"),
            ("Complementos creados", "complementos_creados"),
            ("Rechazados", "rechazados"),
            ("Sin coincidencia", "sin_coincidencia"),
            ("Conflictos", "conflictos"),
            ("Omitidos durante ejecucion", "omitidos"),
            ("Errores", "errores")
        ]:
            self.stdout.write(f"{etiqueta}: {r[clave]}")
        self.stdout.write("=====================================")

    def _rechazar(self, cfdi, motivo, detalle):
        self.resultados["rechazados"] += 1
        self._log(f"UUID={cfdi.uuid} RECHAZADO[{motivo}]: {detalle}")
        if self.simular:
            return
        cfdi.estatus = 'NO_VINCULADO'
        cfdi.motivo_rechazo = motivo
        cfdi.detalle_rechazo = detalle
        cfdi.fecha_rechazo = timezone.now()
        cfdi.save(update_fields=[
            'estatus', 'motivo_rechazo', 'detalle_rechazo', 'fecha_rechazo',
        ])

    def _marcar_vinculado(self, cfdi, update_extra=None):
        cfdi.estatus='VINCULADO'
        cfdi.motivo_rechazo = None
        cfdi.detalle_rechazo = None
        cfdi.fecha_rechazo = None
        fields = ['estatus', 'motivo_rechazo', 'detalle_rechazo', 'fecha_rechazo'] + (update_extra or [])
        cfdi.save(update_fields=fields)