from django.apps import apps as global_apps
from django.contrib.auth import get_user_model
from django.contrib.auth.management import create_permissions
from django.contrib.auth.models import Group
from django.contrib.auth.signals import (
    user_logged_in,
    user_logged_out,
    user_login_failed,
)
from django.db import DEFAULT_DB_ALIAS
from django.db.models.signals import (
    m2m_changed,
    post_delete,
    post_migrate,
    post_save,
    pre_delete,
    pre_save,
)
from django.dispatch import receiver

from asistencias.models import EventoAsistencia
from licencias.models import LicenciaArticulo, LicenciaOtorgada
from personal.models import (
    Cargo,
    Carrera,
    EspacioCurricular,
    Persona,
    TipoInstrumentoLegal,
)

from .auditoria import (
    AccionesReportes,
    a_json,
    foto_en_base,
    ip_de,
    origen_sin_peticion,
    registrar_evento,
)
from .models import DetalleEvento
from .roles import crear_grupos
from .usuario_actual import obtener_peticion_actual, obtener_usuario_actual

User = get_user_model()


class BitacoraInalterable(Exception):
    """Se intentó modificar o borrar un registro de la bitácora (RF-20)."""


@receiver(post_migrate)
def crear_roles(sender, **kwargs):
    """Crea los grupos Bedelía / Secretaría / Subsecretaría."""
    if sender.label != "reportes":
        return

    using = kwargs.get("using", DEFAULT_DB_ALIAS)

    # Los permisos se crean en su propio post_migrate; los generamos acá
    # para no depender del orden en que se ejecutan las señales.
    for label in ("asistencias", "reportes", "personal", "licencias"):
        create_permissions(
            global_apps.get_app_config(label),
            verbosity=0,
            using=using,
        )

    crear_grupos(using)


@receiver(pre_save, sender=EventoAsistencia)
def impedir_edicion_de_eventos(sender, instance, raw=False, **kwargs):
    if not raw and not instance._state.adding:
        raise BitacoraInalterable("Los eventos de la bitácora no se pueden modificar.")


@receiver(pre_delete, sender=EventoAsistencia)
def impedir_borrado_de_eventos(sender, instance, **kwargs):
    raise BitacoraInalterable("Los eventos de la bitácora no se pueden borrar.")


MODELOS_INMUTABLES = (EventoAsistencia, DetalleEvento)


@receiver(pre_save, sender=DetalleEvento)
def impedir_edicion_de_detalles(sender, instance, raw=False, **kwargs):
    if not raw and not instance._state.adding:
        raise BitacoraInalterable("Los eventos de la bitácora no se pueden modificar.")


@receiver(pre_delete, sender=DetalleEvento)
def impedir_borrado_de_detalles(sender, instance, **kwargs):
    raise BitacoraInalterable("Los eventos de la bitácora no se pueden borrar.")


@receiver(post_save, sender=EventoAsistencia)
def completar_detalle(sender, instance, created, raw=False, **kwargs):
    """De cada evento nuevo guarda desde dónde se hizo (IP, navegador, ruta)."""
    if raw or not created:
        return
    p = obtener_peticion_actual()
    DetalleEvento.objects.create(
        evento=instance,
        ip=ip_de(p) or "",
        user_agent=(p.META.get("HTTP_USER_AGENT", "") if p else "")[:300],
        metodo=(p.method if p else "")[:10],
        ruta=(p.path if p else "")[:300],
        estado_http=getattr(p, "_bitacora_estado", None) if p else None,
        origen="web" if p else origen_sin_peticion(),
    )


# ───────────── Auditoría de licencias, legajos y catálogos (RF-20) ─────────────
#
# Cada alta, modificación y baja de una licencia otorgada, un legajo o un
# catálogo deja un evento en la bitácora única (EventoAsistencia) con el usuario de la
# petición, ya venga de una vista o del admin. El evento se crea dentro de la
# misma transacción que el cambio: si el cambio se revierte, el evento también.

Accion = AccionesReportes

