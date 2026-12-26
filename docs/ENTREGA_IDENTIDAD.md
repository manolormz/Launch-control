# Entrega: segunda ronda de identidad de operadores

Rama: `identidad-operadores` (`repo`).

## Cambios

- Solo se cuenta un fallo cuando se presentó un token no válido; llamadas sin token no incrementan ni bloquean al operador declarado.
- Las cinco funciones de misión lanzan `RAISE EXCEPTION 'identidad requerida'` en modo `on`. El contador de una llamada que lanza excepción revierte con la transacción; se documentó ese límite.
- `mision_crear` conserva `INSERT ... ON CONFLICT (idempotency_key) DO NOTHING RETURNING` y la relectura tras conflicto. En modo `on`, verifica identidad antes de buscar la clave y exige que el operador autenticado sea dueño de la misión recuperada.
- Se añadieron `identidad_modo(text)` con registro en `audit` y `operadores_listar()` sin `token_hash`.
- Se ampliaron las pruebas y `docs/IDENTIDAD.md` con sesión nueva por llamada en el conector de Supabase, exposición de tokens en historial/estadísticas, mitigaciones y límites del rol compartido `postgres`.

## Ejecución solicitada

Comando:

```text
node run.mjs db/schema_base.sql db/missions.sql db/identidad.sql db/identidad.sql db/missions_test.sql db/identidad_test.sql
```

Salida real:

```text
OK db/schema_base.sql
OK db/missions.sql
OK db/identidad.sql
OK db/identidad.sql
{ '?column?': 'TODAS LAS PRUEBAS OK' }
OK db/missions_test.sql
{ '?column?': 'IDENTIDAD: TODAS LAS PRUEBAS OK' }
OK db/identidad_test.sql
```

La secuencia terminó correctamente en PGlite; no es una ejecución contra PostgreSQL/Supabase real.
