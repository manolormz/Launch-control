# Operaciones MCP con broker tipado

## Herramientas

Todas rechazan propiedades extra y requieren grant independiente. El broker vuelve a validar la operación y la allowlist. Solo las lecturas llevan `readOnlyHint`.

| Herramienta | Permiso | Efecto |
|---|---|---|
| `server_status` | `server.read` | Carga, memoria, uso por filesystem, uptime y estado de servicios configurados. |
| `containers_status` | `service.read` | Estado, imagen, inicio y marcador DEPLOYED de contenedores permitidos. |
| `container_logs` | `service.logs` | 1–200 líneas con censura en broker antes de retornar. |
| `deploy_plan` | `deploy.read` | fetch, SHA actual/destino, archivos, ancestro de rama y comprobación sin cambios. |
| `deploy_request` | `deploy.request` | Crea aprobación pendiente; no realiza despliegue. |
| `deploy_execute` | `deploy.execute` | Solo procesa una aprobación aprobada, vigente, no reutilizada y con payload igual. |
| `deployment_verify` | `deploy.read` | SHA desplegado y MD5 comparativo host/contenedor. |
| `backups_list` | `deploy.read` | Identificadores de respaldos. |
| `rollback_request` / `rollback_execute` | `deploy.rollback` | Solicitud y restauración aprobadas por ID de respaldo. |
| `service_restart_request` / `service_restart_execute` | `service.restart` | Solicitud y reinicio aprobado de servicio/contenedor permitido. |

## Aprobación

El adaptador `ApprovalAdapter.request(kind, summary, payload, requested_by, project)` corresponde a
`launch_control.pedir_aprobacion(p_kind, p_summary, p_detail, p_payload, p_requested_by, p_project)`;
la función devuelve `approval_id`. El adaptador de producción debe consultar `launch_control.approvals`
por ese id y mapear `status`, `requested_by`, `decided_by`, `payload` y `expires_at`. El broker tiene que
usar su propia consulta de solo lectura para volver a comprobar el registro; no debe confiar en los datos
reenviados por el proceso MCP. Actualmente el repositorio solo define la función de inserción y la tabla,
no un adaptador PostgreSQL de aprobaciones. Ejecución requiere decisión de otra identidad, no caducidad,
payload igual y consumo idempotente. El registro de aprobaciones de producción requiere consumo atómico
(claim de approval_id) compartido entre instancias; el set en memoria cubre solo proceso único.

## Privilegios y despliegue

El socket es `root:lc-mcp`, modo `0660`; el proceso MCP debe pertenecer a `lc-mcp`, sin sudo ni grupo
docker. El broker necesita Docker para inspeccionar/logs/reiniciar el contenedor. Docker equivale a
privilegio root, por lo que darle grupo `docker` al MCP sería demasiado amplio. Se propone broker root
con `NoNewPrivileges`, filesystem estricto y `ReadWritePaths` acotados; es privilegiado para operar en
`/opt/postulador-mx` y el socket Docker, y no recibe comandos. Ajustar la unidad en host para exponer el
socket Docker y limitar rutas reales. Una alternativa es una identidad dedicada con ACL Docker, que sigue
siendo equivalente a root. No se debe instalar la unidad hasta cerrar la validación del broker descrita abajo.

La unidad incluida restringe capacidades de Linux, pero acceso Docker y escrituras de reemplazo deben
probarse con la configuración del host antes de instalar. Para producción, `container_src` no debe ser un
directorio simulado: se requiere adaptador de staging explícito con `docker cp` a ruta temporal, ejecución
de `node --test` de suites allowlisted e importación, y reemplazo de archivos uno por uno. Se debe conservar
configuración de producción fuera del árbol versionado. Este scaffold no contiene una ejecución real de
Docker ni conexión PostgreSQL de aprobación.

El despliegue objetivo requerido es: respaldar host y contenedor con SHA/fecha; staging desde commit;
pruebas en contenedor temporal; sustitución atómica; verificación de hashes, `node --check`, importación;
actualizar DEPLOYED y release; rollback automático al respaldo si falla tras empezar la sustitución. Los
tests locales usan directorios temporales como host/contenedor; no ejercitan ni alteran producción.