_AUDITADOS = {
    LicenciaOtorgada: (Accion.LICENCIA_ALTA, Accion.LICENCIA_EDITAR, Accion.LICENCIA_BAJA),
    LicenciaArticulo: (Accion.CATALOGO_ALTA, Accion.CATALOGO_EDITAR, Accion.CATALOGO_BAJA),
    Cargo: (Accion.CATALOGO_ALTA, Accion.CATALOGO_EDITAR, Accion.CATALOGO_BAJA),
    Carrera: (Accion.CATALOGO_ALTA, Accion.CATALOGO_EDITAR, Accion.CATALOGO_BAJA),
    EspacioCurricular: (Accion.CATALOGO_ALTA, Accion.CATALOGO_EDITAR, Accion.CATALOGO_BAJA),
    TipoInstrumentoLegal: (Accion.CATALOGO_ALTA, Accion.CATALOGO_EDITAR, Accion.CATALOGO_BAJA),
    Persona: (Accion.LEGAJO_ALTA, Accion.LEGAJO_EDITAR, Accion.LEGAJO_BAJA),
}


def _campos_ignorados(modelo):
    """
    Campos que se completan solos y no son una modificación real: las fechas
    automáticas y quién creó el registro (el evento ya guarda el usuario).
    """
    ignorados = {
        f.attname
        for f in modelo._meta.concrete_fields
        if getattr(f, "auto_now", False)
        or getattr(f, "auto_now_add", False)
        or f.name in ("creado_por", "creado_en")
    }
    if modelo is User:
        # La contraseña nunca va a la bitácora (su cambio tiene su propio
        # evento) y last_login cambia en cada ingreso: ya lo cuenta LOGIN.
        ignorados |= {"password", "last_login"}
    return ignorados


def _con_datos_de_licencia(valores):
    """Agrega DNI, docente y artículo para que la bitácora se pueda leer y filtrar."""
    if not valores:
        return valores
    from personal.models import Designacion

    designacion = (
        Designacion.objects.select_related("persona")
        .filter(pk=valores.get("designacion_id"))
        .first()
    )
    articulo = LicenciaArticulo.objects.filter(pk=valores.get("articulo_id")).first()
    extra = {}
    if designacion:
        extra["dni"] = designacion.persona.dni
        extra["docente"] = designacion.persona.apellido_nombre
    if articulo:
        extra["articulo"] = articulo.articulo
    return {**valores, **extra}


def _con_datos_de_persona(valores):
    """
    Para el resto de los modelos ligados a un docente (designaciones,
    horarios, renglones de planilla…): agrega DNI y nombre, así la bitácora
    se puede filtrar por DNI igual que con las licencias.
    """
    if not valores or "dni" in valores:
        return valores
    from personal.models import Designacion

    if valores.get("persona_id"):
        dni = valores["persona_id"]
    elif valores.get("designacion_id"):
        dni = (
            Designacion.objects.filter(pk=valores["designacion_id"])
            .values_list("persona_id", flat=True)
            .first()
        )
    else:
        return valores
    if not dni:
        return valores
    persona = Persona.objects.filter(pk=dni).values_list("apellido_nombre", flat=True).first()
    return {**valores, "dni": dni, "docente": persona or ""}


def _foto(modelo, pk):
    valores = foto_en_base(modelo, pk)
    if valores is not None:
        for campo in _campos_ignorados(modelo):
            valores.pop(campo, None)
        if modelo is LicenciaOtorgada:
            valores = _con_datos_de_licencia(valores)
        elif _AUDITADOS.get(modelo, (None,))[0] == Accion.REGISTRO_ALTA:
            valores = _con_datos_de_persona(valores)
    return valores


def _descripcion(instancia):
    try:
        if isinstance(instancia, LicenciaOtorgada):
            persona = instancia.designacion.persona
            return (
                f"{persona.apellido_nombre} (DNI {persona.dni}) — "
                f"{instancia.articulo.articulo}, desde {instancia.desde:%d/%m/%Y}"
            )
        if isinstance(instancia, Persona):
            return f"Legajo: {instancia.apellido_nombre} (DNI {instancia.dni})"
        return f"{instancia._meta.verbose_name}: {instancia}"
    except Exception:  # la descripción nunca debe impedir guardar el evento
        return f"{instancia._meta.verbose_name} #{instancia.pk}"


