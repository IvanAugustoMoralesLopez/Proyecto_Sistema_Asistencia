"""
Formulario DL-01 (adjunto e impresión), explicación de la emisión de
disposiciones y N° de formulario de las licencias.
"""
import tempfile
import uuid
from datetime import date
from io import StringIO

from django.contrib.auth.models import Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse

from asistencias.models import EventoAsistencia
from licencias.dl01 import hoja_dl01
from licencias.models import LicenciaOtorgada, ResolucionAdjunta
from licencias.planilla_mensual import emitir_disposiciones_planilla, imputar_renglones, procesar_mes
from personal.models import UnidadEducativa

from .test_planilla_mensual import BasePlanillaMensual

MIE_21, JUE_22, VIE_23 = date(2026, 10, 21), date(2026, 10, 22), date(2026, 10, 23)


class BaseDl01(BasePlanillaMensual):
    def setUp(self):
        self.client.force_login(self.usuario)
        self.planilla = reverse("licencias:planilla_mensual", args=[2026, 10])

    def pedido(self, **extra):
        """Una licencia de ZARATE en sus dos materias (un solo pedido)."""
        grupo = uuid.uuid4()
        return [
            LicenciaOtorgada.objects.create(
                designacion=d, articulo=self.enfermedad, sit_rev="Titular",
                desde=MIE_21, hasta=VIE_23, grupo=grupo, **extra,
            )
            for d in (self.m1, self.m2)
        ]


