# Despliegue de Launch Control MCP

## Instalación

`deploy/mcp_instalar.sh --dry-run` es el modo predeterminado. `--aplicar` instala el paquete. El instalador solo reemplaza `/opt/launch-control/mcp/` y `/opt/launch-control/bin/lc-ops-broker`; elimina primero `mcp/` para evitar módulos obsoletos, excluye `test_*.py` y `__pycache__`, y preserva los otros binarios de `bin/`. El servicio usa `WorkingDirectory=/opt/launch-control` y `python3 -m mcp.main`.

Antes de reemplazar, guarda solo `mcp/` y `bin/lc-ops-broker` que estén presentes. El modo de prueba `LC_MCP_PACKAGE_TEST=1 LC_MCP_PREFIX=<directorio-temporal>` instala únicamente el paquete en ese destino falso. El instalador también copia las unidades, crea directorios de estado y conserva el flujo existente de Caddy/SQL. No abre puertos; MCP queda en loopback.

El paquete `mcp` resuelve al código instalado porque systemd fija `WorkingDirectory=/opt/launch-control`, que tiene prioridad en la búsqueda de módulos Python.

Requisitos de aplicación: Ubuntu, systemd, Caddy 2, Python 3, `/usr/bin/psql`, `/etc/launch-control/store.env` en modo 0600 y con propietario `atalaya`. El instalador no crea un rol de base de datos. `STORE_URL` usa `lc_agent`; `db/mcp_auth.sql` y `db/mcp_oauth.sql` otorgan permisos mínimos sobre tablas `mcp_*` si el rol existe y revocan `PUBLIC`, `anon` y `authenticated`.

## Configuración del broker

`etc/lc-ops.json.example` apunta a:

```text
host_src=/opt/postulador-mx/src
deployed_file=/opt/postulador-mx/DEPLOYED
checkout=/home/atalaya/claude/postulador-mx
applications_file=/opt/postulador-mx/data/postulaciones.jsonl
container=postulador-mx-postulador-1
docker_deploy=true
```

El broker corre como root porque controla Docker. MCP solo accede al socket Unix de operaciones y no recibe acceso a Docker. La unidad broker permite escritura en el checkout porque `git fetch` actualiza referencias ahí, y permite lectura del HOME de `atalaya` para que Git acceda a credenciales configuradas. Git se ejecuta con `shell=False`, `-c safe.directory=<checkout>` y un entorno acotado: `HOME=/home/atalaya`, `GIT_TERMINAL_PROMPT=0` y `PATH` fijo de `git_env`. Se eligió esta variante en vez de `runuser`: mantiene argv controlados por el broker y permite validar con el ejecutor inyectable el directorio seguro y entorno exactos.

El broker aplica parches con argv fijos. Solo cambia archivos bajo `src/`, respalda host y contenedor, ejecuta las suites permitidas, verifica MD5 y actualiza `DEPLOYED` con SHA y operador autenticado. Los archivos creados y eliminados se reflejan en el rollback automático y manual. `applications_tail` lee como máximo 100 líneas y devuelve `at`, `portal`, `title`, `company`, `location`, `status` y `detail` truncado a 200 caracteres; `applications_stats` cuenta estados y días dentro de los últimos 14 días. Ninguna de las dos devuelve correo, teléfono o domicilio.

## Pruebas y límite

Prueba local: `python3 -m unittest discover -s mcp -p 'test_*.py'`, `node run.mjs db/schema_base.sql db/missions.sql db/mcp_auth.sql db/mcp_oauth.sql db/mcp_test.sql`, `bash tests/mcp_paquete.sh` y `deploy/mcp_instalar.sh --dry-run`. El test HTTP inicia `mcp.main` en puerto efímero, utiliza un `psql` falso y un broker Unix temporal. No prueba root, servicios, PostgreSQL, Caddy ni Docker reales.
