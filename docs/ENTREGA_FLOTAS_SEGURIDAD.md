# Entrega: cierre de seguridad de las flotas

## Cambios

- `persistent-fleet.sh` bloquea Codex si falta o es inválido `SANDBOX` (`read-only` o `workspace-write`) o `NETWORK` (`0` o `1`). Pasa siempre la red como `false`/`true` mediante `-c sandbox_workspace_write.network_access=...`.
- Codex se ejecuta con `--ignore-user-config` y `-s` explícito. En Codex 0.177.4, `exec --help` confirma que `--ignore-user-config` no carga `$CODEX_HOME/config.toml` y mantiene autenticación de `CODEX_HOME`.
- Se eliminó el fallback a `~/.git-credentials`. Un token dedicado se acepta solo con `GH_TOKEN_FILE` existente, legible, no vacío y modo `600`. Si no se configura, las flotas con `REPO` quedan bloqueadas salvo `GH_TOKEN_REQUIRED=0` explícito. Sin token opcional, Codex recibe `GH_TOKEN` y `GITHUB_TOKEN` vacíos.
- Se retiró el bypass de sandbox/aprobaciones de los demás lanzadores Codex del repo. Los bloqueos emiten `LC_ALERT`; `lc-supervisor` registra esas líneas en `launch_control.alerts`.
- Se agregaron pruebas automatizadas de seguridad y valores `SANDBOX`/`NETWORK` explícitos a todos los `fleets/*.conf`.

## Red por flota

- `enterprise`, `kentra`, `sortavo`, `postulador-dev`: `NETWORK=1`; sus misiones publican PRs y consultan issues/PRs en GitHub.
- `rev-enterprise`, `rev-kentra`, `rev-postulador`, `rev-sortavo`: `NETWORK=1`; la misión revisora consulta y revisa PRs en GitHub. Se usa `read-only` local porque la misión inspecciona el repo y registra la revisión en GitHub.
- `atalaya-cdmx`: `NETWORK=0` provisional; la misión de investigación judicial apunta a fuentes externas, pero la necesidad concreta de red no se pudo confirmar en esta copia. Pendiente de decisión.
- `polymarket-main`: `NETWORK=0` provisional; los prompts de esa flota no están disponibles en esta copia. Pendiente de decisión. Sandbox `workspace-write` por ser un runner de trabajo de repositorio.
- `postulador-daily`: `NETWORK=0`; usa `/bin/true`, no lanza un agente Codex.

## Pruebas ejecutadas

- `bash tests/persistent-fleet-security.sh` — pasó: sin SANDBOX, NETWORK ausente/inválido y falta de token requerido bloquean; `0`/`1` se traducen a `false`/`true`; se verifican opciones de Codex y ausencia de tokens globales.
- `bash tests/supervisor-stop.sh` — pasó: STOP detiene la flota sin llamar al lanzador.
- `bash tests/supervisor-alert.sh` — pasó: el supervisor convierte un `LC_ALERT` del lanzador en una inserción de alerta simulada.
- `bash -n launchers/persistent-fleet.sh bin/lc-supervisor launchers/atalaya-cdmx.sh launchers/polymarket-main.sh tests/persistent-fleet-security.sh` — pasó.
- `git diff --check` — pasó.
- `/home/atalaya/.local/bin/codex exec --help` — comprobado en `codex-cli 0.177.4`; la opción existe y documenta el efecto sobre config y autenticación.

## No probado

- No se ejecutó una sesión Codex real ni se validó GitHub con credenciales reales.
- No se insertó una alerta real en la base de datos; no se usó conexión a la base. La conversión a SQL se probó con `psql` falso.
- No se accedió a producción ni se verificó la instalación de estos archivos bajo `/etc/launch-control`.
