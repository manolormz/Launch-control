# Entrega MCP final

## Hecho

- Integré el almacén OAuth Postgres desde `mcp/oauth_pg.py` con `PostgresStore` y `OAuthServer` en `mcp/main.py`; añadí cookie CSRF firmada y endpoints well-known compatibles con Caddy.
- Unifiqué el catálogo núcleo y broker en 33 herramientas únicas. Operaciones de escritura usan el operador derivado del token; despliegues validan operador y lo escriben en `DEPLOYED`.
- Añadí `applications_tail` y `applications_stats`: JSONL fijo, límite de 100, campos permitidos, detalle de 200 caracteres, censura de email/teléfono/domicilio y conteos de 14 días.
- Git usa `safe.directory`, `HOME`, `PATH` y `GIT_TERMINAL_PROMPT=0` configurados; documenté el acceso al clon y permití la ruta de escritura en systemd.
- Rollback automático/manual restaura archivos eliminados y elimina archivos creados. Se probaron éxito, fallo posterior a sustitución y colisión de backups en el mismo segundo.
- El instalador solo instala `mcp/` y `bin/lc-ops-broker`, limpia módulos anteriores y preserva binarios ajenos. El fixture con `LC_MCP_PREFIX` verifica estas condiciones.
- SQL otorga permisos mínimos a `lc_agent` si existe y revoca `PUBLIC`, `anon` y `authenticated`. Actualicé `MCP_AUTENTICACION`, `MCP_OPERACIONES`, `MCP_CONEXION_CHATGPT`, `MCP_DESPLIEGUE` y la tabla completa `MCP_HERRAMIENTAS`.
- Commit: `b7f85ce` (`Complete Launch Control MCP integration`), rama `mcp-final`, sin push.

## Líneas de integración

- `mcp/main.py`: `PostgresStore(STORE_URL)`, `PostgresOAuthStore(STORE_URL)`, `MCPApplication(..., broker=UnixBrokerClient(LC_OPS_SOCKET))` y `serve(..., oauth=OAuthServer(...))`.
- `mcp/server.py`: ensambla el catálogo único mediante `register_tools`; OAuth `/authorize` entrega y verifica la cookie CSRF.
- `mcp/ops.py`: pasa `operator` autenticado en `deploy_commit`, `rollback` y `service_restart`, y reutiliza el broker inyectado por `main.py`.
- `etc/lc-ops.json.example` y `systemd/lc-ops-broker@.service`: rutas de postulador-mx, HOME/PATH de Git y `ReadWritePaths` del checkout.

## Salida real de pruebas

`python3 -m unittest discover -s mcp -p 'test_*.py'`

```text
............WARNING:root:operation=deploy_execute outcome=error type=CalledProcessError
......................
Ran 34 tests in 10.922s
OK
```

`node run.mjs db/schema_base.sql db/missions.sql db/mcp_auth.sql db/mcp_oauth.sql db/mcp_test.sql`

```text
OK db/schema_base.sql
OK db/missions.sql
OK db/mcp_auth.sql
OK db/mcp_oauth.sql
OK db/mcp_test.sql
```

`bash tests/mcp_paquete.sh`

```text
{"level":"info","ts":1798257901.7597945,"msg":"using config from file","file":"/tmp/tmp.IBc0FrPyZt/one"}
{"level":"info","ts":1798257901.7606177,"msg":"adapted config to JSON","adapter":"caddyfile"}
{"level":"warn","ts":1798257901.760627,"msg":"Caddyfile input is not formatted; run 'caddy fmt --overwrite' to fix inconsistencies","adapter":"caddyfile","file":"/tmp/tmp.IBc0FrPyZt/one","line":2}
{"level":"info","ts":1798257901.760963,"logger":"http.auto_https","msg":"enabling automatic HTTP->HTTPS redirects","server_name":"srv0"}
{"level":"info","ts":1798257901.7611887,"logger":"tls.cache.maintenance","msg":"started background certificate maintenance","cache":"0x187f46f3cd00"}
{"level":"info","ts":1798257901.7612677,"logger":"tls.cache.maintenance","msg":"stopped background certificate maintenance","cache":"0x187f46f3cd00"}
{"level":"info","ts":1798257901.7612824,"logger":"http","msg":"servers shutting down with eternal grace period"}
Valid configuration
{"level":"warn","ts":1798257901.8003793,"logger":"caddyfile","msg":"Caddyfile input is not formatted; run 'caddy fmt --overwrite' to fix inconsistencies","file":"/tmp/tmp.IBc0FrPyZt/one","line":2}
mcp_paquete: OK
```

`deploy/mcp_instalar.sh --dry-run`

```text
Dry run exacto (sin cambios):
1. prerequisitos: id -u=0, /usr/bin/python3, /usr/bin/psql, /usr/bin/systemctl, /usr/bin/caddy, /etc/launch-control/store.env, /etc/caddy/Caddyfile
2. SQL atómico: psql <LC_ADMIN_DB_URL|STORE_URL> -X -q -v ON_ERROR_STOP=1 -1 -f db/mcp_auth.sql -f db/mcp_oauth.sql
3. respaldo: /var/backups/launch-control/<UTC>-mcp/{Caddyfile,mcp,bin-lc-ops-broker,lc-mcp.env,lc-ops.json,unidades existentes}
4. groupadd --system lc-ops; useradd --system --shell /usr/sbin/nologin --user-group lc-mcp; usermod -g lc-mcp -G lc-ops lc-mcp
5. crear lc-mcp.env modo 0600, dueño lc-mcp (STORE_URL, LC_MCP_PUBLIC_URL, LC_MCP_LISTEN, LC_MCP_PORT, LC_OPS_SOCKET, clave aleatoria; valores secretos ocultos)
6. instalar código en /opt/launch-control, ejemplo etc/lc-ops.json.example si falta, tres unidades en /etc/systemd/system
7. renderizar Caddyfile a temporal; caddy validate --adapter caddyfile; instalar; systemctl reload caddy; ante fallo restaurar respaldo y recargar
```

## NO probado

- PostgreSQL real, deploy Caddy/systemd como root, daemon Docker, contenedor de producción, repo privado y credenciales reales de GitHub.
- `mcp_paquete.sh` validó Caddy contra un fixture temporal; el test HTTP usó puerto efímero, `psql` falso y socket broker Unix temporal.
- `git diff --check` terminó sin salida y con código 0.
