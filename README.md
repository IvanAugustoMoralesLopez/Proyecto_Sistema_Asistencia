# Sistema de Gestión de Asistencia y Licencias Docentes

Trabajo Intercátedra · IESETyFP · Tecnicatura Superior en Desarrollo de Software (3° año) · Grupo 3.

Sistema web hecho con Django que controla la asistencia, las licencias y la situación de revista del personal docente de un instituto, e imprime los informes mensuales de licencias (planillas IL-01 e IL-02).

Pantallas principales:

1. Personal, legajos y designaciones.
2. Asistencia diaria y calendario escolar.
3. Licencias, planilla mensual IL-01 / IL-02 y disposiciones.
4. Consultas, alertas y bitácora de auditoría.

## Requisitos

- Python 3.14.4 o superior (según `requirements.txt`).
- MariaDB o MySQL (se probó con MariaDB 13.0.2).
- Git.
- En Windows, `mysqlclient` puede necesitar herramientas de compilación si no hay una versión ya compilada para tu Python.

## Instalación

### 1. Clonar el repositorio

```
git clone https://github.com/IvanAugustoMoralesLopez/Proyecto_Sistema_Asistencia.git
cd Proyecto_Sistema_Asistencia
```

### 2. Crear el entorno virtual e instalar las dependencias

En Windows (PowerShell):

```
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

En Linux o macOS:

```
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 3. Crear la base de datos

Si el servicio de MariaDB está apagado, iniciarlo (en Windows: `net start MariaDB`). Después, desde la consola de MariaDB o MySQL con un usuario administrador:

```sql
CREATE DATABASE asistencia CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'asistencia'@'localhost' IDENTIFIED BY 'elegí_una_clave';
GRANT ALL PRIVILEGES ON asistencia.* TO 'asistencia'@'localhost';
GRANT ALL PRIVILEGES ON test_asistencia.* TO 'asistencia'@'localhost';
FLUSH PRIVILEGES;
SHOW VARIABLES LIKE 'port';
```

El segundo `GRANT` es para las pruebas automáticas: `python manage.py test` crea y borra su propia base, `test_asistencia`, y sin ese permiso falla con «Access denied».

El último comando muestra el puerto que usa tu servidor. Este proyecto está pensado para el puerto **3307**, que se elige al instalar MariaDB (el puerto por defecto del instalador es 3306). Lo necesitás en el paso siguiente.

> El archivo `crear mariadb 13.0.2(...).sql` del repositorio hace lo mismo, pero concede permisos sobre todas las bases (`*.*`) y trae una clave de ejemplo. Usá la versión de arriba y cambiá la clave.

### 4. Configurar el archivo `.env`

Copiá `example.env` como `.env` en la raíz del proyecto y completá los valores:

```
DB_NAME=asistencia
DB_USER=asistencia
DB_PASSWORD=la_clave_que_elegiste
DB_HOST=127.0.0.1
DB_PORT=3307

# Opcionales
DJANGO_DEBUG=1
DJANGO_SECRET_KEY=
DJANGO_ALLOWED_HOSTS=
DJANGO_CSRF_TRUSTED_ORIGINS=
DJANGO_HTTPS=
```

`DJANGO_DEBUG=1` es para desarrollo. Para la puesta en marcha poné `DJANGO_DEBUG=0`, una `DJANGO_SECRET_KEY` propia y el nombre del servidor en `DJANGO_ALLOWED_HOSTS`.

El puerto es **3307**, el mismo que `settings.py` usa por defecto. Si tu MariaDB quedó en otro puerto (por ejemplo 3306), poné el que mostró `SHOW VARIABLES LIKE 'port'`.

**El archivo `.env` está en `.gitignore`: nunca lo subas ni lo compartas.**

### 5. Crear las tablas y los roles

```
python manage.py migrate
python manage.py sincronizar_roles
python manage.py cargar_nomenclador
```

`migrate` crea las tablas, las marcas de asistencia y los tres roles. Las marcas siguen el Documento de Requerimientos v2.0: **P = Permiso, I = Inasistencia, LIC = Licencia médica o especial, LT = Largo tratamiento, PR = Presente**. Si tu base ya tenía registros con el significado anterior (P = Presente, PR = Presente retirado), la migración `asistencias 0011` los convierte solos: los P pasan a PR y los PR pasan a I con una nota en las observaciones. También crea el catálogo de tipos de instrumento legal (Resolución y Disposición). `sincronizar_roles` deja los permisos de cada rol como están definidos en `reportes/roles.py` (pisa los cambios hechos a mano en esos grupos).

