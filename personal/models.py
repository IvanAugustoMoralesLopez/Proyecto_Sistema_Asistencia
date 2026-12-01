from datetime import date

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models, transaction
from django.db.models import F, Q

from reportes.autoria import ConAutoria


# RN-09: las vigencias admiten una fecha o las cadenas especiales.
TEXTO_SIN_INICIO = "SIN INICIO"
TEXTO_SIN_TERMINO = "SIN TERMINO"
# Una designación SIN INICIO guarda esta fecha en `desde` (y sin_inicio=True),
# así todas las consultas por vigencia (`desde__lte=fecha`) siguen funcionando
# sin tener que contemplar un valor nulo.
FECHA_SIN_INICIO = date(1900, 1, 1)


class Persona(ConAutoria):
    dni = models.CharField(
        max_length=10,
        primary_key=True,
        validators=[
            RegexValidator(
                regex=r"^\d{7,10}$",
                message="El DNI debe contener entre 7 y 10 dígitos.",
            )
        ],
        verbose_name="DNI",
    )
    apellido_nombre = models.CharField(max_length=165)
    apellido = models.CharField(max_length=80, blank=True)
    nombres = models.CharField(max_length=80, blank=True)
    tipo_documento = models.CharField(max_length=10, default="DNI")
    sexo = models.CharField(
        max_length=1,
        choices=[("M", "Masculino"), ("F", "Femenino")],
        blank=True,
    )
    fecha_nacimiento = models.DateField(blank=True, null=True)
    estado_civil = models.CharField(max_length=20, blank=True)
    nacionalidad = models.CharField(max_length=40, blank=True)
    nro_dgi = models.CharField(max_length=20, blank=True)
    nro_dgr = models.CharField(max_length=20, blank=True)
    domicilio_calle = models.CharField(max_length=120, blank=True)
    barrio = models.CharField(max_length=80, blank=True)
    localidad = models.CharField(max_length=80, blank=True)
    codigo_postal = models.CharField(max_length=10, blank=True)
    provincia = models.CharField(max_length=60, blank=True)
    telefono = models.CharField(max_length=30, blank=True)
    email = models.EmailField(max_length=120, blank=True)
    activa = models.BooleanField(default=True)

    class Meta:
        db_table = "personal_persona"
        ordering = ["apellido_nombre"]
        indexes = [
            models.Index(fields=["apellido_nombre"], name="ix_persona_apellido"),
        ]

    def __str__(self):
        return f"{self.apellido_nombre} ({self.dni})"

    def save(self, *args, **kwargs):
        apellido_nombre = (self.apellido_nombre or "").strip()
        apellido = (self.apellido or "").strip()
        nombres = (self.nombres or "").strip()

        if not apellido_nombre and (apellido or nombres):
            self.apellido_nombre = ", ".join(
                parte for parte in (apellido, nombres) if parte
            )
        elif apellido_nombre and (apellido or nombres):
            partes = [parte.strip() for parte in apellido_nombre.split(",", 1)]
            if len(partes) == 2:
                apellido = partes[0].strip()
                nombres = partes[1].strip()
                self.apellido = apellido
                self.nombres = nombres

        super().save(*args, **kwargs)


class Cargo(ConAutoria):
    # Código oficial del cargo: solo números (150 Secretaría, 155 Director de
    # Estudio, 165 Bedel, 166 Horas cátedra).
    codigo = models.CharField(
        max_length=10,
        primary_key=True,
        validators=[
            RegexValidator(
                r"^\d+$",
                "El código del cargo debe ser numérico (por ejemplo 166).",
            )
        ],
    )
    descripcion = models.CharField(max_length=120)
    es_docente = models.BooleanField(default=True)
    activo = models.BooleanField(default=True)

    class Meta:
        db_table = "personal_cargo"
        ordering = ["descripcion"]

    def __str__(self):
        return self.descripcion


class Carrera(ConAutoria):
    nombre = models.CharField(max_length=120, unique=True)
    plan_estudio = models.CharField(max_length=60, blank=True)
    anio_plan = models.PositiveSmallIntegerField(blank=True, null=True)
    activa = models.BooleanField(default=True)
    plan_vigente = models.BooleanField(default=True)
    plan_vigente_desde = models.DateField(blank=True, null=True)
    plan_vigente_hasta = models.DateField(blank=True, null=True)

    class Meta:
        db_table = "personal_carrera"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre


