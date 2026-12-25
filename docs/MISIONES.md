# Contrato SQL del motor de misiones

Las funciones están en `launch_control`, son `SECURITY DEFINER` y fijan `search_path = launch_control, pg_temp`. El operador SQL necesita `EXECUTE` sobre la función correspondiente. La identidad (`p_by`, `p_requested_by`, `p_worker`) es declarativa; PostgreSQL no verifica quién la afirmó. Los cambios de estado generan una fila en `mission_events` y otra en `audit`.

## Estados y transiciones

```mermaid
stateDiagram-v2
  [*] --> queued: mision_crear
  queued --> running: mision_tomar
  queued --> cancelled: mision_cancelar
  running --> review: terminar ok
  running --> queued: terminar error/timeout con intentos
  running --> failed: error/timeout agotado
  running --> cancelled: cancelación
  running --> blocked: kill, presupuesto o dato inseguro
  running --> queued: lease vencido con intentos
  running --> failed: lease vencido agotado
  review --> completed: mision_aprobar
  review --> failed: mision_rechazar
  failed --> queued: mision_reintentar
  cancelled --> queued: mision_reintentar
  blocked --> queued: mision_reintentar
```

No hay dependencias entre misiones. `blocked` significa que una política detuvo la ejecución (kill global o de proyecto, presupuesto, o precondición de seguridad del despachador). Se genera alerta. Para reanudar, resolver la causa, y llamar `mision_reintentar`; una misión blocked no consume el cupo de intentos ordinarios.

Prioridad es un entero 1..9; **9 es la más urgente**. A igual prioridad se toma primero la más antigua. `max_parallel` limita misiones running por proyecto.

La reserva serializa globalmente las llamadas a `mision_tomar` con un advisory lock transaccional. Así, cada llamada vuelve a contar y seleccionar después de la reserva anterior y `max_parallel` no se rebasa bajo carrera. `mision_crear` acepta llaves idempotentes concurrentes: las llamadas con la misma llave devuelven una única misión y solo la inserción ganadora genera `created`.

## Funciones y contrato

Las formas JSON indicadas son exactas en claves superiores; los objetos de fila contienen las columnas de su tabla. `NULL` SQL se representa como `null` JSON.

| Función (firma SQL exacta) | Parámetros / defaults | Devuelve | Errores literales relevantes |
|---|---|---|---|
| `mission_event(bigint,text,text,jsonb)` (interna) | `p_id`; `p_actor`; `p_kind`; `p_detail='{}'::jsonb | `void`; inserta evento y audit | Los errores de FK/constraints de PostgreSQL si el id o los datos no corresponden; invocarla solo desde funciones del motor. |
| `mision_crear(text,text,text,text,text,integer,integer,integer,text,boolean,text)` | `p_project`; `p_title`; `p_prompt` (1..20000 caracteres no blancos); `p_requested_by`; `p_acceptance=NULL`; `p_priority=5` (1..9); `p_max_minutes=60` (5..180); `p_max_attempts=2` (1..4); `p_sandbox='workspace-write'` (`read-only` o `workspace-write`); `p_network=NULL` (hereda proyecto); `p_idempotency_key=NULL` | fila de misión JSON | `proyecto inexistente o deshabilitado`; `prompt vacío o supera 20000 caracteres`; `límites inválidos`; `title y requested_by son obligatorios`; `sandbox inválido` |
| `mision_estado(bigint,boolean)` | `p_id`; `p_full=false` | `{"mission": objeto-misión, "attempts": [objeto-intento...]}`; prompt se omite si false | `misión no encontrada` |
| `misiones_listar(text,text,integer)` | `p_project=NULL`; `p_status=NULL`; `p_limit=50` (1..200) | array de misiones sin `prompt` | `limit debe estar entre 1 y 200`; `status inválido` |
| `mision_cancelar(bigint,text)` | `p_id`; `p_by` obligatorio | resultado de `mision_estado(id,true)` | `misión no encontrada`; `actor obligatorio`; `transición inválida desde <estado>` |
| `mision_reintentar(bigint,text,text)` | `p_id`; `p_by`; `p_nota=NULL` | resultado de estado completo | `misión no encontrada`; `actor obligatorio`; `transición o número de intentos inválido` |
| `mision_aprobar(bigint,text)` | `p_id`; `p_by` | resultado de estado completo | `misión no encontrada`; `revisor obligatorio`; `transición inválida desde <estado>`; `el solicitante no puede aprobar su propia misión` |
| `mision_rechazar(bigint,text,text)` | `p_id`; `p_by`; `p_motivo` obligatorio | resultado de estado completo | `misión no encontrada`; `revisor obligatorio`; `motivo requerido o transición inválida` |
| `mision_tomar(text,integer)` | `p_worker`; `p_lease_seconds=120` (1..3600) | `NULL` si nada elegible; si toma: `{"mission": objeto-misión, "attempt_id": número, "attempt_n": número, "repo": string|null}` | `worker/lease inválido` |
| `mision_latido(bigint,text,integer,integer)` | `p_id`; `p_worker`; `p_attempt_n`; `p_lease_seconds=120` (1..3600) | `{"cancel": boolean, "reason": null|"cancel"|"kill"|"budget"}` | `asignación perdida`; `lease/worker inválido`; `lease inválido` |
| `mision_terminar(bigint,text,integer,text,integer,text,text,text)` | `p_id`; `p_worker`; `p_attempt_n`; `p_outcome` (`ok`,`error`,`timeout`,`cancelled`,`blocked`); `p_exit_code`; `p_report`; `p_log_tail`; `p_diagnosis` | resultado de estado completo | `asignación perdida`; `misión/worker inválido`; `outcome inválido` |
| `misiones_recuperar()` | sin parámetros | entero: leases recuperados | — |

Un error PostgreSQL aborta esa llamada. Ante `proyecto inexistente o deshabilitado`, dar de alta/habilitar el proyecto; ante `prompt vacío o supera 20000 caracteres`, corregir el prompt; ante `límites inválidos`, ajustar prioridad/minutos/intentos al rango; ante `sandbox inválido`, usar uno de los dos valores permitidos; ante `transición inválida...` o `transición o número de intentos inválido`, consultar estado y actuar solo desde una transición permitida; ante `asignación perdida`, el worker debe detenerse y no volver a cerrar ese intento. Para actor/revisor/motivo obligatorios, proporcionar texto no blanco. No inventar IDs: usar los que devuelve JSON. Otros errores de restricciones SQL deben leerse literalmente y corregirse según la restricción. `mision_crear` con una llave de idempotencia ya usada devuelve la misión existente, sin crear otra.

Ejemplo real de `mision_crear` ejecutado en PGlite el 2026-12-25 (timestamps de esa ejecución):

```json
{"title":"Ejemplo","prompt":"Misión demostrativa","report":null,"status":"queued","network":false,"project":"lab","sandbox":"read-only","attempts":0,"ended_at":null,"priority":9,"acceptance":null,"created_at":"2026-12-25T20:12:41.852+00:00","mission_id":1,"started_at":null,"updated_at":"2026-12-25T20:12:41.852+00:00","lease_owner":null,"lease_until":null,"max_minutes":5,"max_attempts":1,"requested_by":"operador","result_summary":null,"idempotency_key":"doc-ejemplo","cancel_requested":false}
```

## Alta y recorrido de primera misión de laboratorio

Dar de alta `lab` (repo puede ser NULL):

```sql
INSERT INTO launch_control.mission_projects(project,repo,enabled,max_parallel,default_network,notes)
VALUES ('lab',NULL,true,2,false,'Laboratorio sin repositorio')
ON CONFLICT(project) DO UPDATE SET repo=EXCLUDED.repo, enabled=EXCLUDED.enabled,
 max_parallel=EXCLUDED.max_parallel, default_network=EXCLUDED.default_network, notes=EXCLUDED.notes;
