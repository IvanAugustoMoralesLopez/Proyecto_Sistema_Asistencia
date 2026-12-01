"""
Recepción del formulario en papel de las inasistencias (RF-09).
"""

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme

from ..forms import FiltroRecepcionForm, RecepcionFormularioForm
from ..models import RegistroAsistencia
from ..services import recepcionar_formulario
from ._comun import (
    _aplicar_filtros,
    _asegurar_sesion_edicion,
    _hay_filtros,
    _mensaje_error,
    _paginar,
    vista_protegida,
)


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


@vista_protegida("asistencias.recepcionar_formulario", methods=["GET", "POST"])
def recepcionar_formulario_view(request, pk):
    registro = get_object_or_404(
        RegistroAsistencia.objects.select_related(
            "designacion__persona",
            "designacion__cargo",
            "marca",
            "recepcionado_por",
        ),
        pk=pk,
    )

    if request.method == "POST":
        form = RecepcionFormularioForm(request.POST, registro=registro)

        if form.is_valid():
            datos = form.cleaned_data

            try:
                token = _asegurar_sesion_edicion(request)
                recepcionar_formulario(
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
                messages.success(
                    request,
                    "El estado de la inasistencia se actualizó.",
                )
                # Si se llegó desde la planilla mensual, se vuelve ahí.
                volver = request.POST.get("volver", "")
                if volver and url_has_allowed_host_and_scheme(
                    volver, allowed_hosts={request.get_host()},
                    require_https=request.is_secure(),
                ):
                    return redirect(volver)
                return redirect("asistencia:recepcion_formularios")
    else:
        form = RecepcionFormularioForm(registro=registro)

    return render(
        request,
        "asistencias/recepcionar_formulario.html",
        {
            "form": form,
            "registro": registro,
            "puede_recepcionar": bool(form.fields["estado_justificacion"].choices),
            "volver": request.POST.get("volver") or request.GET.get("volver", ""),
        },
    )