class EspacioCurricular(ConAutoria):
    """
    Materia. Se carga una sola vez y puede pertenecer a varias carreras; la
    carrera concreta de cada docente la indica su designación.
    """

    nombre = models.CharField(max_length=120, unique=True)
    carreras = models.ManyToManyField(
        Carrera,
        related_name="espacios_curriculares",
        db_table="personal_espacio_curricular_carrera",
    )
    activo = models.BooleanField(default=True)

    class Meta:
        db_table = "personal_espacio_curricular"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre


class SituacionRevista(models.Model):
    codigo = models.CharField(max_length=20, primary_key=True)
    descripcion = models.CharField(max_length=80)
    activa = models.BooleanField(default=True)

    class Meta:
        db_table = "personal_situacion_revista"
        ordering = ["descripcion"]
        verbose_name = "situación de revista"
        verbose_name_plural = "situaciones de revista"

    def __str__(self):
        return self.descripcion


class UnidadEducativa(models.Model):
    numero = models.CharField(max_length=20, blank=True)
    descripcion = models.CharField(max_length=120, blank=True)
    codigo_oficina = models.CharField(max_length=10, blank=True)
    codigo_anexo = models.CharField(max_length=10, blank=True)
    nivel_modalidad = models.CharField(max_length=60, blank=True)
    categoria = models.CharField(max_length=20, blank=True)
    zona = models.CharField(max_length=30, blank=True)
    localidad_paraje = models.CharField(max_length=80, blank=True)
    activa = models.BooleanField(default=True)

    class Meta:
        db_table = "personal_unidad_educativa"
        ordering = ["descripcion", "numero"]
        verbose_name = "unidad educativa"
        verbose_name_plural = "unidades educativas"

    def __str__(self):
        return self.descripcion or self.numero or str(self.pk)


class Especialidad(models.Model):
    titulo = models.CharField(max_length=120, unique=True)
    activa = models.BooleanField(default=True)

    class Meta:
        db_table = "personal_especialidad_catalogo"
        ordering = ["titulo"]

    def __str__(self):
        return self.titulo


class Motivo(models.Model):
    codigo = models.CharField(max_length=5, unique=True)
    descripcion = models.CharField(max_length=200)
    activo = models.BooleanField(default=True)

    class Meta:
        db_table = "personal_motivo"
        ordering = ["descripcion"]

    def __str__(self):
        return self.descripcion


def problema_de_horas(hs_nombradas, horas_por_dia):
    """
    Control de horas cátedra: el horario semanal de una designación tiene que
    sumar las horas cátedra nombradas en ella. Devuelve None si coinciden, o
    el texto del problema. Es la única regla: la usan el formulario de
    designación, la importación CSV y las alertas de Reportes.
    """
    total = sum(int(horas or 0) for horas in horas_por_dia)
    if not hs_nombradas:
        if total:
            return (
                "Indique las horas cátedra nombradas de la designación "
                f"(el horario semanal suma {total})."
            )
        return "Indique las horas cátedra nombradas y el horario semanal."
    if total != hs_nombradas:
        return (
            f"El horario semanal suma {total} horas y la designación tiene "
            f"{hs_nombradas} horas cátedra nombradas: deben coincidir."
        )
    return None


def _usuario_de_la_peticion():
    """Usuario de la petición en curso (lo guarda el middleware de reportes)."""
    # Import local: reportes importa personal, no al revés.
    from reportes.usuario_actual import obtener_usuario_actual

    return obtener_usuario_actual()


class TipoInstrumentoLegal(ConAutoria):
    """
    Catálogo de tipos de instrumento legal (RF-05): Resolución, Disposición,
    etc. Se administra desde Personal → Catálogos y alimenta el campo «tipo de
    norma» de las designaciones y el «tipo de instrumento» de las licencias.
    """

    nombre = models.CharField(max_length=30, unique=True)
    activo = models.BooleanField(default=True)

    class Meta:
        db_table = "personal_tipo_instrumento_legal"
        ordering = ["nombre"]
        verbose_name = "tipo de instrumento legal"
        verbose_name_plural = "tipos de instrumento legal"

    def __str__(self):
        return self.nombre

    @classmethod
    def opciones(cls, actual=""):
        """Lista (valor, etiqueta) para un desplegable: los activos y el actual."""
        nombres = list(
            cls.objects.filter(activo=True).values_list("nombre", flat=True)
        )
        if actual and actual not in nombres:
            nombres.append(actual)
        return [("", "---------")] + [(nombre, nombre) for nombre in nombres]


