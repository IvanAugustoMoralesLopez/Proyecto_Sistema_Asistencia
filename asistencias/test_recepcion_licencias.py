"""
Recepción de formularios y licencias (RF-09, RN-10).

- Al recibir el formulario de una licencia (LIC o LT) que todavía no está
  cargada, se abre Licencias › Nueva licencia con el docente, el día y el
  N° de formulario ya completos; al guardarla se vuelve a Recepción.
- Las licencias cargadas en Nueva licencia esperan su formulario en
  Recepción. El papel es uno por pedido: al recibirlo se registra en todos
  sus días y materias. Si la licencia se carga con el N° de formulario, sus
  días ya nacen con el formulario recibido.
"""

from datetime import date
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth.models import Permission
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from licencias.models import LicenciaArticulo, LicenciaOtorgada
from personal.models import Cargo, Designacion, EspacioCurricular, Horario, Persona

from .models import CierreMensual, EventoAsistencia, MarcaAsistencia, RegistroAsistencia
from .services import marcar_licencia
from .tests import PERMISOS_SUPERVISION, crear_usuario

MIE_30_SEP = date(2026, 9, 30)
JUE_1_OCT = date(2026, 10, 1)
MIE_21 = date(2026, 10, 21)
JUE_22 = date(2026, 10, 22)
VIE_23 = date(2026, 10, 23)

PERMISOS_LICENCIAS = (
    "add_licenciaotorgada",
    "view_licenciaotorgada",
    "change_licenciaotorgada",
)


def dar_permisos_de_licencias(usuario):
    usuario.user_permissions.add(
        *Permission.objects.filter(
            content_type__app_label="licencias", codename__in=PERMISOS_LICENCIAS
        )
    )


class BaseRecepcionLicencias(TestCase):
    """
    ZÁRATE dicta Materia 1 (MIE 2 h, JUE 3 h) y Materia 2 (JUE 4 h, VIE 2 h).
    Octubre de 2026: 21 miércoles, 22 jueves, 23 viernes.
    """

    @classmethod
    def setUpTestData(cls):
        cargo = Cargo.objects.create(codigo="HC", descripcion="Hora cátedra")
        cls.zarate = Persona.objects.create(dni="30111222", apellido_nombre="ZÁRATE, Ana")

        def designacion(materia, horarios):
            espacio = EspacioCurricular.objects.create(nombre=materia)
            nueva = Designacion.objects.create(
                persona=cls.zarate, cargo=cargo, espacio_curricular=espacio,
                situacion_revista="TIT", desde=date(2026, 3, 1),
            )
            for dia, horas in horarios:
                Horario.objects.create(designacion=nueva, dia=dia, horas_catedra=horas)
            return nueva

        cls.m1 = designacion("Materia 1", [("MIE", 2), ("JUE", 3)])
        cls.m2 = designacion("Materia 2", [("JUE", 4), ("VIE", 2)])
        cls.enfermedad = LicenciaArticulo.objects.create(
            cod_licencia="T-14", articulo="14", tipo_licencia="Enfermedad común",
            categoria_informe="Enfermedad común", sit_rev="Titular",
            goce_haberes="Con goce", autoridad="Dirección", plazo="-",
        )

    def setUp(self):
        self.usuario = crear_usuario("bedel", PERMISOS_SUPERVISION)
        dar_permisos_de_licencias(self.usuario)
        self.client.force_login(self.usuario)
        self.lista = reverse("asistencia:recepcion_formularios")

    def marcar(self, designacion, fecha, codigo, horas, **extra):
        return RegistroAsistencia.objects.create(
            designacion=designacion, fecha=fecha,
            marca=MarcaAsistencia.objects.get(codigo=codigo),
            horas_inasistidas=Decimal(horas), **extra,
        )

    def recibir(self, registro, **cambios):
        datos = {
            "estado_justificacion": "JUSTIFICADA",
            "nro_formulario": "F-10",
            "fecha_recepcion": "2026-10-23",
            "motivo": "",
        }
        datos.update(cambios)
        return self.client.post(
            reverse("asistencia:recepcionar_formulario", args=[registro.pk]), datos
        )

    def cargar_licencia(self, **cambios):
        """Licencias › Nueva licencia: Zárate, del 21 al 23/10, sus dos materias."""
        datos = {
            "accion": "guardar",
            "persona": self.zarate.pk,
            "articulo": self.enfermedad.pk,
            "desde": "2026-10-21",
            "hasta": "2026-10-23",
            "designaciones": [self.m1.pk, self.m2.pk],
            "nro_formulario": "",
            "disp_tipo": "",
            "disp_oficina": "1452",
        }
        datos.update(cambios)
        return self.client.post(reverse("licencias:nueva_licencia"), datos)

    def registros_de_zarate(self):
        return list(
            RegistroAsistencia.objects.select_related("marca")
            .filter(designacion__persona=self.zarate)
            .order_by("fecha", "designacion_id")
        )

    def mensajes(self, respuesta):
        return " ".join(str(m) for m in get_messages(respuesta.wsgi_request))


