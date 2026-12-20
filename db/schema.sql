-- Launch Control — esquema del store (vive en el proyecto Supabase "enterprise": eixwfzllzgxscmqvfhfn)
-- Idempotente: se puede correr varias veces. NO borra datos.
-- El control-plane (lc, lc-supervisor, bot de Telegram) habla con este esquema vía STORE_URL.

create schema if not exists launch_control;

-- Flotas: una fila por flota. desired_n = lo que quieres; max_n = techo duro; health_cap = techo dinámico del breaker.
create table if not exists launch_control.fleets (
  fleet_id       text primary key,
  project        text not null,
  mission_ref    text,
  desired_n      integer not null default 0,
  max_n          integer not null default 10,
  enabled        boolean not null default true,
  health_cap     integer,
  breaker_reason text,
  breaker_at     timestamptz,
  notes          text,
  updated_at     timestamptz not null default now()
);

-- Flags globales / por proyecto (kill switch).
create table if not exists launch_control.flags (
  scope      text primary key,          -- 'global' | 'project:<nombre>'
  kill       boolean not null default false,
  updated_at timestamptz not null default now()
);

-- Corridas: cada vez que un launcher arranca una misión.
create table if not exists launch_control.runs (
  run_id     bigserial primary key,
  fleet_id   text not null,
  started_at timestamptz not null default now(),
  ended_at   timestamptz,
  note       text
);

-- Claims: cola con reclamo para que dos agentes no tomen la misma misión.
create table if not exists launch_control.claims (
  claim_id   bigserial primary key,
  fleet_id   text not null,
  mission    text not null,
  claimed_by text,
  status     text not null default 'active',   -- active | done | failed
  claimed_at timestamptz not null default now()
);
create unique index if not exists claims_activa_unica
  on launch_control.claims (fleet_id, mission) where status = 'active';

-- Heartbeats: cada supervisor reporta vida.
create table if not exists launch_control.heartbeats (
  fleet_id  text not null,
  worker_id text not null,
  status    text,
  pid       integer,
  last_seen timestamptz not null default now(),
  primary key (fleet_id, worker_id)
);

-- Alertas: el supervisor y los agentes avisan cosas (TTL kill, breaker, errores).
create table if not exists launch_control.alerts (
  alert_id   bigserial primary key,
  severity   text not null default 'info',       -- info | warn | error | critical
  fleet_id   text,
  kind       text,
  message    text,
  created_at timestamptz not null default now(),
  notified_at timestamptz                          -- cuándo el bot lo empujó a Telegram
);

-- =========================================================================
-- APROBACIONES — el gate de dueño. Un agente (o Claude) que quiera hacer algo
-- irreversible inserta aquí una fila 'pending'; el bot la empuja a Telegram con
-- botones; Manolo aprueba/rechaza; el solicitante lee el status y actúa.
-- =========================================================================
create table if not exists launch_control.approvals (
  approval_id   bigserial primary key,
  kind          text not null,                    -- p.ej. 'db_migration', 'prod_deploy', 'destructive', 'spend'
  summary       text not null,                    -- una línea legible para el humano
  detail        text,                             -- contexto largo opcional
  payload       jsonb,                            -- lo que el solicitante necesita de vuelta
  requested_by  text not null,                    -- 'claude' | 'agente:<fleet>' | ...
  project       text,
  status        text not null default 'pending',  -- pending | approved | rejected | expired
  decided_by    text,
  decided_at    timestamptz,
  chat_id       text,
  message_id    bigint,                            -- mensaje de Telegram con los botones
  announced_at  timestamptz,                       -- cuándo el bot lo publicó
  created_at    timestamptz not null default now(),
  expires_at    timestamptz not null default now() + interval '24 hours'
);
create index if not exists approvals_pendientes on launch_control.approvals (status) where status = 'pending';

-- Estado del bot (cursor de getUpdates, etc.). Una sola fila.
create table if not exists launch_control.bot_state (
  id         integer primary key default 1,
  update_id  bigint not null default 0,            -- último update_id de Telegram procesado
  updated_at timestamptz not null default now(),
  constraint bot_state_single check (id = 1)
);
insert into launch_control.bot_state (id) values (1) on conflict (id) do nothing;

-- Helper: pedir una aprobación y devolver su id (para usar desde agentes).
create or replace function launch_control.pedir_aprobacion(
  p_kind text, p_summary text, p_detail text default null,
  p_payload jsonb default '{}'::jsonb, p_requested_by text default 'claude', p_project text default null
) returns bigint language sql as $$
  insert into launch_control.approvals(kind, summary, detail, payload, requested_by, project)
  values (p_kind, p_summary, p_detail, p_payload, p_requested_by, p_project)
  returning approval_id;
$$;
