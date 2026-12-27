# Identidad de operadores

Aplicar `db/identidad.sql` después de `db/missions.sql`. La migración no borra filas.
El token se entrega solo al devolverlo `operador_alta` o `operador_rotar`; la tabla guarda SHA-256.
Se usa SHA-256 y `gen_random_uuid()` nativos de PostgreSQL, sin exigir `pgcrypto`. Los tokens son 384 bits
de entropía. La comparación recorre todos los bytes de los hashes de igual longitud; PostgreSQL no ofrece
una primitiva SQL documentada de comparación constante, así que esto es una mitigación razonable, no una
garantía formal contra medición de tiempo.

No se bloquean operadores por intentos fallidos. Con 384 bits aleatorios, la fuerza bruta no es viable;
atribuir fallos al nombre declarado permitiría que cualquiera provocara una denegación de servicio contra
otro operador. Además, registrar un fallo dentro de una transacción que luego aborta no es fiable en SQL
puro: el registro se revierte junto con la transacción.

## Alta y conexión

Un administrador ejecuta una sola vez por operador y entrega el resultado por un canal seguro:

```sql
select launch_control.operador_alta('claude','assistant','operador Claude');
select launch_control.operador_alta('chatgpt','assistant','operador ChatGPT');
select launch_control.operador_alta('manolo','human','dueño');
```

El conector SQL de Supabase abre una sesión nueva por llamada. Por eso configurar el token en una llamada
y ejecutar la misión en otra no funciona. Envía ambas sentencias juntas en la misma llamada SQL:

```sql
select set_config('launch_control.operator_token','<token>',true);
select launch_control.mision_crear(...);
```

El tercer argumento `true` conserva el ajuste durante esa transacción. Si el conector admite parámetros,
envía el token como parámetro en vez de escribirlo en el SQL. Aun así, el token puede quedar visible en
el historial de consultas o en estadísticas del servidor. Reduce la exposición usando tokens distintos
por operador, limita quién puede consultar esos historiales y rota de inmediato cualquier token que haya
quedado registrado o compartido.

El despachador `lc_agent` puede autenticarse por rol de base, sin token. Un administrador configura el
mapa cuando haya una identidad aprobada para ese rol:

```sql
insert into launch_control.operator_roles(role_name,operator)
values ('lc_agent','despachador') on conflict(role_name) do update set operator=excluded.operator;
```

El rol mapeado necesita una fila `operators` habilitada (puede darse de alta con token y luego custodiar
ese token fuera del despachador). `operador_actual()` prioriza token sobre rol.

## Transición

La tabla de configuración siempre tiene una fila. Cambia el modo con la función auditada:

```sql
select launch_control.identidad_modo('warn'); -- off | warn | on
select * from launch_control.operadores_listar(); -- no devuelve token_hash
```

1. **off** (valor inicial): APIs conservan `p_by`/`p_requested_by` como actor y solicitante.
2. **warn**: acepta llamadas sin identidad y mantiene el actor declarado, pero registra `identity_unverified`;
   una identidad válida prevalece sobre el texto declarado.
3. **on**: toda llamada de crear/cancelar/reintentar/aprobar/rechazar requiere token válido o rol mapeado.
   El actor y el solicitante almacenados son la identidad autenticada. La regla de no auto aprobación compara
   esa identidad con `missions.requested_by`. Si falta identidad, las funciones lanzan
   `RAISE EXCEPTION 'identidad requerida'`. Cada función protegida realiza su propio rechazo.

`operador_actual()` devuelve `NULL` para un token inválido y no produce efectos secundarios. Los clientes
pueden llamar `launch_control.operador_verificar(nombre_declarado)` para diagnóstico: devuelve JSONB
`{ok, operator}` y, si se presentó un token inválido, agrega `identity.invalid_token` a `audit`. El nombre
declarado se guarda solo como dato no confiable; ni el token ni su hash se guardan. La limitación de tasa,
si se necesita, debe hacerse fuera de la base, en el futuro servidor MCP.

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

No se mantiene contador ni bloqueo por intentos fallidos. No registrar tokens en errores ni auditoría.

## Límite de confianza

Mientras todos los operadores se conecten con el rol Supabase `postgres`, esto protege contra errores y
suplantación accidental, pero NO contra un operador malicioso: ese rol puede cambiar la configuración,
leer/modificar tablas, reemplazar funciones o saltarse la política. Para protegerse de operadores maliciosos
hacen falta roles PostgreSQL y credenciales/conexiones separados por operador, permisos mínimos que impidan
alterar tablas y funciones `SECURITY DEFINER`, y mapas explícitos rol→operador. Hay que aprovisionar esos roles
en Supabase y migrar cada conector; esta migración no crea ni modifica roles reales.
