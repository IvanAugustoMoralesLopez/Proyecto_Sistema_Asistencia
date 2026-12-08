"""
Quién creó cada registro y cuándo (RF-20), legajos en la bitácora, y la
pantalla de Designaciones con materia, carrera y vigencia en columnas.
"""
from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from asistencias.models import DiaNoLaborable, EventoAsistencia, MarcaAsistencia, RegistroAsistencia
from licencias.models import LicenciaArticulo, LicenciaOtorgada, ResolucionAdjunta
from personal.models import (
    Cargo,
    Carrera,
    Designacion,
    EspacioCurricular,
    Horario,
    Persona,
    TipoInstrumentoLegal,
)
from reportes.autoria import ConAutoria
from reportes.selectors import buscar_eventos, describir_objetivo


class BaseAutoria(TestCase):
    def setUp(self):
        self.usuario = get_user_model().objects.create_superuser(
            "zuni", password="x", first_name="Zuni", last_name="Aquino",
        )
        self.client.force_login(self.usuario)


class CreadoPorTests(BaseAutoria):
    def test_lo_tienen_las_tablas_que_carga_el_personal(self):
        for modelo in (
            Persona, Designacion, Cargo, Carrera, EspacioCurricular, TipoInstrumentoLegal,
            LicenciaArticulo, LicenciaOtorgada, ResolucionAdjunta, DiaNoLaborable,
        ):
            self.assertTrue(issubclass(modelo, ConAutoria), modelo.__name__)

    def test_desde_una_pantalla_guarda_usuario_y_fecha(self):
        antes = timezone.now()
        self.client.post(reverse("personal:gestion_legajos"), {
            "accion": "guardar_persona", "dni": "30555666", "apellido_nombre": "PEREZ, Ana",
            "activa": "on",
        })
        persona = Persona.objects.get(pk="30555666")
        self.assertEqual(persona.creado_por, self.usuario)
        self.assertGreaterEqual(persona.creado_en, antes)

    def test_desde_un_comando_queda_sin_usuario(self):
        persona = Persona.objects.create(dni="30555666", apellido_nombre="PEREZ, Ana")
        self.assertIsNone(persona.creado_por)
        self.assertIsNotNone(persona.creado_en)

    def test_editar_no_cambia_quien_lo_creo(self):
        otro = get_user_model().objects.create_user("otro")
        persona = Persona.objects.create(dni="30555666", apellido_nombre="PEREZ, Ana", creado_por=otro)
        creado_en = persona.creado_en
        self.client.post(reverse("personal:gestion_legajos"), {
            "accion": "guardar_persona", "persona_id_edicion": "30555666",
            "dni": "30555666", "apellido_nombre": "PEREZ, Ana María",
            "activa": "on",
        })
        persona.refresh_from_db()
        self.assertEqual(persona.apellido_nombre, "PEREZ, Ana María")
        self.assertEqual((persona.creado_por, persona.creado_en), (otro, creado_en))

    def test_catalogo_calendario_e_importacion(self):
        self.client.post(reverse("personal:catalogos") + "?seccion=carreras", {
            "accion": "guardar", "nombre": "Carrera nueva", "activa": "on", "plan_vigente": "on",
        })
        self.assertEqual(Carrera.objects.get(nombre="Carrera nueva").creado_por, self.usuario)
        self.client.post(reverse("asistencia:crear_dia_no_laborable"), {
            "fecha": "2026-12-25", "tipo": "FERIADO", "descripcion": "Navidad",
        })
        self.assertEqual(DiaNoLaborable.objects.get().creado_por, self.usuario)

    def test_el_legajo_y_la_designacion_muestran_quien_los_cargo(self):
        persona = Persona.objects.create(
            dni="30555666", apellido_nombre="PEREZ, Ana", creado_por=self.usuario,
        )
        designacion = Designacion.objects.create(
            persona=persona, cargo=Cargo.objects.get(codigo="166"), desde=date(2026, 3, 1),
            creado_por=self.usuario,
        )
        url = reverse("personal:gestion_legajos")
        self.assertContains(self.client.get(url, {"dni": persona.dni}), "Cargado por Zuni Aquino")
        respuesta = self.client.get(reverse("personal:editar_designacion", args=[designacion.pk]))
        self.assertContains(respuesta, "Cargado por Zuni Aquino")

    def test_un_registro_viejo_no_muestra_nada(self):
        persona = Persona.objects.create(dni="30555666", apellido_nombre="PEREZ, Ana")
        Persona.objects.filter(pk=persona.pk).update(creado_en=None)
        respuesta = self.client.get(reverse("personal:gestion_legajos"), {"dni": persona.dni})
        self.assertNotContains(respuesta, "Cargado")


