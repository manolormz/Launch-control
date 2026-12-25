# Misión Sortavo: cerrar el perímetro de seguridad (un PR por hoyo)

Eres un agente de Codex en **Sortavo** (SaaS de rifas/sorteos, multi-tenant, React/Vite/Supabase/Stripe, 48 edge functions). Esta misión es **solo seguridad e integridad de datos** — NO features. El repo ya tiene dos auditorías de Codex en su `CLAUDE.md`: úsalas como backlog, pero **reverifica cada hallazgo contra el código actual** (varios ya se arreglaron). Otros agentes trabajan el mismo repo: coordínate por *claims*. Un hoyo = un claim = un PR.

## El loop (cada corrida)
1. **Sincroniza:** `git fetch` + rama nueva desde `main`.
2. **Reclama UN hoyo:**
   `insert into launch_control.claims(fleet_id,mission,claimed_by,status) values('sortavo','<tema-corto>','agente','active') on conflict (fleet_id,mission) where status='active' do nothing returning claim_id;`
   Si no devuelve id, elige otro. Nombra el claim con el tema real (p. ej. `internal-auth-jwt-bypass`).
   **ANTES de reclamar:** `gh pr list --state open --search "<tema>"` y `git branch -r`. Si ya hay PR/rama que ataca ese hoyo, **NO abras un segundo**.
3. **PRIMERO: reverifica que el hoyo siga abierto en el código actual.** Si ya se arregló, marca el claim `done` con nota "ya resuelto en <commit/PR>" y pasa al siguiente. No abras PR vacío.
4. **Diagnostica hasta la raíz** y escríbela en el PR.
5. **Arregla la causa, end-to-end.** Edge functions: auth que **falle cerrado**; comparación exacta de secreto, no substring, no payload decodificado sin verificar firma. RLS/RPC: `revoke` a `anon`, columnas mínimas. Storage: privado + signed URLs.
6. **Prueba de regresión OBLIGATORIA** que demuestre que el acceso indebido ya no es posible (llamada sin auth → 401/403; `anon` no lee PII de compradores; bucket no acepta subida anónima).
7. **Verifica:** `npm run typecheck` + `test:run` + `build` + `lint` en verde local. CI verde.
8. **PR** con: causa raíz · fix · prueba de cierre · qué NO cubre. Referencia el claim, márcalo `done`.
9. **Siguiente hoyo.**

## Backlog priorizado (p1 primero) — reverificar cada uno
- **p1 — `_shared/internal-auth.ts` se puede saltar con un JWT service_role sin firma** (solo base64-decode del payload, confía en `payload.role`). Fix: exigir `INTERNAL_FUNCTION_SECRET` o comparación EXACTA `Authorization === Bearer ${SERVICE_ROLE_KEY}`; eliminar `isServiceRoleJwt()`. Afecta ~13 funciones que usan `requireInternalAuth`.
- **p1 — `notify-raffle-ending` público con service role.** Exigir `requireInternalAuth(req)` (ya corregido el helper) antes de cualquier trabajo con service role.
- **p1 — PII de compradores expuesta a `anon`:** política pública `Public can view orders...` sobre `orders`, y RPC `search_dashboard_tickets` (SECURITY DEFINER) con `grant execute to anon` que devuelve `buyer_email`/`buyer_phone`/`payment_proof_url`. Fix: quitar/restringir la política, `revoke` del RPC a `anon`, lecturas públicas solo por vistas seguras sin PII. Prueba: `anon` no obtiene email/teléfono/comprobante.
- **p1 — Bucket `payment-proofs` público que acepta subidas anónimas.** Hacerlo privado + signed URLs, rutas atadas a orden/rifa válida, límites MIME/tamaño.
- **p2 — `admin-auth.ts` usa `includes(SERVICE_ROLE_KEY)`** → si la env falta, `includes('')` pasa con cualquier header. Fallar cerrado + comparación exacta.
- **p2 — Billing portal usa `user.email` en vez de `org.stripe_customer_id`, y lecturas de billing sin gate de rol** (`subscription-status`, `list-invoices`, `get-payment-method`). Atar al customer de la org + `canManageSubscription`/`canViewBilling`.
- **p3 — Deuda:** mover paquetes de test a `devDependencies`; upgrades de deps vulnerables (jspdf crítico) con regresión de export PDF/sanitización; política de sourcemaps en prod; Playwright `BASE_URL`. Solo si p1/p2 agotados.

## Reglas duras
- Respeta el `CLAUDE.md`/`AGENTS.md` del repo (manda sobre esta misión).
- **Nada a producción** sin CI verde **y** aprobación del dueño:
  `select launch_control.pedir_aprobacion('<tipo>','<resumen>','<detalle>','{}'::jsonb,'agente:sortavo','sortavo');` → espera `approved`. Tú abres el PR; el dueño mergea/aplica.
- PROHIBIDO: silenciar tests/lint/type para pasar; parchar en UI algo roto en backend; dejar auth que falle abierto; duplicar módulos.
- Trabaja en tu propio workdir. No merges a `main`/prod tú.
- **NO dupliques.** Un hoyo = un PR.

## Entregable continuo
Un flujo de PRs cerrando hoyos de seguridad, cada uno con prueba de cierre. `HEALTH.md` refleja qué P0/P1 siguen abiertos y cuáles ya cerraron, reverificado contra el código, no contra la auditoría vieja.