`cargar_nomenclador` carga los 148 artículos del Nomenclador de Licencias oficial (`licencias/data/nomenclador.csv`): sin este paso, el selector de artículos de la planilla mensual queda vacío o con artículos de prueba. Se puede correr las veces que haga falta (crea los códigos nuevos y actualiza los que cambiaron); con `--dry-run` muestra qué haría sin guardar nada. Los topes que se cambiaron a mano en **Topes de licencia** no se tocan; `--restablecer-topes` los vuelve al valor oficial. Si la base tiene licencias cargadas con los artículos de prueba (T-14, T-15, T-20, T-22, T-25), `--reemplazar-inventados` muestra cómo pasarían a los del nomenclador y `--reemplazar-inventados --confirmar` lo aplica.

**Después de actualizar el proyecto** (`git pull` o un comprimido nuevo), volvé a correr `python manage.py migrate`. Si no, las pantallas fallan con errores como «Unknown column … creado_por_id» porque la base quedó con las tablas viejas. `python manage.py showmigrations` muestra con `[ ]` las migraciones que faltan aplicar.

### 6. Cargar datos de prueba (opcional)

El archivo `datos_prueba.sql` carga 90 días de uso simulado del sistema, del 28/08/2026 al 25/11/2026: 60 docentes con el legajo completo, 92 designaciones con horario, unas 2.000 asistencias, licencias, formularios en papel, pendientes, la planilla mensual con sus disposiciones, cierres de jornadas y de meses, la bitácora y 9 usuarios. Todo es ficticio (DNI 99000001 a 99000060). Trae también los 148 artículos del nomenclador oficial: si ya corriste `cargar_nomenclador`, se usan los que hay.

Antes tenés que haber corrido `migrate` (paso 5) sobre una base sin datos propios. Ejecutalo completo como script SQL sobre la base `asistencia` (por ejemplo "Archivo → Ejecutar archivo SQL" en HeidiSQL o "Execute SQL Script" en DBeaver, no una sentencia suelta). Va en una sola transacción: si la base ya tiene datos que chocan con los de prueba, se detiene sin guardar nada. Para volver a cargarlo, borrá las tablas de la base y corré `migrate` de nuevo.

Las fechas están pensadas para el 25/11/2026: ese día la planilla tiene cargado solo el turno mañana y hay pendientes con aviso y uno vencido. Si lo cargás otro día, los pendientes del final aparecen vencidos.

#### Planilla de personal de ejemplo (para probar la importación CSV)

La carpeta `demo/` trae una planilla de personal ficticia para probar la importación por CSV (RF-06): 70 docentes y 310 designaciones con horario, en 7 carreras. Los nombres y DNI son inventados y no chocan con los de `datos_prueba.sql`.

1. Si vas a usar `datos_prueba.sql`, cargalo primero (necesita una base sin datos).
2. Ejecutá `demo/catalogos_planilla.sql` como script sobre la base: crea las carreras y materias que usa la planilla. Usa `INSERT IGNORE`, así que no duplica las que ya existen.
3. En **Personal → Importar CSV**, elegí `demo/planilla_personal_ficticia.csv` y tocá *Validar archivo*: muestra las filas válidas y las rechazadas sin guardar nada. Recién *Confirmar e importar* guarda.

### 7. Uso mensual (cuadros IL-01 / IL-02)