class LegajosEnLaBitacoraTests(BaseAutoria):
    def guardar(self, nombre):
        """Alta la primera vez; después edita el mismo legajo, como la pantalla."""
        datos = {
            "accion": "guardar_persona", "dni": "30555666", "apellido_nombre": nombre, "activa": "on",
        }
        if Persona.objects.filter(pk="30555666").exists():
            datos["persona_id_edicion"] = "30555666"
        return self.client.post(reverse("personal:gestion_legajos"), datos)
     
    def test_alta_y_modificacion_con_usuario(self):
        self.guardar("PEREZ, Ana")
        self.guardar("PEREZ, Ana María")
        alta = EventoAsistencia.objects.get(accion="LEGAJO_ALTA")
        self.assertEqual(alta.usuario, self.usuario)
        self.assertEqual(alta.motivo, "Legajo: PEREZ, Ana (DNI 30555666)")
        self.assertEqual(describir_objetivo(alta), "Legajo")
        cambio = EventoAsistencia.objects.get(accion="LEGAJO_EDITAR")
        self.assertEqual(cambio.antes["apellido_nombre"], "PEREZ, Ana")
        self.assertEqual(cambio.despues["apellido_nombre"], "PEREZ, Ana María")

    def test_guardar_sin_cambios_no_deja_evento(self):
        self.guardar("PEREZ, Ana")
        self.guardar("PEREZ, Ana")
        self.assertFalse(EventoAsistencia.objects.filter(accion="LEGAJO_EDITAR").exists())

    def test_la_autoria_no_ensucia_la_bitacora(self):
        self.guardar("PEREZ, Ana")
        alta = EventoAsistencia.objects.get(accion="LEGAJO_ALTA")
        self.assertNotIn("creado_por_id", alta.despues)
        self.assertNotIn("creado_en", alta.despues)

    def test_se_filtra_por_accion_y_por_dni(self):
        self.guardar("PEREZ, Ana")
        self.assertEqual(buscar_eventos({"accion": "LEGAJO_ALTA"}).count(), 1)
        self.assertTrue(buscar_eventos({"dni": "30555666"}).exists())
        respuesta = self.client.get(reverse("reportes:bitacora"), {"accion": "LEGAJO_ALTA"})
        self.assertContains(respuesta, "Alta de legajo")


class ColumnasTests(BaseAutoria):
    def setUp(self):
        super().setUp()
        self.carrera = Carrera.objects.create(nombre="Profesorado en Física")
        espacio = EspacioCurricular.objects.create(nombre="Álgebra")
        espacio.carreras.add(self.carrera)
        self.persona = Persona.objects.create(dni="30555666", apellido_nombre="PEREZ, Ana")
        self.designacion = Designacion.objects.create(
            persona=self.persona, cargo=Cargo.objects.get(codigo="166"),
            espacio_curricular=espacio, carrera=self.carrera, situacion_revista="TIT",
            hs_catedra=4, desde=date(2026, 3, 1), hasta=date(2026, 12, 31),
            norma_tipo="Resolución", norma_numero="55", norma_anio=2026,
            organismo_emisor="M.E.C.C. y T.",
        )
        Horario.objects.create(designacion=self.designacion, dia="JUE", horas_catedra=4)

    def test_materia_y_carrera_antes_de_la_norma_y_vigencia_separada(self):
        html = self.client.get(reverse("inicio_personal")).content.decode()
        encabezados = [
            "<th>Espacio curricular</th>", "<th>Carrera</th>", "<th>Tipo</th>",
            "<th>Org. emisor</th>", "<th>Desde</th>", "<th>Hasta</th>",
        ]
        posiciones = [html.index(e) for e in encabezados]
        self.assertEqual(posiciones, sorted(posiciones))
        self.assertNotIn("<th>Vigencia</th>", html)
        fila = html[html.index("<td>30555666</td>"):]
        datos = [fila.index(t) for t in (
            "<td>Álgebra</td>", "<td>Profesorado en Física</td>", "<td>Resolución</td>",
            "<td>M.E.C.C. y T.</td>", "<td>01/03/2026</td>", "<td>31/12/2026</td>",
        )]
        self.assertEqual(datos, sorted(datos))

    def test_la_fila_tiene_tantas_celdas_como_encabezados(self):
        html = self.client.get(reverse("inicio_personal")).content.decode()
        encabezado = html[html.index("<thead>"):html.index("</thead>")]
        cuerpo = html[html.index("<tbody>"):html.index("</tbody>")]
        celdas = encabezado.count("<th>") + encabezado.count("<th ")
        self.assertEqual(celdas, cuerpo.count("<td"))

    def test_materia_y_carrera_del_modelo(self):
        self.assertEqual(self.designacion.materia_y_carrera, "Álgebra (Profesorado en Física)")
        bedel = Designacion.objects.create(
            persona=self.persona, cargo=Cargo.objects.get(codigo="165"), desde=date(2026, 3, 1),
        )
        self.assertEqual(bedel.materia_y_carrera, "Bedel")

    def test_la_carrera_se_ve_en_las_pantallas_de_asistencia(self):
        fecha = date(2026, 10, 22)
        registro = RegistroAsistencia.objects.create(
            designacion=self.designacion, fecha=fecha, horas_inasistidas=4,
            marca=MarcaAsistencia.objects.get(codigo="I"), estado_justificacion="INJUSTIFICADA",
        )
        pantallas = (
            (reverse("asistencia:registro_diario"), {"fecha": "2026-10-22"}),
            (reverse("asistencia:planilla_rapida"), {"fecha": "2026-10-22"}),
            (reverse("asistencia:historial"), {}),
            (reverse("asistencia:recepcion_formularios"), {}),
            (reverse("asistencia:recepcionar_formulario", args=[registro.pk]), {}),
            (reverse("asistencia:detalle_asistencia", args=[registro.pk]), {}),
            (reverse("asistencia:editar_asistencia", args=[registro.pk]), {}),
            (reverse("asistencia:exportar_csv"), {}),
        )
        for url, parametros in pantallas:
            respuesta = self.client.get(url, parametros)
            self.assertContains(respuesta, "Profesorado en Física", msg_prefix=url)

    def test_el_menu_dice_asistencia_diaria(self):
        respuesta = self.client.get(reverse("asistencia:registro_diario"))
        self.assertContains(respuesta, "<span>Asistencia diaria</span>", html=True)
        self.assertContains(respuesta, "<title>Asistencia diaria</title>", html=True)
        self.assertNotContains(respuesta, "Asistencia del Dia")
