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
probarse con la configuración del host antes de instalar. El despliegue de `postulador-mx` trabaja sobre
una copia de `/opt/postulador-mx/src`, aplica únicamente `git diff <DEPLOYED> <sha> -- src`, y aborta
si `git apply --check` falla. Nunca copia el árbol del repositorio. La configuración fija el contenedor
`postulador-mx-postulador-1`, las dos suites permitidas y la rama `origin/main`.

El flujo respaldará `/opt/postulador-mx/src` y `/app/src`, montará el staging en `/tmp/lc-deploy-<id>`,
ejecutará `node --test`, importación y `node --check` antes de cambiar producción, y transferirá solo
archivos modificados. Los fallos durante la sustitución activan restauración desde ambos respaldos y
verificación MD5. Las salidas externas se limitan y censuran. La prueba local con Git y `docker` falso
valida la traducción a directorios temporales; no acredita el daemon ni el contenedor de producción.
