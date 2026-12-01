"""
Formulario DL-01: disposición de licencia / permiso / inasistencia.

Arma los datos de la hoja imprimible. Es una sola por disposición (RN-11):
reúne todas las materias y cargos de un docente que comparten el número, sean
de una licencia otorgada o de un permiso o una inasistencia con formulario
imputados en la planilla mensual.

Solo lee; no guarda nada. El diseño es propio: reproduce los campos del
formulario, no el papel oficial.
"""

from .models import LicenciaOtorgada, RenglonMensual
from .planilla_mensual import FORMULARIO_SIN_NUMERO

# Clase que corresponde a la marca cuando el renglón no tiene artículo.
CLASE_DE_MARCA = {
    "LIC": "Licencia",
    "LT": "Licencia",
    "P": "Permiso",
    "I": "Inasistencia",
}

_RELACIONES = (
    "designacion__persona",
    "designacion__cargo",
    "designacion__espacio_curricular",
    "designacion__carrera",
    "designacion__unidad_educativa",
    "articulo",
)


def _bloque(designacion, articulo, *, clase, desde, hasta, justifica):
    return {
        "designacion": designacion,
        "situacion": (
            designacion.get_situacion_revista_display()
            if designacion.situacion_revista else ""
        ),
        "clase": clase,
        "articulo": articulo,
        "desde": desde,
        "hasta": hasta,
        "justifica": justifica,
    }


def hoja_dl01(persona, numero, anio):
    """
    Datos de la hoja de la disposición `numero`/`anio` del docente, o None si
    no tiene ninguna materia con esa disposición.
    """
    licencias = list(
        LicenciaOtorgada.objects.filter(
            designacion__persona=persona, disp_numero=numero, disp_anio=anio,
        )
        .select_related(*_RELACIONES)
        .order_by("desde", "designacion_id")
    )
    renglones = (
        RenglonMensual.objects.filter(
            designacion__persona=persona, disp_numero=numero, disp_anio=anio,
        )
        # Los de una licencia de esta disposición ya están por la licencia.
        .exclude(licencia__in=licencias)
        .select_related(*_RELACIONES)
        .order_by("desde", "designacion_id", "anio", "mes")
    )

    bloques, formularios, sellos, oficinas = [], [], [], []
    for licencia in licencias:
        bloques.append(_bloque(
            licencia.designacion, licencia.articulo,
            clase=licencia.articulo.clase,
            desde=licencia.desde, hasta=licencia.hasta,
            justifica=licencia.justifica,
        ))
        formularios.append(licencia.nro_formulario)
        sellos.append(licencia.sello_regional_as)
        oficinas.append(licencia.disp_oficina)

    vistos = set()
    for renglon in renglones:
        # Un período que cruza de mes tiene un renglón en cada mes.
        clave = (renglon.designacion_id, renglon.marca, renglon.desde, renglon.hasta)
        if clave in vistos:
            continue
        vistos.add(clave)
        bloques.append(_bloque(
            renglon.designacion, renglon.articulo,
            clase=(
                renglon.articulo.clase if renglon.articulo_id
                else CLASE_DE_MARCA.get(renglon.marca, "")
            ),
            desde=renglon.desde, hasta=renglon.hasta,
            # Una inasistencia solo lleva disposición con el formulario recibido.
            justifica=True if renglon.marca == "I" else None,
        ))
        formularios.append(
            "" if renglon.nro_formulario == FORMULARIO_SIN_NUMERO else renglon.nro_formulario
        )
        oficinas.append(renglon.oficina)

    if not bloques:
        return None

    from reportes.models import ParametroSistema

    parametros = ParametroSistema.obtener()
    unidad = next(
        (b["designacion"].unidad_educativa for b in bloques if b["designacion"].unidad_educativa_id),
        None,
    )

    def primero(valores, por_defecto=""):
        return next((v for v in valores if v), por_defecto)

    apellido, nombres = persona.apellido, persona.nombres
    if not apellido:
        apellido, _, nombres = (p.strip() for p in persona.apellido_nombre.partition(","))
    return {
        "numero": numero,
        "anio": anio,
        "persona": persona,
        "apellido": apellido,
        "nombres": nombres,
        "oficina": primero(oficinas, parametros.codigo_oficina),
        "unidad": unidad,
        "unidad_nombre": str(unidad) if unidad else parametros.nombre_oficina,
        "sello": primero(sellos),
        "formulario": primero(formularios),
        "bloques": bloques,
    }
