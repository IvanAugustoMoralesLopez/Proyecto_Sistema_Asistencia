from collections import Counter
from urllib.parse import urlencode
import csv
import os

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.dateparse import parse_date
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from asistencias.services import (
    ESTADO_AVISO,
    ESTADO_EN_PLAZO,
    ESTADO_VENCIDO,
    TIPO_FALTA,
    TIPO_LICENCIA,
    marcar_licencia,
    pendientes as listar_pendientes,
    motivo_dia_no_laborable,
    registros_huerfanos_de_licencia,
)

from .dias import COMPUTO_CHOICES, ciclo_de, fecha_de_hoy, mes_vecino
from .forms import (
    FiltroLicenciasForm,
    FiltroTopesArticulosForm,
    FiltroTopesForm,
    LicenciaDocenteForm,
    LicenciaOtorgadaForm,
    ResolucionAdjuntaForm,
)
from .licencia_docente import (
    crear_licencia_docente,
    cortar,
    dias_del_tope,
    igualar_nro_formulario,
    licencias_del_grupo,
    materias_afectadas,
    motivos_frecuentes,
    prorrogar,
    ultimas_licencias,
)
from .dl01 import hoja_dl01
from .models import (
    LicenciaArticulo,
    LicenciaOtorgada,
    RenglonMensual,
    ResolucionAdjunta,
)
from .planilla_mensual import (
    articulos_para_renglon,
    corregir_disposiciones,
    cuadros_del_mes,
    emitir_disposiciones_planilla,
    disposiciones_emitidas_del_mes,
    faltas_sin_formulario,
    imputar_renglones,
    licencias_sin_fin_del_mes,
    previsualizar_disposiciones_planilla,
    procesar_mes,
)
from .topes import topes_por_docente, topes_superados


@login_required
@permission_required("licencias.view_licenciaotorgada", raise_exception=True)
def reporte_mensual_licencias(request, anio: int, mes: int):
    """
    El reporte por licencias fue reemplazado por la planilla mensual IL-01 /
    IL-02, que se arma desde la asistencia diaria (RF-12 a RF-16). La
    dirección se conserva para que los enlaces guardados no den error.
    """
    messages.info(
        request,
        "El reporte por licencias se reemplazó por la planilla mensual IL-01 / IL-02.",
    )
    return redirect("licencias:planilla_mensual", anio, mes)


def _marcar_y_avisar(request, licencia):
    """
    RN-07 / RF-14: marca en asistencias los días hábiles de la licencia y
    le informa al operador cómo quedó.
    """
    resumen = marcar_licencia(licencia, usuario=request.user)

    cantidad = len(resumen["marcados"])
    if cantidad:
        verbo = "Se marcó" if cantidad == 1 else "Se marcaron"
        dias = "día" if cantidad == 1 else "días"
        messages.info(request, f"{verbo} {cantidad} {dias} en asistencias.")

    # Fines de semana y feriados no se avisan: es lo esperado y haría ruido
    # en cada licencia que cruce un fin de semana.
    sin_marcar = [
        f"{fecha:%d/%m/%Y}: {motivo}"
        for fecha, motivo in resumen["omitidos"]
        if not motivo_dia_no_laborable(fecha)
    ]
    if sin_marcar:
        messages.warning(
            request,
            "No se marcaron en asistencias: " + "; ".join(sin_marcar) + ".",
        )

    for advertencia in resumen["advertencias"]:
        messages.warning(request, advertencia)

    # Dias que quedaron marcados como licencia pero ya no estan cubiertos
    # (por ejemplo, despues de acortar las fechas). No se corrigen solos:
    # el operador los ajusta a mano desde la carga diaria.
    huerfanos = registros_huerfanos_de_licencia(licencia)
    if huerfanos:
        fechas = ", ".join(f"{registro.fecha:%d/%m/%Y}" for registro in huerfanos)
        messages.warning(
            request,
            "Estos días quedaron marcados como licencia pero ya no están "
            f"cubiertos por ella: {fechas}. Corregilos desde la carga diaria "
            "de asistencias.",
        )

