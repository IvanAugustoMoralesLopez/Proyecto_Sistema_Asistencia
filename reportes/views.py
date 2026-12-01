import csv

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from asistencias.models import EventoAsistencia

from .auditoria import datos_usuario, etiqueta_de_accion, registrar_evento
from .exportaciones import ENCABEZADO_CONSULTA, filas_consulta
from .forms import (
    FiltroAlertasForm,
    FiltroBitacoraForm,
    FiltroConsultaForm,
    FiltroDesignacionesForm,
    FiltroInasistenciasForm,
    FiltroLicenciasVencimientoForm,
    ParametroSistemaForm,
    UsuarioForm,
)
from .models import ParametroSistema
from .roles import ROLES
from .selectors import (
    DIAS_ANTICIPACION_POR_DEFECTO,
    calcular_designaciones_con_horas_sin_cuadrar,
    calcular_designaciones_por_vencer,
    calcular_licencias_por_vencer,
    calcular_licencias_sin_fin,
    UMBRAL_POR_DEFECTO,
    buscar_eventos,
    calcular_alertas,
    calcular_acumulado_inasistencias,
    buscar_consulta,
    describir_objetivo,
    resumir_cambios,
)

User = get_user_model()


def _querystring_sin(request, *claves):
    """Parámetros GET actuales sin las claves indicadas (para paginar/exportar)."""
    parametros = request.GET.copy()
    for clave in claves:
        parametros.pop(clave, None)
    return parametros.urlencode()


# ───────────── Bitácora (RF-20) ─────────────

@login_required
@permission_required("reportes.ver_bitacora", raise_exception=True)
def bitacora(request):
    form = FiltroBitacoraForm(request.GET or None)
    filtros = form.cleaned_data if form.is_valid() else {}

    pagina = Paginator(buscar_eventos(filtros), 25).get_page(request.GET.get("page"))
    for evento in pagina:
        evento.accion_texto = etiqueta_de_accion(evento.accion)
        evento.objetivo = describir_objetivo(evento)
        evento.cambios = resumir_cambios(evento)

    return render(
        request,
        "reportes/bitacora.html",
        {"form": form, "pagina": pagina, "querystring": _querystring_sin(request, "page")},
    )


# ───────────── Parámetros (RF-21) ─────────────

@login_required
@permission_required("reportes.gestionar_parametros", raise_exception=True)
def parametros(request):
    campos = (
        "codigo_oficina",
        "nombre_oficina",
        "ciclo_lectivo",
        "limite_inasistencias_anual",
        "mes_inicio_ciclo",
    )
    instancia = ParametroSistema.obtener()
    # Foto previa: is_valid() ya modifica la instancia en memoria.
    antes = {c: getattr(instancia, c) for c in campos}
    form = ParametroSistemaForm(request.POST or None, instance=instancia)

    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            parametro = form.save(commit=False)
            parametro.actualizado_por = request.user
            parametro.save()
            registrar_evento(
                request.user,
                EventoAsistencia.Accion.PARAMETROS,
                antes=antes,
                despues={c: getattr(parametro, c) for c in campos},
            )
        messages.success(request, "Parámetros actualizados.")
        return redirect("reportes:parametros")

    return render(
        request,
        "reportes/parametros.html",
        {"form": form, "parametro": instancia},
    )


# ───────────── Usuarios y roles (RF-19) ─────────────

def _rol_de(usuario):
    return next((g.name for g in usuario.groups.all() if g.name in ROLES), "Sin rol")


@login_required
@permission_required("reportes.gestionar_usuarios", raise_exception=True)
def usuarios(request):
    texto = request.GET.get("q", "").strip()
    rol = request.GET.get("rol", "").strip()

    lista = User.objects.prefetch_related("groups").order_by("username")
    if texto:
        lista = lista.filter(
            Q(username__icontains=texto)
            | Q(first_name__icontains=texto)
            | Q(last_name__icontains=texto)
        )
    if rol in ROLES:
        lista = lista.filter(groups__name=rol)

    for usuario in lista:
        usuario.rol = _rol_de(usuario)

    return render(
        request,
        "reportes/usuarios.html",
        {"usuarios": lista, "q": texto, "rol": rol, "roles": ROLES},
    )


@login_required
@permission_required("reportes.gestionar_usuarios", raise_exception=True)
def usuario_crear(request):
    form = UsuarioForm(request.POST or None, usuario_actual=request.user)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            nuevo = form.save()
            registrar_evento(
                request.user,
                EventoAsistencia.Accion.USUARIO_ALTA,
                despues=datos_usuario(nuevo, form.cleaned_data["rol"].name),
            )
        messages.success(request, f"Usuario «{nuevo.username}» creado.")
        return redirect("reportes:usuarios")
    return render(request, "reportes/usuario_form.html", {"form": form, "titulo": "Nuevo usuario"})


@login_required
@permission_required("reportes.gestionar_usuarios", raise_exception=True)
def usuario_editar(request, pk):
    objetivo = get_object_or_404(User, pk=pk)
    # Un superusuario solo lo puede tocar otro superusuario.
    if objetivo.is_superuser and not request.user.is_superuser:
        raise PermissionDenied

    # Foto previa: is_valid() ya modifica la instancia en memoria.
    antes = datos_usuario(objetivo, _rol_de(objetivo))
    form = UsuarioForm(request.POST or None, instance=objetivo, usuario_actual=request.user)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            form.save()
            objetivo.refresh_from_db()
            despues = datos_usuario(objetivo, form.cleaned_data["rol"].name)
            if form.cleaned_data.get("password1"):
                despues["contraseña"] = "restablecida"  # nunca el valor
            registrar_evento(
                request.user,
                EventoAsistencia.Accion.USUARIO_EDITAR,
                antes=antes,
                despues=despues,
            )
        messages.success(request, f"Usuario «{objetivo.username}» actualizado.")
        return redirect("reportes:usuarios")
    return render(
        request,
        "reportes/usuario_form.html",
        {"form": form, "titulo": f"Editar usuario: {objetivo.username}"},
    )


