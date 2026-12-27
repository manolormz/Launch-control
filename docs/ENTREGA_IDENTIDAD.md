# Entrega: tercera ronda de identidad de operadores

Rama: `identidad-operadores` (`repo`).

## Cambios

- Eliminé el bloqueo por intentos fallidos y quité idempotentemente `failed_attempts` y `locked_until`. Los tokens son aleatorios de 384 bits, por lo que la fuerza bruta no es viable; un contador atribuido al nombre declarado permite denegación de servicio y un fallo auditado dentro de una transacción abortada no persiste de forma fiable en SQL puro.
- `operador_actual()` devuelve `NULL` ante token inválido sin efectos secundarios. Las funciones protegidas siguen rechazando con excepción en modo `on`.
- Añadí `launch_control.operador_verificar()`: devuelve `{ok, operator}` y audita `identity.invalid_token` si se presentó token inválido, sin guardar el token ni su hash. El nombre declarado se registra como dato no confiable.
- Documenté que los clientes pueden usar la verificación para diagnóstico y que la limitación de tasa debe implementarse fuera de la base, en el futuro servidor MCP.
- Las pruebas cubren que 20 tokens inválidos dirigidos al nombre de otro operador no cambian su estado y que su token legítimo sigue autenticando; también verifican modo `on` y auditoría sin exposición de token.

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

La secuencia terminó correctamente en PGlite; no se conectó a PostgreSQL/Supabase real.
