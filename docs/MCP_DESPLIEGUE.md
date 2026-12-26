# Despliegue del paquete MCP

## Requisitos y límites

Ubuntu con systemd, Python 3, `psql`, Caddy 2 activo y `/etc/launch-control/store.env` legible por root, modo `0600`, dueño `atalaya`. El archivo debe definir `STORE_URL`; `LC_ADMIN_DB_URL` puede definir una URL administrativa separada para migrar. La cuenta que ejecuta psql necesita `CREATE` en el esquema `launch_control` y permisos para las tablas; el script aplica los dos SQL con `ON_ERROR_STOP` y una transacción. Si el rol no tiene esos permisos, la ejecución termina antes de tocar el host: aplique `db/mcp_auth.sql` y `db/mcp_oauth.sql` por la vía de migración aprobada y vuelva con `--sin-sql`.

El instalador espera el Caddyfile actual con `default_sni` y `reverse_proxy 127.0.0.1:8080` en el sitio HTTPS existente. No abre puertos. El listener MCP queda en loopback 8765. `lc-mcp` no pertenece a `sudo` ni a `docker`; usa el grupo `lc-ops` únicamente para conectar al socket Unix.

## Instalar

Desde el checkout del host:

```sh
./deploy/mcp_instalar.sh                 # dry-run predeterminado
sudo ./deploy/mcp_instalar.sh --aplicar  # instala, no arranca
sudo ./deploy/mcp_instalar.sh --aplicar --arrancar
```

La instalación crea un respaldo `/var/backups/launch-control/<UTC>-mcp/` antes de cambiar Caddy o destinos existentes. `lc-mcp.env` se instala con modo `0600`, dueño `lc-mcp`; contiene `STORE_URL`, `LC_MCP_PUBLIC_URL`, loopback port, socket y clave aleatoria. Sus valores no se imprimen. Si `lc-ops.json` ya existe, se conserva. El ejemplo del repo contiene rutas simuladas y debe ser revisado y ajustado por el administrador para rutas reales antes de habilitar operaciones del broker.

La validación de Caddy se ejecuta en una copia temporal antes de instalar. Si la validación falla no se reemplaza el archivo. Si `systemctl reload caddy` falla, el script restaura el respaldo y vuelve a intentar recargar.

## Verificar

```sh
sudo ./deploy/mcp_verificar.sh
```

El verificador solo consulta estado HTTP, systemd y permisos. Requiere que ambas unidades estén activas, incluido `lc-ops-broker.socket`; `/healthz`, ambos well-known OAuth, `401 + WWW-Authenticate` sin token y la raíz code-server deben responder. Imprime el puntaje de `systemd-analyze security lc-mcp.service` y falla si `lc-mcp` aparece en `docker` o `sudo`.

**Estado actual de integración:** `mcp/server.py` no implementa `/healthz` y su metadata OAuth actual está en `/lc-mcp/.well-known/...`, no en los dos well-known estándar que verifica este paquete. `mcp/main.py` actualmente no inicializa OAuth. El almacén OAuth del código es en memoria. Esas interfaces requieren integración en los archivos MCP antes de que los checks OAuth/health y DCR sean satisfactorios. La prueba de paquete en este repo valida sintaxis y transformación Caddy; no simula un daemon instalado.

## Reversa

Para restaurar literalmente el Caddyfile y los destinos que existían antes de instalar:

```sh
sudo ./deploy/mcp_reversa.sh --respaldo /var/backups/launch-control/<UTC>-mcp
```

Sin `--respaldo`, elimina el bloque MCP marcado y conserva el sitio. La reversa detiene y deshabilita `lc-mcp` y el socket; valida y recarga Caddy. Conserva usuario y tablas. Solo si se solicita explícitamente, `--borrar-datos` elimina las cinco tablas OAuth/operadores/grants en una transacción. No borra el usuario ni los archivos de configuración.

## Operación diaria

Cargue `STORE_URL` desde el archivo protegido y ejecute `scripts/lc-mcp-operador` con sudo o un rol DB autorizado:

```sh
set -a; . /etc/launch-control/store.env; set +a
scripts/lc-mcp-operador alta ana operador
scripts/lc-mcp-operador permiso ana postulador-mx service.read
scripts/lc-mcp-operador permiso ana postulador-mx deploy.read
scripts/lc-mcp-operador rotar ana
scripts/lc-mcp-operador baja ana
scripts/lc-mcp-operador listar
```

`alta` y `rotar` imprimen un token aleatorio de 256 bits una sola vez; entréguelo por un canal seguro y no lo copie a logs. Se persiste únicamente SHA-256. `baja` y `rotar` revocan access/refresh tokens OAuth y eliminan authorization codes de ese operador. `permiso` agrega o desactiva un grant exacto; `*` solo funciona como scope explícito. El tipo de alta (`owner`, `operador`, `consulta`) es una etiqueta operativa y no crea grants: asigne cada permiso expresamente.

El broker se ejecuta como root porque necesita Docker y escritura de despliegue. El grupo Docker da esencialmente control root: un proceso con acceso a `/run/docker.sock` puede montar el host y cambiar archivos. Por eso solo `lc-ops-broker@.service` accede a ese socket y `lc-mcp` solo puede enviar mensajes de protocolo al socket lc-ops. La unidad broker limita escrituras con `ReadWritePaths` a `/opt/postulador-mx`, `/var/lib/lc-ops-backups`, `/var/lib/lc-ops-stage`, `/var/lib/lc-ops` y el socket Docker; `ProtectSystem=strict`, `ProtectHome=read-only`, `NoNewPrivileges`, runtime máximo y filtros de syscall reducen el resto de superficie. Estas barreras no hacen que Docker sea un privilegio bajo: mantenga el ejecutable, config y unidad root-owned, revise allowlists, y no permita `argv`, comandos, SQL o rutas libres.
