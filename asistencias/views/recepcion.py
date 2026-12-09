"""
Recepción del formulario en papel de las inasistencias (RF-09).
"""

from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from ..forms import FiltroRecepcionForm, RecepcionFormularioForm
from ..models import RegistroAsistencia
from ..services import recepcionar_formulario
from ..services.pendientes import CODIGOS_LICENCIA
from ..services.recepcion import registros_del_pedido
from ._comun import (
    _aplicar_filtros,
    _asegurar_sesion_edicion,
    _hay_filtros,
    _mensaje_error,
    _paginar,
    vista_protegida,
)

# La licencia se carga en Licencias › Nueva licencia (otro módulo): solo se
# ofrece a quien puede cargarla.
PERMISO_NUEVA_LICENCIA = "licencias.add_licenciaotorgada"


def _es_licencia_sin_cargar(registro):
    """Marcado como licencia (LIC o LT) sin la licencia cargada (RN-07)."""
    return registro.marca.codigo in CODIGOS_LICENCIA and registro.licencia_id is None


def _falta_cargar_la_licencia(registro):
    """
    Se recibió (o está en trámite) el formulario de una licencia que todavía
    no está cargada: el paso siguiente es cargarla en Nueva licencia.
    """
    return (
        _es_licencia_sin_cargar(registro)
        and registro.estado_justificacion
        != RegistroAsistencia.EstadoJustificacion.INJUSTIFICADA
    )


def _url_nueva_licencia(registro, volver):
    """
    Licencias › Nueva licencia con el docente, el día y el N° del formulario
    ya completos. Al guardarla vuelve a `volver`.
    """
    parametros = {
        "persona": registro.designacion.persona_id,
        "desde": registro.fecha.isoformat(),
    }

    if registro.nro_formulario:
        parametros["nro_formulario"] = registro.nro_formulario

    if volver:
        parametros["volver"] = volver

    return f"{reverse('licencias:nueva_licencia')}?{urlencode(parametros)}"


