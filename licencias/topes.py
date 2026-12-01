"""
Topes de licencia (RN-08): cuántos días usó cada docente de cada artículo.

Es la ÚNICA cuenta del sistema. La usan la validación al cargar una licencia,
el aviso de la planilla mensual, el detalle de la licencia, Nueva licencia,
Alertas › Topes y el apartado Licencias › Topes, así que todos muestran el
mismo número.

Reglas:
- Se cuenta por código del nomenclador (2-13-1, 2-13-2...): cada código tiene
  su propio tope, aunque compartan el número de artículo.
- Se cuentan días del docente, no licencias: el mismo día en dos materias es un
  solo día.
- Días hábiles (lunes a viernes) o corridos, según el artículo.
- Cuentan las licencias otorgadas y también lo imputado en la planilla mensual
  sin una licencia cargada. Una inasistencia (I) cuenta por los días en que
  ocurrió (RN-06); un permiso o una licencia, por su período.
- El año del tope es el ciclo que fija ParametroSistema.mes_inicio_ciclo.

Este módulo no importa `asistencias` ni `reportes` a nivel de módulo para no
generar importaciones circulares.
"""

from collections import defaultdict
from datetime import date

from django.db.models import Q

from .dias import (
    ciclo_de,
    fecha_de_hoy,
    limites_del_ciclo,
    listar_dias,
    mes_inicio_ciclo,
    rango_en_ciclo,
)
from .models import LicenciaArticulo, LicenciaOtorgada, RenglonMensual

MARCA_INASISTENCIA = "I"
# Porcentaje del tope desde el que se avisa que falta poco.
PORCENTAJE_PROXIMO = 80

ESTADO_NORMAL = "normal"
ESTADO_PROXIMO = "proximo"
ESTADO_AGOTADO = "agotado"
ESTADO_SUPERADO = "superado"
ESTADOS = (
    (ESTADO_SUPERADO, "Superado"),
    (ESTADO_AGOTADO, "Agotado"),
    (ESTADO_PROXIMO, "Próximo al tope"),
    (ESTADO_NORMAL, "Normal"),
)


# ───────────── La cuenta ─────────────


def fechas_usadas(
    ciclo, *, dnis=None, articulos=None, excluir_id=None, excluir_grupo=None,
):
    """
    {(dni, id del artículo): set de fechas} usadas en el ciclo.

    `dnis` y `articulos` (ids) limitan la búsqueda. `excluir_id` y
    `excluir_grupo` dejan afuera la licencia o el pedido que se está cargando
    o editando, para que no se cuente contra sí mismo.
    """
    mes = mes_inicio_ciclo()
    hoy = fecha_de_hoy()
    primero, ultimo = limites_del_ciclo(ciclo, mes)
    usadas = defaultdict(set)

    licencias = LicenciaOtorgada.objects.filter(desde__lte=ultimo).filter(
        Q(hasta__isnull=True) | Q(hasta__gte=primero)
    )
    renglones = RenglonMensual.objects.filter(
        articulo__isnull=False,
        licencia__isnull=True,
        desde__lte=ultimo,
        hasta__gte=primero,
    )
    if dnis is not None:
        licencias = licencias.filter(designacion__persona_id__in=dnis)
        renglones = renglones.filter(designacion__persona_id__in=dnis)
    if articulos is not None:
        licencias = licencias.filter(articulo_id__in=articulos)
        renglones = renglones.filter(articulo_id__in=articulos)
    if excluir_id is not None:
        licencias = licencias.exclude(pk=excluir_id)
    if excluir_grupo is not None:
        licencias = licencias.exclude(grupo=excluir_grupo)

    for dni, articulo_id, computo, desde, hasta in licencias.values_list(
        "designacion__persona_id", "articulo_id", "articulo__tope_computo",
        "desde", "hasta",
    ):
        rango = rango_en_ciclo(desde, hasta, ciclo, hoy, mes)
        if rango is not None:
            usadas[dni, articulo_id].update(listar_dias(*rango, computo))

    faltas = []
    for renglon in renglones.values(
        "designacion_id", "designacion__persona_id", "articulo_id",
        "articulo__tope_computo", "marca", "desde", "hasta",
    ):
        if renglon["marca"] == MARCA_INASISTENCIA:
            faltas.append(renglon)
            continue
        rango = rango_en_ciclo(renglon["desde"], renglon["hasta"], ciclo, hoy, mes)
        if rango is not None:
            usadas[renglon["designacion__persona_id"], renglon["articulo_id"]].update(
                listar_dias(*rango, renglon["articulo__tope_computo"])
            )

    if faltas:
        from asistencias.models import RegistroAsistencia

        dias_de_falta = defaultdict(set)
        for designacion_id, fecha in RegistroAsistencia.objects.filter(
            designacion_id__in={f["designacion_id"] for f in faltas},
            fecha__range=(primero, ultimo),
            marca__codigo=MARCA_INASISTENCIA,
        ).values_list("designacion_id", "fecha"):
            dias_de_falta[designacion_id].add(fecha)
        for falta in faltas:
            usadas[falta["designacion__persona_id"], falta["articulo_id"]].update(
                fecha
                for fecha in dias_de_falta[falta["designacion_id"]]
                if falta["desde"] <= fecha <= falta["hasta"]
            )

    return {clave: fechas for clave, fechas in usadas.items() if fechas}


