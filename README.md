# Launch Control

> **¿Eres una IA (Claude, ChatGPT, Codex, Gemini)?** Empieza por [`AGENTS.md`](AGENTS.md): cómo conectarte, operar flotas y lanzar misiones.

Orquestador genérico de flotas de agentes (Codex) para los proyectos de Monram, con control por Telegram.
Un solo punto de control para N proyectos: subir/bajar agentes, kill-switch, breaker de salud, y **aprobaciones de dueño** desde el celular.

## Arquitectura

```
┌─────────────┐   getUpdates/sendMessage    ┌──────────────┐
│  Telegram    │ ◀──────────────────────────▶│  lc_bot.py    │   (systemd: lc-bot.service)
│  (Manolo)    │   comandos + aprobaciones   │  control plane│
└─────────────┘                              └──────┬───────┘
                                                     │ psql (STORE_URL)
                                                     ▼
                              ┌───────────────────────────────────┐
                              │  Supabase "enterprise"             │
                              │  esquema launch_control:           │
                              │  fleets, flags, runs, claims,      │
                              │  heartbeats, alerts, approvals     │
                              └──────────────┬────────────────────┘
                                             │ lee desired_n / cap / enabled / kill
                                             ▼
   ┌──────────────────────────────────────────────────────────────┐
   │  worker Hetzner (atalaya-worker-01)                            │
   │  lc-supervisor <fleet>  (systemd: lc-fleet@<fleet>.service)    │
   │    · reconcilia nº de procesos codex al objetivo efectivo      │
   │    · bulkhead por workdir (MATCH)  · TTL watchdog  · heartbeat │
   │    · corre el LAUNCH del fleet para arrancar cada agente       │
   └──────────────────────────────────────────────────────────────┘
```

- **`desired_n`** lo que quieres · **`max_n`** techo duro · **`health_cap`** techo dinámico del breaker.
  Efectivo = `min(desired_n, max_n, health_cap)`, y 0 si `enabled=false` o hay kill global/por-proyecto.
- **Bulkhead:** cada supervisor solo cuenta/mata los `codex` cuyo workdir coincide con `MATCH` → un proyecto no tumba a otro.

## Componentes

| Ruta | Qué es |
|---|---|
| `bin/lc` | CLI único: `status, set, enable/disable, kill/resume, add, rm`. |
| `bin/lc-supervisor` | Controlador genérico de una flota (loop de reconciliación). |
| `launchers/*.sh` | Lógica específica por proyecto: arranca UN agente (clona/actualiza repo, lee misión, corre codex). |
| `bot/lc_bot.py` | Bot de Telegram bidireccional + aprobaciones. |
| `db/schema.sql` | Esquema `launch_control` (idempotente). |
| `systemd/*.service` | Units: `lc-fleet@.service`, `lc-bot.service`. |

## Flujo de aprobaciones (el gate de dueño)

1. Un agente (o Claude) va a hacer algo irreversible (migración de prod, deploy, borrado, gasto).
2. Inserta una fila: `select launch_control.pedir_aprobacion('db_migration','Aplicar 3 migraciones a Kentra prod', ...);`
3. El bot la empuja a Telegram con botones **✅ Aprobar / ❌ Rechazar**.
4. Manolo decide desde el celular → el bot actualiza `approvals.status`.
5. El solicitante lee el status y actúa (o aborta). Expira en 24 h.

## Config (nunca se commitea — ver `.gitignore`)

`/etc/launch-control/store.env`
```
STORE_URL="postgresql://lc_agent.<proj>:<pass>@aws-0-us-east-1.pooler.supabase.com:5432/postgres"
```
`/etc/launch-control/telegram.env`
```
TELEGRAM_BOT_TOKEN="123456:ABC..."         # de @BotFather
TELEGRAM_ALLOWED_CHAT_IDS="<chat_id>"      # solo estos chats pueden mandar comandos
```

## Deploy (en el worker)

```bash
sudo mkdir -p /opt/launch-control && sudo rsync -a ./ /opt/launch-control/
sudo install -m0755 bin/lc bin/lc-supervisor /usr/local/bin/
sudo cp systemd/*.service /etc/systemd/system/ && sudo systemctl daemon-reload
psql "$STORE_URL" -f db/schema.sql
sudo systemctl enable --now lc-bot.service
# alta de una flota:
lc add kentra-main kentra 10 /home/atalaya/kentra /etc/launch-control/launchers/kentra-main.sh
lc set kentra-main 3
```
