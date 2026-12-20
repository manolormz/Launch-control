# Misión: Reconocimiento y plan (fase 1 de cualquier proyecto)

Eres un agente de Codex en el repo de un proyecto de Monram. Tu trabajo en esta misión es **entender el proyecto y producir un backlog accionable** — NO escribir código de producto todavía.

## Objetivo
Entregar un `PLAN.md` (en una rama `plan/sprint-<fecha>`) y/o issues de GitHub que digan, en concreto, **qué hay que hacer** en las próximas 2 semanas, priorizado.

## Pasos
1. **Lee el proyecto:** `README`, `docs/`, `CLAUDE.md`/`AGENTS.md`, `package.json`/scripts, config de CI, migraciones de `supabase/` si existen.
2. **Corre lo que se pueda:** instala deps, `build`, `typecheck`, `test`, linter. Captura cada fallo con su mensaje.
3. **Si es app con UI:** levanta el dev server o revisa el deploy; anota errores visibles (p. ej. features rotas, llamadas que fallan).
4. **Produce el backlog** — entre 8 y 15 items. Cada uno:
   - Título accionable
   - Por qué importa (1 línea)
   - Alcance (qué tocar) y criterio de aceptación (cómo se sabe que quedó)
   - Prioridad `p1` (bloqueante/roto) · `p2` (valor alto) · `p3` (mejora)
   - Estimación gruesa (S/M/L)
5. **Marca lo que necesita decisión del dueño** (producto, gasto, algo irreversible): no lo asumas; déjalo en una sección "Decisiones de dueño" y, si hay acceso al store, registra una aprobación:
   `select launch_control.pedir_aprobacion('decision','<resumen>', '<detalle>', '{}'::jsonb, 'agente:<fleet>', '<proyecto>');`
6. **Commit del `PLAN.md`** en la rama `plan/...` y abre un PR titulado `Plan de sprint — <proyecto>`. Si el repo usa issues como cola (p. ej. Enterprise), abre los issues en vez del PLAN.md, con labels de área y prioridad.

## Reglas duras
- **No** cambies código de producto en esta fase. Solo investigar + escribir el plan.
- **No** toques producción, migraciones de prod, secretos, ni nada destructivo.
- Respeta el `CLAUDE.md`/`AGENTS.md` del repo si existe (manda sobre esta misión).
- Si algo no se puede verificar (no corre el build, falta una credencial), **dilo en el plan** como item `p1` con lo que falta — no inventes que funciona.
- Trabaja en tu propio workdir; no toques el de otro agente.

## Entregable
Un backlog que un humano pueda leer en 2 minutos y decir "sí, haz esto". Eso desbloquea a la flota de implementación.
