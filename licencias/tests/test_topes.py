"""
Topes de licencia (RN-08): una sola cuenta para la validación, el aviso de la
planilla mensual, Alertas y el apartado Licencias › Topes.
"""
from datetime import date
from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from asistencias.models import EventoAsistencia
from licencias.dias import COMPUTO_CORRIDOS, COMPUTO_HABILES, listar_dias
from licencias.forms import LicenciaArticuloForm
from licencias.models import LicenciaArticulo, LicenciaOtorgada
from licencias.nomenclador import cargar_nomenclador, leer_nomenclador
from licencias.planilla_mensual import imputar_renglones, procesar_mes
from licencias.services import dias_usados_en_ciclo
from licencias.topes import estado_del_tope, fechas_usadas, topes_por_docente
from reportes.selectors import calcular_alertas

from .test_planilla_mensual import BasePlanillaMensual

LUN_5, MAR_6, VIE_9 = date(2026, 10, 5), date(2026, 10, 6), date(2026, 10, 9)
JUE_15, JUE_22, JUE_29 = date(2026, 10, 15), date(2026, 10, 22), date(2026, 10, 29)


class BaseTopes(BasePlanillaMensual):
    """Inasistencias con goce (10 días) y sin goce (4): mismo artículo, dos códigos."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()

        def articulo(codigo, numero, tope, **extra):
            return LicenciaArticulo.objects.create(
                cod_licencia=codigo, articulo=numero, tipo_licencia=f"Motivo {codigo}",
                categoria_informe="Inasistencia justificada", sit_rev="Titular",
                goce_haberes="Con goce de haberes", autoridad="Director", plazo="-",
                clase="Inasistencia", tope_dias_anual=tope, **extra,
            )

        cls.con_goce = articulo("2-13-1", "323", 2)
        cls.sin_goce = articulo("2-13-2", "323", 4)
        cls.anual = articulo("2-1-1", "309-A", 7, tope_computo=COMPUTO_CORRIDOS)
        cls.usuario.user_permissions.add(
            Permission.objects.get(codename="change_licenciaarticulo"),
        )

    def licencia(self, articulo, desde, hasta, designacion=None):
        return LicenciaOtorgada.objects.create(
            designacion=designacion or self.m3, articulo=articulo, sit_rev="Titular",
            desde=desde, hasta=hasta,
        )

    def falta_imputada(self, *fechas, articulo=None):
        """Inasistencias de ABEL con el papel, imputadas en la planilla mensual."""
        for fecha in fechas:
            self.marcar(
                self.m3, fecha, "I", "2",
                estado_justificacion="JUSTIFICADA", nro_formulario="F-1",
            )
        procesar_mes(2026, 10, self.usuario)
        imputar_renglones(2026, 10, {
            r.pk: {"articulo": (articulo or self.con_goce).pk} for r in self.renglones()
        }, self.usuario)


class CuentaTests(BaseTopes):
    def test_habiles_o_corridos_segun_el_articulo(self):
        # Viernes 9 a lunes 12/10: 2 días hábiles, 4 corridos.
        self.assertEqual(len(listar_dias(VIE_9, date(2026, 10, 12), COMPUTO_HABILES)), 2)
        self.assertEqual(len(listar_dias(VIE_9, date(2026, 10, 12), COMPUTO_CORRIDOS)), 4)
        self.licencia(self.anual, VIE_9, date(2026, 10, 12))
        self.assertEqual(dias_usados_en_ciclo(self.abel.pk, self.anual, 2026), 4)

    def test_la_validacion_usa_los_dias_corridos(self):
        # Lun 5 a lun 12/10: 6 hábiles (entraría en 7), pero 8 corridos.
        licencia = LicenciaOtorgada(
            designacion=self.m3, articulo=self.anual, sit_rev="Titular",
            desde=LUN_5, hasta=date(2026, 10, 12),
        )
        with self.assertRaises(ValidationError) as ctx:
            licencia.full_clean()
        self.assertIn("7 días corridos", " ".join(ctx.exception.message_dict["hasta"]))

    def test_cada_codigo_tiene_su_tope_aunque_compartan_el_articulo(self):
        self.licencia(self.con_goce, LUN_5, MAR_6)
        self.licencia(self.sin_goce, JUE_15, JUE_15)
        usadas = fechas_usadas(2026)
        self.assertEqual(len(usadas[self.abel.pk, self.con_goce.pk]), 2)
        self.assertEqual(len(usadas[self.abel.pk, self.sin_goce.pk]), 1)

    def test_la_falta_imputada_en_la_planilla_descuenta(self):
        self.falta_imputada(JUE_15)
        self.assertEqual(dias_usados_en_ciclo(self.abel.pk, self.con_goce, 2026), 1)

    def test_una_falta_cuenta_por_los_dias_en_que_ocurrio(self):
        """RN-06: jueves 15 y 22 son un período, pero dos días de falta."""
        self.falta_imputada(JUE_15, JUE_22)
        (renglon,) = self.renglones()
        self.assertEqual((renglon.desde, renglon.hasta), (JUE_15, JUE_22))
        self.assertEqual(dias_usados_en_ciclo(self.abel.pk, self.con_goce, 2026), 2)

    def test_el_mismo_dia_no_se_cuenta_dos_veces(self):
        self.falta_imputada(JUE_15)
        self.licencia(self.con_goce, JUE_15, JUE_15)
        self.assertEqual(dias_usados_en_ciclo(self.abel.pk, self.con_goce, 2026), 1)

    def test_el_renglon_de_una_licencia_cuenta_por_la_licencia(self):
        licencia = self.licencia(self.con_goce, JUE_15, JUE_15)
        self.marcar(self.m3, JUE_15, "LIC", "2", licencia=licencia)
        procesar_mes(2026, 10, self.usuario)
        self.assertEqual(dias_usados_en_ciclo(self.abel.pk, self.con_goce, 2026), 1)

    def test_la_falta_imputada_tambien_limita_una_licencia_nueva(self):
        self.falta_imputada(JUE_15, JUE_22)
        with self.assertRaises(ValidationError):
            LicenciaOtorgada(
                designacion=self.m3, articulo=self.con_goce, sit_rev="Titular",
                desde=JUE_29, hasta=JUE_29,
            ).full_clean()
        # Cargar como licencia un día ya imputado no suma otro.
        LicenciaOtorgada(
            designacion=self.m3, articulo=self.con_goce, sit_rev="Titular",
            desde=JUE_22, hasta=JUE_22,
        ).full_clean()

    def test_estados(self):
        self.assertEqual(estado_del_tope(1, 10), "normal")
        self.assertEqual(estado_del_tope(8, 10), "proximo")
        self.assertEqual(estado_del_tope(10, 10), "agotado")
        self.assertEqual(estado_del_tope(11, 10), "superado")

    def test_alertas_muestra_lo_mismo_por_codigo(self):
        self.licencia(self.con_goce, LUN_5, MAR_6)   # 2 de 2
        self.licencia(self.sin_goce, JUE_15, JUE_15)  # 1 de 4: no avisa
        alertas = calcular_alertas(2026, 80)
        self.assertEqual(
            [(a["cod_licencia"], a["usados"], a["tope"]) for a in alertas], [("2-13-1", 2, 2)],
        )


class PlanillaAvisaTests(BaseTopes):
    def test_avisa_pero_deja_guardar(self):
        self.falta_imputada(JUE_15, JUE_22, JUE_29)
        self.client.force_login(self.usuario)
        respuesta = self.client.get(reverse("licencias:planilla_mensual", args=[2026, 10]))
        self.assertContains(respuesta, 'id="topes-superados"')
        self.assertContains(respuesta, "Supera el tope: 3 de 2")
        self.assertEqual(self.renglones()[0].articulo, self.con_goce)

    def test_sin_exceso_no_avisa(self):
        self.falta_imputada(JUE_15)
        self.client.force_login(self.usuario)
        respuesta = self.client.get(reverse("licencias:planilla_mensual", args=[2026, 10]))
        self.assertNotContains(respuesta, 'id="topes-superados"')

    def test_con_resolucion_de_excepcion_no_avisa(self):
        licencia = LicenciaOtorgada.objects.create(
            designacion=self.m3, articulo=self.con_goce, sit_rev="Titular",
            desde=JUE_15, hasta=JUE_22, resolucion_excepcion="Res. 5/2026",
        )
        self.marcar(self.m3, JUE_15, "LIC", "2", licencia=licencia)
        self.marcar(self.m3, JUE_22, "LIC", "2", licencia=licencia)
        procesar_mes(2026, 10, self.usuario)
        self.client.force_login(self.usuario)
        respuesta = self.client.get(reverse("licencias:planilla_mensual", args=[2026, 10]))
        self.assertNotContains(respuesta, 'id="topes-superados"')


class ApartadoDocentesTests(BaseTopes):
    def setUp(self):
        self.url = reverse("licencias:topes")
        self.client.force_login(self.usuario)

    def test_sin_buscar_lista_solo_a_quienes_usaron_dias(self):
        self.licencia(self.con_goce, LUN_5, LUN_5)
        filas = topes_por_docente(2026)
        self.assertEqual([(f["persona"], f["articulo"], f["usados"], f["quedan"]) for f in filas],
                         [(self.abel, self.con_goce, 1, 1)])

    def test_buscando_un_docente_muestra_tambien_los_que_no_uso(self):
        filas = topes_por_docente(2026, docente="abel")
        self.assertEqual({f["articulo"].cod_licencia for f in filas}, {"2-1-1", "2-13-1", "2-13-2"})
        self.assertTrue(all(f["usados"] == 0 for f in filas))
        # Por DNI con puntos también.
        self.assertEqual(len(topes_por_docente(2026, docente="28.999.888")), 3)

    def test_filtra_por_articulo_y_estado(self):
        self.licencia(self.con_goce, LUN_5, MAR_6)
        self.licencia(self.sin_goce, JUE_15, JUE_15)
        self.assertEqual(len(topes_por_docente(2026, articulo=self.sin_goce)), 1)
        (agotado,) = topes_por_docente(2026, estado="agotado")
        self.assertEqual(agotado["articulo"], self.con_goce)

    def test_la_pantalla_abre_y_filtra(self):
        self.licencia(self.con_goce, LUN_5, MAR_6)
        respuesta = self.client.get(self.url, {"ciclo": 2026})
        self.assertContains(respuesta, "Abel, Luis")
        self.assertContains(respuesta, "Agotado")
        respuesta = self.client.get(self.url, {"ciclo": 2025})
        self.assertNotContains(respuesta, "Abel, Luis")

    def test_un_filtro_invalido_no_rompe(self):
        respuesta = self.client.get(self.url, {"ciclo": "abc", "articulo": "999999"})
        self.assertEqual(respuesta.status_code, 200)

    def test_requiere_permiso(self):
        self.client.force_login(get_user_model().objects.create_user("nadie"))
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.get(reverse("licencias:topes_articulos")).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_el_menu_tiene_el_apartado(self):
        self.assertContains(self.client.get(self.url), "Topes de licencia</span>")


class ApartadoArticulosTests(BaseTopes):
    def setUp(self):
        self.url = reverse("licencias:topes_articulos")
        self.client.force_login(self.usuario)

    def test_muestra_los_que_tienen_tope_y_permite_ver_el_resto(self):
        self.assertContains(self.client.get(self.url), "2-13-1")
        self.assertNotContains(self.client.get(self.url), "T-14")
        self.assertContains(self.client.get(self.url, {"mostrar": "sin"}), "T-14")
        self.assertContains(self.client.get(self.url, {"mostrar": "todos", "q": "T-1"}), "T-14")

    def test_guarda_y_queda_en_la_bitacora(self):
        respuesta = self.client.post(self.url + "?q=2-13", {
            f"tope-{self.con_goce.pk}": "12",
            f"computo-{self.con_goce.pk}": "CORRIDOS",
            f"tope-{self.sin_goce.pk}": "4",
            f"computo-{self.sin_goce.pk}": "HABILES",
        })
        self.assertRedirects(respuesta, self.url + "?q=2-13")
        self.con_goce.refresh_from_db()
        self.sin_goce.refresh_from_db()
        self.assertEqual(
            (self.con_goce.tope_dias_anual, self.con_goce.tope_computo, self.con_goce.tope_editado),
            (12, "CORRIDOS", True),
        )
        # Lo que no cambió no queda marcado como editado.
        self.assertFalse(self.sin_goce.tope_editado)
        evento = EventoAsistencia.objects.filter(accion="CATALOGO_EDITAR").latest("pk")
        self.assertEqual(evento.usuario, self.usuario)
        self.assertEqual(evento.despues["tope_dias_anual"], 12)

    def test_vacio_quita_el_tope(self):
        self.client.post(self.url, {f"tope-{self.con_goce.pk}": ""})
        self.con_goce.refresh_from_db()
        self.assertIsNone(self.con_goce.tope_dias_anual)

    def test_un_valor_invalido_no_guarda_ninguno(self):
        for valor in ("0", "-3", "abc", "400", "1.5"):
            respuesta = self.client.post(self.url, {
                f"tope-{self.con_goce.pk}": "9",
                f"tope-{self.sin_goce.pk}": valor,
            }, follow=True)
            self.assertContains(respuesta, "tiene que ser un número de 1 a 366")
        self.con_goce.refresh_from_db()
        self.assertEqual(self.con_goce.tope_dias_anual, 2)

    def test_editar_requiere_permiso_de_catalogo(self):
        consulta = get_user_model().objects.create_user("consulta")
        consulta.user_permissions.add(Permission.objects.get(codename="view_licenciaotorgada"))
        self.client.force_login(consulta)
        self.assertNotContains(self.client.get(self.url), "Guardar topes")
        respuesta = self.client.post(self.url, {f"tope-{self.con_goce.pk}": "9"})
        self.assertEqual(respuesta.status_code, 403)


class CatalogoYNomencladorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cargar_nomenclador(leer_nomenclador())

    def articulo(self, codigo):
        return LicenciaArticulo.objects.get(cod_licencia=codigo)

    def test_solo_los_claramente_corridos_se_cuentan_asi(self):
        con_tope = LicenciaArticulo.objects.filter(
            tope_dias_anual__isnull=False, tope_computo=COMPUTO_CORRIDOS,
        )
        self.assertEqual(
            set(con_tope.values_list("cod_licencia", flat=True)), {"2-1-1", "2-1-3", "2-1-4"},
        )
        # «45 días corridos o no»: seguidos o salteados, se cuentan hábiles.
        self.assertEqual(self.articulo("1-1-1").tope_computo, COMPUTO_HABILES)

    def test_el_comando_respeta_el_tope_cambiado_a_mano(self):
        LicenciaArticulo.objects.filter(cod_licencia="1-1-4").update(
            tope_dias_anual=15, plazo="viejo", tope_editado=True,
        )
        salida = StringIO()
        call_command("cargar_nomenclador", stdout=salida)
        articulo = self.articulo("1-1-4")
        self.assertEqual(articulo.tope_dias_anual, 15)
        self.assertNotEqual(articulo.plazo, "viejo")  # lo demás sí se actualiza
        self.assertIn("no se tocaron: 1-1-4", salida.getvalue())

    def test_se_puede_volver_al_valor_oficial(self):
        LicenciaArticulo.objects.filter(cod_licencia="1-1-4").update(
            tope_dias_anual=15, tope_editado=True,
        )
        call_command("cargar_nomenclador", "--restablecer-topes", stdout=StringIO())
        articulo = self.articulo("1-1-4")
        self.assertEqual((articulo.tope_dias_anual, articulo.tope_editado), (30, False))

    def test_el_catalogo_marca_el_tope_como_editado_solo_si_cambia(self):
        articulo = self.articulo("1-1-4")
        datos = {
            campo: getattr(articulo, campo)
            for campo in LicenciaArticuloForm.Meta.fields if campo != "tope_computo"
        }
        form = LicenciaArticuloForm({**datos, "plazo": "Otro plazo"}, instance=articulo)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.save().tope_editado)

        articulo = self.articulo("1-1-4")
        form = LicenciaArticuloForm({**datos, "tope_dias_anual": 15}, instance=articulo)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertTrue(form.save().tope_editado)

    def test_un_computo_desconocido_en_el_csv_se_rechaza(self):
        import tempfile

        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as archivo:
            archivo.write(
                "codigo,agrupacion,motivo,articulo,sit_rev,goce_haberes,autoridad,plazo,"
                "tope_dias_anual,clase,categoria,tope_computo\n"
                "1-1-1,1,Enfermedad,309 B 1,Titular,Con goce,Director,45 días,45,Licencia,"
                "Enfermedad común,Lunares\n"
            )
        with self.assertRaises(ValidationError):
            leer_nomenclador(archivo.name)


class CicloEnParametrosTests(TestCase):
    def test_el_mes_de_inicio_se_cambia_desde_parametros(self):
        from reportes.models import ParametroSistema

        usuario = get_user_model().objects.create_user("jefa")
        usuario.user_permissions.add(Permission.objects.get(codename="gestionar_parametros"))
        self.client.force_login(usuario)
        url = reverse("reportes:parametros")
        self.assertContains(self.client.get(url), "Mes en que empieza el ciclo")

        datos = {"codigo_oficina": "1452", "nombre_oficina": "IESETyFP", "ciclo_lectivo": 2026}
        self.client.post(url, {**datos, "mes_inicio_ciclo": "3"})
        self.assertEqual(ParametroSistema.obtener().mes_inicio_ciclo, 3)
        # Si no se envía, se conserva.
        self.client.post(url, datos)
        self.assertEqual(ParametroSistema.obtener().mes_inicio_ciclo, 3)
        evento = EventoAsistencia.objects.filter(accion="PARAMETROS").first()
        self.assertIn("mes_inicio_ciclo", evento.despues)