1. Todos los días se carga la asistencia en **Cargar asistencia** (planilla rápida): una fila por docente con su marca (PR, P, I, LIC o LT), que se reparte entre sus materias del día. Una falta sin papel o una licencia avisada sin cargar queda en **Pendientes**: el día hábil siguiente aparece el aviso y al segundo día hábil vence; mientras haya pendientes vencidos sin responder no se puede cerrar la jornada ni el mes.
2. Cuando llega el formulario en papel, en **Recepción de formularios** se registra y la inasistencia pasa a LIC, LT o P. Si es una licencia que todavía no está cargada, al guardar se abre **Nueva licencia** con el docente, el día y el N° de formulario ya completos; al guardarla se vuelve a Recepción.
3. Las licencias se cargan en **Nueva licencia**, una vez por docente: el sistema detecta sus materias y marca solo los días en la asistencia. Una licencia sin fecha de fin se marca hasta hoy. Si se carga sin el N° de formulario, sus días esperan el papel en **Recepción de formularios** (marcados como «Licencia cargada»); el papel es uno por pedido y al recibirlo se registra en todos los días y materias de la licencia. Si se carga con el número, sus días ya quedan justificados. Desde el detalle de la licencia se puede **prorrogar** o **cortar antes** (el docente volvió a trabajar).
4. A fin de mes, en **Planilla mensual IL-01 / IL-02**, *Procesar el mes* arma un renglón por docente, período y materia, con las horas afectadas. Arriba, un recuadro rojo lista las faltas que todavía esperan el formulario, con botones para recibirlo o cargar la licencia. La planilla se exporta con *Exportar CSV* y se imprime o guarda en PDF con *Imprimir / PDF*.
5. Se elige el artículo de cada renglón (solo los de su situación de revista) y se guarda: el renglón pasa a IL-01 o IL-02.
6. En **Disposiciones del mes a emitir** se revisa la vista previa y se emite (RF-16): cada docente y período recibe un número correlativo, en orden alfabético. La pantalla explica qué se numera y qué no, y antes de confirmar muestra un resumen. Hasta ese momento, las licencias figuran como «Pendiente de numerar». Las licencias sin fecha de fin aparecen en un cuadro propio de la planilla y en **Alertas**.
7. Con el número asignado se imprime el **Formulario DL-01** de cada disposición, desde *Disposiciones del mes* o desde el detalle de la licencia. El firmado se sube en PDF con el botón **Formulario DL-01** de *Licencias otorgadas*.

Los registros se validan en **Historial** (uno por uno o varios a la vez) y cada jornada se cierra desde **Asistencia diaria** (*Cerrar jornada*). El mes se cierra en **Cierres** (*Cerrar un mes*): no se puede con registros sin validar ni con pendientes vencidos, y un mes cerrado ya no admite cambios. Para corregirlo se usa *Reabrir*, con un motivo que queda registrado.

En **Topes de licencia** se ve cuántos días usó y le quedan a cada docente en cada artículo, y se cambia el tope de los artículos. Cuentan las licencias y también lo imputado en la planilla mensual, en días hábiles o corridos según el artículo. El mes en que empieza el ciclo se elige en **Parámetros**.

Para mirar el mes completo, en **Asistencia diaria** está la pestaña **Mes**: una fila por docente y una columna por día, como la hoja «ASISTENCIA» del Excel. Se puede filtrar por carrera, exportar a CSV e imprimir. Un «·» marca un día con clase que todavía no se cargó.

El detalle de qué cambió para cumplir cada requerimiento está en `CAMBIOS_REQUERIMIENTOS_v2.md`.

### 8. Levantar el servidor
```
python manage.py runserver
```

Abrí http://127.0.0.1:8000/ e ingresá con alguno de los usuarios de prueba. Si no cargaste los datos de prueba, creá un administrador con `python manage.py createsuperuser`.

### 9. Puesta en marcha con Tailscale (uso real)