def _volver_seguro(request):
    """La pantalla de origen (por ejemplo, la planilla mensual), si es de este sitio."""
    volver = request.POST.get("volver") or request.GET.get("volver") or ""

    if volver and url_has_allowed_host_and_scheme(
        volver,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return volver

    return ""


@vista_protegida("asistencias.view_registroasistencia")
def recepcion_formularios(request):
    """Inasistencias a la espera de formulario en papel (RF-09)."""
    form = FiltroRecepcionForm(request.GET or None)
    Justificacion = RegistroAsistencia.EstadoJustificacion

    registros = (
        RegistroAsistencia.objects.select_related(
            "designacion__persona",
            "designacion__cargo",
            "designacion__espacio_curricular",
            "designacion__carrera",
            "marca",
            "recepcionado_por",
            # RN-10: las licencias cargadas en Nueva licencia esperan acá su
            # formulario; se muestran como tales.
            "licencia__articulo",
        )
        .filter(marca__computa_inasistencia=True)
        .order_by("-fecha", "designacion__persona__apellido_nombre")
    )

    estado = FiltroRecepcionForm.PENDIENTES
    filtro_con_error = form.is_bound and not form.is_valid()

    if filtro_con_error:
        # Como en el Historial: un filtro con error no se ignora en silencio
        # (antes se descartaban todos y se veían todas las pendientes).
        registros = registros.none()
    elif form.is_valid():
        datos = form.cleaned_data
        registros = _aplicar_filtros(registros, datos)
        estado = (
            datos.get("estado_justificacion")
            or FiltroRecepcionForm.PENDIENTES
        )

    if estado == FiltroRecepcionForm.PENDIENTES:
        registros = registros.filter(
            estado_justificacion__in=[
                Justificacion.INJUSTIFICADA,
                Justificacion.EN_TRAMITE,
            ]
        )
    elif estado != FiltroRecepcionForm.TODAS:
        registros = registros.filter(estado_justificacion=estado)

    pendientes = (
        RegistroAsistencia.objects.filter(
            marca__computa_inasistencia=True,
            estado_justificacion__in=[
                Justificacion.INJUSTIFICADA,
                Justificacion.EN_TRAMITE,
            ],
        ).count()
    )

    pagina, querystring = _paginar(request, registros)

    # Una LIC o LT sin la licencia cargada: se ofrece cargarla, y al
    # guardarla se vuelve a esta misma lista.
    for registro in pagina:
        if _es_licencia_sin_cargar(registro):
            registro.url_nueva_licencia = _url_nueva_licencia(
                registro, request.get_full_path()
            )

    return render(
        request,
        "asistencias/recepcion_formularios.html",
        {
            "form": form,
            "pagina": pagina,
            "querystring": querystring,
            "pendientes": pendientes,
            # «Pendientes» es lo que la pantalla ya muestra por defecto:
            # elegirlo (o buscar con todo vacío) no es un filtro activo.
            "hay_filtros": _hay_filtros(
                request,
                {"estado_justificacion": FiltroRecepcionForm.PENDIENTES},
            ),
            "filtro_con_error": filtro_con_error,
        },
    )


def _mensaje_recepcion(registro):
    """Qué cambió al recibir (o rechazar) el formulario."""
    if registro.licencia_id is not None and registro.afectados > 1:
        # RN-10: el papel es uno por pedido de licencia.
        return (
            "El formulario vale para toda la licencia: se actualizaron "
            f"{registro.afectados} días de clase, en todas sus materias."
        )

    return "El estado de la inasistencia se actualizó."


@vista_protegida("asistencias.recepcionar_formulario", methods=["GET", "POST"])
def recepcionar_formulario_view(request, pk):
    registro = get_object_or_404(
        RegistroAsistencia.objects.select_related(
            "designacion__persona",
            "designacion__cargo",
            "marca",
            "recepcionado_por",
            "licencia__articulo",
        ),
        pk=pk,
    )
    puede_cargar_licencia = request.user.has_perm(PERMISO_NUEVA_LICENCIA)
    lista = reverse("asistencia:recepcion_formularios")

    if request.method == "POST":
        form = RecepcionFormularioForm(request.POST, registro=registro)

        if form.is_valid():
            datos = form.cleaned_data

            try:
                token = _asegurar_sesion_edicion(request)
                recibido = recepcionar_formulario(
                    usuario=request.user,
                    token=token,
                    registro_id=registro.pk,
                    nuevo_estado=datos["estado_justificacion"],
                    nro_formulario=datos["nro_formulario"],
                    fecha_recepcion=datos["fecha_recepcion"],
                    motivo=datos["motivo"],
                    nueva_marca=datos.get("nueva_marca", ""),
                )
            except (ValidationError, PermissionDenied) as exc:
                messages.error(request, _mensaje_error(exc))
            else:
                messages.success(request, _mensaje_recepcion(recibido))

                if recibido.omitidos:
                    fechas = ", ".join(f"{fecha:%d/%m/%Y}" for fecha in recibido.omitidos)
                    messages.warning(
                        request,
                        "Estos días de la licencia son de un período cerrado y "
                        f"quedaron como estaban: {fechas}. Para corregirlos hay "
                        "que reabrir el período.",
                    )

                # Si se llegó desde la planilla mensual, se vuelve ahí.
                volver = _volver_seguro(request)

                if _falta_cargar_la_licencia(recibido):
                    if puede_cargar_licencia:
                        # RN-07: el formulario era de una licencia que todavía
                        # no está cargada. Se carga ahora, con el docente y el
                        # día ya completos; al guardarla se vuelve acá.
                        messages.info(
                            request,
                            "Ahora cargá la licencia: el docente, el día y el N° "
                            "de formulario ya están completos. Elegí el motivo y "
                            "hasta cuándo.",
                        )
                        return redirect(
                            _url_nueva_licencia(recibido, volver or lista)
                        )

                    messages.warning(
                        request,
                        "Falta cargar la licencia en Licencias › Nueva licencia. "
                        "Pedíselo a quien carga las licencias.",
                    )

                return redirect(volver or lista)
    else:
        form = RecepcionFormularioForm(registro=registro)

    if "nueva_marca" in form.fields and not puede_cargar_licencia:
        form.fields["nueva_marca"].help_text = (
            "La marca cambia en todas las materias del docente ese día. "
            "Si es una licencia (LIC o LT), después hay que cargarla en "
            "Licencias › Nueva licencia."
        )

    licencia_sin_cargar = _es_licencia_sin_cargar(registro)

    return render(
        request,
        "asistencias/recepcionar_formulario.html",
        {
            "form": form,
            "registro": registro,
            "puede_recepcionar": bool(form.fields["estado_justificacion"].choices),
            "volver": request.POST.get("volver") or request.GET.get("volver", ""),
            "licencia_sin_cargar": licencia_sin_cargar,
            "url_nueva_licencia": (
                _url_nueva_licencia(registro, _volver_seguro(request) or lista)
                if licencia_sin_cargar
                else ""
            ),
            # RN-10: con la licencia cargada, el mismo papel vale para sus
            # otros días y materias.
            "otros_del_pedido": registros_del_pedido(registro).count(),
        },
    )
