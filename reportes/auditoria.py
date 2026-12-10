import json

from django.core.serializers.json import DjangoJSONEncoder

from asistencias.models import EventoAsistencia


def registrar_evento(usuario, accion, *, motivo="", antes=None, despues=None):
    """
    Deja un evento en la bitácora (RF-20) para cambios de configuración que
    no están ligados a un registro de asistencia: usuarios y parámetros.
    Nunca incluir contraseñas en antes/despues.
    """
    return EventoAsistencia.objects.create(
        usuario=usuario,
        accion=accion,
        motivo=motivo,
        antes=antes,
        despues=despues,
    )


def datos_usuario(usuario, rol):
    """Foto de los datos de un usuario que interesan para auditar."""
    return {
        "usuario": usuario.username,
        "nombre": usuario.first_name,
        "apellido": usuario.last_name,
        "email": usuario.email,
        "activo": usuario.is_active,
        "rol": rol,
    }


def a_json(valores):
    """Pasa fechas, decimales, etc. a tipos que acepta un JSONField."""
    return json.loads(json.dumps(valores, cls=DjangoJSONEncoder))


def foto_en_base(modelo, pk):
    """Valores actuales de un registro tal como están en la base (o None)."""
    fila = modelo.objects.filter(pk=pk).values().first()
    return a_json(fila) if fila else None


class AccionesReportes:
    """
    Acciones de auditoría que registra reportes (RF-20) además de las de
    `EventoAsistencia.Accion`. Son códigos de texto: el campo `accion` es un
    CharField, así que no hace falta tocar el modelo de asistencias.
    """

    LICENCIA_ALTA = "LICENCIA_ALTA"
    LICENCIA_EDITAR = "LICENCIA_EDITAR"
    LICENCIA_BAJA = "LICENCIA_BAJA"
    CATALOGO_ALTA = "CATALOGO_ALTA"
    CATALOGO_EDITAR = "CATALOGO_EDITAR"
    CATALOGO_BAJA = "CATALOGO_BAJA"
    IMPORTACION = "IMPORTACION"
    PLANILLA_MENSUAL = "PLANILLA_MENSUAL"
    LEGAJO_ALTA = "LEGAJO_ALTA"
    LEGAJO_EDITAR = "LEGAJO_EDITAR"
    LEGAJO_BAJA = "LEGAJO_BAJA"

    # Auditoría total: todo lo demás que pasa en el sistema.
    REGISTRO_ALTA = "REGISTRO_ALTA"          # alta de cualquier otro dato
    REGISTRO_EDITAR = "REGISTRO_EDITAR"      # modificación de cualquier otro dato
    REGISTRO_BAJA = "REGISTRO_BAJA"          # baja de cualquier otro dato
    CAMBIO_MASIVO = "CAMBIO_MASIVO"          # update()/bulk_*() sobre varios registros
    CAMBIO_PASSWORD = "CAMBIO_PASSWORD"      # nunca guarda la contraseña ni su hash
    CAMBIO_ROLES = "CAMBIO_ROLES"            # grupos/permisos de un usuario o rol
    LOGIN = "LOGIN"
    LOGIN_FALLIDO = "LOGIN_FALLIDO"
    LOGOUT = "LOGOUT"
    ACCESO_DENEGADO = "ACCESO_DENEGADO"      # 403 a un usuario con sesión
    EXPORTACION = "EXPORTACION"              # descarga de CSV/PDF/planillas
    PETICION = "PETICION"                    # cada pantalla que se abre o envía
    ERROR_SISTEMA = "ERROR_SISTEMA"          # 500

    CHOICES = [
        (LICENCIA_ALTA, "Alta de licencia"),
        (LICENCIA_EDITAR, "Modificar licencia"),
        (LICENCIA_BAJA, "Baja de licencia"),
        (CATALOGO_ALTA, "Alta en catálogo"),
        (CATALOGO_EDITAR, "Modificar catálogo"),
        (CATALOGO_BAJA, "Baja en catálogo"),
        (IMPORTACION, "Importación CSV"),
        (PLANILLA_MENSUAL, "Planilla mensual"),
        (LEGAJO_ALTA, "Alta de legajo"),
        (LEGAJO_EDITAR, "Modificar legajo"),
        (LEGAJO_BAJA, "Baja de legajo"),
        (REGISTRO_ALTA, "Alta de datos"),
        (REGISTRO_EDITAR, "Modificación de datos"),
        (REGISTRO_BAJA, "Baja de datos"),
        (CAMBIO_MASIVO, "Cambio masivo"),
        (CAMBIO_PASSWORD, "Cambio de contraseña"),
        (CAMBIO_ROLES, "Cambio de roles o permisos"),
        (LOGIN, "Ingreso al sistema"),
        (LOGIN_FALLIDO, "Ingreso fallido"),
        (LOGOUT, "Cierre de sesión"),
        (ACCESO_DENEGADO, "Acceso denegado"),
        (EXPORTACION, "Descarga / exportación"),
        (PETICION, "Pantalla consultada"),
        (ERROR_SISTEMA, "Error del sistema"),
    ]

    # Acciones que solo dicen «alguien miró una pantalla»: la bitácora las
    # oculta por defecto para no tapar los cambios reales.
    SOLO_LECTURA = (PETICION,)


def opciones_de_accion():
    """Todas las acciones de la bitácora (sin repetir si el modelo ya las tiene)."""
    base = list(EventoAsistencia.Accion.choices)
    existentes = {codigo for codigo, _ in base}
    return base + [c for c in AccionesReportes.CHOICES if c[0] not in existentes]


def etiqueta_de_accion(codigo):
    return dict(opciones_de_accion()).get(codigo, codigo)


# ───────────── Contexto de cada evento (IP, navegador, origen) ─────────────

CLAVES_SENSIBLES = ("password", "pass", "clave", "token", "csrf", "secret", "key")


def redactar_consulta(querystring):
    """El querystring tal cual, pero sin valores de claves, tokens ni csrf."""
    from urllib.parse import parse_qsl, urlencode

    limpios = [
        (clave, "***" if any(s in clave.lower() for s in CLAVES_SENSIBLES) else valor)
        for clave, valor in parse_qsl(querystring or "", keep_blank_values=True)
    ]
    return urlencode(limpios)


def ip_de(peticion):
    """
    IP de quien hizo la petición. Solo se mira X-Forwarded-For si el sistema
    está detrás de un proxy de confianza (BITACORA_CONFIAR_X_FORWARDED_FOR):
    si no, cualquiera podría escribir la IP que quiera en el encabezado.
    """
    from django.conf import settings

    if peticion is None:
        return None
    if getattr(settings, "BITACORA_CONFIAR_X_FORWARDED_FOR", False):
        reenviada = peticion.META.get("HTTP_X_FORWARDED_FOR", "")
        if reenviada:
            return reenviada.split(",")[0].strip()[:45] or None
    return (peticion.META.get("REMOTE_ADDR") or "")[:45] or None


def origen_sin_peticion():
    """Qué comando de manage.py (o el shell) generó un evento sin request."""
    import sys

    argv = sys.argv
    if len(argv) > 1 and argv[0].endswith("manage.py"):
        return f"manage.py {argv[1]}"[:100]
    return "sistema"
