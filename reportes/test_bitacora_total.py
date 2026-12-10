"""Auditoría total (RF-20 ampliado): todo lo que pasa queda en la bitácora."""

import json

from django.contrib.auth.models import Group, User
from django.db import transaction
from django.test import TestCase, override_settings
from django.urls import reverse

from asistencias.models import EventoAsistencia
from personal.models import Carrera, EspacioCurricular, Especialidad

from .auditoria import AccionesReportes as A
from .models import DetalleEvento
from .signals import BitacoraInalterable
from .tests import crear_usuario, usuario_actual


def eventos(accion):
    return EventoAsistencia.objects.filter(accion=accion).order_by("pk")


class IngresosTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ana", password="clave-secreta-1")

    def test_ingreso_correcto_queda_con_ip_y_usuario(self):
        self.client.post(
            reverse("login"),
            {"username": "ana", "password": "clave-secreta-1"},
            REMOTE_ADDR="10.1.2.3",
            HTTP_USER_AGENT="Firefox de prueba",
        )
        e = eventos(A.LOGIN).get()
        self.assertEqual(e.usuario, self.user)
        self.assertEqual(e.detalle.ip, "10.1.2.3")
        self.assertEqual(e.detalle.user_agent, "Firefox de prueba")
        self.assertEqual(e.detalle.origen, "web")

    def test_ingreso_fallido_no_guarda_la_clave(self):
        self.client.post(reverse("login"), {"username": "ana", "password": "MAL-INTENTO-9"})
        e = eventos(A.LOGIN_FALLIDO).get()
        self.assertIsNone(e.usuario)
        self.assertEqual(e.despues, {"usuario_intentado": "ana"})
        self.assertNotIn("MAL-INTENTO-9", json.dumps(list(
            EventoAsistencia.objects.values("motivo", "antes", "despues")
        )))

    def test_cierre_de_sesion(self):
        self.client.force_login(self.user)
        self.client.post(reverse("logout"))
        self.assertEqual(eventos(A.LOGOUT).get().usuario, self.user)


class PeticionesTests(TestCase):
    def setUp(self):
        self.user = crear_usuario("sec", "ver_bitacora")
        self.client.force_login(self.user)

    def test_cada_pantalla_queda_con_su_consulta_y_sin_secretos(self):
        self.client.get(reverse("reportes:bitacora"), {"dni": "30123456", "token": "abc"})
        e = eventos(A.PETICION).filter(motivo__contains="/reportes/bitacora/").get()
        self.assertEqual(e.usuario, self.user)
        self.assertIn("dni=30123456", e.motivo)
        self.assertNotIn("abc", e.motivo)
        self.assertEqual(e.detalle.estado_http, 200)
        self.assertEqual(e.detalle.metodo, "GET")

    def test_las_pantallas_consultadas_no_tapan_los_cambios(self):
        self.client.get(reverse("reportes:bitacora"))
        r = self.client.get(reverse("reportes:bitacora"))
        self.assertFalse(any(e.accion == A.PETICION for e in r.context["pagina"]))
        r = self.client.get(reverse("reportes:bitacora"), {"incluir_consultas": "on"})
        self.assertTrue(any(e.accion == A.PETICION for e in r.context["pagina"]))

    def test_acceso_denegado(self):
        self.client.force_login(crear_usuario("curioso"))
        self.client.get(reverse("reportes:bitacora"))
        e = eventos(A.ACCESO_DENEGADO).get()
        self.assertEqual(e.usuario.username, "curioso")

    def test_descarga_csv_es_exportacion(self):
        self.client.force_login(crear_usuario("cons", "consultar_licencias"))
        self.client.get(reverse("reportes:consultas"), {"exportar": "csv"})
        e = eventos(A.EXPORTACION).get()
        self.assertIn("exportar=csv", e.motivo)

    def test_sin_sesion_no_se_anota_nada(self):
        self.client.logout()
        antes = EventoAsistencia.objects.count()
        self.client.get(reverse("reportes:bitacora"))
        self.assertEqual(EventoAsistencia.objects.count(), antes)

    @override_settings(BITACORA_REGISTRAR_PETICIONES=False)
    def test_se_puede_apagar_el_registro_de_pantallas(self):
        self.client.get(reverse("reportes:bitacora"))
        self.assertFalse(eventos(A.PETICION).exists())
        self.client.force_login(crear_usuario("curioso"))
        self.client.get(reverse("reportes:bitacora"))
        self.assertTrue(eventos(A.ACCESO_DENEGADO).exists())

    def test_la_ip_ignora_x_forwarded_for_salvo_que_se_confie(self):
        kw = dict(REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="9.9.9.9")
        self.client.get(reverse("reportes:bitacora"), **kw)
        self.assertEqual(eventos(A.PETICION).latest("pk").detalle.ip, "10.0.0.1")
        with override_settings(BITACORA_CONFIAR_X_FORWARDED_FOR=True):
            self.client.get(reverse("reportes:bitacora"), **kw)
        self.assertEqual(eventos(A.PETICION).latest("pk").detalle.ip, "9.9.9.9")