def _volver_seguro(request):
    """
    Dirección a la que volver después de guardar (por ejemplo, la planilla
    mensual). Solo se aceptan direcciones de este mismo sitio.
    """
    destino = request.POST.get("volver") or request.GET.get("volver") or ""
    if destino and url_has_allowed_host_and_scheme(
        destino, allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return destino
    return ""


@login_required 
@permission_required("licencias.add_licenciaotorgada", raise_exception=True)
@require_http_methods(["GET", "POST"])
def nueva_licencia_otorgada(request):
    volver = _volver_seguro(request)

    if request.method == "POST":
        form = LicenciaOtorgadaForm(request.POST)

        if form.is_valid():
            licencia = form.save()
            messages.success(
                request,
                "La licencia se registró correctamente."
            )
            _marcar_y_avisar(request, licencia)
            return redirect(volver or reverse("licencias:nueva_licencia_otorgada"))

    else:
        # Desde el cuadro de faltas sin formulario de la planilla mensual se
        # llega con la designación y la fecha ya elegidas. Solo precarga los
        # campos: el guardado es el mismo de siempre.
        inicial = {}
        designacion = request.GET.get("designacion", "")
        if designacion.isdigit():
            inicial["designacion"] = int(designacion)
        desde = parse_date(request.GET.get("desde", "") or "")
        if desde:
            inicial["desde"] = desde
            inicial["hasta"] = desde
        form = LicenciaOtorgadaForm(initial=inicial)

    return render(
        request,
        "licencias/nueva_licencia_otorgada.html",
        {"form": form, "volver": volver}
    )

LICENCIAS_POR_PAGINA = 20
@login_required
@permission_required("licencias.view_licenciaotorgada", raise_exception=True)
def listado_licencias_otorgadas(request):
    licencias = LicenciaOtorgada.objects.select_related(
        "designacion__persona",
        "designacion__cargo",
        "designacion__espacio_curricular",
        "designacion__carrera",
        "articulo",
    ).order_by("-desde", "-id")

    filtros = FiltroLicenciasForm(request.GET)
    filtros.is_valid()
    # Si algún parámetro es inválido, queda fuera de cleaned_data y se ignora.
    datos = filtros.cleaned_data

    if filtros.errors:
        messages.warning(
            request,
            "Algunos filtros no son válidos y se ignoraron.",
        )

    docente = (datos.get("docente") or "").strip()

    if docente:
        licencias = licencias.filter(
            Q(designacion__persona__apellido_nombre__icontains=docente)
        )

    nro_formulario = (datos.get("nro_formulario") or "").strip()
    if nro_formulario:
        licencias = licencias.filter(nro_formulario__icontains=nro_formulario)

    articulo = datos.get("articulo")

    if articulo:
        licencias = licencias.filter(articulo=articulo)

    fecha_desde = datos.get("fecha_desde")
    fecha_hasta = datos.get("fecha_hasta")

    if fecha_desde:
        licencias = licencias.filter(
            Q(hasta__isnull=True) | Q(hasta__gte=fecha_desde)
        )

    if fecha_hasta:
        licencias = licencias.filter(desde__lte=fecha_hasta)


    articulos = LicenciaArticulo.objects.all().order_by("articulo")

    # Se muestran de a LICENCIAS_POR_PAGINA. get_page() tolera un número
    # inválido (va a la primera) o fuera de rango (va a la última).
    paginador = Paginator(licencias, LICENCIAS_POR_PAGINA)
    pagina = paginador.get_page(request.GET.get("page"))

    # Filtros actuales sin "page", para armar los enlaces de paginación.
    parametros = request.GET.copy()
    parametros.pop("page", None)

    return render(
        request,
        "licencias/listado_licencias_otorgadas.html",
        {
            "licencias": pagina,
            "articulos": articulos,
            "querystring": parametros.urlencode(),
        },
    )

@login_required
@permission_required("licencias.change_licenciaotorgada", raise_exception=True)
@require_http_methods(["GET", "POST"])
def editar_licencia_otorgada(request, licencia_id):
    licencia = get_object_or_404(LicenciaOtorgada, pk=licencia_id)

    if request.method == "POST":
        form = LicenciaOtorgadaForm(
            request.POST,
            instance=licencia,
        )

        if form.is_valid():
            with transaction.atomic():
                licencia = form.save()
                otras = (
                    igualar_nro_formulario(licencia)
                    if "nro_formulario" in form.changed_data
                    else 0
                )

            mensaje = "La licencia se actualizó correctamente."
            if otras:
                mensaje += (
                    " El N° de formulario también se cambió en "
                    f"{otras} materia{'s' if otras != 1 else ''} más del mismo pedido."
                )
            messages.success(request, mensaje)

            _marcar_y_avisar(request, licencia)

            url_listado = reverse("licencias:listado_licencias_otorgadas")
            filtros = request.GET.urlencode()

            if filtros:
                url_listado = f"{url_listado}?{filtros}"

            return redirect(url_listado)

        messages.error(request, "Revise los datos de la licencia.")

    else:
        form = LicenciaOtorgadaForm(instance=licencia)

    return render(
        request,
        "licencias/editar_licencia_otorgada.html",
        {
            "form": form,
            "licencia": licencia,
        },
    ) 

MESES = [
    (1, "Enero"), (2, "Febrero"), (3, "Marzo"), (4, "Abril"),
    (5, "Mayo"), (6, "Junio"), (7, "Julio"), (8, "Agosto"),
    (9, "Septiembre"), (10, "Octubre"), (11, "Noviembre"), (12, "Diciembre"),
]


@login_required
@permission_required("licencias.change_licenciaotorgada", raise_exception=True)
def generador_disposiciones(request):
    """
    Las disposiciones se emiten desde la planilla mensual (un solo lugar, para
    que una misma licencia no reciba dos números). La dirección se conserva
    para que los enlaces guardados no den error.
    """
    hoy = fecha_de_hoy()
    try:
        anio = int(request.GET.get("anio", hoy.year))
        mes = int(request.GET.get("mes", hoy.month))
    except ValueError:
        anio, mes = hoy.year, hoy.month
    if not (1 <= mes <= 12 and 2000 <= anio <= 2100):
        anio, mes = hoy.year, hoy.month
    messages.info(
        request,
        "Las disposiciones se emiten desde la planilla mensual IL-01 / IL-02.",
    )
    return redirect("licencias:planilla_mensual", anio, mes)


@login_required
@permission_required("licencias.change_licenciaotorgada", raise_exception=True)
@require_http_methods(["GET", "POST"])
def resoluciones_licencia(request, licencia_id):
    """
    RF-16: PDF de una licencia (el DL-01 firmado y las resoluciones) y alta de
    otro. El DL-01 es uno por pedido: se listan los de todas sus materias.
    """
    licencia = get_object_or_404(
        LicenciaOtorgada.objects.select_related("designacion__persona", "articulo"),
        pk=licencia_id,
    )

    if request.method == "POST":
        form = ResolucionAdjuntaForm(request.POST, request.FILES)
        if form.is_valid():
            resolucion = form.save(commit=False)
            resolucion.licencia = licencia
            resolucion.save()
            messages.success(request, f"{resolucion.get_tipo_display()}: el PDF se adjuntó correctamente.")
            return redirect("licencias:resoluciones_licencia", licencia_id=licencia.pk)
        messages.error(request, "Revise los datos del documento.")
    else:
        form = ResolucionAdjuntaForm()

    return render(request, "licencias/resoluciones_licencia.html", {
        "licencia": licencia,
        "resoluciones": ResolucionAdjunta.objects.filter(
            licencia__in=licencias_del_grupo(licencia)
        ).select_related("creado_por"),
        "form": form,
    })


@login_required
@permission_required("licencias.view_licenciaotorgada", raise_exception=True)
def descargar_resolucion(request, resolucion_id):
    """RF-16: entrega el PDF solo a quien tiene permiso (nunca por URL pública)."""
    resolucion = get_object_or_404(ResolucionAdjunta, pk=resolucion_id)
    return FileResponse(
        resolucion.archivo.open("rb"),
        as_attachment=True,
        filename=os.path.basename(resolucion.archivo.name),
        content_type="application/pdf",
    )


# ───────────── Formulario DL-01 para imprimir ─────────────

def _hoja_dl01(request, persona, numero, anio, volver):
    hoja = hoja_dl01(persona, numero, anio)
    if hoja is None:
        raise Http404("No hay materias con esa disposición")
    return render(request, "licencias/dl01.html", {
        "hoja": hoja,
        "volver": _volver_seguro(request) or volver,
    })


SIN_DISPOSICION = (
    "El formulario DL-01 se imprime cuando la disposición ya tiene número: "
    "se asigna al emitir las disposiciones del mes."
)


@login_required
@permission_required("licencias.view_licenciaotorgada", raise_exception=True)
def dl01_licencia(request, licencia_id):
    """DL-01 de una licencia, con todas sus materias (RN-11)."""
    licencia = get_object_or_404(
        LicenciaOtorgada.objects.select_related("designacion__persona"), pk=licencia_id,
    )
    detalle = reverse("licencias:detalle_licencia", args=[licencia.pk])
    if not licencia.disp_numero:
        messages.warning(request, SIN_DISPOSICION)
        return redirect(detalle)
    return _hoja_dl01(
        request, licencia.designacion.persona, licencia.disp_numero, licencia.disp_anio, detalle,
    )


@login_required
@permission_required("licencias.view_licenciaotorgada", raise_exception=True)
def dl01_renglon(request, renglon_id):
    """DL-01 de una disposición de la planilla mensual (permiso, inasistencia o licencia)."""
    renglon = get_object_or_404(
        RenglonMensual.objects.select_related("designacion__persona"), pk=renglon_id,
    )
    planilla = reverse("licencias:planilla_mensual", args=[renglon.anio, renglon.mes])
    if not renglon.disp_numero:
        messages.warning(request, SIN_DISPOSICION)
        return redirect(planilla)
    return _hoja_dl01(
        request, renglon.designacion.persona, renglon.disp_numero, renglon.disp_anio,
        f"{planilla}#disposiciones-del-mes",
    )


# ───────────── Planilla mensual IL-01 / IL-02 desde la diaria ─────────────

def _periodo_valido(anio, mes):
    if not 1 <= mes <= 12:
        raise Http404("Mes inválido")
    if not 2000 <= anio <= 2100:
        raise Http404("Año fuera de rango")


@login_required
@permission_required("licencias.view_licenciaotorgada", raise_exception=True)
@require_http_methods(["GET", "POST"])
def planilla_mensual(request, anio: int, mes: int):
    """
    Interfaz mensual (RF-12 a RF-16). Tres acciones, todas por POST:

    - procesar: genera o actualiza los renglones desde la asistencia diaria.
    - guardar:  imputa artículos (autocompleta código y cuadro), oficina,
                año y resolución.
    - emitir:   numera las disposiciones internas del mes.
    """
    _periodo_valido(anio, mes)
    url = reverse("licencias:planilla_mensual", args=[anio, mes])

    if request.method == "POST":
        if not request.user.has_perm("licencias.change_licenciaotorgada"):
            messages.error(request, "No tenés permiso para modificar la planilla mensual.")
            return redirect(url)

        accion = request.POST.get("accion")

        if accion == "procesar":
            resumen = procesar_mes(anio, mes, usuario=request.user)
            _registrar_en_bitacora(
                request.user, "Procesamiento de la planilla mensual",
                {"anio": anio, "mes": mes, **resumen},
            )
            messages.success(
                request,
                f"Mes procesado: {resumen['creados']} renglones nuevos, "
                f"{resumen['actualizados']} actualizados y "
                f"{resumen['eliminados']} eliminados.",
            )
            if resumen["desactualizados"]:
                messages.warning(
                    request,
                    f"{resumen['desactualizados']} renglones con disposición emitida "
                    "ya no coinciden con la asistencia diaria: revisalos a mano.",
                )

        elif accion == "guardar":
            datos = {}
            for clave, valor in request.POST.items():
                campo, _, pk = clave.rpartition("-")
                if campo in ("articulo", "resolucion", "oficina", "anio") and pk.isdigit():
                    datos.setdefault(int(pk), {})[campo] = valor
            try:
                cantidad = imputar_renglones(anio, mes, datos, usuario=request.user)
            except ValidationError as error:
                messages.error(request, " ".join(error.messages))
            else:
                messages.success(request, f"Se guardaron {cantidad} renglones.")

        elif accion == "disposiciones":
            cambios = {}
            for clave, valor in request.POST.items():
                if clave.startswith("disp-"):
                    _, campo, codigo = clave.split("-", 2)
                    if campo in ("numero", "oficina"):
                        cambios.setdefault(codigo, {})[campo] = valor
            try:
                cantidad = corregir_disposiciones(anio, mes, cambios, usuario=request.user)
            except ValidationError as error:
                messages.error(request, " ".join(error.messages))
            else:
                if cantidad:
                    _registrar_en_bitacora(
                        request.user, "Corrección de disposiciones del mes",
                        {"anio": anio, "mes": mes, "corregidas": cantidad},
                    )
                    messages.success(request, f"Se corrigieron {cantidad} disposiciones.")
                else:
                    messages.info(request, "No había cambios en las disposiciones.")

        elif accion == "emitir":
            emitidas = emitir_disposiciones_planilla(anio, mes, usuario=request.user)
            if emitidas:
                _registrar_en_bitacora(
                    request.user, "Emisión de disposiciones de la planilla mensual",
                    {"anio": anio, "mes": mes, "disposiciones": [n for n, _ in emitidas]},
                )
                messages.success(
                    request,
                    f"Se emitieron {len(emitidas)} disposiciones "
                    f"(N° {emitidas[0][0]} a {emitidas[-1][0]}).",
                )
            else:
                messages.info(request, "No había disposiciones para emitir en este mes.")

        return redirect(url)

    cuadros = cuadros_del_mes(anio, mes)
    articulos = list(LicenciaArticulo.objects.order_by("articulo", "sit_rev"))
    renglones = [renglon for cuadro in cuadros for renglon in cuadro["filas"]]
    superados = topes_superados(renglones, anio, mes)
    sobre_el_tope = {}
    for renglon in renglones:
        renglon.articulos = articulos_para_renglon(renglon, articulos)
        # RN-08: solo avisa (la falta ya ocurrió). Con resolución de excepción
        # el exceso está autorizado.
        clave = (renglon.designacion.persona_id, renglon.articulo_id)
        autorizado = renglon.licencia and (renglon.licencia.resolucion_excepcion or "").strip()
        renglon.tope_superado = None if autorizado else superados.get(clave)
        if renglon.tope_superado:
            sobre_el_tope[clave] = {
                "docente": renglon.designacion.persona,
                "articulo": renglon.articulo,
                **renglon.tope_superado,
            }

    anio_anterior, mes_anterior = mes_vecino(anio, mes, -1)
    anio_siguiente, mes_siguiente = mes_vecino(anio, mes, 1)
    hay_renglones = any(cuadro["filas"] for cuadro in cuadros)
    por_emitir = previsualizar_disposiciones_planilla(anio, mes)
    for _, bloque in por_emitir:
        bloque["tipo"] = _tipo_de_bloque(bloque)

    return render(request, "licencias/planilla_mensual.html", {
        "anio": anio,
        "mes": mes,
        "nombre_mes": dict(MESES)[mes],
        "cuadros": cuadros,
        "hay_renglones": hay_renglones,
        "sobre_el_tope": list(sobre_el_tope.values()),
        "por_emitir": por_emitir,
        "emision": _resumen_de_emision(por_emitir, renglones),
        "emitidas": disposiciones_emitidas_del_mes(anio, mes),
        "sin_formulario": faltas_sin_formulario(anio, mes),
        "sin_fin": licencias_sin_fin_del_mes(anio, mes),
        "puede_modificar": request.user.has_perm("licencias.change_licenciaotorgada"),
        "mes_anterior": {"anio": anio_anterior, "mes": mes_anterior},
        "mes_siguiente": {"anio": anio_siguiente, "mes": mes_siguiente},
    })


def _tipo_de_bloque(bloque):
    """«licencia», «permiso» o «inasistencia», para explicar qué se numera."""
    if not bloque["renglones"]:
        return "licencia"  # licencia sin fecha de fin, todavía sin días marcados
    return {"P": "permiso", "I": "inasistencia"}.get(
        bloque["renglones"][0].marca, "licencia"
    )


def _resumen_de_emision(por_emitir, renglones):
    """Lo que va a pasar al emitir, para mostrarlo antes de confirmar."""
    if not por_emitir:
        return None
    tipos = Counter(bloque["tipo"] for _, bloque in por_emitir)
    return {
        "cantidad": len(por_emitir),
        "primero": por_emitir[0][0],
        "ultimo": por_emitir[-1][0],
        "licencias": tipos["licencia"],
        "permisos": tipos["permiso"],
        "inasistencias": tipos["inasistencia"],
        "sin_articulo": sum(
            1 for _, bloque in por_emitir for r in bloque["renglones"] if r.articulo_id is None
        ),
        "injustificadas": len({
            r.clave_de_bloque for r in renglones if r.injustificada
        }),
    }


def _registrar_en_bitacora(usuario, motivo, datos):
    """RF-20: el procesamiento y la emisión quedan en la bitácora única."""
    # Import local: reportes importa licencias, no al revés.
    from reportes.auditoria import AccionesReportes, registrar_evento
    registrar_evento(usuario, AccionesReportes.PLANILLA_MENSUAL, motivo=motivo, despues=datos)


ENCABEZADO_PLANILLA = [
    "Cuadro", "N° disposición", "Año disp.", "Resolución", "Oficina", "Año",
    "DNI", "Apellido y nombre", "Materia / cargo", "Carrera", "Sit. de revista", "Marca",
    "Artículo", "Cód. licencia", "Desde", "Hasta", "Días", "Horas",
]


def _texto_seguro(valor):
    """Evita que una planilla de cálculo interprete el texto como fórmula."""
    valor = "" if valor is None else str(valor)
    return "'" + valor if valor.startswith(("=", "+", "-", "@", "\t", "\r")) else valor


@login_required
@permission_required("licencias.view_licenciaotorgada", raise_exception=True)
def planilla_mensual_csv(request, anio: int, mes: int):
    """Exportación básica de los cuadros del mes (INC-01: datos básicos)."""
    _periodo_valido(anio, mes)

    respuesta = HttpResponse(content_type="text/csv; charset=utf-8")
    respuesta["Content-Disposition"] = (
        f'attachment; filename="planilla_mensual_{anio}_{mes:02d}.csv"'
    )
    respuesta.write("\ufeff")
    escritor = csv.writer(respuesta, delimiter=";")
    escritor.writerow(ENCABEZADO_PLANILLA)

    for cuadro in cuadros_del_mes(anio, mes):
        for r in cuadro["filas"]:
            designacion = r.designacion
            escritor.writerow([
                cuadro["planilla"],
                r.disp_numero,
                r.disp_anio or "",
                _texto_seguro(r.resolucion),
                _texto_seguro(r.oficina),
                r.anio_planilla,
                _texto_seguro(designacion.persona.dni),
                _texto_seguro(designacion.persona.apellido_nombre),
                _texto_seguro(designacion.nombre_materia),
                _texto_seguro(designacion.carrera.nombre if designacion.carrera else ""),
                designacion.situacion_revista,
                r.marca,
                _texto_seguro(r.articulo.articulo if r.articulo else ""),
                _texto_seguro(r.cod_licencia),
                r.desde.strftime("%d/%m/%Y"),
                r.hasta.strftime("%d/%m/%Y"),
                r.dias,
                r.horas,
            ])

    return respuesta


@login_required
@permission_required("licencias.view_licenciaotorgada", raise_exception=True)
def planilla_mensual_imprimir(request, anio: int, mes: int):
    """
    La planilla del mes con la misma forma que la pantalla (faltas sin
    formulario, IL-01, IL-02 y pendientes de imputar), con los valores
    escritos en vez de los campos para editar. Se imprime o se guarda como
    PDF desde el navegador, igual que la hoja DL-01.
    """
    from django.utils import timezone

    from reportes.models import ParametroSistema

    _periodo_valido(anio, mes)
    cuadros = cuadros_del_mes(anio, mes)

    return render(request, "licencias/planilla_mensual_imprimir.html", {
        "anio": anio,
        "mes": mes,
        "nombre_mes": dict(MESES)[mes],
        "cuadros": cuadros,
        "hay_renglones": any(cuadro["filas"] for cuadro in cuadros),
        "sin_formulario": faltas_sin_formulario(anio, mes),
        "parametros": ParametroSistema.obtener(),
        "generado": timezone.localtime(),
    })


# ───────────── Licencia por docente ─────────────

def _docente_pedido(datos):
    """Docente de la URL o del formulario: ?persona=<dni> o ?designacion=<id>."""
    from personal.models import Designacion, Persona

    dni = (datos.get("persona") or "").strip()
    if dni.isdigit():
        persona = Persona.objects.filter(pk=dni).first()
        if persona is not None:
            return persona

    designacion = (datos.get("designacion") or "").strip()
    if designacion.isdigit() and len(designacion) < 10:
        encontrada = Designacion.objects.select_related("persona").filter(
            pk=int(designacion)
        ).first()
        if encontrada is not None:
            return encontrada.persona

    return None


@login_required
@permission_required("licencias.add_licenciaotorgada", raise_exception=True)
@require_http_methods(["GET", "POST"])
def nueva_licencia(request):
    """
    Licencia por docente: se elige el docente y el período; el sistema muestra
    sus materias afectadas (se pueden destildar) y propone el número de
    disposición, editable. Al guardar crea una licencia por materia, todas
    con la misma disposición, y marca la asistencia diaria.

    Se llega desde el menú (licencias anticipadas o largas), desde la carga
    diaria o desde los pendientes, con ?persona=&desde=&volver=.
    """
    from reportes.models import ParametroSistema

    from .planilla_mensual import DISPOSICION_TIPO

    from .dias import ciclo_de
    from .licencia_docente import designaciones_del_docente
    from .nomenclador import motivo_de, motivos_para

    volver = _volver_seguro(request)
    datos = request.POST if request.method == "POST" else request.GET
    persona = _docente_pedido(datos)
    desde = parse_date(datos.get("desde", "") or "")
    hasta = parse_date(datos.get("hasta", "") or "")
    if request.method == "GET" and desde and not hasta:
        hasta = desde

    # El motivo elegido: desde el atajo (últimas licencias o frecuentes) o
    # desde la lista. Es un artículo «representante»: el de cada materia lo
    # pone el sistema según su situación de revista.
    atajo = (datos.get("atajo") or "").strip()
    texto_articulo = atajo or (datos.get("articulo") or "").strip()
    articulo = (
        LicenciaArticulo.objects.filter(pk=texto_articulo).first()
        if texto_articulo.isdigit() else None
    )

    materias = materias_afectadas(persona, desde, hasta, articulo) if (persona and desde) else []
    habilitadas = [m for m in materias if not m["sin_articulo"]]
    con_clase = [str(m["designacion"].pk) for m in habilitadas if m["dias"]] or [
        str(m["designacion"].pk) for m in habilitadas
    ]
    oficina = ParametroSistema.obtener().codigo_oficina

    if request.method == "POST":
        accion = request.POST.get("accion", "guardar")
        datos_form = request.POST.copy()
        if atajo:
            datos_form["articulo"] = atajo
            accion = "calcular"
        if accion == "calcular":
            # Recalcular con el docente y las fechas nuevas: se tildan las
            # materias con clase en el período.
            datos_form.setlist("designaciones", con_clase)
        form = LicenciaDocenteForm(datos_form, materias=materias)

        if accion == "guardar" and form.is_valid():
            elegidas = [
                m["designacion"]
                for m in materias
                if str(m["designacion"].pk) in form.cleaned_data["designaciones"]
            ]
            try:
                creadas = crear_licencia_docente(
                    persona=form.cleaned_data["persona"],
                    articulo=form.cleaned_data["articulo"],
                    desde=form.cleaned_data["desde"],
                    hasta=form.cleaned_data["hasta"],
                    designaciones=elegidas,
                    datos=form.cleaned_data,
                    # RF-16: la licencia se carga sin número; lo recibe al emitir
                    # las disposiciones del mes, junto con faltas y permisos.
                    disposicion={
                        "tipo": form.cleaned_data["disp_tipo"],
                        "oficina": form.cleaned_data["disp_oficina"],
                        "numero": "",
                        "anio": None,
                    },
                )
            except ValidationError as exc:
                for mensaje in exc.messages:
                    form.add_error(None, mensaje)
            else:
                materias_texto = "materia" if len(creadas) == 1 else "materias"
                messages.success(
                    request,
                    f"La licencia se registró en {len(creadas)} {materias_texto}. "
                    "La disposición queda pendiente de numerar: recibe su número al "
                    "emitir las disposiciones del mes.",
                )
                for licencia in creadas:
                    _marcar_y_avisar(request, licencia)
                return redirect(
                    volver or reverse("licencias:detalle_licencia", args=[creadas[0].pk])
                )
    else:
        inicial = {
            "persona": persona.pk if persona else None,
            "desde": desde,
            "hasta": hasta,
            "designaciones": con_clase,
            "disp_oficina": oficina,
            "disp_tipo": DISPOSICION_TIPO,
            "articulo": articulo.pk if articulo else None,
            # Desde Recepción de formularios llega el N° del papel recibido.
            "nro_formulario": (datos.get("nro_formulario") or "").strip(),
        }
        form = LicenciaDocenteForm(initial=inicial, materias=materias)

    total_dias = len({fecha for m in materias for fecha in m["dias"]})
    total_horas = sum((m["horas"] for m in materias), 0)

    # Atajo: las últimas licencias del docente (o los motivos más usados del
    # instituto si nunca pidió) y la lista completa filtrada por sus cargos.
    ciclo = ciclo_de(desde or fecha_de_hoy())
    if persona is not None:
        situaciones = [m["situacion"] for m in materias] or [
            d.get_situacion_revista_display()
            for d in designaciones_del_docente(persona, desde or fecha_de_hoy(), hasta)
            if d.situacion_revista
        ]
        ultimas = ultimas_licencias(persona, ciclo)
    else:
        situaciones, ultimas = [], []
    frecuentes = motivos_frecuentes(ciclo) if (persona is not None and not ultimas) else []
    motivo_elegido = (motivo_de(articulo.cod_licencia) or articulo.cod_licencia) if articulo else ""

    return render(
        request,
        "licencias/nueva_licencia.html",
        {
            "form": form,
            "volver": volver,
            "persona": persona,
            "materias": materias,
            "total_dias": total_dias,
            "total_horas": total_horas,
            "desde": desde,
            "hasta": hasta,
            "ciclo": ciclo,
            "articulo_elegido": articulo,
            "motivo_elegido": motivo_elegido,
            "motivos": motivos_para(dict.fromkeys(situaciones)),
            "ultimas": ultimas,
            "frecuentes": frecuentes,
            "situaciones": list(dict.fromkeys(situaciones)),
        },
    )


@login_required
@permission_required("licencias.view_licenciaotorgada", raise_exception=True)
@require_http_methods(["GET", "POST"])
def detalle_licencia(request, licencia_id):
    """
    Detalle de un pedido de licencia (todas sus materias): período,
    disposición, formulario, tope anual del artículo y resoluciones. Permite
    prorrogarla o cortarla si el docente volvió antes.
    """
    licencia = get_object_or_404(
        LicenciaOtorgada.objects.select_related(
            "designacion__persona", "articulo", "creado_por"
        ),
        pk=licencia_id,
    )
    grupo = licencias_del_grupo(licencia)

    if request.method == "POST":
        if not request.user.has_perm("licencias.change_licenciaotorgada"):
            raise PermissionDenied
        accion = request.POST.get("accion")
        try:
            if accion == "prorrogar":
                nuevo_hasta = parse_date(request.POST.get("nuevo_hasta", "") or "")
                if nuevo_hasta is None:
                    raise ValidationError("Indicá hasta cuándo se prorroga.")
                prorrogar(grupo, nuevo_hasta)
                messages.success(
                    request, f"La licencia se prorrogó hasta el {nuevo_hasta:%d/%m/%Y}."
                )
                for parte in grupo:
                    _marcar_y_avisar(request, parte)
            elif accion == "cortar":
                volvio = parse_date(request.POST.get("volvio_el", "") or "")
                if volvio is None:
                    raise ValidationError("Indicá el día en que volvió a trabajar.")
                # Una licencia sin fecha de fin solo estaba marcada hasta hoy:
                # al cortarla se le pone fin, y hay que marcar los días que
                # faltan hasta ese fin (si ya tenía fin, ya estaban marcados).
                estaba_abierta = any(parte.hasta is None for parte in grupo)
                liberados, avisos = cortar(grupo, volvio, request.user)
                messages.success(
                    request,
                    f"La licencia se cortó: termina el {grupo[0].hasta:%d/%m/%Y}.",
                )
                if estaba_abierta:
                    for parte in grupo:
                        _marcar_y_avisar(request, parte)
                if liberados:
                    messages.info(
                        request,
                        "Pasaron a Presente (para revisar en la diaria): "
                        + ", ".join(f"{fecha:%d/%m/%Y}" for fecha in liberados)
                        + ".",
                    )
                for aviso in avisos:
                    messages.warning(request, aviso)
            else:
                raise ValidationError("Acción no válida.")
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            # Con error se queda en el detalle (conservando a dónde volver).
            destino = reverse("licencias:detalle_licencia", args=[licencia.pk])
            volver = _volver_seguro(request)
            if volver:
                destino += f"?{urlencode({'volver': volver})}#prorrogar"
            return redirect(destino)
        # Si vino desde Legajos o Alertas, vuelve ahí con el aviso actualizado.
        volver = _volver_seguro(request)
        if volver:
            return redirect(volver)
        return redirect("licencias:detalle_licencia", licencia_id=licencia.pk)

    partes = []
    for parte in grupo:
        dias = parte.asistencias_relacionadas.order_by("fecha")
        partes.append(
            {
                "licencia": parte,
                "materia": parte.designacion.materia_y_carrera,
                "situacion": parte.sit_rev,
                "dias": [registro.fecha for registro in dias],
                "horas": sum((registro.horas_inasistidas for registro in dias), 0),
            }
        )

    resoluciones = ResolucionAdjunta.objects.filter(
        licencia__in=[parte.pk for parte in grupo]
    ).order_by("-pk")

    return render(
        request,
        "licencias/detalle_licencia.html",
        {
            "licencia": licencia,
            "grupo": grupo,
            "partes": partes,
            "tope": dias_del_tope(licencia),
            "resoluciones": resoluciones,
            "vigente": licencia.hasta is None or licencia.hasta >= fecha_de_hoy(),
            "total_dias": len({f for parte in partes for f in parte["dias"]}),
            "total_horas": sum((parte["horas"] for parte in partes), 0),
            "volver": _volver_seguro(request),
            "vence_hoy": licencia.hasta == fecha_de_hoy(),
        },
    )


@login_required
@permission_required("licencias.view_licenciaotorgada", raise_exception=True)
def pendientes_licencias(request):
    """
    Bandeja de Licencias: todo lo que Bedelía cargó en la diaria y todavía no
    se cerró (faltas sin formulario y licencias sin completar). Se responde
    con los mismos botones que en la diaria.
    """
    tipo = request.GET.get("tipo", "")
    estado = request.GET.get("estado", "")
    docente = (request.GET.get("docente") or "").strip().lower()

    todos = listar_pendientes(tipo=tipo if tipo in (TIPO_FALTA, TIPO_LICENCIA) else None)
    contadores = {
        "total": len(todos),
        "vencidos": sum(1 for p in todos if p["estado"] == ESTADO_VENCIDO),
        "avisos": sum(1 for p in todos if p["estado"] == ESTADO_AVISO),
        "en_plazo": sum(1 for p in todos if p["estado"] == ESTADO_EN_PLAZO),
    }

    lista = todos
    if estado in (ESTADO_VENCIDO, ESTADO_AVISO, ESTADO_EN_PLAZO):
        lista = [p for p in lista if p["estado"] == estado]
    if docente:
        lista = [
            p for p in lista
            if docente in p["persona"].apellido_nombre.lower() or docente in str(p["persona"].pk)
        ]

    return render(request, "licencias/pendientes.html", {
        "lista_pendientes": lista,
        "hay_vencidos": False,   # en la bandeja no se muestra el cartel de bloqueo de la diaria
        "contadores": contadores,
        "filtro_tipo": tipo,
        "filtro_estado": estado,
        "filtro_docente": request.GET.get("docente", ""),
        "volver": request.get_full_path(),
    })


# ───────────── Topes de licencia (RN-08) ─────────────

TOPES_POR_PAGINA = 50
TOPE_MAXIMO = 366


@login_required
@permission_required("licencias.view_licenciaotorgada", raise_exception=True)
def topes_docentes(request):
    """Cuántos días usó y le quedan a cada docente en cada artículo con tope."""
    ciclo_actual = ciclo_de(fecha_de_hoy())
    datos = request.GET.copy()
    datos.setdefault("ciclo", ciclo_actual)
    form = FiltroTopesForm(datos)
    filas = []
    ciclo = ciclo_actual
    if form.is_valid():
        ciclo = form.cleaned_data["ciclo"]
        filas = topes_por_docente(
            ciclo,
            docente=form.cleaned_data["docente"].strip(),
            articulo=form.cleaned_data["articulo"],
            estado=form.cleaned_data["estado"],
        )
    parametros = request.GET.copy()
    parametros.pop("page", None)
    return render(request, "licencias/topes_docentes.html", {
        "form": form,
        "ciclo": ciclo,
        "pagina": Paginator(filas, TOPES_POR_PAGINA).get_page(request.GET.get("page")),
        "querystring": parametros.urlencode(),
        "busca_docente": bool(form.is_valid() and form.cleaned_data["docente"].strip()),
    })


def _guardar_topes(datos):
    """
    Guarda los topes enviados ({id: {"tope": texto, "computo": valor}}) y
    devuelve cuántos artículos cambiaron. Todo o nada.
    """
    computos = dict(COMPUTO_CHOICES)
    cambiados = []
    for articulo in LicenciaArticulo.objects.filter(pk__in=datos).order_by("pk"):
        enviado = datos[articulo.pk]
        texto = (enviado.get("tope") or "").strip()
        if texto and not (texto.isdecimal() and 1 <= int(texto) <= TOPE_MAXIMO):
            raise ValidationError(
                f"El tope de {articulo.articulo} ({articulo.cod_licencia}) tiene que ser "
                f"un número de 1 a {TOPE_MAXIMO}, o quedar vacío si no tiene tope."
            )
        tope = int(texto) if texto else None
        computo = enviado.get("computo") or articulo.tope_computo
        if computo not in computos:
            raise ValidationError("Elegí si los días del tope son hábiles o corridos.")
        if (tope, computo) == (articulo.tope_dias_anual, articulo.tope_computo):
            continue
        articulo.tope_dias_anual = tope
        articulo.tope_computo = computo
        articulo.tope_editado = True
        cambiados.append(articulo)
    with transaction.atomic():
        for articulo in cambiados:
            # save() y no update(): el cambio queda en la bitácora (RF-20).
            articulo.save(update_fields=["tope_dias_anual", "tope_computo", "tope_editado"])
    return len(cambiados)


@login_required
@permission_required("licencias.view_licenciaotorgada", raise_exception=True)
@require_http_methods(["GET", "POST"])
def topes_articulos(request):
    """Tope anual de cada artículo del nomenclador: verlo y cambiarlo."""
    if request.method == "POST":
        if not request.user.has_perm("licencias.change_licenciaarticulo"):
            raise PermissionDenied
        datos = {}
        for clave, valor in request.POST.items():
            campo, _, pk = clave.rpartition("-")
            # Un id más largo que esto no entra en la clave de la base.
            if campo in ("tope", "computo") and pk.isdecimal() and len(pk) < 19:
                datos.setdefault(int(pk), {})[campo] = valor
        try:
            cantidad = _guardar_topes(datos)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        else:
            if cantidad:
                messages.success(
                    request,
                    f"Se cambió el tope de {cantidad} artículo{'s' if cantidad != 1 else ''}.",
                )
            else:
                messages.info(request, "No había cambios en los topes.")
        destino = reverse("licencias:topes_articulos")
        filtros = request.GET.urlencode()
        return redirect(f"{destino}?{filtros}" if filtros else destino)

    form = FiltroTopesArticulosForm(request.GET)
    articulos = LicenciaArticulo.objects.all()
    mostrar = FiltroTopesArticulosForm.CON_TOPE
    if form.is_valid():
        mostrar = form.cleaned_data["mostrar"] or mostrar
        texto = form.cleaned_data["q"].strip()
        if texto:
            articulos = articulos.filter(
                Q(cod_licencia__icontains=texto)
                | Q(articulo__icontains=texto)
                | Q(tipo_licencia__icontains=texto)
            )
        if form.cleaned_data["sit_rev"]:
            articulos = articulos.filter(sit_rev=form.cleaned_data["sit_rev"])
    if mostrar == FiltroTopesArticulosForm.CON_TOPE:
        articulos = articulos.filter(tope_dias_anual__isnull=False)
    elif mostrar == FiltroTopesArticulosForm.SIN_TOPE:
        articulos = articulos.filter(tope_dias_anual__isnull=True)

    from .nomenclador import _orden_codigo

    return render(request, "licencias/topes_articulos.html", {
        "form": form,
        "articulos": sorted(articulos, key=lambda a: (_orden_codigo(a.cod_licencia), a.cod_licencia)),
        "computos": COMPUTO_CHOICES,
        "tope_maximo": TOPE_MAXIMO,
        "puede_editar": request.user.has_perm("licencias.change_licenciaarticulo"),
    })
