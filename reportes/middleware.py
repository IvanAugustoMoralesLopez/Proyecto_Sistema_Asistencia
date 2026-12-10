from django.conf import settings

from .auditoria import AccionesReportes, redactar_consulta, registrar_evento
from .usuario_actual import (
    fijar_peticion_actual,
    fijar_usuario_actual,
    restaurar_peticion_actual,
    restaurar_usuario_actual,
)

# Lo que no vale la pena anotar: archivos estáticos y recursos del navegador.
_PREFIJOS_IGNORADOS = ("/static/", "/media/", "/favicon.ico", "/admin/jsi18n/")
# Rutas que sirven una planilla o formulario para imprimir o guardar.
_PALABRAS_DE_SALIDA = ("imprimir", "exportar", "csv", "pdf", "dl-01", "descargar")


def _es_descarga(peticion, respuesta):
    disposicion = respuesta.headers.get("Content-Disposition", "").lower()
    tipo = respuesta.headers.get("Content-Type", "").lower()
    return (
        disposicion.startswith("attachment")
        or tipo.startswith(("text/csv", "application/pdf"))
        or any(p in peticion.path.lower() for p in _PALABRAS_DE_SALIDA)
    )


def _accion_para(peticion, respuesta):
    """Qué acción corresponde registrar para esta petición (o None)."""
    estado = respuesta.status_code
    if estado >= 500:
        return AccionesReportes.ERROR_SISTEMA
    if estado == 403:
        return AccionesReportes.ACCESO_DENEGADO
    if 200 <= estado < 400 and _es_descarga(peticion, respuesta):
        return AccionesReportes.EXPORTACION
    if getattr(settings, "BITACORA_REGISTRAR_PETICIONES", True):
        return AccionesReportes.PETICION
    return None


def _registrar_peticion(peticion, respuesta):
    usuario = getattr(peticion, "user", None)
    if usuario is None or not usuario.is_authenticated:
        return  # los intentos sin sesión no se anotan: solo llenarían la tabla
    if peticion.path.startswith(_PREFIJOS_IGNORADOS):
        return
    accion = _accion_para(peticion, respuesta)
    if accion is None:
        return

    consulta = redactar_consulta(peticion.META.get("QUERY_STRING", ""))
    destino = peticion.path + (f"?{consulta}" if consulta else "")
    peticion._bitacora_estado = respuesta.status_code
    registrar_evento(
        usuario,
        accion,
        motivo=f"{peticion.method} {destino} → {respuesta.status_code}"[:500],
    )


class UsuarioActualMiddleware:
    """
    Debe ir después de AuthenticationMiddleware en settings.MIDDLEWARE.

    Deja a mano el usuario y la petición para que las señales sepan quién y
    desde dónde, y anota las pantallas abiertas, las descargas, los accesos
    denegados y los errores. Con BITACORA_REGISTRAR_PETICIONES = False solo
    quedan estos tres últimos.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token_usuario = fijar_usuario_actual(getattr(request, "user", None))
        token_peticion = fijar_peticion_actual(request)
        try:
            respuesta = self.get_response(request)
            try:
                _registrar_peticion(request, respuesta)
            except Exception:  # la bitácora nunca debe tirar abajo una pantalla
                import logging

                logging.getLogger(__name__).exception(
                    "No se pudo registrar la petición en la bitácora"
                )
            return respuesta
        finally:
            restaurar_peticion_actual(token_peticion)
            restaurar_usuario_actual(token_usuario)