class HojaTests(BaseDl01):
    def test_una_hoja_por_disposicion_con_todas_las_materias(self):
        uno, dos = self.pedido(
            disp_numero="7", disp_anio=2026, disp_oficina="1452",
            nro_formulario="F-9", sello_regional_as="SR-1",
        )
        unidad = UnidadEducativa.objects.create(descripcion="IESETyFP", codigo_anexo="00")
        self.m1.unidad_educativa = unidad
        self.m1.save()
        hoja = hoja_dl01(self.zarate, "7", 2026)
        self.assertEqual([b["designacion"].pk for b in hoja["bloques"]], [self.m1.pk, self.m2.pk])
        self.assertEqual((hoja["apellido"], hoja["nombres"]), ("Zárate", "Ana"))
        self.assertEqual((hoja["oficina"], hoja["formulario"], hoja["sello"]), ("1452", "F-9", "SR-1"))
        self.assertEqual(hoja["unidad"], unidad)

        for licencia in (uno, dos):
            respuesta = self.client.get(reverse("licencias:dl01_licencia", args=[licencia.pk]))
            self.assertContains(respuesta, "Formulario DL-01")
            self.assertContains(respuesta, "7/2026")
            self.assertContains(respuesta, "Materia 1")
            self.assertContains(respuesta, "Materia 2")
            self.assertContains(respuesta, "TSDS")
            self.assertContains(respuesta, "Con goce")

    def test_no_mezcla_docentes_ni_disposiciones(self):
        self.pedido(disp_numero="7", disp_anio=2026)
        LicenciaOtorgada.objects.create(
            designacion=self.m3, articulo=self.enfermedad, sit_rev="Titular",
            desde=MIE_21, hasta=MIE_21, disp_numero="7", disp_anio=2026,
        )
        self.assertEqual(len(hoja_dl01(self.zarate, "7", 2026)["bloques"]), 2)
        self.assertEqual(len(hoja_dl01(self.abel, "7", 2026)["bloques"]), 1)
        self.assertIsNone(hoja_dl01(self.zarate, "8", 2026))
        self.assertIsNone(hoja_dl01(self.zarate, "7", 2025))

    def test_sin_numero_no_se_imprime(self):
        licencia = self.pedido()[0]
        detalle = reverse("licencias:detalle_licencia", args=[licencia.pk])
        self.assertNotContains(self.client.get(detalle), "Imprimir DL-01")
        respuesta = self.client.get(reverse("licencias:dl01_licencia", args=[licencia.pk]), follow=True)
        self.assertRedirects(respuesta, detalle)
        self.assertContains(respuesta, "cuando la disposición ya tiene número")

    def test_permiso_e_inasistencia_de_la_planilla(self):
        self.marcar(self.m3, JUE_22, "P", "2", observaciones="Trámite")
        procesar_mes(2026, 10, self.usuario)
        (renglon,) = self.renglones()
        url = reverse("licencias:dl01_renglon", args=[renglon.pk])
        self.assertRedirects(self.client.get(url), self.planilla)  # sin número todavía

        imputar_renglones(2026, 10, {renglon.pk: {"articulo": self.particulares.pk}}, self.usuario)
        emitir_disposiciones_planilla(2026, 10, self.usuario)
        respuesta = self.client.get(url)
        self.assertContains(respuesta, "1/2026")
        self.assertContains(respuesta, "Razones particulares")
        self.assertContains(self.client.get(self.planilla), url)

    def test_un_renglon_sin_articulo_tambien_se_imprime(self):
        self.marcar(self.m3, JUE_22, "P", "2", observaciones="Trámite")
        procesar_mes(2026, 10, self.usuario)
        emitir_disposiciones_planilla(2026, 10, self.usuario)
        (bloque,) = hoja_dl01(self.abel, "1", 2026)["bloques"]
        self.assertEqual(bloque["clase"], "Permiso")
        respuesta = self.client.get(reverse("licencias:dl01_renglon", args=[self.renglones()[0].pk]))
        self.assertContains(respuesta, "Sin artículo imputado")

    def test_licencia_y_renglones_no_se_repiten(self):
        for parte in self.pedido():
            fechas = (MIE_21, JUE_22) if parte.designacion_id == self.m1.pk else (JUE_22, VIE_23)
            for fecha in fechas:
                self.marcar(parte.designacion, fecha, "LIC", "2", licencia=parte)
        procesar_mes(2026, 10, self.usuario)
        emitir_disposiciones_planilla(2026, 10, self.usuario)
        self.assertEqual(len(hoja_dl01(self.zarate, "1", 2026)["bloques"]), 2)

    def test_requiere_permiso(self):
        licencia = self.pedido(disp_numero="7", disp_anio=2026)[0]
        url = reverse("licencias:dl01_licencia", args=[licencia.pk])
        self.client.force_login(User.objects.create_user("nadie"))
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_volver_solo_a_este_sitio(self):
        licencia = self.pedido(disp_numero="7", disp_anio=2026)[0]
        url = reverse("licencias:dl01_licencia", args=[licencia.pk])
        self.assertNotContains(self.client.get(url, {"volver": "https://otro.example/"}), "otro.example")


class AdjuntoTests(BaseDl01):
    def setUp(self):
        super().setUp()
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        ajuste = override_settings(MEDIA_ROOT=carpeta.name)
        ajuste.enable()
        self.addCleanup(ajuste.disable)

    def adjuntar(self, licencia, **datos):
        return self.client.post(reverse("licencias:resoluciones_licencia", args=[licencia.pk]), {
            "tipo": "DL-01", "descripcion": "DL-01 firmado",
            "archivo": SimpleUploadedFile("dl01.pdf", b"%PDF-1.4 prueba"), **datos,
        }, follow=True)

    def test_el_listado_dice_formulario_dl01(self):
        self.pedido()
        respuesta = self.client.get(reverse("licencias:listado_licencias_otorgadas"))
        self.assertContains(respuesta, "Formulario DL-01")
        self.assertNotContains(respuesta, "Resoluciones")

    def test_el_tipo_viene_en_dl01_y_se_puede_elegir_resolucion(self):
        uno, dos = self.pedido()
        url = reverse("licencias:resoluciones_licencia", args=[uno.pk])
        self.assertContains(self.client.get(url), '<option value="DL-01" selected>')
        self.assertContains(self.adjuntar(uno), "Formulario DL-01: el PDF se adjuntó correctamente.")
        self.adjuntar(uno, tipo="RESOLUCION", descripcion="Res. 9")
        self.assertEqual(
            set(ResolucionAdjunta.objects.values_list("tipo", "creado_por")),
            {("DL-01", self.usuario.pk), ("RESOLUCION", self.usuario.pk)},
        )
        # El DL-01 es uno por pedido: se ve también desde la otra materia.
        respuesta = self.client.get(reverse("licencias:resoluciones_licencia", args=[dos.pk]))
        self.assertContains(respuesta, "DL-01 firmado")

    def test_lo_adjuntado_antes_son_resoluciones(self):
        self.assertEqual(ResolucionAdjunta().tipo, ResolucionAdjunta.Tipo.RESOLUCION)

    def test_un_tipo_invalido_se_rechaza(self):
        self.adjuntar(self.pedido()[0], tipo="OTRO")
        self.assertFalse(ResolucionAdjunta.objects.exists())


