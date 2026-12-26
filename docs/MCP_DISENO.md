# Diseño del servidor MCP remoto Launch Control

## Arquitectura

- Servicio `lc-mcp`, proceso systemd con usuario dedicado sin privilegios, `NoNewPrivileges`, filesystem de solo lectura salvo estado temporal, límites de memoria/procesos y sin grupo Docker.
- Caddy conserva TLS en 80/443 y enruta una ruta propia (por ejemplo `/lc-mcp/`) a `127.0.0.1:<puerto-local>`. El servicio implementa Streamable HTTP en `/mcp`; el proxy elimina el prefijo o conserva ruta según la configuración final. Nada de escucha pública directa.
- Python de biblioteca estándar para transporte HTTP, JSON-RPC, autenticación, validación y tests. PostgreSQL mediante adapter al `STORE_URL` ya existente, mínimo privilegio y consultas parametrizadas. No se crea otro Postgres ni otro broker general.
- Las cuatro herramientas del esqueleto son el primer corte; este documento especifica el catálogo completo objetivo. Operaciones privilegiadas pasan a acciones tipadas del broker Unix socket de misiones o un broker hermano con allowlist. El MCP no ejecuta SQL dinámico ni comandos arbitrarios.

## Identidad y acceso

Elegir credenciales estáticas individuales para la primera fase: token aleatorio de alta entropía por operador, cargado al agregar el servidor en el cliente compatible; el servidor conserva SHA-256 (y opcionalmente pepper local) y resuelve `operator_id`. Rotar/revocar un operador no afecta a los demás. Evitar bearer compartido por equipo.

ChatGPT documenta credenciales estáticas, OAuth, CIMD y DCR para conexiones MCP personalizadas. La opción estática es la más simple para tres operadores y da identidad individual si cada cual configura su propio token. CIMD/DCR no son autenticación de usuario: registran clientes. OAuth 2.1 es mejor para SSO, ciclo de vida y refresh, pero precisa authorization server, redirect URIs, metadata y soporte/configuración del cliente. Keycloak MCE es compatible como base técnica para esa evolución, aunque sobredimensionado para tres cuentas. Verificar en la cuenta ChatGPT y en Claude el modo estático exacto antes de desplegar; no degradar a token común. Transportes admitidos por ChatGPT: Streamable HTTP o SSE.

Cada solicitud, incluida `tools/call`, se autentica. El principal se deriva exclusivamente del token; nunca de un campo que envíe el modelo. Tabla conceptual: `mcp_operators(operator_id, token_hash, active)` y `mcp_grants(operator_id, project, operation, active)`. No persistir tokens. Denegación cerrada por defecto. Los permisos tienen forma operador × proyecto × operación; `*` solo para grants explícitos del dueño.

## Autorización, auditoría y aprobación

- Resolver proyecto contra una allowlist/registro válido y exigir un grant exacto para cada operación. Validar tipos, tamaños, enumeraciones y ausencia de claves adicionales.
- Cada intento de herramienta produce fila en `launch_control.audit`: actor = operador, action = nombre de herramienta + resultado, scope = proyecto/objeto, detail = parámetros saneados, request id, aprobación y error tipado. Nunca incluir Authorization, token, variables de entorno, contraseñas ni payloads sensibles. Censurar logs de aplicación y recortar/sanear salida de contenedor.
- Lecturas devuelven lo mínimo necesario. Límites iniciales por identidad: 60 llamadas/minuto y ráfaga 10; herramientas de estado de contenedor 6/minuto. Responder 429 y auditar solo identidad, ruta y resultado. Límites de cuerpo 64 KiB, timeout y concurrencia acotados.
- Para acción sensible, la herramienta `approval_request` invoca `launch_control.pedir_aprobacion(kind, summary, detail, payload, requested_by, project)` y devuelve “pendiente de aprobación” + `approval_id`. El bot existente entrega botones al dueño en Telegram. `approval_status` consulta `launch_control.approvals`; solo si status es `approved`, `approval_execute` valida que actor, proyecto, tipo y hash de parámetros coincidan con el payload aprobado y envía la acción al broker. No interpretar “approved” como permiso para cambiar parámetros. Auditar solicitud, decisión observada y ejecución. El broker rechaza expiradas/rechazadas o repetidas; `approval_id` es idempotente.
- Para operaciones que requieran aprobación, ChatGPT puede pedir confirmación adicional por herramienta. MCP `readOnlyHint: true` únicamente en lecturas; herramientas de escritura no deben anunciarla. La confirmación del cliente no sustituye aprobación Telegram.

