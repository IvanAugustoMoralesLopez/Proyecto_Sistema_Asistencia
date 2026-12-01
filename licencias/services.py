from .clasificacion import (
    CategoriaSinPlanillaError,
    PLANILLA_IL01,
    PLANILLA_IL02,
    planilla_para_categoria,
)
from .models import LicenciaArticulo, LicenciaOtorgada
from .topes import fechas_usadas


def dias_usados_en_ciclo(
    dni: str,
    articulo,
    ciclo: int,
    excluir_id: int = None,
    excluir_grupo=None,
) -> int:
    """
    Días consumidos por el docente en el ciclo `ciclo` para el artículo dado
    (RN-08). La cuenta es la de `licencias.topes`.

    `articulo`: un LicenciaArticulo (cuenta ese código del nomenclador) o el
    número de artículo como texto (cuenta todos los códigos con ese número).
    `excluir_id` y `excluir_grupo`: la licencia o el pedido que se está
    cargando o editando, que no se cuenta contra sí mismo.
    """
    if isinstance(articulo, LicenciaArticulo):
        articulos = [articulo.pk]
    else:
        articulos = list(
            LicenciaArticulo.objects.filter(articulo=articulo).values_list("pk", flat=True)
        )
    usadas = fechas_usadas(
        ciclo,
        dnis=[dni],
        articulos=articulos,
        excluir_id=excluir_id,
        excluir_grupo=excluir_grupo,
    )
    return len(set().union(*usadas.values()))


# Nombre anterior: el «año» del tope ahora es el ciclo lectivo.
dias_usados_en_anio = dias_usados_en_ciclo


def clasificar_planilla_licencia(licencia: LicenciaOtorgada) -> str:
    """
    Asigna la licencia a IL-01 (salud, RN-04) o IL-02 (administrativas, RN-05).
    Lanza CategoriaSinPlanillaError si la categoría del artículo no está
    contemplada en ninguna de las dos reglas.
    """
    return planilla_para_categoria(licencia.articulo.categoria_informe) 


DISPOSICION_TIPO = 'Disposición'


TITULOS_PLANILLA = {
    PLANILLA_IL01: 'IL-01 Salud',
    PLANILLA_IL02: 'IL-02 Administrativas',
}
TITULO_SIN_PLANILLA = 'Sin planilla asignada'


def articulos_para_asistente(situacion: str = None) -> list:
    """
    RF-15: datos del catálogo para guiar la elección del artículo.

    Devuelve una lista de diccionarios (aptos para JSON) con la planilla de
    salida de cada artículo (IL-01 / IL-02), su tope, goce, plazo y autoridad.
    Si `situacion` viene (titular, interino, suplente), se filtra por ella sin
    distinguir mayúsculas. Un artículo con categoría sin planilla no rompe:
    queda con planilla None.
    """
    articulos = LicenciaArticulo.objects.all()
    if situacion:
        articulos = articulos.filter(sit_rev__iexact=situacion.strip())

    datos = []
    for articulo in articulos.order_by('articulo', 'sit_rev'):
        try:
            planilla = planilla_para_categoria(articulo.categoria_informe)
        except CategoriaSinPlanillaError:
            planilla = None
        datos.append({
            'id': articulo.pk,
            'articulo': articulo.articulo,
            'cod_licencia': articulo.cod_licencia,
            'tipo_licencia': articulo.tipo_licencia,
            'situacion': (articulo.sit_rev or '').strip().lower(),
            'planilla': planilla,
            'planilla_titulo': TITULOS_PLANILLA.get(planilla, TITULO_SIN_PLANILLA),
            'tope_dias_anual': articulo.tope_dias_anual,
            'tope_computo': articulo.get_tope_computo_display().lower(),
            'goce_haberes': articulo.goce_haberes,
            'plazo': articulo.plazo,
            'autoridad': articulo.autoridad,
        })
    return datos