# ───────────── /asistencia/recepcion/<pk>/: si es licencia, Nueva licencia ─────────────

class RecibirLicenciaAbreNuevaLicenciaTests(BaseRecepcionLicencias):
    def parametros(self, respuesta):
        destino = urlsplit(respuesta["Location"])
        self.assertEqual(destino.path, reverse("licencias:nueva_licencia"))
        return parse_qs(destino.query)

    def test_recibir_una_falta_como_licencia_abre_nueva_licencia_con_el_docente(self):
        falta = self.marcar(self.m1, MIE_21, "I", "2", estado_justificacion="INJUSTIFICADA")

        respuesta = self.recibir(falta, nueva_marca="LIC")

        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(
            self.parametros(respuesta),
            {
                "persona": [self.zarate.pk],
                "desde": ["2026-10-21"],
                "nro_formulario": ["F-10"],
                "volver": [self.lista],
            },
        )
        falta.refresh_from_db()
        self.assertEqual(falta.marca.codigo, "LIC")
        self.assertEqual(falta.estado_justificacion, "JUSTIFICADA")

    def test_nueva_licencia_se_abre_con_los_datos_del_docente_completos(self):
        falta = self.marcar(self.m1, MIE_21, "I", "2", estado_justificacion="INJUSTIFICADA")

        pantalla = self.client.get(self.recibir(falta, nueva_marca="LIC")["Location"])

        self.assertEqual(pantalla.status_code, 200)
        self.assertEqual(pantalla.context["persona"], self.zarate)
        inicial = pantalla.context["form"].initial
        self.assertEqual(inicial["persona"], self.zarate.pk)
        self.assertEqual(inicial["desde"], MIE_21)
        self.assertEqual(inicial["hasta"], MIE_21)
        self.assertEqual(inicial["nro_formulario"], "F-10")
        self.assertContains(pantalla, 'value="F-10"')
        self.assertContains(pantalla, "Materia 1")
        # Al guardar vuelve a Recepción.
        self.assertContains(pantalla, f'name="volver" value="{self.lista}"')

    def test_largo_tratamiento_tambien_abre_nueva_licencia(self):
        falta = self.marcar(self.m1, MIE_21, "I", "2", estado_justificacion="INJUSTIFICADA")
        self.assertIn("persona", self.parametros(self.recibir(falta, nueva_marca="LT")))

    def test_en_tramite_tambien_abre_nueva_licencia(self):
        falta = self.marcar(self.m1, MIE_21, "I", "2", estado_justificacion="INJUSTIFICADA")
        respuesta = self.recibir(falta, nueva_marca="LIC", estado_justificacion="EN_TRAMITE")
        self.assertIn("persona", self.parametros(respuesta))

    def test_sin_numero_de_formulario_igual_abre_nueva_licencia(self):
        falta = self.marcar(self.m1, MIE_21, "I", "2", estado_justificacion="INJUSTIFICADA")
        parametros = self.parametros(self.recibir(falta, nueva_marca="LIC", nro_formulario=""))
        self.assertNotIn("nro_formulario", parametros)
        self.assertEqual(parametros["persona"], [self.zarate.pk])

    def test_una_lic_sin_licencia_cargada_al_recibirla_abre_nueva_licencia(self):
        """La diaria marcó LIC (el docente avisó) y todavía no se cargó la licencia."""
        avisada = self.marcar(self.m2, VIE_23, "LIC", "2", estado_justificacion="INJUSTIFICADA")
        parametros = self.parametros(self.recibir(avisada))
        self.assertEqual(parametros["desde"], ["2026-10-23"])

    def test_un_permiso_vuelve_a_la_lista(self):
        falta = self.marcar(self.m1, MIE_21, "I", "2", estado_justificacion="INJUSTIFICADA")
        self.assertRedirects(
            self.recibir(falta, nueva_marca="P"), self.lista, fetch_redirect_response=False
        )

    def test_justificar_sin_cambiar_la_marca_vuelve_a_la_lista(self):
        falta = self.marcar(self.m1, MIE_21, "I", "2", estado_justificacion="INJUSTIFICADA")
        self.assertRedirects(self.recibir(falta), self.lista, fetch_redirect_response=False)

    def test_rechazar_el_formulario_no_abre_nueva_licencia(self):
        en_tramite = self.marcar(
            self.m2, VIE_23, "LIC", "2", estado_justificacion="EN_TRAMITE", nro_formulario="F-1"
        )
        respuesta = self.recibir(
            en_tramite, estado_justificacion="INJUSTIFICADA",
            motivo="El certificado no tiene firma del médico.",
        )
        self.assertRedirects(respuesta, self.lista, fetch_redirect_response=False)

    def test_una_licencia_ya_cargada_no_vuelve_a_abrir_nueva_licencia(self):
        self.cargar_licencia()
        dia = RegistroAsistencia.objects.get(designacion=self.m1, fecha=MIE_21)
        self.assertRedirects(self.recibir(dia), self.lista, fetch_redirect_response=False)

    def test_vuelve_a_la_pantalla_de_origen_despues_de_cargar_la_licencia(self):
        planilla = reverse("licencias:planilla_mensual", args=[2026, 10])
        falta = self.marcar(self.m1, MIE_21, "I", "2", estado_justificacion="INJUSTIFICADA")
        parametros = self.parametros(self.recibir(falta, nueva_marca="LIC", volver=planilla))
        self.assertEqual(parametros["volver"], [planilla])

    def test_un_volver_de_otro_sitio_se_ignora(self):
        falta = self.marcar(self.m1, MIE_21, "I", "2", estado_justificacion="INJUSTIFICADA")
        parametros = self.parametros(
            self.recibir(falta, nueva_marca="LIC", volver="https://otro.sitio/")
        )
        self.assertEqual(parametros["volver"], [self.lista])

    def test_sin_permiso_para_cargar_licencias_se_queda_en_recepcion_y_avisa(self):
        operador = crear_usuario("solo_asistencia", PERMISOS_SUPERVISION)
        self.client.force_login(operador)
        falta = self.marcar(self.m1, MIE_21, "I", "2", estado_justificacion="INJUSTIFICADA")

        respuesta = self.recibir(falta, nueva_marca="LIC")

        self.assertRedirects(respuesta, self.lista, fetch_redirect_response=False)
        self.assertIn("Nueva licencia", self.mensajes(respuesta))
        falta.refresh_from_db()
        self.assertEqual(falta.marca.codigo, "LIC")

    def test_la_pantalla_avisa_que_si_es_licencia_se_abre_nueva_licencia(self):
        falta = self.marcar(self.m1, MIE_21, "I", "2", estado_justificacion="INJUSTIFICADA")
        pantalla = self.client.get(
            reverse("asistencia:recepcionar_formulario", args=[falta.pk])
        )
        self.assertContains(pantalla, "se abre Nueva licencia")

    def test_una_licencia_ya_recibida_sin_cargar_ofrece_cargarla(self):
        recibida = self.marcar(
            self.m2, VIE_23, "LIC", "2", estado_justificacion="JUSTIFICADA", nro_formulario="F-7"
        )
        pantalla = self.client.get(
            reverse("asistencia:recepcionar_formulario", args=[recibida.pk])
        )
        self.assertFalse(pantalla.context["puede_recepcionar"])
        self.assertContains(pantalla, "Cargar la licencia")
        self.assertContains(
            pantalla,
            f"{reverse('licencias:nueva_licencia')}?persona={self.zarate.pk}&amp;desde=2026-10-23",
        )

    def test_un_presente_no_lleva_formulario(self):
        presente = self.marcar(self.m1, MIE_21, "PR", "0")
        pantalla = self.client.get(
            reverse("asistencia:recepcionar_formulario", args=[presente.pk])
        )
        self.assertContains(pantalla, "no es una falta")
        self.assertNotContains(pantalla, "ya está justificada")


