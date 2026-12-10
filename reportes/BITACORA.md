# Bitácora total (RF-20 ampliado)

Todo vive dentro de `reportes/`: no hay que tocar `settings.py` ni los módulos de los demás.
Después de copiar los archivos: `python manage.py migrate` (crea `reportes_detalle_evento`).

## Qué queda registrado y con qué acción

| Qué pasa | Acción en la bitácora | Dónde se engancha |
|---|---|---|
| Alta / cambio / baja de licencias, legajos, catálogos | `LICENCIA_*`, `LEGAJO_*`, `CATALOGO_*` (como antes) | `signals.py` |
| Alta / cambio / baja de **cualquier otro modelo** de personal, licencias y asistencias (designaciones, horarios, renglones, resoluciones…) | `REGISTRO_ALTA/EDITAR/BAJA`, con antes/después, DNI y docente | `signals.py` (se conecta solo a modelos nuevos) |
| Relaciones muchos a muchos (materia ↔ carreras, usuario ↔ grupos) | `REGISTRO_EDITAR` / `CAMBIO_ROLES` | `signals.py` |
| `update()`, `bulk_create()`, `bulk_update()` (no pasan por `save()`) | `CAMBIO_MASIVO` (detalle campo por campo hasta 50 registros) | `masivas.py` |
| Ingreso, salida, intento fallido (solo el nombre de usuario, nunca la clave) | `LOGIN`, `LOGOUT`, `LOGIN_FALLIDO` | `signals.py` |
| Cambio de contraseña (sin clave ni hash) | `CAMBIO_PASSWORD` | `signals.py` |
| Cada pantalla abierta o formulario enviado, con su querystring (claves/tokens tachados) | `PETICION` | `middleware.py` |
| Descargas de CSV / PDF / planillas / DL-01 | `EXPORTACION` | `middleware.py` |
| 403 a un usuario con sesión | `ACCESO_DENEGADO` | `middleware.py` |
| Errores 500 | `ERROR_SISTEMA` | `middleware.py` |
| Todo lo anterior: IP, navegador, método, ruta, código HTTP y origen (`web` o `manage.py <comando>`) | tabla `DetalleEvento` | `signals.py` |

Siguen igual los eventos específicos de asistencias (CREAR, EDITAR, VALIDAR, CERRAR…), usuarios y parámetros,
que registran sus propias pantallas. Para no duplicar, `User` y `Group` solo se auditan de forma genérica
cuando el cambio viene del admin de Django o del shell.

## Configuración (opcional, en settings.py)

- `BITACORA_REGISTRAR_PETICIONES = True` (por defecto). En `False` se dejan de anotar las pantallas
  abiertas (`PETICION`); descargas, accesos denegados y errores se siguen anotando.
- `BITACORA_CONFIAR_X_FORWARDED_FOR = False` (por defecto). Ponerlo en `True` solo si el sistema está detrás
  de un proxy propio; si no, cualquiera podría falsear su IP.

En la pantalla de Bitácora las pantallas consultadas están ocultas salvo que se tilde
«Incluir pantallas consultadas» o se filtre por esa acción.

## Qué NO puede ver (límites reales)

- SQL escrito a mano, la consola de MariaDB o el panel del hosting: Django no se entera.
  Para cerrar ese hueco, que el usuario de la base que usa la app no pueda modificar la bitácora:

  ```sql
  REVOKE UPDATE, DELETE ON asistencia.asistencia_evento FROM 'asistencia'@'%';
  REVOKE UPDATE, DELETE ON asistencia.reportes_detalle_evento FROM 'asistencia'@'%';
  ```
  (las migraciones deben correrse con otro usuario con más permisos).
- Visitas sin sesión (rebotes al login): no se anotan para no llenar la tabla con robots.
  Sí se anotan los intentos fallidos de ingreso.
- Los cambios hechos en migraciones de datos usan modelos históricos y no se auditan.

## Costos a tener en cuenta

- Cada cambio guardado hace 1 consulta extra (foto «antes») y se crea 1 evento + 1 detalle.
  Una importación CSV de miles de filas va a tardar más que antes.
- Con `PETICION` activa, la tabla crece con cada pantalla abierta. Para una oficina chica es manejable;
  si crece mucho, apagarla o purgar con una tarea programada fuera de la app.