def estado_del_tope(usados, tope):
    if usados > tope:
        return ESTADO_SUPERADO
    if usados == tope:
        return ESTADO_AGOTADO
    if usados * 100 >= tope * PORCENTAJE_PROXIMO:
        return ESTADO_PROXIMO
    return ESTADO_NORMAL


def resumen_del_tope(usados, articulo):
    """Los números de un tope, listos para mostrar."""
    tope = articulo.tope_dias_anual
    return {
        "usados": usados,
        "tope": tope,
        "quedan": max(tope - usados, 0),
        "exceso": max(usados - tope, 0),
        "porcentaje": round(usados * 100 / tope),
        "computo": articulo.get_tope_computo_display().lower(),
        "estado": estado_del_tope(usados, tope),
    }


# ───────────── Apartado Licencias › Topes ─────────────


def articulos_con_tope():
    return LicenciaArticulo.objects.filter(tope_dias_anual__gt=0)


def topes_por_docente(ciclo, *, docente="", articulo=None, estado=""):
    """
    Una fila por docente y artículo con tope: usados, restantes y estado.

    Sin buscar un docente se listan los que usaron algún día. Buscando uno, se
    agregan los artículos de su situación de revista que todavía no usó, para
    poder contestar «¿cuántos días le quedan?». Las filas van ordenadas por
    docente y, dentro de cada uno, por código.
    """
    from personal.models import Designacion, Persona

    from .nomenclador import _orden_codigo

    articulos = articulos_con_tope()
    if articulo is not None:
        articulos = articulos.filter(pk=articulo.pk)
    articulos = {a.pk: a for a in articulos}

    personas = None
    if docente:
        personas = {
            p.pk: p
            for p in Persona.objects.filter(
                Q(apellido_nombre__icontains=docente)
                | Q(dni__icontains=docente.replace(".", "").replace(" ", ""))
            )
        }

    usadas = fechas_usadas(
        ciclo,
        dnis=list(personas) if personas is not None else None,
        articulos=list(articulos),
    )
    pares = {clave: len(fechas) for clave, fechas in usadas.items()}

    if personas is None:
        personas = {
            p.pk: p for p in Persona.objects.filter(pk__in={dni for dni, _ in pares})
        }
    else:
        por_situacion = defaultdict(list)
        for a in articulos.values():
            por_situacion[(a.sit_rev or "").strip().lower()].append(a.pk)
        for designacion in Designacion.objects.filter(
            persona_id__in=personas, activo=True
        ):
            if not designacion.situacion_revista:
                continue
            situacion = designacion.get_situacion_revista_display().lower()
            for pk in por_situacion[situacion]:
                pares.setdefault((designacion.persona_id, pk), 0)

    filas = []
    for (dni, articulo_id), usados in pares.items():
        fila = {
            "persona": personas[dni],
            "articulo": articulos[articulo_id],
            **resumen_del_tope(usados, articulos[articulo_id]),
        }
        if estado and fila["estado"] != estado:
            continue
        filas.append(fila)
    filas.sort(key=lambda f: (
        f["persona"].apellido_nombre.casefold(),
        f["persona"].pk,
        _orden_codigo(f["articulo"].cod_licencia),
        f["articulo"].pk,
    ))
    return filas


# ───────────── Aviso en la planilla mensual ─────────────


def topes_superados(renglones, anio, mes):
    """
    {(dni, id del artículo): resumen} de los renglones del mes cuyo docente ya
    pasó el tope del artículo. Solo avisa: la falta ya ocurrió.
    """
    articulos = {
        r.articulo_id: r.articulo
        for r in renglones
        if r.articulo_id and r.articulo.tope_dias_anual
    }
    if not articulos:
        return {}
    usadas = fechas_usadas(
        ciclo_de(date(anio, mes, 1)),
        dnis={r.designacion.persona_id for r in renglones if r.articulo_id in articulos},
        articulos=list(articulos),
    )
    superados = {}
    for (dni, articulo_id), fechas in usadas.items():
        resumen = resumen_del_tope(len(fechas), articulos[articulo_id])
        if resumen["estado"] == ESTADO_SUPERADO:
            superados[dni, articulo_id] = resumen
    return superados
