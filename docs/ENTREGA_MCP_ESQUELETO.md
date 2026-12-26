# Entrega MCP Launch Control

## Hecho

- Documentos: inventario MCE, diseño (64 líneas) y conexión/aceptación ChatGPT.
- `mcp/`: transporte Streamable HTTP mínimo, initialize/tools/list/tools/call, autenticación bearer por hash, grants operador/proyecto/operación, auditoría y cuatro lecturas.
- `PsqlStore` usa `STORE_URL` y SQL fijo con variables psql; `db/mcp_auth.sql` define hashes y grants. El DDL no se aplicó.
- Ejecutor de postulador usa `docker inspect` fijo, `shell=False`; no acepta comandos ni argumentos del usuario.
- Sincronización de diseño con launch_control: flotas, misiones, aprobaciones/Telegram, presupuestos, postulador, broker y lista de herramientas objetivo.
- Commits locales, sin push.

## Pruebas

`python3 -m unittest discover -s mcp -p 'test_*.py' -v`: 7 tests, OK. Cubren 401, permisos, herramienta inexistente, anotaciones, auditoría, parámetros rechazados antes del ejecutor y argv fijo sin shell.
`python3 -m py_compile mcp/server.py mcp/test_server.py`: OK. `git diff --check`: OK.

## Decisiones del dueño

1. Confirmar token estático individual para ChatGPT y Claude o requerir OAuth/Keycloak desde el inicio.
2. Definir los grants iniciales por operador/proyecto y quién cuenta como dueño para aprobaciones.
3. Aprobar ruta Caddy y alcance de acciones del broker/sudoers.

## No hecho

No desplegado ni probado contra Postgres/Docker reales. DDL sin aplicar; sin rate limit compartido, Caddy/systemd, broker, catálogo de escrituras ni aprobación de extremo a extremo. No se ejecutó despliegue de postulador-mx. Ninguna acción de Workday, contraseña o creación de cuenta se implementó.