Para que el sistema se use de verdad sin publicarlo en internet, corre en una compu del instituto y las operadoras entran por una red privada de [Tailscale](https://tailscale.com). Fuera de esa red, el sistema no es visible.

1. **Tailscale:** instalarlo en la compu-servidor y en los dispositivos de las operadoras, con cuentas de la misma red. Con `tailscale status` se ve el nombre de la compu.
2. **`.env` de la compu-servidor:**
   ```
   DJANGO_DEBUG=0
   DJANGO_SECRET_KEY='una clave propia'
   DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,nombre-pc.tailXXXX.ts.net
   DJANGO_CSRF_TRUSTED_ORIGINS=https://nombre-pc.tailXXXX.ts.net
   DJANGO_HTTPS=1
   ```
   La clave se genera con `python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"`. En `DJANGO_CSRF_TRUSTED_ORIGINS`, la dirección va con `https://` y **sin barra al final**.
3. **Archivos estáticos:** `python manage.py collectstatic --noinput` (los sirve WhiteNoise).
4. **Servidor:** `python -m waitress --listen=127.0.0.1:8000 config.wsgi:application`. Se usa `python -m` porque el Control de aplicaciones de Windows puede bloquear `waitress-serve.exe`.
5. **HTTPS:** `tailscale serve --bg 8000`. La primera vez pide habilitar los certificados HTTPS en el panel de Tailscale. Se entra por `https://nombre-pc.tailXXXX.ts.net`.

Waitress escucha solo en `127.0.0.1`: la única entrada es la dirección `https://` de Tailscale.

`python manage.py check --deploy` deja dos advertencias **a propósito**:

- **W008 (`SECURE_SSL_REDIRECT`):** el HTTPS lo pone Tailscale. Activarlo en Django provocaría redirecciones infinitas.
- **W004 (HSTS):** no aporta, porque la única entrada ya es `https`, y mal configurado puede dejar el sitio inaccesible.

Para desarrollo, volver a `DJANGO_DEBUG=1` y `DJANGO_HTTPS=0` y usar `runserver`.

## Tareas programadas y otros comandos

| Comando | Para qué sirve | Cuándo |
|---|---|---|
| `python manage.py cerrar_designaciones_vencidas` | Da de baja las designaciones cuya fecha *Hasta* ya pasó y registra el cese en el historial. | Una vez por día (Programador de tareas de Windows o `cron`). No corre solo. |
| `python manage.py purgar_sesiones` | Borra las sesiones de edición inactivas con más de 30 días (`--dias N` para cambiar el plazo). | De vez en cuando, para no acumular datos. |
| `python manage.py emitir_disposiciones <año> <mes>` | Emite las disposiciones del mes, igual que el botón de la planilla mensual. El mes tiene que estar procesado. | Opcional: lo normal es emitir desde la pantalla. |

Los PDF que se suben (formularios DL-01 firmados y resoluciones) se guardan en la carpeta `media/`, que no se sube a git: incluila en las copias de seguridad junto con la base.

## Usuarios de prueba

Contraseña de todos: `Prueba2026!`. **Cambiala antes de usar el sistema con datos reales.**

| Rol | Usuarios | Qué puede hacer |
|---|---|---|
| Bedelía | `bedelia1` a `bedelia3` | Todos los permisos: asistencia (cargar, corregir, validar, cerrar jornada y mes), formularios en papel, licencias, calendario escolar, legajos y designaciones, consultas, alertas, bitácora, parámetros, usuarios y catálogos. |
| Secretaría | `secretaria1` a `secretaria3` | Todos los permisos: asistencia (cargar, corregir, validar, cerrar jornada y mes), formularios en papel, licencias, calendario escolar, legajos y designaciones, consultas, alertas, bitácora, parámetros, usuarios y catálogos. |
| Subsecretaría | `subsecretaria1` a `subsecretaria3` | Todos los permisos: asistencia (cargar, corregir, validar, cerrar jornada y mes), formularios en papel, licencias, calendario escolar, legajos y designaciones, consultas, alertas, bitácora, parámetros, usuarios y catálogos. |

Los tres roles tienen los mismos permisos (los de Subsecretaría). Se definen en `reportes/roles.py`; si se cambian, hay que volver a correr `python manage.py sincronizar_roles`.

## Tests

```
python manage.py test
```

Corren sobre MariaDB, en una base aparte (`test_asistencia`) que se crea y se borra sola: tus datos no se tocan, pero el usuario de la base necesita el permiso del paso 3. Para probar una sola app: `python manage.py test asistencias` (o `personal`, `licencias`, `reportes`).

Tienen que pasar todos antes de integrar cambios a `main`.

## Estructura

```
config/       configuración de Django (settings, urls)
personal/     legajos, designaciones, catálogos, importación CSV
asistencias/  asistencia diaria, planilla rápida, pendientes, recepción de formularios, cierres, calendario escolar
licencias/    licencias otorgadas, nueva licencia, topes, planilla mensual IL-01/IL-02, disposiciones, DL-01
reportes/     consultas, alertas, bitácora, usuarios, parámetros, roles
templates/    base.html, ingreso y páginas compartidas (403, 404, 500)
static/       estilos propios (static/css) e imágenes (static/img)
demo/         planilla de personal ficticia (CSV) y sus catálogos (SQL)
media/        PDF subidos (DL-01 firmados y resoluciones); se crea sola y no se sube a git
```

## Equipo

| Integrante | Rol |
|---|---|
| Iván Morales López | Desarrollo back (módulo Asistencias) |
| Lucas Gabriel Montenegro | Líder de gestión y desarrollo back (módulo Personal) |
| Enzo Sebastián Cañete | Desarrollo back y consultor (módulo Licencias) |
| Lucas Nahuel Juárez Irigoyen | Desarrollo back y sub encargado de base de datos (módulo Reportes) |
| Benjamín Ariel Loto Rivarola | Desarrollo front y documentación |
| Abril Antonella Carmona | Desarrollo front y manual de usuario |