class EmisionTests(BaseDl01):
    def test_explica_y_resume_lo_que_se_va_a_emitir(self):
        self.licencia_de_zarate()
        self.marcar(self.m3, JUE_22, "P", "2", observaciones="Trámite")
        procesar_mes(2026, 10, self.usuario)
        respuesta = self.client.get(self.planilla)
        self.assertContains(respuesta, 'id="ayuda-emitir"')
        self.assertContains(respuesta, 'id="modal-emitir"')
        emision = respuesta.context["emision"]
        self.assertEqual(
            {k: emision[k] for k in ("cantidad", "primero", "ultimo", "licencias", "permisos", "inasistencias")},
            {"cantidad": 2, "primero": 1, "ultimo": 2, "licencias": 1, "permisos": 1, "inasistencias": 0},
        )
        self.assertEqual(emision["sin_articulo"], 3)
        self.assertContains(respuesta, "Emitir 2 disposiciones")

    def test_cuenta_lo_que_queda_afuera(self):
        self.marcar(self.m1, MIE_21, "I", "2", estado_justificacion="INJUSTIFICADA")
        self.marcar(self.m3, JUE_22, "P", "2", observaciones="Trámite")
        procesar_mes(2026, 10, self.usuario)
        self.assertContains(self.client.get(self.planilla), "1 falta sin formulario")

    def test_ya_no_dice_que_la_licencia_se_numera_al_guardarla(self):
        self.licencia_de_zarate()
        procesar_mes(2026, 10, self.usuario)
        emitir_disposiciones_planilla(2026, 10, self.usuario)
        self.assertNotContains(self.client.get(self.planilla), "se generan al guardar")

    def test_se_puede_emitir_un_mes_sin_renglones(self):
        """Una licencia abierta sin días marcados se numera con el mes en que empieza."""
        licencia = LicenciaOtorgada.objects.create(
            designacion=self.m3, articulo=self.enfermedad, sit_rev="Titular", desde=JUE_22,
        )
        respuesta = self.client.get(self.planilla)
        self.assertFalse(respuesta.context["hay_renglones"])
        self.assertContains(respuesta, "Emitir ahora")
        self.client.post(self.planilla, {"accion": "emitir"})
        licencia.refresh_from_db()
        self.assertEqual(licencia.disp_numero, "1")

    def test_el_comando_tambien(self):
        LicenciaOtorgada.objects.create(
            designacion=self.m3, articulo=self.enfermedad, sit_rev="Titular", desde=JUE_22,
        )
        salida = StringIO()
        call_command("emitir_disposiciones", 2026, 10, stdout=salida)
        self.assertIn("Emitidas: 1", salida.getvalue())

    def test_sin_nada_que_emitir_no_aparece(self):
        self.assertNotContains(self.client.get(self.planilla), "Emitir ahora")


