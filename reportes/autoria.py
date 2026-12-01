"""
Autoría de los registros (RF-20): quién creó cada uno y cuándo.

`ConAutoria` es la base de los modelos que carga el personal (legajos,
designaciones, licencias, calendario y catálogos). El usuario sale de la
petición en curso, así que vale lo mismo para una pantalla, la importación CSV
o el admin. Desde un comando o el shell no hay usuario y queda vacío.

Los cambios posteriores no se guardan acá: quedan en la bitácora y en el
historial de designaciones.

Este módulo no importa otros modelos, así que lo puede usar cualquier app.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone

from .usuario_actual import obtener_usuario_actual


class ConAutoria(models.Model):
    # Vacíos en los registros anteriores a este cambio.
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        editable=False,
        on_delete=models.PROTECT,
        related_name="+",
    )
    # Sin auto_now_add: la migración les pondría su propia fecha a los viejos.
    creado_en = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self._state.adding:
            if self.creado_en is None:
                self.creado_en = timezone.now()
            if self.creado_por_id is None:
                usuario = obtener_usuario_actual()
                if usuario is not None:
                    self.creado_por_id = usuario.pk
        super().save(*args, **kwargs)
