"""
Consultas y reglas de lectura de la app reportes.

Las vistas no arman querysets: piden acá los resultados ya filtrados.
Así las reglas (por ejemplo, la superposición de períodos) viven en un
solo lugar y se pueden probar o reutilizar sin pasar por HTTP.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from django.db.models import Q
from django.utils import timezone

from asistencias.models import EventoAsistencia, RegistroAsistencia
from personal.models import Designacion, Persona
from licencias.dias import fecha_de_hoy
from licencias.models import LicenciaOtorgada
from licencias.topes import articulos_con_tope, fechas_usadas

from .auditoria import AccionesReportes


# ───────────── Bitácora (RF-20) ─────────────

def _inicio_del_dia(fecha):
    return timezone.make_aware(datetime.combine(fecha, time.min))


def buscar_eventos(filtros=None):
    """Eventos de la bitácora, del más reciente al más antiguo."""
    filtros = filtros or {}
    eventos = EventoAsistencia.objects.select_related(
        "usuario",
        "asistencia__designacion__persona",
        "cierre",
        "cierre_diario",
        "detalle",
    ).order_by("-creado_en", "-pk")

    # Las pantallas consultadas (PETICION) son lo más numeroso y tapan los
    # cambios reales: solo se listan si se pide esa acción o se tilda la opción.
    if not filtros.get("incluir_consultas") and not filtros.get("accion"):
        eventos = eventos.exclude(accion__in=AccionesReportes.SOLO_LECTURA)

    if filtros.get("usuario"):
        eventos = eventos.filter(usuario=filtros["usuario"])
    if filtros.get("accion"):
        eventos = eventos.filter(accion=filtros["accion"])
    if filtros.get("dni"):
        dni = filtros["dni"].strip()
        # Los eventos de asistencia se ligan por el registro; los de licencias
        # guardan el DNI dentro de antes/después.
        eventos = eventos.filter(
            Q(asistencia__designacion__persona__dni=dni)
            | Q(despues__dni=dni)
            | Q(antes__dni=dni)
        )
    # Se comparan datetimes (y no __date) para no depender de las tablas
    # de zonas horarias de MySQL/MariaDB.
    if filtros.get("desde"):
        eventos = eventos.filter(creado_en__gte=_inicio_del_dia(filtros["desde"]))
    if filtros.get("hasta"):
        eventos = eventos.filter(
            creado_en__lt=_inicio_del_dia(filtros["hasta"] + timedelta(days=1))
        )
    return eventos


_A = AccionesReportes
_OBJETIVO_FIJO = {
    _A.LICENCIA_ALTA: "Licencia otorgada",
    _A.LICENCIA_EDITAR: "Licencia otorgada",
    _A.LICENCIA_BAJA: "Licencia otorgada",
    _A.CATALOGO_ALTA: "Catálogo",
    _A.CATALOGO_EDITAR: "Catálogo",
    _A.CATALOGO_BAJA: "Catálogo",
    _A.IMPORTACION: "Importación de personal",
    _A.PLANILLA_MENSUAL: "Planilla mensual IL-01 / IL-02",
    _A.LEGAJO_ALTA: "Legajo",
    _A.LEGAJO_EDITAR: "Legajo",
    _A.LEGAJO_BAJA: "Legajo",
    _A.CAMBIO_PASSWORD: "Contraseña de usuario",
}
# Eventos cuyo «registro afectado» es lo que dice el motivo.
_OBJETIVO_EN_MOTIVO = {
    _A.REGISTRO_ALTA, _A.REGISTRO_EDITAR, _A.REGISTRO_BAJA, _A.CAMBIO_MASIVO,
    _A.CAMBIO_ROLES, _A.LOGIN, _A.LOGIN_FALLIDO, _A.LOGOUT, _A.ACCESO_DENEGADO,
    _A.EXPORTACION, _A.PETICION, _A.ERROR_SISTEMA,
}


def describir_objetivo(evento):
    """Texto del registro al que se refiere el evento."""
    if evento.asistencia_id:
        registro = evento.asistencia
        persona = registro.designacion.persona
        return f"{persona.apellido_nombre} — {registro.fecha:%d/%m/%Y}"
    if evento.cierre_id:
        return f"Período {evento.cierre.anio}-{evento.cierre.mes:02d}"
    if evento.cierre_diario_id:
        return f"Jornada {evento.cierre_diario.fecha:%d/%m/%Y}"
    if evento.accion == EventoAsistencia.Accion.PARAMETROS:
        return "Parámetros del sistema"
    if evento.accion in _OBJETIVO_FIJO:
        return _OBJETIVO_FIJO[evento.accion]
    if evento.accion in _OBJETIVO_EN_MOTIVO:
        return evento.motivo.split(" — ")[0].split(" → ")[0] or "—"
    if evento.accion in (
        EventoAsistencia.Accion.USUARIO_ALTA,
        EventoAsistencia.Accion.USUARIO_EDITAR,
    ):
        datos = evento.despues if isinstance(evento.despues, dict) else {}
        return f"Usuario {datos.get('usuario', '—')}"
    return "—"


def resumir_cambios(evento):
    """Lista de (campo, antes, después) con lo que cambió en el evento."""
    antes = evento.antes if isinstance(evento.antes, dict) else {}
    despues = evento.despues if isinstance(evento.despues, dict) else {}
    if not despues and antes:  # baja: se muestra lo que había
        return [(campo, valor, "—") for campo, valor in antes.items()]
    return [
        (campo, antes.get(campo, "—"), despues.get(campo, "—"))
        for campo in despues
        if campo not in antes or antes[campo] != despues[campo]
    ]


# ───────────── Consultas de licencias (RF-17) ─────────────

def buscar_licencias(filtros=None):
    """Licencias otorgadas que cumplen todos los filtros indicados."""
    filtros = filtros or {}
    licencias = LicenciaOtorgada.objects.select_related(
        "designacion__persona",
        "designacion__cargo",
        "designacion__espacio_curricular",
        "designacion__carrera",
        "articulo",
    ).order_by("-desde", "designacion__persona__apellido_nombre", "pk")

    if filtros.get("dni"):
        dni = filtros["dni"].replace(".", "").replace(" ", "")
        licencias = licencias.filter(designacion__persona__dni__startswith=dni)
    if filtros.get("apellido"):
        licencias = licencias.filter(
            designacion__persona__apellido_nombre__icontains=filtros["apellido"].strip()
        )
    if filtros.get("carrera"):
        licencias = licencias.filter(
            designacion__carrera=filtros["carrera"]
        )
    if filtros.get("espacio_curricular"):
        licencias = licencias.filter(
            designacion__espacio_curricular=filtros["espacio_curricular"]
        )
    # La licencia entra si su período se superpone con el rango pedido.
    # Una licencia sin fecha "hasta" se considera abierta.
    if filtros.get("hasta"):
        licencias = licencias.filter(desde__lte=filtros["hasta"])
    if filtros.get("desde"):
        licencias = licencias.filter(
            Q(hasta__isnull=True) | Q(hasta__gte=filtros["desde"])
        )
    if filtros.get("tipo_licencia"):
        licencias = licencias.filter(articulo__tipo_licencia=filtros["tipo_licencia"])
    if filtros.get("disp_tipo"):
        licencias = licencias.filter(disp_tipo__icontains=filtros["disp_tipo"].strip())
    if filtros.get("disp_numero"):
        licencias = licencias.filter(disp_numero=filtros["disp_numero"].strip())
    if filtros.get("disp_anio"):
        licencias = licencias.filter(disp_anio=filtros["disp_anio"])

    estado = filtros.get("justifica")
    if estado == "si":
        licencias = licencias.filter(justifica=True)
    elif estado == "no":
        licencias = licencias.filter(justifica=False)
    elif estado == "pendiente":
        licencias = licencias.filter(justifica__isnull=True)
    return licencias


def texto_instrumento(licencia):
    """Texto legible del instrumento legal, ej. 'Disposición 12/2026'."""
    numero = licencia.disp_numero or ""
    if licencia.disp_anio:
        numero = f"{numero}/{licencia.disp_anio}" if numero else str(licencia.disp_anio)
    return " ".join(p for p in (licencia.disp_tipo, numero) if p) or "—"


# ───────────── Consulta unificada: licencias + ausencias/permisos (RF-17) ─────────────

ORIGEN_TODOS = "todos"
ORIGEN_LICENCIAS = "licencias"
ORIGEN_AUSENCIAS = "ausencias"

# Filtros que solo existen para licencias otorgadas (artículo e instrumento
# legal). Si se usa alguno, las ausencias simples no pueden cumplirlo.
FILTROS_SOLO_LICENCIAS = ("tipo_licencia", "disp_tipo", "disp_numero", "disp_anio")

_JUSTIFICA_A_ESTADO = {
    "si": RegistroAsistencia.EstadoJustificacion.JUSTIFICADA,
    "no": RegistroAsistencia.EstadoJustificacion.INJUSTIFICADA,
    "pendiente": RegistroAsistencia.EstadoJustificacion.EN_TRAMITE,
}
_JUSTIFICA_TEXTO = {True: "Sí", False: "No", None: "Sin definir"}


@dataclass(frozen=True)
class FilaConsulta:
    """Una fila de la consulta, venga de una licencia o de una ausencia."""

    origen: str          # "Licencia" o "Ausencia"
    pk: int
    dni: str
    docente: str
    cargo: str
    carrera: str
    materia: str
    codigo: str          # código de licencia (vacío en ausencias)
    articulo: str        # artículo de licencia (vacío en ausencias)
    tipo: str            # tipo de licencia o descripción de la marca
    sit_rev: str
    desde: date
    hasta: date | None
    instrumento: str     # instrumento legal o Nº de formulario
    justifica: str

    @property
    def es_licencia(self):
        return self.origen == "Licencia"


def _fila_de_licencia(lic):
    designacion = lic.designacion
    espacio = designacion.espacio_curricular
    return FilaConsulta(
        origen="Licencia",
        pk=lic.pk,
        dni=designacion.persona.dni,
        docente=designacion.persona.apellido_nombre,
        cargo=str(designacion.cargo),
        carrera=str(designacion.carrera) if designacion.carrera_id else "",
        materia=espacio.nombre if espacio else "",
        codigo=lic.articulo.cod_licencia,
        articulo=lic.articulo.articulo,
        tipo=lic.articulo.tipo_licencia,
        sit_rev=lic.sit_rev,
        desde=lic.desde,
        hasta=lic.hasta,
        instrumento=texto_instrumento(lic),
        justifica=_JUSTIFICA_TEXTO[lic.justifica],
    )


def _fila_de_ausencia(registro):
    designacion = registro.designacion
    espacio = designacion.espacio_curricular
    formulario = f"Formulario {registro.nro_formulario}" if registro.nro_formulario else "—"
    return FilaConsulta(
        origen="Ausencia",
        pk=registro.pk,
        dni=designacion.persona.dni,
        docente=designacion.persona.apellido_nombre,
        cargo=str(designacion.cargo),
        carrera=str(designacion.carrera) if designacion.carrera_id else "",
        materia=espacio.nombre if espacio else "",
        codigo="",
        articulo="",
        tipo=registro.marca.descripcion,
        sit_rev="",
        desde=registro.fecha,
        hasta=registro.fecha,
        instrumento=formulario,
        justifica=registro.get_estado_justificacion_display(),
    )


def buscar_ausencias(filtros=None):
    """
    Ausencias y permisos simples: registros diarios que computan inasistencia
    (I, P, LIC y LT del catálogo v2.0) y que no están amparados por una
    licencia otorgada. Las licencias otorgadas se consultan como licencias.
    """
    filtros = filtros or {}
    registros = RegistroAsistencia.objects.filter(
        marca__computa_inasistencia=True,
        licencia__isnull=True,
    ).select_related(
        "designacion__persona",
        "designacion__cargo",
        "designacion__espacio_curricular",
        "designacion__carrera",
        "marca",
    ).order_by("-fecha", "designacion__persona__apellido_nombre", "pk")

    if filtros.get("dni"):
        dni = filtros["dni"].replace(".", "").replace(" ", "")
        registros = registros.filter(designacion__persona__dni__startswith=dni)
    if filtros.get("apellido"):
        registros = registros.filter(
            designacion__persona__apellido_nombre__icontains=filtros["apellido"].strip()
        )
    if filtros.get("carrera"):
        registros = registros.filter(
            designacion__carrera=filtros["carrera"]
        )
    if filtros.get("espacio_curricular"):
        registros = registros.filter(
            designacion__espacio_curricular=filtros["espacio_curricular"]
        )
    if filtros.get("desde"):
        registros = registros.filter(fecha__gte=filtros["desde"])
    if filtros.get("hasta"):
        registros = registros.filter(fecha__lte=filtros["hasta"])
    if filtros.get("justifica") in _JUSTIFICA_A_ESTADO:
        registros = registros.filter(
            estado_justificacion=_JUSTIFICA_A_ESTADO[filtros["justifica"]]
        )
    return registros


class ConsultaCombinada:
    """
    Secuencia perezosa de FilaConsulta que une licencias y ausencias.

    Sirve para el Paginator (len + slicing) sin cargar todo en memoria:
    para una página se piden a cada fuente solo las primeras `stop` filas,
    se mezclan por fecha descendente y se corta la página.

    Orden: cada fuente ya viene ordenada por la base (fecha descendente,
    apellido, id). La mezcla solo compara la fecha entre fuentes y respeta
    el orden de la base dentro de cada una; si hay empate de fecha entre
    una licencia y una ausencia, va primero la licencia. Como Python no
    vuelve a ordenar por apellido, el criterio es el mismo (el de la base)
    en todas las páginas y no se repiten ni se omiten filas entre ellas.
    """

    def __init__(self, licencias=None, ausencias=None):
        self.licencias = licencias
        self.ausencias = ausencias

    @staticmethod
    def _mezclar(licencias, ausencias):
        """Une dos listas ya ordenadas por fecha descendente, de forma estable."""
        filas = [(-f.desde.toordinal(), 0, i, f) for i, f in enumerate(licencias)]
        filas += [(-f.desde.toordinal(), 1, i, f) for i, f in enumerate(ausencias)]
        filas.sort(key=lambda t: t[:3])
        return [t[3] for t in filas]

    def count(self):
        total = 0
        if self.licencias is not None:
            total += self.licencias.count()
        if self.ausencias is not None:
            total += self.ausencias.count()
        return total

    def __len__(self):
        return self.count()

    def _primeras(self, cantidad):
        licencias = []
        ausencias = []
        if self.licencias is not None:
            licencias = [_fila_de_licencia(x) for x in self.licencias[:cantidad]]
        if self.ausencias is not None:
            ausencias = [_fila_de_ausencia(x) for x in self.ausencias[:cantidad]]
        return self._mezclar(licencias, ausencias)

    def __getitem__(self, indice):
        if isinstance(indice, slice):
            inicio, fin, paso = indice.indices(self.count())
            return self._primeras(fin)[inicio:fin:paso]
        if indice < 0:
            indice += self.count()
        return self._primeras(indice + 1)[indice]

    def __iter__(self):
        """Recorre todo (para exportar): une ambas fuentes sin repetir consultas."""
        licencias = []
        ausencias = []
        if self.licencias is not None:
            licencias = [_fila_de_licencia(x) for x in self.licencias.iterator()]
        if self.ausencias is not None:
            ausencias = [_fila_de_ausencia(x) for x in self.ausencias.iterator()]
        return iter(self._mezclar(licencias, ausencias))


def buscar_consulta(filtros=None):
    """
    Consulta única de RF-17: licencias otorgadas y ausencias/permisos simples
    con los mismos filtros (docente, carrera, materia, fechas, justificación).

    El filtro «origen» elige qué mostrar. Los filtros propios de las
    licencias (tipo, instrumento legal) dejan afuera las ausencias.
    """
    filtros = filtros or {}
    origen = filtros.get("origen") or ORIGEN_TODOS
    solo_licencias = any(filtros.get(c) for c in FILTROS_SOLO_LICENCIAS)

    licencias = None
    ausencias = None
    if origen in (ORIGEN_TODOS, ORIGEN_LICENCIAS):
        licencias = buscar_licencias(filtros)
    if origen in (ORIGEN_TODOS, ORIGEN_AUSENCIAS) and not solo_licencias:
        ausencias = buscar_ausencias(filtros)
    return ConsultaCombinada(licencias, ausencias)


# ───────────── Alertas de agotamiento (RF-18) ─────────────

UMBRAL_POR_DEFECTO = 80  # % del tope a partir del cual se avisa


def calcular_alertas(anio, umbral=UMBRAL_POR_DEFECTO):
    """
    Docentes que consumieron al menos `umbral` % del tope anual de días de
    un artículo de licencia. Solo se evalúan los artículos con tope numérico.

    La cuenta es la de `licencias.topes`, la misma que valida al cargar una
    licencia y que muestra Licencias › Topes: por código del nomenclador, en
    días hábiles o corridos según el artículo.

    RN-08: el «año» del tope es el ciclo que empieza en `anio`; el mes de
    inicio sale de los parámetros del sistema (1 = año calendario).
    """
    articulos = {a.pk: a for a in articulos_con_tope()}
    usadas = fechas_usadas(anio, articulos=list(articulos))
    nombres = dict(
        Persona.objects.filter(pk__in={dni for dni, _ in usadas})
        .values_list("pk", "apellido_nombre")
    )

    alertas = []
    for (dni, articulo_id), fechas in usadas.items():
        articulo = articulos[articulo_id]
        tope = articulo.tope_dias_anual
        usados = len(fechas)
        porcentaje = round(usados * 100 / tope)
        if porcentaje >= umbral:
            alertas.append({
                "dni": dni,
                "docente": nombres[dni],
                "articulo": articulo.articulo,
                "cod_licencia": articulo.cod_licencia,
                "tipo_licencia": articulo.tipo_licencia,
                "computo": articulo.get_tope_computo_display().lower(),
                "usados": usados,
                "tope": tope,
                "restantes": max(tope - usados, 0),
                "porcentaje": porcentaje,
                "agotado": usados >= tope,
            })
    alertas.sort(key=lambda a: (-a["porcentaje"], a["docente"], a["cod_licencia"]))
    return alertas


# ───────────── Contador de inasistencias por agente (RF-18) ─────────────

# Marcas de la diaria que cuentan para el límite anual: inasistencias (I) y
# permisos (P). Las licencias (LIC, LT) tienen su propio tope por artículo.
MARCAS_QUE_CUENTAN = ("I", "P")


def calcular_acumulado_inasistencias(anio, umbral=UMBRAL_POR_DEFECTO,
                                     solo_alertas=False, limite=None):
    """
    RF-18: por cada agente, total acumulado de inasistencias y permisos
    tomados en el ciclo lectivo `anio`, comparado con el límite anual
    reglamentario (parámetro del sistema).

    Se cuenta por AGENTE y por DÍA: un docente que faltó un día a sus tres
    materias suma una inasistencia, no tres. `estado` es:
      - "agotado":  alcanzó o superó el límite;
      - "proximo":  consumió al menos `umbral` % del límite (alerta previa);
      - "normal":   por debajo del umbral.
    Orden: primero los más cercanos al límite.
    """
    # Import local: evita el ciclo reportes.models <-> selectors en la carga.
    from .models import ParametroSistema

    if limite is None:
        limite = ParametroSistema.obtener().limite_inasistencias_anual

    registros = (
        RegistroAsistencia.objects.filter(
            fecha__range=(date(anio, 1, 1), date(anio, 12, 31)),
            marca__codigo__in=MARCAS_QUE_CUENTAN,
        )
        .values_list(
            "designacion__persona_id",
            "designacion__persona__apellido_nombre",
            "fecha",
            "marca__codigo",
            "horas_inasistidas",
        )
    )

    agentes = {}
    for dni, nombre, fecha, codigo, horas in registros:
        agente = agentes.setdefault(dni, {
            "dni": dni,
            "docente": nombre,
            "dias_inasistencia": set(),
            "dias_permiso": set(),
            "horas": 0,
        })
        clave = "dias_inasistencia" if codigo == "I" else "dias_permiso"
        agente[clave].add(fecha)
        agente["horas"] += horas or 0

    filas = []
    for agente in agentes.values():
        inasistencias = len(agente["dias_inasistencia"])
        permisos = len(agente["dias_permiso"] - agente["dias_inasistencia"])
        total = inasistencias + permisos
        porcentaje = round(total * 100 / limite) if limite else 0

        if total >= limite:
            estado = "agotado"
        elif porcentaje >= umbral:
            estado = "proximo"
        else:
            estado = "normal"

        if solo_alertas and estado == "normal":
            continue

        filas.append({
            "dni": agente["dni"],
            "docente": agente["docente"],
            "inasistencias": inasistencias,
            "permisos": permisos,
            "total": total,
            "horas": agente["horas"],
            "limite": limite,
            "restantes": max(limite - total, 0),
            "porcentaje": porcentaje,
            "estado": estado,
        })

    filas.sort(key=lambda fila: (-fila["total"], fila["docente"]))
    return filas


def estados_de_inasistencias(anio, dnis=None):
    """
    {dni: fila} solo de los agentes en alerta ("proximo" o "agotado"), para
    mostrar el aviso en la carga diaria (RF-18: alerta visual al personal
    administrativo antes de que se agote el límite).
    """
    return {
        fila["dni"]: fila
        for fila in calcular_acumulado_inasistencias(anio, solo_alertas=True)
        if dnis is None or fila["dni"] in dnis
    }


# ───────────── Alertas de vencimiento de designaciones ─────────────

DIAS_ANTICIPACION_POR_DEFECTO = 30  # ventana para avisar antes del "hasta"


def _texto_norma(designacion):
    """Texto legible de la norma de designación, ej. 'Disposición 12/2026'."""
    numero = designacion.norma_numero or ""
    if designacion.norma_anio:
        numero = f"{numero}/{designacion.norma_anio}" if numero else str(designacion.norma_anio)
    return " ".join(p for p in (designacion.norma_tipo, numero) if p) or "—"


def calcular_designaciones_por_vencer(dias=DIAS_ANTICIPACION_POR_DEFECTO,
                                      incluir_vencidas=True, hoy=None):
    """
    Designaciones activas con fecha «hasta» próxima o ya vencida.

    - Por vencer: «hasta» entre hoy y hoy + `dias` (inclusive).
    - Vencida: «hasta» anterior a hoy y la designación sigue activa
      (hay que renovarla o darla de baja).
    Quedan afuera las de plazo indeterminado y las que no tienen «hasta».
    Orden: primero las que vencen antes (las vencidas arriba de todo).
    """
    hoy = hoy or fecha_de_hoy()
    limite = hoy + timedelta(days=dias)

    designaciones = Designacion.objects.filter(
        activo=True,
        plazo_indeterminado=False,
        hasta__isnull=False,
    ).select_related("persona", "cargo", "espacio_curricular", "carrera")

    if incluir_vencidas:
        designaciones = designaciones.filter(hasta__lte=limite)
    else:
        designaciones = designaciones.filter(hasta__gte=hoy, hasta__lte=limite)

    filas = []
    for d in designaciones.order_by("hasta", "persona__apellido_nombre", "pk"):
        restantes = (d.hasta - hoy).days
        espacio = d.espacio_curricular
        filas.append({
            "pk": d.pk,
            "dni": d.persona.dni,
            "docente": d.persona.apellido_nombre,
            "cargo": str(d.cargo),
            "materia": espacio.nombre if espacio else "",
            "carrera": str(d.carrera) if d.carrera_id else "",
            "situacion": d.get_situacion_revista_display() if d.situacion_revista else "",
            "es_suplencia": d.es_suplencia,
            "norma": _texto_norma(d),
            "desde": d.desde,
            "hasta": d.hasta,
            "dias_restantes": restantes,
            "vencida": restantes < 0,
            "vence_hoy": restantes == 0,
        })
    return filas


# ───────────── Alertas de horas cátedra ─────────────

def calcular_designaciones_con_horas_sin_cuadrar():
    """
    Designaciones activas cuyo horario semanal no suma las horas cátedra
    nombradas, o que no tienen horas nombradas. La regla es la de personal
    (`Designacion.problema_de_horas`): acá solo se listan para avisar.
    """
    designaciones = (
        Designacion.objects.filter(activo=True)
        .select_related("persona", "cargo", "espacio_curricular", "carrera")
        .prefetch_related("horarios")
        .order_by("persona__apellido_nombre", "pk")
    )
    filas = []
    for d in designaciones:
        problema = d.problema_de_horas()
        if not problema:
            continue
        horario = sum(h.horas_catedra for h in d.horarios.all())
        espacio = d.espacio_curricular
        filas.append({
            "pk": d.pk,
            "dni": d.persona.dni,
            "docente": d.persona.apellido_nombre,
            "cargo": str(d.cargo),
            "materia": espacio.nombre if espacio else "",
            "carrera": str(d.carrera) if d.carrera_id else "",
            "situacion": d.get_situacion_revista_display() if d.situacion_revista else "",
            "nombradas": d.hs_catedra,
            "horario": horario,
            "diferencia": horario - (d.hs_catedra or 0),
            "problema": problema,
        })
    return filas


# ───────────── Alertas de vencimiento de licencias ─────────────

def calcular_licencias_por_vencer(dias=DIAS_ANTICIPACION_POR_DEFECTO, hoy=None):
    """
    Licencias otorgadas cuyo «hasta» cae entre hoy y hoy + `dias` (inclusive).

    Sirve para anticipar la renovación o el alta del reemplazo antes de que
    el docente vuelva o la licencia caduque. Las licencias sin «hasta»
    (abiertas) no tienen vencimiento y no se listan; las ya finalizadas
    tampoco. Orden: las que vencen antes, primero.

    Una fila por licencia del docente: si abarca varias materias (mismo
    `grupo`), van juntas, con la cantidad y los nombres en `materias`. `pk`
    es el de una de ellas y lleva al detalle, donde se prorrogan todas.
    """
    hoy = hoy or fecha_de_hoy()
    limite = hoy + timedelta(days=dias)

    licencias = (
        LicenciaOtorgada.objects.filter(hasta__gte=hoy, hasta__lte=limite)
        .select_related(
            "designacion__persona", "designacion__cargo",
            "designacion__espacio_curricular", "designacion__carrera", "articulo",
        )
        .order_by("hasta", "designacion__persona__apellido_nombre", "pk")
    )

    filas, por_pedido = [], {}
    for lic in licencias:
        designacion = lic.designacion
        materia = designacion.materia_y_carrera
        clave = lic.grupo or f"pk-{lic.pk}"
        if clave in por_pedido:
            fila = por_pedido[clave]
            fila["materias"].append(materia)
            fila["cantidad_materias"] += 1
            fila["desde"] = min(fila["desde"], lic.desde)
            continue

        restantes = (lic.hasta - hoy).days
        fila = {
            "pk": lic.pk,
            "dni": designacion.persona.dni,
            "docente": designacion.persona.apellido_nombre,
            "cargo": str(designacion.cargo),
            "articulo": lic.articulo.articulo,
            "cod_licencia": lic.articulo.cod_licencia,
            "tipo_licencia": lic.articulo.tipo_licencia,
            "instrumento": texto_instrumento(lic),
            "desde": lic.desde,
            "hasta": lic.hasta,
            "dias_restantes": restantes,
            "vence_hoy": restantes == 0,
            "materias": [materia],
            "cantidad_materias": 1,
        }
        por_pedido[clave] = fila
        filas.append(fila)
    return filas


def calcular_licencias_sin_fin(hoy=None):
    """
    Licencias otorgadas que todavía no tienen fecha de fin («hasta» vacío).

    En la asistencia diaria se marcan solo hasta hoy, hasta que se les carga
    la fecha de fin (Prorrogar). Se listan para que
    ninguna quede olvidada, sin importar el mes en que empezaron: las más
    viejas, primero. Una fila por licencia del docente (mismo `grupo`), con
    las mismas claves que calcular_licencias_por_vencer, `hasta` en None y
    `dias_abierta`: los días desde que empezó.
    """
    hoy = hoy or fecha_de_hoy()
    licencias = (
        LicenciaOtorgada.objects.filter(hasta__isnull=True)
        .select_related(
            "designacion__persona", "designacion__cargo",
            "designacion__espacio_curricular", "designacion__carrera", "articulo",
        )
        .order_by("desde", "designacion__persona__apellido_nombre", "pk")
    )

    filas, por_pedido = [], {}
    for lic in licencias:
        designacion = lic.designacion
        materia = designacion.materia_y_carrera
        clave = lic.grupo or f"pk-{lic.pk}"
        if clave in por_pedido:
            por_pedido[clave]["materias"].append(materia)
            por_pedido[clave]["cantidad_materias"] += 1
            continue
        fila = {
            "pk": lic.pk,
            "dni": designacion.persona.dni,
            "docente": designacion.persona.apellido_nombre,
            "cargo": str(designacion.cargo),
            "articulo": lic.articulo.articulo,
            "cod_licencia": lic.articulo.cod_licencia,
            "tipo_licencia": lic.articulo.tipo_licencia,
            "instrumento": texto_instrumento(lic) if lic.disp_numero else "Pendiente de numerar",
            "desde": lic.desde,
            "hasta": None,
            "sin_fin": True,
            "dias_abierta": max((hoy - lic.desde).days, 0),
            "dias_restantes": None,
            "vence_hoy": False,
            "materias": [materia],
            "cantidad_materias": 1,
        }
        por_pedido[clave] = fila
        filas.append(fila)
    return filas