def _registrar_generico(accion, motivo, antes, despues):
    usuario = obtener_usuario_actual()
    EventoAsistencia.objects.create(
        usuario_id=usuario.pk if usuario else None,
        accion=accion,
        motivo=motivo[:500],
        antes=antes,
        despues=despues,
    )


def _registrar(instancia, accion, antes, despues):
    _registrar_generico(accion, _descripcion(instancia), antes, despues)


# Usuarios y roles ya los registran sus pantallas (USUARIO_ALTA, USUARIO_EDITAR,
# PARAMETROS…). Para no duplicar, el registro genérico de estos modelos solo
# actúa cuando el cambio viene del admin de Django o de un comando/shell.
_SOLO_ADMIN_O_SISTEMA = (User, Group)


def debe_auditar(modelo):
    if modelo not in _SOLO_ADMIN_O_SISTEMA:
        return True
    p = obtener_peticion_actual()
    return p is None or p.path.startswith("/admin/")


def _antes_de_guardar(sender, instance, raw=False, **kwargs):
    nuevo = raw or instance._state.adding or instance.pk is None
    instance._auditoria_antes = None if nuevo else _foto(sender, instance.pk)
    if sender is User:
        instance._auditoria_password = (
            None if nuevo
            else User.objects.filter(pk=instance.pk).values_list("password", flat=True).first()
        )


def _despues_de_guardar(sender, instance, created, raw=False, **kwargs):
    if raw:
        return
    if sender is User and not created:
        anterior = getattr(instance, "_auditoria_password", None)
        if anterior is not None and anterior != instance.password:
            _registrar_generico(
                Accion.CAMBIO_PASSWORD,
                f"Cambio de contraseña de {instance.get_username()}",
                None,
                None,
            )
    if not debe_auditar(sender):
        return
    alta, editar, _ = _AUDITADOS[sender]
    antes = getattr(instance, "_auditoria_antes", None)
    despues = _foto(sender, instance.pk)
    if created:
        _registrar(instance, alta, None, despues)
    elif antes != despues:
        _registrar(instance, editar, antes, despues)


def _antes_de_borrar(sender, instance, **kwargs):
    instance._auditoria_baja = _foto(sender, instance.pk) if debe_auditar(sender) else None


def _despues_de_borrar(sender, instance, **kwargs):
    if not debe_auditar(sender):
        return
    _, _, baja = _AUDITADOS[sender]
    antes = getattr(instance, "_auditoria_baja", None)
    if antes is None:
        antes = a_json({
            f.attname: getattr(instance, f.attname)
            for f in sender._meta.concrete_fields
        })
    _registrar(instance, baja, antes, None)


for _modelo in _AUDITADOS:
    _uid = f"auditoria_{_modelo._meta.label_lower}"
    pre_save.connect(_antes_de_guardar, sender=_modelo, dispatch_uid=f"{_uid}_pre_save")
    post_save.connect(_despues_de_guardar, sender=_modelo, dispatch_uid=f"{_uid}_post_save")
    pre_delete.connect(_antes_de_borrar, sender=_modelo, dispatch_uid=f"{_uid}_pre_delete")
    post_delete.connect(_despues_de_borrar, sender=_modelo, dispatch_uid=f"{_uid}_post_delete")


# ───────────── Auditoría total: todo lo demás (RF-20 ampliado) ─────────────
#
# Cualquier modelo de estas apps que no esté en la lista de arriba ni en la
# de excluidos queda auditado solo: si un compañero agrega un modelo nuevo
# mañana, ya aparece en la bitácora sin tocar nada.

_APPS_AUDITADAS = ("personal", "licencias", "asistencias")

