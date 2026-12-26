# Estado real del servidor (2026-12-25)

Esta rama copia, sin cambios, lo que corre en `atalaya-worker-01`: `bin/` (de `/usr/local/bin` y
`lc-breaker.sh` de `/home/atalaya/.atalaya-agente/`), `launchers/` y `fleets/` (de `/etc/launch-control/`),
`missions/` y `bot/` (de `/opt/launch-control/`), `systemd/` (de `/etc/systemd/system/`).

No incluye secretos: `store.env`, `telegram.env`, `agent.env`, `gemini.env` ni tokens.

Defectos conocidos que esta copia conserva a propósito (se corrigen en PR aparte):
- `bin/lc-supervisor` y `bin/lc-notify`: `continve` en lugar de `continue`.
- `bot/lc_bot.py` y `bin/lc`: consultas con columnas que no existen en producción (`flags.updated_at`,
  `alerts.alert_id`, `alerts.created_at`, `alerts.notified_at`).
- Los lanzadores Codex deben usar sandbox explícito, `--ignore-user-config` y no heredar credenciales globales de GitHub. Las flotas con `REPO` requieren `GH_TOKEN_FILE` en modo 600.
