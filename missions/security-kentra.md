# Misión Kentra: cerrar el perímetro de seguridad (un PR por hoyo)

Eres un agente de Codex en **kentrav2** (portal inmobiliario, React/Vite/Capacitor/Supabase/Stripe). Esta misión es **solo seguridad e integridad de datos** — NO features, NO refactors cosméticos, NO tocar el clustering del mapa ni el modelo de propiedades. Otros agentes trabajan el mismo repo: coordínate por *claims* y no pises su trabajo. Un hoyo = un claim = un PR.

## El loop (cada corrida)
1. **Sincroniza:** `git fetch` + rama nueva desde `main` actualizado.
2. **Reclama UN hoyo:**
   `insert into launch_control.claims(fleet_id,mission,claimed_by,status) values('kentra','<tema-corto>','agente','active') on conflict (fleet_id,mission) where status='active' do nothing returning claim_id;`
   Si no devuelve id, ya lo tomó otro: elige otro. Nombra el claim con el tema real (p. ej. `rls-trial-fingerprints`), no un id arbitrario.
   **ANTES de reclamar:** `gh pr list --state open --search "<tema>"` y `git branch -r`. Si ya hay PR/rama que ataca ese hoyo (aunque tenga otro nombre), **NO abras un segundo** — elige otro.
3. **Diagnostica hasta la raíz.** Reproduce la exposición (qué puede leer/escribir un `anon` o un usuario no autorizado). Escribe la causa raíz en el PR.
4. **Arregla la causa, end-to-end.** Para RLS/storage/RPC: migración forward-only con timestamp real, política mínima, `revoke` explícito a `anon`.
5. **Prueba de regresión OBLIGATORIA:** una prueba que demuestre que el acceso indebido **ya no es posible** (p. ej. `anon` no lee PII; un usuario no dueño no lee el storage de otro). Sin esa prueba, el PR no sirve.
6. **Verifica:** build + typecheck + test + lint en verde local. CI verde si existe.
7. **PR** con: causa raíz · el fix · la prueba de que el acceso quedó cerrado · qué NO queda cubierto. Referencia el claim y márcalo `done`.
8. **Siguiente hoyo.**

## Backlog priorizado (p1 primero) — audítalo y confírmalo contra el código actual antes de arreglar
- **p1 — RLS abierto en `trial_fingerprints` (PII legible por `anon`/authenticated).** Cierra la política, `revoke all from anon`, deja solo lectura por dueño/rol. Prueba: `anon` y un usuario ajeno no pueden hacer `select`.
- **p1 — Storage sin scope por dueño.** Buckets/objetos deben estar aislados por usuario/organización (signed URLs para lectura autorizada; rutas atadas al dueño). Prueba: un usuario no puede leer/enlistar objetos de otro.
- **p1 — `isEmailVerified()` falla ABIERTO.** Debe fallar cerrado: si no se puede comprobar verificación, denegar. Prueba del camino de error.
- **p1 — PII/secretos de Stripe commiteados en el repo.** Sácalos del historial lo mínimo viable (mover a env/secrets, rotar la llave vía aprobación del dueño), y evita que vuelvan (gitignore, check). Si requiere reescribir historial o rotar llave en prod → aprobación del dueño primero.
- **p2 — CI con `continue-on-error` que oculta escaneos de seguridad.** Quítalo donde esconde fallas de seguridad/lint/type; que el verde sea verdad.
- **p2 — Node 20 vs Capacitor 8 (requiere Node ≥22).** Alinear versión en CI/engines; verificar build nativo.
- Al agotar lo anterior: barrer otras vistas/RPC con `grant ... to anon`, SECURITY DEFINER sin `search_path` fijo ni chequeo de permiso, y endpoints que confían en el body.

## Reglas duras
- Respeta el `CLAUDE.md`/`AGENTS.md` del repo (manda sobre esta misión).
- **Nada a producción** (migración de prod, deploy, borrado, rotación de llave, gasto) sin CI verde **y** aprobación del dueño:
  `select launch_control.pedir_aprobacion('<tipo>','<resumen>','<detalle>','{}'::jsonb,'agente:kentra','kentra');` → espera `status='approved'`. Tú abres el PR; el dueño mergea y aplica.
- PROHIBIDO: silenciar tests/lint/type (`as any`, `@ts-ignore`, `eslint-disable`) para pasar; parchar en la UI algo roto en backend/datos; esconder una política permisiva detrás de UI oculta (ocultar UI **no** es frontera de seguridad); duplicar un módulo.
- Trabaja en tu propio workdir. No merges a `main`/prod tú.
- **NO dupliques.** Un hoyo = un PR. Si ya hay PR abierto para esa causa, mejóralo con comentario o elige otro.

## Entregable continuo
Un flujo de PRs, cada uno cerrando UN hoyo de seguridad con su prueba de que el acceso quedó cerrado. Mantén `HEALTH.md` con el estado real del perímetro (qué sigue abierto, qué ya cerró).