class ModelosGenericosTests(TestCase):
    def setUp(self):
        self.user = crear_usuario("ana")

    def test_alta_edicion_y_baja_de_cualquier_modelo(self):
        with usuario_actual(self.user):
            esp = Especialidad.objects.create(titulo="Matemática")
            esp.titulo = "Física"
            esp.save()
            esp.delete()
        alta = eventos(A.REGISTRO_ALTA).filter(motivo__icontains="Matemática").get()
        self.assertEqual(alta.usuario, self.user)
        edicion = eventos(A.REGISTRO_EDITAR).filter(despues__titulo="Física").get()
        self.assertEqual(edicion.antes["titulo"], "Matemática")
        baja = eventos(A.REGISTRO_BAJA).filter(antes__titulo="Física").get()
        self.assertEqual(baja.usuario, self.user)

    def test_guardar_sin_cambios_no_genera_evento(self):
        esp = Especialidad.objects.create(titulo="Química")
        n = EventoAsistencia.objects.count()
        esp.save()
        self.assertEqual(EventoAsistencia.objects.count(), n)

    def test_sin_peticion_el_origen_es_el_comando(self):
        Especialidad.objects.create(titulo="Historia")
        e = eventos(A.REGISTRO_ALTA).filter(motivo__icontains="Historia").get()
        self.assertEqual(e.detalle.origen, "manage.py test")
        self.assertIsNone(e.usuario)

    def test_relaciones_muchos_a_muchos(self):
        carrera = Carrera.objects.create(**self._datos_carrera())
        with usuario_actual(self.user):
            materia = EspacioCurricular.objects.create(nombre="Álgebra")
            materia.carreras.add(carrera)
        e = eventos(A.REGISTRO_EDITAR).get()
        self.assertEqual(e.usuario, self.user)
        self.assertIn(str(carrera.pk), list(e.despues.values())[0])

    def _datos_carrera(self):
        campos = {f.name for f in Carrera._meta.concrete_fields}
        datos = {}
        if "codigo" in campos:
            datos["codigo"] = "TDS"
        if "nombre" in campos:
            datos["nombre"] = "Tecnicatura de prueba"
        return datos


class CambiosMasivosTests(TestCase):
    def setUp(self):
        self.user = crear_usuario("ana")
        for t in ("A", "B", "C"):
            Especialidad.objects.create(titulo=t)

    def test_update_masivo_queda_con_antes_y_despues(self):
        with usuario_actual(self.user):
            n = Especialidad.objects.filter(titulo__in=["A", "B"]).update(activa=False)
        self.assertEqual(n, 2)
        e = eventos(A.CAMBIO_MASIVO).get()
        self.assertEqual(e.usuario, self.user)
        self.assertIn("2 registro(s)", e.motivo)
        self.assertEqual(len(e.antes), 2)
        self.assertTrue(all(v is True for v in e.antes.values()))
        self.assertTrue(all(v is False for v in e.despues.values()))

    def test_update_que_no_cambia_nada_no_genera_evento(self):
        Especialidad.objects.filter(titulo="A").update(activa=True)
        self.assertFalse(eventos(A.CAMBIO_MASIVO).exists())

    def test_bulk_create_y_bulk_update(self):
        with usuario_actual(self.user):
            Especialidad.objects.bulk_create(
                [Especialidad(titulo="X"), Especialidad(titulo="Y")]
            )
            objs = list(Especialidad.objects.filter(titulo__in=["X", "Y"]))
            for o in objs:
                o.activa = False
            Especialidad.objects.bulk_update(objs, ["activa"])
        motivos = [e.motivo for e in eventos(A.CAMBIO_MASIVO)]
        self.assertTrue(any(m.startswith("Alta masiva de 2") for m in motivos))
        self.assertTrue(any(m.startswith("Actualización masiva de 2") for m in motivos))

    def test_la_bitacora_no_se_puede_tocar_en_masa(self):
        e = EventoAsistencia.objects.create(accion="CREAR")
        with self.assertRaises(BitacoraInalterable):
            EventoAsistencia.objects.filter(pk=e.pk).update(motivo="x")
        e.motivo = "x"
        with self.assertRaises(BitacoraInalterable):
            EventoAsistencia.objects.bulk_update([e], ["motivo"])
        # delete() abre su propia transacción: se aísla en un savepoint.
        with self.assertRaises(BitacoraInalterable), transaction.atomic():
            EventoAsistencia.objects.filter(pk=e.pk).delete()
        detalle = DetalleEvento.objects.get(evento=e)
        detalle.ip = "1.1.1.1"
        with self.assertRaises(BitacoraInalterable):
            detalle.save()
        with self.assertRaises(BitacoraInalterable):
            DetalleEvento.objects.filter(pk=detalle.pk).update(ip="2.2.2.2")


class UsuariosYClavesTests(TestCase):
    def test_cambio_de_contrasena_sin_guardar_la_clave_ni_el_hash(self):
        user = User.objects.create_user("ana", password="vieja-clave-1")
        user.set_password("nueva-clave-2")
        user.save()
        e = eventos(A.CAMBIO_PASSWORD).get()
        self.assertIn("ana", e.motivo)
        volcado = json.dumps(list(EventoAsistencia.objects.values("motivo", "antes", "despues")))
        self.assertNotIn("pbkdf2", volcado)
        self.assertNotIn("nueva-clave-2", volcado)
        self.assertNotIn("password", volcado)

    def test_roles_desde_el_shell_o_el_admin_quedan_registrados(self):
        user = User.objects.create_user("ana")
        grupo = Group.objects.create(name="Prueba")
        user.groups.add(grupo)
        self.assertTrue(eventos(A.CAMBIO_ROLES).exists())

    def test_ingresar_no_deja_un_evento_de_edicion_por_last_login(self):
        user = User.objects.create_user("ana", password="x")
        antes = eventos(A.REGISTRO_EDITAR).count()
        self.client.force_login(user)
        self.assertEqual(eventos(A.REGISTRO_EDITAR).count(), antes)