class NroFormularioDelPedidoTests(BaseDl01):
    def editar(self, licencia, **cambios):
        datos = {
            "designacion": licencia.designacion_id, "articulo": licencia.articulo_id,
            "sit_rev": "Titular", "desde": "2026-10-21", "hasta": "2026-10-23",
            "justifica": "", "nro_formulario": licencia.nro_formulario or "",
        }
        return self.client.post(
            reverse("licencias:editar_licencia_otorgada", args=[licencia.pk]),
            {**datos, **cambios}, follow=True,
        )

    def test_cambiarlo_lo_copia_a_todas_las_materias(self):
        uno, dos = self.pedido(nro_formulario="F-1")
        respuesta = self.editar(uno, nro_formulario="F-2")
        self.assertContains(respuesta, "también se cambió en 1 materia más")
        self.assertEqual(
            set(LicenciaOtorgada.objects.values_list("nro_formulario", flat=True)), {"F-2"},
        )
        # Las dos quedan en la bitácora con el usuario.
        eventos = EventoAsistencia.objects.filter(accion="LICENCIA_EDITAR", usuario=self.usuario)
        self.assertEqual(eventos.count(), 2)

    def test_editar_otra_cosa_no_toca_las_otras_materias(self):
        uno, dos = self.pedido(nro_formulario="F-1")
        LicenciaOtorgada.objects.filter(pk=dos.pk).update(nro_formulario="F-OTRO")
        self.editar(uno, observaciones="Nota")
        dos.refresh_from_db()
        self.assertEqual(dos.nro_formulario, "F-OTRO")

    def test_no_toca_otros_pedidos(self):
        uno, _ = self.pedido(nro_formulario="F-1")
        ajena = LicenciaOtorgada.objects.create(
            designacion=self.m3, articulo=self.enfermedad, sit_rev="Titular",
            desde=MIE_21, hasta=MIE_21, nro_formulario="F-1",
        )
        self.editar(uno, nro_formulario="F-2")
        ajena.refresh_from_db()
        self.assertEqual(ajena.nro_formulario, "F-1")

    def test_el_listado_lo_muestra_y_lo_busca(self):
        self.pedido(nro_formulario="F-2026-0007")
        LicenciaOtorgada.objects.create(
            designacion=self.m3, articulo=self.enfermedad, sit_rev="Titular",
            desde=MIE_21, hasta=MIE_21, nro_formulario="F-2026-0099",
        )
        url = reverse("licencias:listado_licencias_otorgadas")
        self.assertContains(self.client.get(url), "F-2026-0099")
        respuesta = self.client.get(url, {"nro_formulario": "0007"})
        self.assertEqual(len(respuesta.context["licencias"]), 2)
        self.assertNotContains(respuesta, "F-2026-0099")
        # Materia y carrera distinguen las licencias del mismo docente.
        self.assertContains(respuesta, "Materia 1 (TSDS)")


class PermisosDeAltaTests(BaseDl01):
    def test_el_detalle_muestra_quien_la_cargo(self):
        self.usuario.first_name, self.usuario.last_name = "Zuni", "Aquino"
        self.usuario.save()
        self.usuario.user_permissions.add(Permission.objects.get(codename="add_licenciaotorgada"))
        self.client.force_login(User.objects.get(pk=self.usuario.pk))
        self.client.post(reverse("licencias:nueva_licencia"), {
            "accion": "guardar", "persona": self.zarate.pk, "articulo": self.enfermedad.pk,
            "desde": "2026-10-21", "hasta": "2026-10-23",
            "designaciones": [self.m1.pk, self.m2.pk], "disp_tipo": "", "disp_oficina": "1452",
        })
        licencia = LicenciaOtorgada.objects.first()
        self.assertEqual(licencia.creado_por, self.usuario)
        self.assertIsNotNone(licencia.creado_en)
        respuesta = self.client.get(reverse("licencias:detalle_licencia", args=[licencia.pk]))
        self.assertContains(respuesta, "Cargado por Zuni Aquino")