# ───────────── Consultas (RF-17) ─────────────

@login_required
@permission_required("reportes.consultar_licencias", raise_exception=True)
def consultas(request):
    form = FiltroConsultaForm(request.GET or None)
    resultados = buscar_consulta(form.cleaned_data if form.is_valid() else {})

    if form.is_valid() and request.GET.get("exportar") == "csv":
        respuesta = HttpResponse(content_type="text/csv; charset=utf-8")
        respuesta["Content-Disposition"] = 'attachment; filename="consulta_licencias_y_ausencias.csv"'
        respuesta.write("\ufeff")  # para que Excel respete los acentos
        escritor = csv.writer(respuesta)
        escritor.writerow(ENCABEZADO_CONSULTA)
        escritor.writerows(filas_consulta(resultados))
        return respuesta

    pagina = Paginator(resultados, 25).get_page(request.GET.get("page"))

    return render(
        request,
        "reportes/consultas.html",
        {
            "form": form,
            "pagina": pagina,
            "querystring": _querystring_sin(request, "page", "exportar"),
        },
    )


# ───────────── Alertas de agotamiento (RF-18) ─────────────

@login_required
@permission_required("reportes.consultar_licencias", raise_exception=True)
def alertas(request):
    # Sin filtros elegidos: ciclo lectivo configurado y umbral por defecto.
    datos = request.GET or {
        "anio": ParametroSistema.obtener().ciclo_lectivo,
        "umbral": UMBRAL_POR_DEFECTO,
    }
    form = FiltroAlertasForm(datos)
    lista = []
    if form.is_valid():
        lista = calcular_alertas(form.cleaned_data["anio"], form.cleaned_data["umbral"])

    return render(request, "reportes/alertas.html", {"form": form, "alertas": lista})


# ───────────── Contador de inasistencias por agente (RF-18) ─────────────

@login_required
@permission_required("reportes.consultar_licencias", raise_exception=True)
def alertas_inasistencias(request):
    """
    RF-18: total acumulado de inasistencias y permisos de cada agente en el
    ciclo lectivo, con alerta visual antes de que se agote el límite anual.
    """
    parametros = ParametroSistema.obtener()
    datos = request.GET or {
        "anio": parametros.ciclo_lectivo,
        "umbral": UMBRAL_POR_DEFECTO,
    }
    form = FiltroInasistenciasForm(datos)
    lista = []
    if form.is_valid():
        lista = calcular_acumulado_inasistencias(
            form.cleaned_data["anio"],
            form.cleaned_data["umbral"],
            solo_alertas=form.cleaned_data["solo_alertas"],
        )

    return render(
        request,
        "reportes/alertas_inasistencias.html",
        {
            "form": form,
            "agentes": lista,
            "limite": parametros.limite_inasistencias_anual,
            "cant_alertas": sum(1 for a in lista if a["estado"] != "normal"),
        },
    )


# ───────────── Alertas de vencimiento de designaciones ─────────────

@login_required
@permission_required("reportes.consultar_licencias", raise_exception=True)
def alertas_designaciones(request):
    # Sin filtros elegidos: 30 días de anticipación e incluye las vencidas.
    if request.GET:
        form = FiltroDesignacionesForm(request.GET)
    else:
        form = FiltroDesignacionesForm(
            {"dias": DIAS_ANTICIPACION_POR_DEFECTO, "incluir_vencidas": "on"}
        )
    lista = []
    if form.is_valid():
        lista = calcular_designaciones_por_vencer(
            form.cleaned_data["dias"], form.cleaned_data["incluir_vencidas"]
        )
    return render(
        request,
        "reportes/alertas_designaciones.html",
        {
            "form": form,
            "alertas": lista,
            "cant_vencidas": sum(1 for a in lista if a["vencida"]),
        },
    )


# ───────────── Alertas de horas cátedra ─────────────

@login_required
@permission_required("reportes.consultar_licencias", raise_exception=True)
def alertas_horas(request):
    """Designaciones activas cuyo horario no suma las horas cátedra nombradas."""
    return render(
        request,
        "reportes/alertas_horas.html",
        {"alertas": calcular_designaciones_con_horas_sin_cuadrar()},
    )


# ───────────── Alertas de vencimiento de licencias ─────────────

@login_required
@permission_required("reportes.consultar_licencias", raise_exception=True)
def alertas_licencias_vencimiento(request):
    datos = request.GET.copy() if request.GET else {}
    datos.setdefault("dias", DIAS_ANTICIPACION_POR_DEFECTO)
    form = FiltroLicenciasVencimientoForm(datos)
    lista, mostrar = [], FiltroLicenciasVencimientoForm.POR_VENCER
    por_vencer, sin_fin = [], []
    if form.is_valid():
        mostrar = form.cleaned_data["mostrar"]
        por_vencer = calcular_licencias_por_vencer(form.cleaned_data["dias"])
        sin_fin = calcular_licencias_sin_fin()
        if mostrar == FiltroLicenciasVencimientoForm.SIN_FIN:
            lista = sin_fin
        elif mostrar == FiltroLicenciasVencimientoForm.TODAS:
            lista = por_vencer + sin_fin
        else:
            lista = por_vencer
    return render(
        request,
        "reportes/alertas_licencias_vencimiento.html",
        {
            "form": form,
            "alertas": lista,
            "mostrar": mostrar,
            "cantidad_por_vencer": len(por_vencer),
            "cantidad_sin_fin": len(sin_fin),
        },
    )