# Ya los registra su propio servicio con acciones más precisas, o son
# ruido técnico (bloqueos de edición, filas de errores de importación…).
_EXCLUIDOS = {
    "asistencias.eventoasistencia",     # es la bitácora misma
    "reportes.detalleevento",
    "licencias.registrobitacora",       # historial viejo, ya no se escribe
    "asistencias.registroasistencia",   # services/registro.py: CREAR/EDITAR/VALIDAR
    "asistencias.cierremensual",        # services/cierres.py: CERRAR/REABRIR
    "asistencias.cierrediario",         # services/cierres.py: CERRAR_DIA
    "asistencias.dianolaborable",       # services/calendario.py: CALENDARIO_*
    "asistencias.controlconcurrencia",  # bloqueo técnico
    "asistencias.sesionedicion",        # bloqueo técnico
    "personal.historialdesignacion",    # ya es un historial por diseño
    "personal.importacionpersonalerror",
}

_GENERICO = (Accion.REGISTRO_ALTA, Accion.REGISTRO_EDITAR, Accion.REGISTRO_BAJA)


def _modelos_genericos():
    modelos = [
        m
        for etiqueta in _APPS_AUDITADAS
        for m in global_apps.get_app_config(etiqueta).get_models()
        if m not in _AUDITADOS and m._meta.label_lower not in _EXCLUIDOS
    ]
    return modelos + [User, Group]


def _conectar(modelo):
    uid = f"auditoria_{modelo._meta.label_lower}"
    pre_save.connect(_antes_de_guardar, sender=modelo, dispatch_uid=f"{uid}_pre_save")
    post_save.connect(_despues_de_guardar, sender=modelo, dispatch_uid=f"{uid}_post_save")
    pre_delete.connect(_antes_de_borrar, sender=modelo, dispatch_uid=f"{uid}_pre_delete")
    post_delete.connect(_despues_de_borrar, sender=modelo, dispatch_uid=f"{uid}_post_delete")


for _modelo in _modelos_genericos():
    _AUDITADOS[_modelo] = _GENERICO
    _conectar(_modelo)


# Relaciones muchos-a-muchos (carreras de una materia, grupos de un usuario…)

def _accion_m2m(modelo):
    return Accion.CAMBIO_ROLES if modelo in _SOLO_ADMIN_O_SISTEMA else Accion.REGISTRO_EDITAR


def _relacion_cambiada(sender, instance, action, reverse, pk_set=None, **kwargs):
    modelo = type(instance)
    if modelo not in _AUDITADOS or not debe_auditar(modelo):
        return
    if action not in ("post_add", "post_remove", "post_clear"):
        return
    relacion = sender._meta.verbose_name or sender._meta.model_name
    ids = ", ".join(str(p) for p in sorted(pk_set or [], key=str))
    antes = despues = None
    if action == "post_add" and ids:
        despues = {f"{relacion} (agregados)": ids}
    elif action == "post_remove" and ids:
        antes = {f"{relacion} (quitados)": ids}
    elif action == "post_clear":
        antes = {f"{relacion}": "se quitaron todos"}
    if antes or despues:
        _registrar(instance, _accion_m2m(modelo), antes, despues)


for _modelo in list(_AUDITADOS):
    for _campo in _modelo._meta.many_to_many:
        m2m_changed.connect(
            _relacion_cambiada,
            sender=_campo.remote_field.through,
            dispatch_uid=f"auditoria_m2m_{_modelo._meta.label_lower}_{_campo.name}",
        )


# ───────────── Ingresos, salidas e intentos fallidos ─────────────
#
# Nunca se guarda la contraseña: del intento fallido solo el nombre de usuario.

@receiver(user_logged_in)
def registrar_ingreso(sender, request, user, **kwargs):
    registrar_evento(user, Accion.LOGIN, motivo=f"Ingreso de {user.get_username()}")


@receiver(user_logged_out)
def registrar_salida(sender, request, user, **kwargs):
    nombre = user.get_username() if user else "—"
    registrar_evento(user, Accion.LOGOUT, motivo=f"Cierre de sesión de {nombre}")


@receiver(user_login_failed)
def registrar_ingreso_fallido(sender, credentials, request=None, **kwargs):
    intentado = str(credentials.get("username") or credentials.get("email") or "")[:150]
    registrar_evento(
        None,
        Accion.LOGIN_FALLIDO,
        motivo=f"Intento fallido de ingreso con el usuario «{intentado}»",
        despues={"usuario_intentado": intentado},
    )