# ───────────── Recibir, cargar la licencia y volver a Recepción ─────────────

class FlujoRecepcionNuevaLicenciaTests(BaseRecepcionLicencias):
    def test_recibir_cargar_la_licencia_y_volver_a_recepcion(self):
        falta = self.marcar(self.m1, MIE_21, "I", "2", estado_justificacion="INJUSTIFICADA")
        nueva_licencia = self.recibir(falta, nueva_marca="LIC")["Location"]
        volver = parse_qs(urlsplit(nueva_licencia).query)["volver"][0]

        guardado = self.cargar_licencia(nro_formulario="F-10", volver=volver)

        self.assertRedirects(guardado, self.lista, fetch_redirect_response=False)
        registros = self.registros_de_zarate()
        self.assertEqual(
            [(r.designacion_id, r.fecha) for r in registros],
            [(self.m1.pk, MIE_21), (self.m1.pk, JUE_22), (self.m2.pk, JUE_22), (self.m2.pk, VIE_23)],
        )
        for registro in registros:
            self.assertEqual(registro.marca.codigo, "LIC")
            self.assertIsNotNone(registro.licencia_id)
            self.assertEqual(registro.estado_justificacion, "JUSTIFICADA")
            self.assertEqual(registro.nro_formulario, "F-10")
        self.assertEqual(
            set(LicenciaOtorgada.objects.values_list("nro_formulario", flat=True)), {"F-10"}
        )

        # Ya no espera ningún formulario; figura entre las justificadas.
        self.assertEqual(list(self.client.get(self.lista).context["pagina"]), [])
        justificadas = self.client.get(self.lista, {"estado_justificacion": "JUSTIFICADA"})
        self.assertEqual(len(justificadas.context["pagina"]), 4)
        self.assertContains(justificadas, "Licencia cargada")