## Ejecución sin terminal arbitraria

MCP expone acciones con parámetros validados, nunca `cmd`, `argv`, script, SQL o ruta libre. Broker por socket Unix con mensajes JSON versionados y enum de operación, proyecto y argumentos cerrados; el servicio MCP no tiene sudo ni acceso a Docker. El broker aplica su allowlist, ejecuta subprocess con argv constante/validado y `shell=False`. Alternativa si socket no es viable: sudoers con un wrapper root-owned por operación, sin argumentos libres ni comodines peligrosos. Preferir socket reutilizando el patrón de `lc-mission-broker.socket` y ampliar el broker de misiones con operaciones explícitas tras revisar su aislamiento.

## Catálogo objetivo

`RO` = `readOnlyHint: true`. `Approval` se solicita a Telegram; lectura/consulta no exige aprobación.

| Herramienta | Entradas principales | RO | Permiso | Aprobación |
|---|---|:---:|---|---|
| `server_status` | sin entrada | sí | `server.read` | no |
| `containers_status` | servicio enum | sí | `service.read` | no |
| `container_logs` | servicio enum, líneas 1–200 | sí | `service.logs` | no; censurar |
| `deploy_commit` | repo enum, SHA completo | no | `deploy.request` | sí |
| `backup_create` | componente enum | no | `backup.create` | sí |
| `rollback` | release/backup id | no | `deploy.rollback` | sí |
| `service_restart` | servicio enum allowlist | no | `service.restart` | sí |
| `deployment_verify` | release id | sí | `deploy.read` | no |
| `tests_run` | suite enum, commit/release id | no | `tests.run` | sí si consume recursos o toca entorno compartido |
| `mission_create` | proyecto, título, prompt, aceptación y límites tipados | no | `mission.create` | según riesgo/proyecto; producción siempre sí |
| `missions_list` | proyecto, status enum, límite | sí | `mission.read` | no |
| `mission_status` | proyecto, mission id | sí | `mission.read` | no |
| `mission_cancel` | proyecto, mission id | no | `mission.cancel` | sí |
| `mission_approve` | proyecto, mission id | no | `mission.review` | sí; además actor no solicitante según función existente |
| `fleet_status` | proyecto opcional restringido | sí | `fleet.read` | no |
| `budget_status` | proyecto | sí | `budget.read` | no |
| `approval_status` | approval id | sí | `approval.read` | no |
| `approval_execute` | approval id | no | permiso original | aprobación previa obligatoria |
| `applications_status` | proyecto postulador | sí | `applications.read` | no |
| `applications_queue` | filtro/limit tipado | sí | `applications.read` | no |
| `application_result` | id interno | sí | `applications.read` | no |
| `application_evidence` | id interno | sí | `applications.read` | no; datos minimizados |
| `application_process` | id interno y acción enum no externa | no | `applications.process` | sí |

No se ofrece ninguna herramienta para ejecutar postulaciones en Workday, manejar contraseñas o crear cuentas. Esas acciones quedan manuales para el dueño. Se permite solo consultar el estado de postulador-mx y la cola/resultados/evidencias; “procesar” se limita a acciones internas explícitas y aprobadas, nunca a login/captcha/envío de postulaciones.

## Estado de esta entrega

El esqueleto incorpora JSON-RPC MCP por Streamable HTTP, cuatro lecturas, `PsqlStore` contra hashes/grants y auditoría de `launch_control.audit`, además de `DockerPostuladorExecutor` con argv fijo. `MemoryStore` y ejecutores simulados se usan en tests. `db/mcp_auth.sql` define operadores y grants, pero no se ha aplicado. Rate limit compartido, TLS/Caddy, systemd y broker quedan para fase de integración y despliegue.
