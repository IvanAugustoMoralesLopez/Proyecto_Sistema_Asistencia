from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


def anio_actual():
    return timezone.localdate().year


class ParametroSistema(models.Model):
    """
    Parámetros globales del sistema (RF-21).

    Es una tabla de una sola fila (pk=1). El resto de los módulos debe
    leerla con ParametroSistema.obtener() en lugar de fijar valores a mano.
    """

    codigo_oficina = models.CharField(
        "Código de oficina",
        max_length=10,
        default="1452",
    )
    nombre_oficina = models.CharField(
        "Nombre de la oficina",
        max_length=120,
        default="IESETyFP",
    )
    ciclo_lectivo = models.PositiveSmallIntegerField(
        "Ciclo lectivo",
        default=anio_actual,
        validators=[MinValueValidator(2000), MaxValueValidator(2100)],
    )
    # RF-18: límite anual reglamentario de inasistencias y permisos por
    # agente. El Documento de Requerimientos no fija el número: el valor por
    # defecto es provisorio y lo define el área administrativa desde la
    # pantalla de parámetros.
    limite_inasistencias_anual = models.PositiveSmallIntegerField(
        "Límite anual de inasistencias y permisos (días por agente)",
        default=6,
        db_default=6,
        validators=[MinValueValidator(1), MaxValueValidator(365)],
    )
    # RN-08: el tope de días de cada artículo se cuenta por ciclo, que
    # empieza el primer día de este mes. 1 = año calendario (lo que dice el
    # nomenclador: «X días por año»); 4 = de abril a marzo.
    mes_inicio_ciclo = models.PositiveSmallIntegerField(
        "Mes en que empieza el ciclo del tope de licencias",
        default=1,
        db_default=1,
        validators=[MinValueValidator(1), MaxValueValidator(12)],
        help_text="El tope anual de licencias se cuenta desde el día 1 de este mes.",
    )
    actualizado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="parametros_actualizados",
    )
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "reportes_parametro_sistema"
        verbose_name = "Parámetro del sistema"
        verbose_name_plural = "Parámetros del sistema"
        # Permisos de la Pantalla 4 (se asignan a los roles en roles.py).
        permissions = [
            ("gestionar_parametros", "Puede modificar los parámetros del sistema"),
            ("ver_bitacora", "Puede consultar la bitácora de auditoría"),
            ("gestionar_usuarios", "Puede administrar usuarios y roles"),
            ("consultar_licencias", "Puede usar el módulo de consultas de licencias"),
        ]

    def save(self, *args, **kwargs):
        self.pk = 1  # una única fila de configuración
        super().save(*args, **kwargs)

    @classmethod
    def obtener(cls):
        parametros, _ = cls.objects.get_or_create(pk=1)
        return parametros

    def __str__(self):
        return f"Oficina {self.codigo_oficina} - {self.nombre_oficina} ({self.ciclo_lectivo})"


class DetalleEvento(models.Model):
    """
    De dónde vino cada evento de la bitácora (RF-20): IP, navegador, ruta y
    comando. Vive en reportes para no tocar el modelo de asistencias; cada
    evento tiene como mucho un detalle. Igual que el evento, no se edita ni
    se borra (ver signals.py).
    """

    evento = models.OneToOneField(
        "asistencias.EventoAsistencia",
        # DO_NOTHING y no PROTECT: borrar un evento lo corta la señal con
        # BitacoraInalterable, que es el mensaje correcto.
        on_delete=models.DO_NOTHING,
        related_name="detalle",
    )
    ip = models.CharField(max_length=45, blank=True)
    user_agent = models.CharField(max_length=300, blank=True)
    metodo = models.CharField(max_length=10, blank=True)
    ruta = models.CharField(max_length=300, blank=True)
    estado_http = models.PositiveSmallIntegerField(null=True, blank=True)
    origen = models.CharField(
        max_length=100,
        blank=True,
        help_text="«web», o el comando de manage.py si no hubo petición.",
    )

    class Meta:
        db_table = "reportes_detalle_evento"
        verbose_name = "Detalle de evento"
        verbose_name_plural = "Detalles de eventos"
