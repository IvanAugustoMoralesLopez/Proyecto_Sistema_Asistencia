"""
Cambios masivos (RF-20): los que NO pasan por las señales de Django.

`QuerySet.update()`, `bulk_create()` y `bulk_update()` escriben en la base sin
llamar a `save()`, así que `post_save` nunca se entera. Para que un
`Designacion.objects.filter(...).update(...)` no sea un agujero en la
bitácora, `instalar()` envuelve esos tres métodos: si el modelo es uno de los
auditados, deja un evento CAMBIO_MASIVO con quién, cuántos registros y qué
valores cambiaron (el detalle campo por campo llega hasta LIMITE_DETALLE
registros; de ahí en adelante queda solo el total).

También impide `update()` y `bulk_update()` sobre la propia bitácora.

Lo que ningún código de Django puede ver: SQL a mano, la consola de MariaDB o
un `_raw_delete`. Para eso hace falta proteger la base (ver BITACORA.md).
"""

import contextvars

from django.db.models.query import QuerySet

from .auditoria import AccionesReportes, a_json

LIMITE_DETALLE = 50

_original_update = QuerySet.update
_original_bulk_update = QuerySet.bulk_update
_original_bulk_create = QuerySet.bulk_create
_adentro = contextvars.ContextVar("auditoria_masiva_adentro", default=False)


def _inmutable(modelo):
    from .signals import MODELOS_INMUTABLES

    return modelo in MODELOS_INMUTABLES


def _auditar(modelo):
    from . import signals

    return (
        not _adentro.get()
        and modelo in signals._AUDITADOS
        and signals.debe_auditar(modelo)
    )


def _fotos(modelo, pks, campos=None):
    from . import signals

    ignorados = signals._campos_ignorados(modelo)
    filas = modelo.objects.filter(pk__in=pks).values()
    resultado = {}
    for fila in filas:
        fila = a_json(fila)
        resultado[fila[modelo._meta.pk.attname]] = {
            c: v
            for c, v in fila.items()
            if c not in ignorados and (campos is None or c in campos)
        }
    return resultado


def _diferencias(modelo, antes, despues):
    """Dos dicts planos «pk · campo» con solo lo que cambió."""
    a, d = {}, {}
    for pk, valores_antes in antes.items():
        valores_despues = despues.get(pk)
        if valores_despues is None:
            continue
        for campo, valor in valores_antes.items():
            if valores_despues.get(campo) != valor:
                a[f"{pk} · {campo}"] = valor
                d[f"{pk} · {campo}"] = valores_despues.get(campo)
    return a, d


def _registrar(modelo, motivo, antes=None, despues=None):
    from . import signals

    _adentro.set(True)
    try:
        signals._registrar_generico(
            AccionesReportes.CAMBIO_MASIVO, f"{motivo}", antes, despues
        )
    finally:
        _adentro.set(False)


def _update(self, **kwargs):
    modelo = self.model
    if _inmutable(modelo):
        from .signals import BitacoraInalterable

        raise BitacoraInalterable("Los eventos de la bitácora no se pueden modificar.")
    if not _auditar(modelo):
        return _original_update(self, **kwargs)

    pk_attr = modelo._meta.pk.attname
    pks = list(self.values_list(pk_attr, flat=True)[: LIMITE_DETALLE + 1])
    detalle_pks = pks[:LIMITE_DETALLE]
    antes = _fotos(modelo, detalle_pks)
    cantidad = _original_update(self, **kwargs)
    if cantidad:
        despues = _fotos(modelo, detalle_pks)
        a, d = _diferencias(modelo, antes, despues)
        if a or cantidad > LIMITE_DETALLE:
            parcial = (
                f" (detalle de los primeros {LIMITE_DETALLE})"
                if cantidad > LIMITE_DETALLE
                else ""
            )
            _registrar(
                modelo,
                f"Actualización masiva de {cantidad} registro(s) de "
                f"{modelo._meta.verbose_name}{parcial}",
                a,
                d,
            )
    return cantidad


def _bulk_update(self, objs, fields, *args, **kwargs):
    modelo = self.model
    if _inmutable(modelo):
        from .signals import BitacoraInalterable

        raise BitacoraInalterable("Los eventos de la bitácora no se pueden modificar.")
    objs = list(objs)
    if not _auditar(modelo) or not objs:
        return _original_bulk_update(self, objs, fields, *args, **kwargs)

    pks = [o.pk for o in objs if o.pk is not None][:LIMITE_DETALLE]
    campos = {modelo._meta.get_field(f).attname for f in fields}
    antes = _fotos(modelo, pks, campos)
    cantidad = _original_bulk_update(self, objs, fields, *args, **kwargs)
    despues = _fotos(modelo, pks, campos)
    a, d = _diferencias(modelo, antes, despues)
    if a or len(objs) > LIMITE_DETALLE:
        _registrar(
            modelo,
            f"Actualización masiva de {len(objs)} registro(s) de "
            f"{modelo._meta.verbose_name} (campos: {', '.join(fields)})",
            a,
            d,
        )
    return cantidad


def _bulk_create(self, objs, *args, **kwargs):
    modelo = self.model
    creados = _original_bulk_create(self, objs, *args, **kwargs)
    if _auditar(modelo) and creados:
        pks = [o.pk for o in creados if o.pk is not None]
        _registrar(
            modelo,
            f"Alta masiva de {len(creados)} registro(s) de {modelo._meta.verbose_name}",
            None,
            {"registros": ", ".join(str(p) for p in pks[:LIMITE_DETALLE])} if pks else None,
        )
    return creados


def instalar():
    """Idempotente: se puede llamar más de una vez (ready() en tests, etc.)."""
    QuerySet.update = _update
    QuerySet.bulk_update = _bulk_update
    QuerySet.bulk_create = _bulk_create