# ───────────── /asistencia/recepcion/: licencias cargadas en Nueva licencia ─────────────

class LicenciasCargadasEnRecepcionTests(BaseRecepcionLicencias):
    def test_una_licencia_cargada_sin_formulario_espera_en_recepcion(self):
        self.cargar_licencia()

        respuesta = self.client.get(self.lista)

        self.assertEqual(
            {(r.designacion_id, r.fecha) for r in respuesta.context["pagina"]},
            {(self.m1.pk, MIE_21), (self.m1.pk, JUE_22), (self.m2.pk, JUE_22), (self.m2.pk, VIE_23)},
        )
        self.assertContains(respuesta, "Licencia cargada", count=4)
        self.assertContains(respuesta, "T-14")
        self.assertContains(respuesta, "Nueva licencia")

    def test_recibir_el_formulario_lo_registra_en_toda_la_licencia(self):
        self.cargar_licencia()
        ultimo_dia = RegistroAsistencia.objects.get(designacion=self.m2, fecha=VIE_23)

        respuesta = self.recibir(ultimo_dia, nro_formulario="F-20")

        # La licencia ya está cargada: no vuelve a Nueva licencia.
        self.assertRedirects(respuesta, self.lista, fetch_redirect_response=False)
        self.assertIn("toda la licencia", self.mensajes(respuesta))
        for registro in self.registros_de_zarate():
            self.assertEqual(registro.estado_justificacion, "JUSTIFICADA")
            self.assertEqual(registro.nro_formulario, "F-20")
            self.assertEqual(registro.recepcionado_por, self.usuario)
        self.assertEqual(list(self.client.get(self.lista).context["pagina"]), [])
        self.assertEqual(
            EventoAsistencia.objects.filter(accion=EventoAsistencia.Accion.RECEPCIONAR).count(),
            4,
        )

    def test_la_pantalla_del_formulario_avisa_que_vale_para_toda_la_licencia(self):
        self.cargar_licencia()
        dia = RegistroAsistencia.objects.get(designacion=self.m1, fecha=MIE_21)
        pantalla = self.client.get(reverse("asistencia:recepcionar_formulario", args=[dia.pk]))
        self.assertContains(pantalla, "Licencia cargada")
        self.assertEqual(pantalla.context["otros_del_pedido"], 3)

    def test_una_licencia_cargada_con_el_numero_de_formulario_no_queda_esperando(self):
        self.cargar_licencia(nro_formulario="F-30")

        self.assertEqual(list(self.client.get(self.lista).context["pagina"]), [])
        justificadas = self.client.get(self.lista, {"estado_justificacion": "JUSTIFICADA"})
        self.assertEqual(len(justificadas.context["pagina"]), 4)
        self.assertContains(justificadas, "N° F-30")

    def test_una_lic_sin_licencia_cargada_ofrece_cargarla_desde_la_lista(self):
        self.marcar(self.m2, VIE_23, "LIC", "2", estado_justificacion="INJUSTIFICADA")
        respuesta = self.client.get(self.lista)
        self.assertContains(respuesta, "Licencia sin cargar")
        self.assertContains(
            respuesta,
            f"{reverse('licencias:nueva_licencia')}?persona={self.zarate.pk}&amp;desde=2026-10-23",
        )

    def test_los_dias_de_un_periodo_cerrado_no_se_tocan(self):
        self.cargar_licencia(desde="2026-09-30", hasta="2026-10-01")
        CierreMensual.objects.create(anio=2026, mes=9, estado=CierreMensual.Estado.CERRADO)
        jueves = RegistroAsistencia.objects.get(designacion=self.m1, fecha=JUE_1_OCT)

        respuesta = self.recibir(jueves, nro_formulario="F-50")

        self.assertIn("30/09/2026", self.mensajes(respuesta))
        estados = {
            (r.designacion_id, r.fecha): r.estado_justificacion
            for r in self.registros_de_zarate()
        }
        self.assertEqual(
            estados,
            {
                (self.m1.pk, MIE_30_SEP): "INJUSTIFICADA",
                (self.m1.pk, JUE_1_OCT): "JUSTIFICADA",
                (self.m2.pk, JUE_1_OCT): "JUSTIFICADA",
            },
        )


