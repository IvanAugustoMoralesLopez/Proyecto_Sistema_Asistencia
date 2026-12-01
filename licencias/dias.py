"""
Cálculo de días hábiles: ÚNICA fuente de verdad para RF-14, RN-07 y RN-08.

Este módulo NO importa modelos a nivel de módulo (solo dentro de
`obtener_feriados`), así que puede importarse desde models.py, services.py
y views.py sin generar importaciones circulares.
"""
from datetime import date, timedelta 
from django.utils import timezone 


def fecha_de_hoy() -> date:
    """
    Fecha de hoy según la zona horaria del proyecto (TIME_ZONE). Es el único
    punto de "hoy" del módulo: así se fija en un solo lugar en los tests.
    """
    return timezone.localdate()


def obtener_feriados(desde: date, hasta: date) -> set:
    """Fechas de DiaNoLaborable entre `desde` y `hasta` (inclusive), en un set."""
    if hasta < desde:
        return set()
    # Import local: asistencias es otra app y no queremos acoplar la carga de modelos.
    from asistencias.models import DiaNoLaborable

    return set(
        DiaNoLaborable.objects.filter(fecha__range=[desde, hasta])
        .values_list('fecha', flat=True)
    )


def es_dia_habil(fecha: date, feriados=None) -> bool:
    """
    Lunes a viernes.

    RF-10: los feriados y asuetos del calendario son solo visuales; no se
    descuentan de ningún cómputo. `feriados` se conserva en la firma para no
    romper las llamadas existentes, pero ya no se usa.
    """
    return fecha.weekday() < 5


def listar_dias_habiles(desde: date, hasta: date, feriados=None) -> list:
    """
    Lista de fechas hábiles en [desde, hasta].

    Lunes a viernes; los feriados no se descuentan (RF-10).
    """
    if hasta < desde:
        return []
    cantidad = (hasta - desde).days + 1
    return [
        dia
        for dia in (desde + timedelta(days=i) for i in range(cantidad))
        if es_dia_habil(dia, feriados)
    ]


# Cómo se cuentan los días de un tope (LicenciaArticulo.tope_computo).
COMPUTO_HABILES = "HABILES"
COMPUTO_CORRIDOS = "CORRIDOS"
COMPUTO_CHOICES = [
    (COMPUTO_HABILES, "Hábiles"),
    (COMPUTO_CORRIDOS, "Corridos"),
]


def listar_dias(desde: date, hasta: date, computo: str = COMPUTO_HABILES) -> list:
    """Fechas de [desde, hasta]: todas si el cómputo es corrido, si no las hábiles."""
    if computo != COMPUTO_CORRIDOS:
        return listar_dias_habiles(desde, hasta)
    return [desde + timedelta(days=n) for n in range((hasta - desde).days + 1)]


def contar_dias_habiles(desde: date, hasta: date, feriados=None) -> int:
    return len(listar_dias_habiles(desde, hasta, feriados))


def rango_en_anio(desde: date, hasta, anio: int, hoy: date = None):
    """
    Recorta el período de una licencia al año `anio`.

    - `hasta=None` (licencia abierta) se acota a `hoy`, sin pasar del 31/12,
      para no proyectar consumos futuros.
    - Devuelve (inicio, fin) o None si el período no toca ese año.
    """
    hoy = hoy or fecha_de_hoy()
    inicio = max(desde, date(anio, 1, 1))
    fin = min(hasta if hasta else hoy, date(anio, 12, 31))
    if fin < inicio:
        return None
    return inicio, fin 

def mes_vecino(anio, mes, desplazamiento):
    """(anio, mes) desplazado esa cantidad de meses; puede ser negativa.

    Resuelve el cruce de año: enero - 1 = diciembre del año anterior.
    """
    indice = anio * 12 + (mes - 1) + desplazamiento
    return indice // 12, indice % 12 + 1



# ───────────── Ciclo lectivo (RN-08: el tope se cuenta por ciclo) ─────────────

def mes_inicio_ciclo():
    """Mes en que empieza el ciclo lectivo, de los parámetros del sistema."""
    from reportes.models import ParametroSistema  # import local: evita ciclos

    return ParametroSistema.obtener().mes_inicio_ciclo or 1


def ciclo_de(fecha: date, mes: int = None) -> int:
    """Ciclo lectivo al que pertenece la fecha: el año en que ese ciclo empezó.

    Con el ciclo de marzo a febrero, el 10/02/2027 es del ciclo 2026.
    """
    mes = mes or mes_inicio_ciclo()
    return fecha.year if fecha.month >= mes else fecha.year - 1


def limites_del_ciclo(ciclo: int, mes: int = None):
    """(primer día, último día) del ciclo lectivo."""
    mes = mes or mes_inicio_ciclo()
    inicio = date(ciclo, mes, 1)
    if mes == 1:
        return inicio, date(ciclo, 12, 31)
    return inicio, date(ciclo + 1, mes, 1) - timedelta(days=1)


def rango_en_ciclo(desde: date, hasta, ciclo: int, hoy: date = None, mes: int = None):
    """
    Como rango_en_anio, pero recortado al ciclo lectivo `ciclo`.
    Devuelve (inicio, fin) o None si el período no toca ese ciclo.
    """
    hoy = hoy or fecha_de_hoy()
    primero, ultimo = limites_del_ciclo(ciclo, mes)
    inicio = max(desde, primero)
    fin = min(hasta if hasta else hoy, ultimo)
    if fin < inicio:
        return None
    return inicio, fin
