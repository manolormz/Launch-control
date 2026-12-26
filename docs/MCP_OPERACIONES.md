# Operaciones MCP y broker tipado

El catálogo final y sus permisos están en `docs/MCP_HERRAMIENTAS.md`. Las lecturas de servidor, servicios, contenedores, logs, despliegues y postulaciones tienen `readOnlyHint: true`. Los nombres de `tools/list` se unen sin duplicados desde `mcp/server.py` y `mcp/ops.py`.

Las herramientas privilegiadas cruzan el socket Unix `/run/lc-ops-broker.sock`. El protocolo acepta únicamente una operación enumerada y argumentos estructurados. Broker valida repositorios, contenedores, servicios, SHA, operador y respaldo contra allowlists/config. No acepta comandos, SQL ni rutas libres; ejecuta argv constantes con `shell=False`.

## Deploy de postulador-mx

`deploy_plan` realiza fetch, verifica que el SHA sea ancestro de `origin/main`, calcula archivos y comprueba el diff. `deploy_commit` toma respaldo del host y contenedor, prepara staging con el diff limitado a `src/`, ejecuta suites de config, importa `src/run.js`, revisa `node --check`, copia archivos modificados/deleted individualmente y compara MD5 host/contenedor. Actualiza `DEPLOYED` con el operador derivado del token. Los archivos nuevos y eliminados se restauran en rollback automático y manual.

El broker llama Git con `-c safe.directory=<checkout>`, `HOME=/home/atalaya`, `GIT_TERMINAL_PROMPT=0`, `PATH` de config y `shell=False`. La unidad permite escribir en el checkout para fetch y usa `ProtectHome=read-only` para que Git pueda leer las credenciales de atalaya; `ReadWritePaths` habilita el clon indicado.

## Postulaciones

`applications_recent(limit)` lee las últimas 1–100 líneas de `applications_file`, devuelve únicamente `at`, `portal`, `title`, `company`, `location`, `status`, `detail`, censura contacto/domicilio y corta `detail` a 200 caracteres. `applications_stats()` cuenta por `status` y día durante los últimos 14 días. Ninguna herramienta procesa o envía postulaciones.

## Aprobación y auditoría

La configuración de ejemplo establece `approval.deploy`, `approval.rollback` y `approval.restart` en `none`; la app MCP usa `LC_MCP_APPROVAL_POLICY` y asume `none` si no existe. Cada escritura exitosa bajo modo `none` genera fila en `launch_control.audit`; las herramientas de operaciones insertan además alerta en `launch_control.alerts`. Broker `peer`/`owner` se cierra con rechazo si no hay aprobación durable. No debe habilitarse hasta cablear ese adaptador.