```

Ejecutar en orden; reemplazar `:id` por `mission_id` del primer resultado:

```sql
-- 1. Crear
SELECT launch_control.mision_crear('lab','Primera misión','Crea un archivo HOLA.txt con el texto listo.','operador',
 'El archivo debe contener listo.',9,5,2,'workspace-write',false,'lab-primera-001');
-- 2. Consultar incluyendo prompt e intentos
SELECT launch_control.mision_estado(:id,true);
-- 3. Listar lo pendiente
SELECT launch_control.misiones_listar('lab','queued',50);
-- 4. Tras ejecución, inspeccionar review y artefactos
SELECT launch_control.mision_estado(:id,true);
-- 5. Aprobar (actor distinto del solicitante)
SELECT launch_control.mision_aprobar(:id,'revisor');
-- Alternativa si se necesita detener antes de tomar:
-- SELECT launch_control.mision_cancelar(:id,'operador');
-- Y para reanudar un failed/cancelled/blocked tras corregir su causa:
-- SELECT launch_control.mision_reintentar(:id,'operador','causa corregida');
```

## Eventos, auditoría y límites

```sql
SELECT at,actor,kind,detail FROM launch_control.mission_events
WHERE mission_id=:id ORDER BY id;
SELECT at,actor,action,scope,detail FROM launch_control.audit
WHERE scope='mission:'||:id::text ORDER BY id;
```

`mission_events` es la secuencia legible de transiciones de la misión. `audit` conserva la envoltura general `mission.<kind>` y el detalle con `mission_id`, `kind` y `detail`. `mision_estado(id,true)` incluye intentos, diagnosis, outcome y `log_tail`; úsalo para conocer por qué falló o se bloqueó.

Límites conocidos: identidad declarativa (no autenticación del operador); contabilidad en agente-minutos (redondeo hacia arriba por intento, guardados en `budgets.tokens_used`); todavía no existen dependencias entre misiones. Sin repo se trabaja en carpeta de artefactos aislada. El despachador solo ejecuta con sandbox permitido y bloquea la misión con alerta si falta información de seguridad o el ejecutable Codex.

Antes de arrancar Codex, el despachador consulta de nuevo `mision_latido`; un kill, presupuesto agotado o cancelación impide el lanzamiento y la misión se cierra con el estado calculado por SQL. Codex y los comandos git de preparación reciben un entorno explícito (`PATH`, `HOME`, `LANG`, `LC_ALL`, `TERM`); git puede seguir usando los ayudantes de credenciales configurados en el sistema, y las credenciales del servicio no se exportan al agente.