class Designacion(ConAutoria):
    class Situacion(models.TextChoices):
        TITULAR = "TIT", "Titular"
        INTERINO = "INT", "Interino"
        SUPLENTE = "SUP", "Suplente"

    class TipoNorma(models.TextChoices):
        # Valores iniciales del catálogo TipoInstrumentoLegal (RF-05). El campo
        # `norma_tipo` ya no está limitado a esta lista: toma sus opciones del
        # catálogo, que se administra desde la pantalla de catálogos.
        RESOLUCION = "Resolución", "Resolución"
        DISPOSICION = "Disposición", "Disposición"

    persona = models.ForeignKey(
        Persona,
        on_delete=models.PROTECT,
        related_name="designaciones",
    )
    cargo = models.ForeignKey(
        Cargo,
        on_delete=models.PROTECT,
        related_name="designaciones",
    )
    espacio_curricular = models.ForeignKey(
        EspacioCurricular,
        on_delete=models.PROTECT,
        related_name="designaciones",
        blank=True,
        null=True,
    )
    # Carrera en la que el docente dicta la materia: una de las carreras de
    # `espacio_curricular` (la misma materia puede estar en varias).
    carrera = models.ForeignKey(
        Carrera,
        on_delete=models.PROTECT,
        related_name="designaciones",
        blank=True,
        null=True,
    )
    unidad_educativa = models.ForeignKey(
        UnidadEducativa,
        on_delete=models.PROTECT,
        related_name="designaciones",
        blank=True,
        null=True,
    )
    especialidad = models.ForeignKey(
        Especialidad,
        on_delete=models.PROTECT,
        related_name="designaciones",
        blank=True,
        null=True,
    )
    reemplaza = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        related_name="reemplazos",
        blank=True,
        null=True,
    )
    situacion_revista = models.CharField(
        max_length=30,
        choices=Situacion.choices,
        blank=True,
    )
    anio_curso = models.CharField(max_length=10, blank=True)
    division_seccion = models.CharField(max_length=20, blank=True)
    turno = models.CharField(max_length=20, blank=True)
    hs_catedra = models.PositiveSmallIntegerField(
        blank=True,
        null=True,
        validators=[MaxValueValidator(255)],
    )
    jornada = models.CharField(max_length=30, blank=True)
    disp_alta_nro = models.CharField(max_length=20, blank=True)
    sello_regional_as = models.CharField(max_length=30, blank=True)
    motivo = models.ForeignKey(
        Motivo,
        on_delete=models.PROTECT,
        related_name="designaciones",
        blank=True,
        null=True,
    )
    norma_tipo = models.CharField(
        max_length=30,
        blank=True,
    )
    norma_numero = models.CharField(max_length=30, blank=True)
    norma_anio = models.PositiveSmallIntegerField(blank=True, null=True)
    organismo_emisor = models.CharField(max_length=120, blank=True)
    desde = models.DateField()
    # RN-09: vigencia SIN INICIO (ver FECHA_SIN_INICIO). SIN TERMINO es
    # `hasta` vacío.
    # db_default: los INSERT de datos_prueba.sql no traen esta columna.
    sin_inicio = models.BooleanField(default=False, db_default=False)
    hasta = models.DateField(blank=True, null=True)
    pof = models.CharField(max_length=30, blank=True)
    anio_pof = models.PositiveSmallIntegerField(blank=True, null=True)
    novedad = models.CharField(max_length=40, blank=True)
    activo = models.BooleanField(default=True)
    observaciones = models.TextField(blank=True)
    es_suplencia = models.BooleanField(default=False)
    plazo_indeterminado = models.BooleanField(default=False)

    class Meta:
        db_table = "personal_designacion"
        ordering = ["persona__apellido_nombre", "desde"]
        constraints = [
            models.CheckConstraint(
                condition=Q(hasta__isnull=True) | Q(hasta__gte=F("desde")),
                name="ck_designacion_fechas",
            ),
        ]
        indexes = [
            models.Index(
                fields=["persona", "activo"],
                name="ix_designacion_persona_activo",
            ),
            models.Index(
                fields=["cargo", "activo"],
                name="ix_designacion_cargo_activo",
            ),
            models.Index(fields=["desde", "hasta"], name="ix_desig_vigencia"),
        ]

    @property
    def desde_texto(self):
        """Desde para mostrar: dd/mm/aaaa o «SIN INICIO» (RN-09)."""
        if self.sin_inicio or self.desde == FECHA_SIN_INICIO:
            return TEXTO_SIN_INICIO
        return self.desde.strftime("%d/%m/%Y") if self.desde else ""

    @property
    def hasta_texto(self):
        """Hasta para mostrar: dd/mm/aaaa o «SIN TERMINO» (RN-09)."""
        return self.hasta.strftime("%d/%m/%Y") if self.hasta else TEXTO_SIN_TERMINO

    @property
    def nombre_materia(self):
        """La materia que dicta, o el cargo si la designación no tiene una."""
        if self.espacio_curricular_id:
            return self.espacio_curricular.nombre
        return self.cargo.descripcion

    @property
    def materia_y_carrera(self):
        """
        «Álgebra (Profesorado en Física)»: la misma materia puede dictarse en
        varias carreras, así que el nombre solo no alcanza para distinguirla.
        """
        if self.espacio_curricular_id and self.carrera_id:
            return f"{self.nombre_materia} ({self.carrera.nombre})"
        return self.nombre_materia

    def vigente_en(self, fecha):
        return (
            self.activo
            and self.desde <= fecha
            and (self.hasta is None or fecha <= self.hasta)
        )

    def problema_de_horas(self):
        """Texto del desajuste entre el horario y las horas nombradas, o None."""
        return problema_de_horas(
            self.hs_catedra, [h.horas_catedra for h in self.horarios.all()]
        )

    def _completar_carrera(self):
        """Si la materia está en una sola carrera, la designación toma esa."""
        if self.espacio_curricular_id and not self.carrera_id:
            carreras = list(
                self.espacio_curricular.carreras.values_list("pk", flat=True)[:2]
            )
            if len(carreras) == 1:
                self.carrera_id = carreras[0]

    def clean(self):
        errores = {}
        self._completar_carrera()
        if self.espacio_curricular_id:
            carreras_materia = set(
                self.espacio_curricular.carreras.values_list("pk", flat=True)
            )
            if carreras_materia and not self.carrera_id:
                errores["carrera"] = (
                    "La materia se dicta en varias carreras: indique en cuál."
                )
            elif self.carrera_id and carreras_materia and (
                self.carrera_id not in carreras_materia
            ):
                errores["carrera"] = (
                    "La materia elegida no pertenece a esa carrera."
                )
        if self.plazo_indeterminado and not self.es_suplencia:
            errores["plazo_indeterminado"] = (
                "El plazo indeterminado sólo corresponde a una suplencia."
            )
        if self.es_suplencia and not self.plazo_indeterminado and self.hasta is None:
            errores["hasta"] = (
                "Indique la fecha de cese en Hasta o escriba SIN TERMINO "
                "(plazo indeterminado)."
            )
        if self.plazo_indeterminado and self.hasta is not None:
            errores["hasta"] = (
                "Una designación con plazo indeterminado no puede tener fecha de cese."
            )
        if self.reemplaza_id:
            if not self.es_suplencia:
                errores["reemplaza"] = (
                    "Sólo una suplencia puede reemplazar otra designación."
                )
            elif self.persona_id == self.reemplaza.persona_id:
                errores["reemplaza"] = (
                    "El docente suplente no puede reemplazarse a sí mismo."
                )
            elif (
                self._state.adding
                and self.desde
                and not self.reemplaza.vigente_en(self.desde)
            ):
                errores["reemplaza"] = (
                    "La designación reemplazada no está vigente al inicio de la suplencia."
                )
        if errores:
            raise ValidationError(errores)

    def save(self, *args, **kwargs):
        with transaction.atomic():
            es_nueva = self._state.adding
            anterior = None
            campos_historial = (
                "persona_id",
                "cargo_id",
                "espacio_curricular_id",
                "carrera_id",
                "unidad_educativa_id",
                "especialidad_id",
                "reemplaza_id",
                "situacion_revista",
                "anio_curso",
                "division_seccion",
                "turno",
                "hs_catedra",
                "jornada",
                "disp_alta_nro",
                "sello_regional_as",
                "motivo_id",
                "norma_tipo",
                "norma_numero",
                "norma_anio",
                "organismo_emisor",
                "desde",
                "sin_inicio",
                "hasta",
                "pof",
                "anio_pof",
                "novedad",
                "activo",
                "observaciones",
                "es_suplencia",
                "plazo_indeterminado",
            )
            # RN-09: SIN INICIO se guarda con la fecha convenida.
            if self.sin_inicio:
                self.desde = FECHA_SIN_INICIO
            elif self.desde == FECHA_SIN_INICIO:
                self.sin_inicio = True
            self._completar_carrera()
            if not es_nueva:
                anterior = (
                    type(self).objects.filter(pk=self.pk)
                    .values(*campos_historial)
                    .first()
                )

            super().save(*args, **kwargs)

            actual = {
                campo: getattr(self, campo)
                for campo in campos_historial
            }
            if anterior is not None and anterior == actual:
                return

            if es_nueva:
                accion = HistorialDesignacion.Accion.ALTA
            elif anterior and anterior["activo"] and not self.activo:
                accion = HistorialDesignacion.Accion.BAJA
            elif (
                anterior
                and anterior["situacion_revista"] != self.situacion_revista
            ):
                accion = HistorialDesignacion.Accion.CAMBIO_SITUACION
            elif anterior and anterior["desde"] != self.desde:
                accion = HistorialDesignacion.Accion.TOMA_POSESION
            elif anterior:
                accion = HistorialDesignacion.Accion.MODIFICACION
            else:
                return

            HistorialDesignacion.objects.create(
                designacion=self,
                accion=accion,
                situacion_revista=self.situacion_revista,
                cargo_id=self.cargo_id,
                espacio_curricular_id=self.espacio_curricular_id,
                desde=self.desde,
                hasta=self.hasta,
                activo=self.activo,
                datos_anteriores=_serializar_valores(anterior),
                datos_nuevos=_serializar_valores(actual),
                # RF-20: usuario responsable del cambio.
                usuario=_usuario_de_la_peticion(),
            )

    def __str__(self):
        return (
            f"{self.persona.apellido_nombre} - "
            f"{self.cargo.descripcion} - "
            f"{TEXTO_SIN_INICIO if self.sin_inicio else self.desde}"
        )