# ───────────── Marcado de la licencia con el formulario ya recibido ─────────────

class MarcarLicenciaConFormularioTests(BaseRecepcionLicencias):
    def licencia(self, nro_formulario=""):
        return LicenciaOtorgada.objects.create(
            designacion=self.m1, articulo=self.enfermedad, sit_rev="Titular",
            desde=MIE_21, hasta=JUE_22, nro_formulario=nro_formulario,
        )

    def test_con_numero_de_formulario_los_dias_nacen_recibidos(self):
        marcar_licencia(self.licencia("F-40"), usuario=self.usuario)
        for registro in self.registros_de_zarate():
            self.assertEqual(registro.marca.codigo, "LIC")
            self.assertEqual(registro.estado_justificacion, "JUSTIFICADA")
            self.assertEqual(registro.nro_formulario, "F-40")
            self.assertEqual(registro.fecha_recepcion, timezone.localdate())
            self.assertEqual(registro.recepcionado_por, self.usuario)

    def test_sin_numero_los_dias_esperan_el_formulario(self):
        marcar_licencia(self.licencia(), usuario=self.usuario)
        self.assertEqual(
            {r.estado_justificacion for r in self.registros_de_zarate()}, {"INJUSTIFICADA"}
        )

    def test_no_pisa_un_formulario_que_ya_esta_en_tramite(self):
        self.marcar(
            self.m1, MIE_21, "I", "2", estado_justificacion="EN_TRAMITE", nro_formulario="F-1"
        )
        marcar_licencia(self.licencia("F-40"), usuario=self.usuario)
        registro = RegistroAsistencia.objects.get(designacion=self.m1, fecha=MIE_21)
        self.assertEqual(registro.marca.codigo, "LIC")
        self.assertEqual(registro.estado_justificacion, "EN_TRAMITE")
        self.assertEqual(registro.nro_formulario, "F-1")

    def test_cargar_el_numero_despues_registra_el_formulario(self):
        """Editar la licencia y agregarle el N° vuelve a marcarla: los días quedan recibidos."""
        licencia = self.licencia()
        marcar_licencia(licencia, usuario=self.usuario)
        licencia.nro_formulario = "F-41"
        licencia.save()
        marcar_licencia(licencia, usuario=self.usuario)
        self.assertEqual(
            {(r.estado_justificacion, r.nro_formulario) for r in self.registros_de_zarate()},
            {("JUSTIFICADA", "F-41")},
        )

    def test_marcar_dos_veces_no_repite_eventos(self):
        licencia = self.licencia("F-40")
        marcar_licencia(licencia, usuario=self.usuario)
        marcar_licencia(licencia, usuario=self.usuario)
        self.assertFalse(
            EventoAsistencia.objects.filter(accion=EventoAsistencia.Accion.EDITAR).exists()
        )
