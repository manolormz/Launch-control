# Inventario MCP de Mission Control Enterprise v8rc2

Revisión de solo lectura de `../mce`; no se copiaron contenidos de configuración o credenciales.

## Reutilizable con adaptación mínima

| Archivo | Símbolos | Uso previsto |
|---|---|---|
| `v8_fleet_mcp_tools.py` | `_grants`, `register_fleet_tools` | Esqueleto de registro de herramientas y chequeo por proyecto. Adaptar la fuente de grants al esquema Launch Control y eliminar dependencias de `FleetViews`/V8. |
| `v8_fleet_views.py` | `FleetViews.fleet_report`, `agent_status`, `fleet_gaps`; `load_json_file` | Solo el patrón de vista de lectura, frescura y resumen. No apuntar los lectores de snapshots de V8 a producción sin revisar origen y filtrado de datos. |
| `v8_common.py` | `Principal.can`, `require`, `visible_projects`, `redact`, `redact_obj` | Patrones útiles de principal, permisos y censura. Reescribir para no acoplarse al modelo V8. |
| `control_plane.py` | `Store.authenticate`, `Store.authorize`, `Store.audit`, `record_auth_denial`, `MceAuthMiddleware` | Diseño de hash de token, identidad, permisos y auditoría. Cambiar SQLite/Store por adapter PostgreSQL `launch_control`; no importar el plano de ejecución completo. |
| `mce_tools.py` | `_audited`, `register_tools`, `declare_oauth_tools` | Patrón de envoltura auditada y declaración de metadatos OAuth. Filtrar funciones a lectura/operaciones aprobables de Launch Control. |
| `v8_fleet_auth.py` | `load_access`, `FleetStore` | Referencia para permisos explícitos de identidad por operación. La carga de grants de V8 se reemplaza por tablas de operador/grants del producto. |
| `v8_run_fleet_mcp.py` | `build_app`, `_settings_from`, `main` | Referencia de arranque/configuración MCP y validación de configuración. El server de esta entrega usa biblioteca estándar y no depende del runtime MCP de MCE. |
| `oauth_resource.py` | `OAuthSettings`, `OAuthTokenVerifier` | Referencia para validar emisor/audiencia/recurso/scopes si se incorpora OAuth más adelante. |
| `tests/test_oauth_resource.py` | casos de verificación OAuth y aislamiento | Casos para ampliar el conjunto de pruebas después de integrar OAuth. |

## Adaptar antes de reutilizar

- `control_plane.py` contiene un plano de misiones propio, SQLite, middleware ASGI y adaptadores de ejecución. Conservar patrones de control de acceso/auditoría, pero no conectar ese plano a las operaciones de Launch Control ni reutilizar sus tablas de tareas.
- `mce_tools.py` y `v8_fleet_mcp_tools.py` contienen nombres y formas de datos de MCE/V8. Traducir explícitamente a `launch_control.fleets`, `heartbeats`, `missions`, `budgets`, `approvals` y `audit`.
- `v8_store.py`/`v8_evidence.py` mantienen almacenamiento y evidencias propias; no duplicar datos que ya están en Launch Control.
- `keycloak/render_realm.py`, `keycloak/mcp.json.template`, `keycloak/smoke_test.py`, `keycloak/realm_smoke.py` y `keycloak/chatgpt_client_smoke.py` sirven como guía y pruebas para el proveedor OAuth, no como despliegue directo. URLs, cliente, realm y claves deben pertenecer al entorno de producción y no al repositorio.
- `provision_principal.py` automatiza alta de principal para MCE; crear un flujo de emisión/revocación de credenciales para operadores Launch Control con almacenamiento solo de hashes.

## Descartar para este servidor

- Workers/adapters de ejecución MCE (`claude_worker.py`, `claude_adapter.py`, `run_service.py`) y las herramientas de tareas/liberaciones de `mce_release_tools.py`: otro producto, otro ciclo de vida y privilegios no requeridos.
- El store SQLite y su esquema (`control_plane.Store._init_db`, `v8_store.V8Store`) como fuente de verdad: duplicarían identidades, misiones y auditoría ya presentes en Postgres Launch Control.
- Fuentes/exportaciones de snapshots de V8 (`v8_export_producer.py`, `v8_sources.py`, `v8_real_report.py`, `v8_fleet_report.py`) salvo una adopción futura con límites de datos revisados.
- Ningún archivo de credenciales, realm renderizado o configuración privada de MCE. Se registran únicamente rutas, nunca valores.

## ¿Keycloak para tres operadores?

Es técnicamente viable. `oauth_resource.OAuthTokenVerifier` valida access tokens firmados y ligados al recurso, y las pruebas de `tests/test_oauth_resource.py` cubren aislamiento y metadatos. `v8_run_fleet_mcp.build_app` integra esa capa. ChatGPT admite OAuth y su documentación describe CIMD/DCR además de credenciales estáticas.

Para tres operadores, Keycloak es excesivo como primer paso: requiere mantener realm, cliente, redirecciones, claves/JWKS, refresh tokens y flujo de alta. Propuesta: tokens estáticos largos, aleatorios y distintos por persona, introducidos en la configuración de autenticación de la conexión MCP; el servidor conserva solo SHA-256, asigna identidad individual y revoca/reemite por operador. Esto satisface la modalidad de credenciales estáticas documentada para ChatGPT y mantiene autorización/auditoría por persona. Confirmar que el flujo de conexión disponible para la cuenta ChatGPT y Claude permite introducir la credencial requerida; si no, pasar a OAuth 2.1 con Keycloak. Los tokens no se incluirán en este repo ni en logs.

## Ubicaciones sensibles observadas

La revisión fue por lista de rutas y definiciones, sin abrir archivos de configuración privada. En el árbol hay archivos OAuth/realm de configuración en `keycloak/`; no se reproducen ni se copian valores. Antes de promover MCE, el dueño debe revisar si la copia contiene artefactos generados sensibles y retirarlos del circuito de publicación.