class Horario(models.Model):
    class Dia(models.TextChoices):
        LUNES = "LUN", "Lunes"
        MARTES = "MAR", "Martes"
        MIERCOLES = "MIE", "Miércoles"
        JUEVES = "JUE", "Jueves"
        VIERNES = "VIE", "Viernes"

    designacion = models.ForeignKey(
        Designacion,
        on_delete=models.CASCADE,
        related_name="horarios",
    )
    dia = models.CharField(max_length=3, choices=Dia.choices)
    horas_catedra = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(255)]
    )
    hora_inicio = models.TimeField(blank=True, null=True)
    hora_fin = models.TimeField(blank=True, null=True)

    class Meta:
        db_table = "personal_horario"
        ordering = ["dia"]
        constraints = [
            models.UniqueConstraint(
                fields=["designacion", "dia"],
                name="uq_horario_desig_dia",
            ),
            models.CheckConstraint(
                condition=(
                    Q(hora_inicio__isnull=True)
                    | Q(hora_fin__isnull=True)
                    | Q(hora_fin__gt=F("hora_inicio"))
                ),
                name="ck_horario_horas",
            ),
        ]

    def __str__(self):
        return f"{self.get_dia_display()}: {self.horas_catedra} horas"


class HistorialDesignacion(models.Model):
    class Accion(models.TextChoices):
        ALTA = "ALTA", "Alta"
        MODIFICACION = "MODIFICACION", "Modificación"
        BAJA = "BAJA", "Baja"
        TOMA_POSESION = "TOMA_POSESION", "Toma de posesión"
        CAMBIO_SITUACION = "CAMBIO_SITUACION", "Cambio de situación"

    designacion = models.ForeignKey(
        Designacion,
        on_delete=models.PROTECT,
        related_name="historial",
    )
    accion = models.CharField(max_length=20, choices=Accion.choices)
    fecha_hora = models.DateTimeField(auto_now_add=True)
    situacion_revista = models.CharField(max_length=20, blank=True)
    cargo_id = models.CharField(max_length=10)
    espacio_curricular_id = models.PositiveBigIntegerField(blank=True, null=True)
    desde = models.DateField()
    hasta = models.DateField(blank=True, null=True)
    activo = models.BooleanField()
    datos_anteriores = models.JSONField(default=dict)
    datos_nuevos = models.JSONField(default=dict)
    # RF-20: quién hizo el cambio (vacío si vino de un comando o del shell).
    usuario = models.ForeignKey(
        "auth.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="cambios_de_designaciones",
    )

    class Meta:
        db_table = "personal_historial_designacion"
        ordering = ["-fecha_hora", "-pk"]
        verbose_name = "historial de designación"
        verbose_name_plural = "historiales de designación"


class ImportacionPersonalError(models.Model):
    archivo = models.CharField(max_length=255)
    numero_fila = models.PositiveIntegerField()
    dni_texto = models.CharField(max_length=20, blank=True)
    motivo_error = models.CharField(max_length=255)
    fila_original = models.JSONField(default=dict)
    fecha_hora = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "personal_importacion_error"
        ordering = ["-fecha_hora", "numero_fila"]
        verbose_name = "error de importación de personal"
        verbose_name_plural = "errores de importación de personal"

    def __str__(self):
        return f"{self.archivo}, fila {self.numero_fila}: {self.motivo_error}"


def _serializar_valores(valores):
    if not valores:
        return {}
    return {
        clave: valor.isoformat() if hasattr(valor, "isoformat") else valor
        for clave, valor in valores.items()
    }
