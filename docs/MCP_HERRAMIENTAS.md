# Catálogo MCP

El servidor publica estos nombres a través de `tools/list`. `RO` corresponde a `readOnlyHint`. Permisos se verifican por operador, proyecto y operación. La política núcleo se configura con `LC_MCP_APPROVAL_POLICY`; si no se define, es `none`. Las políticas del broker están en `etc/lc-ops.json` y también tienen `none` por defecto. Aprobación del cliente no sustituye aprobación durable.

| Nombre | Entradas | Solo lectura | Permiso | Aprobación predeterminada |
|---|---|:---:|---|---|
| `fleet_status` | `project` | sí | `fleet.read` | no |
| `fleet_set` | `project`, `fleet_id`, `enabled`, `desired_n` | no | `fleet.set` | `LC_MCP_APPROVAL_POLICY` (none) |
| `fleet_set_request` | igual que `fleet_set` | no | `fleet.set` | solicitud peer cuando política `peer`; por defecto none |
| `budget_status` | `project` | sí | `budget.read` | no |
| `budget_set` | `project`, `token_cap` | no | `budget.set` | `LC_MCP_APPROVAL_POLICY` (none) |
| `budget_set_request` | igual que `budget_set` | no | `budget.set` | solicitud peer cuando política `peer`; por defecto none |
| `flags` | `scope`, `kill`, `pause`, opcional `reason` | no | `flags.set` | `LC_MCP_APPROVAL_POLICY` (none) |
| `flags_request` | igual que `flags` | no | `flags.set` | solicitud peer cuando política `peer`; por defecto none |
| `missions_list` | `project`, opcional `status`, `limit` | sí | `mission.read` | no |
| `mission_status` | `project`, `mission_id` | sí | `mission.read` | no |
| `mission_create` | `project`, `title`, `prompt`, opcionales `acceptance`, `priority`, `max_minutes`, `max_attempts`, `sandbox`, `idempotency_key` | no | `mission.create` | `LC_MCP_APPROVAL_POLICY` (none); owner crea aprobación |
| `mission_create_request` | igual que `mission_create` | no | `mission.create` | peer/owner según política; none por defecto |
| `mission_cancel` | `project`, `mission_id` | no | `mission.cancel` | `LC_MCP_APPROVAL_POLICY` (none) |
| `mission_cancel_request` | igual que `mission_cancel` | no | `mission.cancel` | peer/owner según política; none por defecto |
| `mission_approve` | `project`, `mission_id` | no | `mission.review` | `LC_MCP_APPROVAL_POLICY` (none) |
| `mission_approve_request` | igual que `mission_approve` | no | `mission.review` | peer/owner según política; none por defecto |
| `mission_reject` | `project`, `mission_id`, `reason` | no | `mission.review` | `LC_MCP_APPROVAL_POLICY` (none) |
| `mission_reject_request` | igual que `mission_reject` | no | `mission.review` | peer/owner según política; none por defecto |
| `mission_retry` | `project`, `mission_id`, opcional `note` | no | `mission.retry` | `LC_MCP_APPROVAL_POLICY` (none) |
| `mission_retry_request` | igual que `mission_retry` | no | `mission.retry` | peer/owner según política; none por defecto |
| `applications_recent` | `limit` (1–100) | sí | `applications.read` | no |
| `applications_stats` | ninguno | sí | `applications.read` | no |
| `request_confirm` | `project`, `request_id` | no | `request.confirm` | consume una solicitud peer aprobada, una vez |
| `request_execute` | `project`, `approval_id` | no | `approval.execute` | aprobación owner previa obligatoria |
| `server_status` | ninguno | sí | `server.read` | no |
| `containers_status` | ninguno | sí | `service.read` | no |
| `container_logs` | `container`, `lines` (1–200) | sí | `service.logs` | no |
| `deploy_plan` | `repo`, `sha` (40 hex) | sí | `deploy.read` | no |
| `deploy_commit` | `repo`, `sha` (40 hex) | no | `deploy.request` | `etc/lc-ops.json` (`none`) |
| `deployment_verify` | ninguno | sí | `deploy.read` | no |
| `backups_list` | ninguno | sí | `deploy.read` | no |
| `rollback` | `repo`, `backup_id` | no | `deploy.rollback` | `etc/lc-ops.json` (`none`) |
| `service_restart` | `target` | no | `service.restart` | `etc/lc-ops.json` (`none`) |

## Campos cerrados del broker

`container` y `target` deben pertenecer a allowlists de config; `repo` también. No existe entrada para comandos, argv, SQL o rutas libres. `applications_recent` devuelve únicamente fecha, portal, título, empresa, ubicación, estado y detalle censurado de hasta 200 caracteres.
