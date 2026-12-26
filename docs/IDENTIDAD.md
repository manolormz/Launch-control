# Identidad de operadores

Aplicar `db/identidad.sql` después de `db/missions.sql`. La migración no borra filas.
El token se entrega solo al devolverlo `operador_alta` o `operador_rotar`; la tabla guarda SHA-256.
Se usa SHA-256 y `gen_random_uuid()` nativos de PostgreSQL, sin exigir `pgcrypto`. Los tokens son 384 bits
de entropía. La comparación recorre todos los bytes de los hashes de igual longitud; PostgreSQL no ofrece
una primitiva SQL documentada de comparación constante, así que esto es una mitigación razonable, no una
garantía formal contra medición de tiempo.

## Alta y conexión

Un administrador ejecuta una sola vez por operador y entrega el resultado por un canal seguro:

```sql
select launch_control.operador_alta('claude','assistant','operador Claude');
select launch_control.operador_alta('chatgpt','assistant','operador ChatGPT');
select launch_control.operador_alta('manolo','human','dueño');
```

El cliente abre su conexión SQL y, en cada conexión nueva, antes de llamar funciones de misiones:

```sql
select set_config('launch_control.operator_token', '<token entregado>', false);
select launch_control.operador_actual(); -- comprobar devuelve la identidad esperada
```

El tercer argumento `false` mantiene el ajuste durante la sesión; con `true` solo dura la transacción.
Cada operador debe guardar su token en su gestor local de secretos y nunca copiarlo a SQL compartido,
logs, auditoría o prompts. Los conectores compartidos con el rol `postgres` no ofrecen aislamiento real.

El despachador `lc_agent` puede autenticarse por rol de base, sin token. Un administrador configura el
mapa cuando haya una identidad aprobada para ese rol:

```sql
insert into launch_control.operator_roles(role_name,operator)
values ('lc_agent','despachador') on conflict(role_name) do update set operator=excluded.operator;
```

El rol mapeado necesita una fila `operators` habilitada (puede darse de alta con token y luego custodiar
ese token fuera del despachador). `operador_actual()` prioriza token sobre rol.

## Transición

La tabla de configuración siempre tiene una fila. El dueño la cambia con SQL:

```sql
update launch_control.identity_config set enforce_identity='warn' where singleton;
```

1. **off** (valor inicial): APIs conservan `p_by`/`p_requested_by` como actor y solicitante.
2. **warn**: acepta llamadas sin identidad y mantiene el actor declarado, pero registra `identity_unverified`;
   una identidad válida prevalece sobre el texto declarado.
3. **on**: toda llamada de crear/cancelar/reintentar/aprobar/rechazar requiere token válido o rol mapeado.
   El actor y el solicitante almacenados son la identidad autenticada. La regla de no auto aprobación compara
   esa identidad con `missions.requested_by`. Si falta identidad, las funciones devuelven
   `{"error":"identidad requerida"}` (no una excepción SQL), para conservar el contador de intentos fallidos.

Antes de `on`, cada operador debe actualizar su conector para fijar el token por sesión y confirmar que
`operador_actual()` devuelve su nombre. Revisar `mission_events` y `audit` para `identity_unverified` en warn.
La interfaz conserva las firmas anteriores, incluidos sus argumentos de texto, para migrar clientes gradualmente.

## Rotación, baja y reversión

```sql
select launch_control.operador_rotar('claude'); -- entrega una vez el nuevo token; el anterior deja de valer
select launch_control.operador_baja('claude');   -- deshabilita y borra el hash
```

Rotar y entregar el valor por canal seguro; actualizar los conectores y verificar antes de retirar el anterior
(la operación invalida el anterior inmediatamente). Para revertir el despliegue, poner `enforce_identity='warn'`
o `'off'`; luego revertir el código mediante el historial de migraciones. No se recomienda borrar tablas,
eventos ni hashes como parte de una reversión.

Cinco llamadas fallidas consecutivas declarando el nombre de un operador habilitado bloquean sus tokens por
15 minutos; una autenticación correcta o rotación limpia el contador. Es una defensa básica y también permite
denegación de servicio dirigida al nombre declarado. No registrar tokens en errores ni auditoría.

## Límite de confianza

Quien tenga el rol Supabase `postgres` puede cambiar configuración, leer/modificar tablas, reemplazar funciones,
usar el rol mapeado o saltarse la política. Un token de sesión tampoco demuestra quién controla una conexión
compartida; sirve para atribución y controles dentro de clientes separados. Para cerrar ese límite hacen falta
roles PostgreSQL separados por operador, credenciales/conexiones individuales, permisos mínimos que impidan
alterar tablas y funciones SECURITY DEFINER, y mapas explícitos rol→operador. Eso requiere aprovisionar roles
en Supabase y migrar cada conector; este cambio no crea ni modifica roles reales.
