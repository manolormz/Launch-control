ESTADO: RESUELTO

# Launch Control: cierre final

## Cambios realizados

- `mision_tomar` adquiere un advisory lock transaccional global antes de contar y elegir misión. Se eligió el lock global porque la selección abarca todos los proyectos; así cada toma vuelve a evaluar el cupo después de confirmar la reserva previa. Esto serializa tomas entre proyectos también.
- `mision_crear` inserta con `ON CONFLICT (idempotency_key) DO NOTHING`, devuelve la fila ganadora y emite `created` únicamente desde la inserción ganadora.
- Codex y todos los comandos git de preparación reciben solo `PATH`, `HOME`, `LANG`, `LC_ALL` y `TERM`. Git conserva acceso a los ayudantes de credenciales de su configuración del sistema. Las pruebas falsas ahora leen su configuración desde archivos del directorio de trabajo.
- Después de preparar el directorio, el despachador ejecuta `mision_latido` justo antes de iniciar Codex. Si el plano de control devuelve cancelación, kill o presupuesto, Codex no arranca y SQL decide el estado final.
- Las suites PostgreSQL derivan sus destinos como `final_c` y `final_x` de `PG_TEST_URL.txt`. Cada prueba elimina y recrea `launch_control`; las bases quedan aisladas entre suites. La URL no se incluye aquí.
- Se añadió [probar_todo.sh](./probar_todo.sh), con los cuatro comandos requeridos en orden y `set -e` para detenerse ante cualquier fallo. Se actualizaron [docs/MISIONES.md](./docs/MISIONES.md) y las pruebas PGlite.

Las suites C y X pasaron tres ejecuciones consecutivas cada una; la corrida final de `probar_todo.sh` añadió una cuarta ejecución exitosa de cada suite.

## Matriz de pruebas

| Prueba | Resultado | Qué no cubre |
|---|---|---|
| E1 — SIGKILL del agente | PASA | Recuperación ante caída del host completo. |
| E2 — reinicio del despachador | PASA | Reinicio coordinado del host o del servicio real. |
| E3 — dos tomas `--once` | PASA | Coordinación entre regiones o servidores PostgreSQL distintos. |
| E4 — fence de intento anterior | PASA | Pérdida o corrupción física de la base. |
| E5 — reintento conserva archivos y diagnóstico | PASA | Artefactos mayores que los límites configurados. |
| E6 — cancelación mata el grupo | PASA | Señales y cgroups de systemd en producción. |
| E7 — presupuesto bloquea y factura | PASA | Facturación externa o tokens reales de Codex. |
| E8 — desconexión temporal y permanente | PASA | Fallos de red con el servicio instalado en producción. |
| E9 — kill global | PASA | Cambios de kill simultáneos en un clúster distribuido. |
| E10 — servicio completa tres misiones | PASA | Codex real y sandbox bajo systemd. |
| C1 — carga idempotente, permisos y RLS | PASA, 4/4 corridas | Roles y políticas de una instalación de producción. |
| C2 — 20 competidores, 30 rondas | PASA, 4/4 corridas | Carga sostenida a escala de producción. |
| C3 — 50 misiones, 8 workers | PASA, 4/4 corridas | Fallos de nodos PostgreSQL o failover. |
| C4 — `max_parallel=2` bajo carrera | PASA, 4/4 corridas | Rendimiento con tomas serializadas globalmente. |
| C5 — fence antiguo pierde la carrera | PASA, 4/4 corridas | Particiones de red prolongadas. |
| C6 — recuperación concurrente de leases | PASA, 4/4 corridas | Recuperación desde respaldos. |
| C7 — tres despachadores reales de prueba | PASA, 4/4 corridas | Binario Codex real, unit y sandbox de systemd. |
| X1 — idempotencia, 10 conexiones × 20 llaves | PASA, 4/4 corridas | Conflictos con sistemas externos de idempotencia. |
| X2 — presupuesto concurrente y kill por proyecto | PASA, 4/4 corridas | Consumo de tokens reportado por Codex real. |
| X3 — proyectos y entorno del hijo | PASA, 4/4 corridas | Clone/fetch real con ayudantes de credenciales instalados. |
| X4 — kill entre toma y arranque | PASA, 4/4 corridas | Un kill que llegue después de la consulta previa al arranque. |

## Salida real de `probar_todo.sh`

```text
OK db/schema_base.sql
OK db/missions.sql
OK db/missions.sql
{ '?column?': 'TODAS LAS PRUEBAS OK' }
OK db/missions_test.sql
test_cancel_kills_process_group (test_dispatcher.DispatcherTests.test_cancel_kills_process_group) ... ok
test_failure_is_error_with_diagnosis (test_dispatcher.DispatcherTests.test_failure_is_error_with_diagnosis) ... ok
test_missing_codex_is_blocked (test_dispatcher.DispatcherTests.test_missing_codex_is_blocked) ... ok
test_missing_or_invalid_sandbox_is_blocked (test_dispatcher.DispatcherTests.test_missing_or_invalid_sandbox_is_blocked) ... ok
test_startup_guard_rejects_bypass_string_in_source (test_dispatcher.DispatcherTests.test_startup_guard_rejects_bypass_string_in_source) ... ok
test_startup_guard_rejects_unsafe_environment (test_dispatcher.DispatcherTests.test_startup_guard_rejects_unsafe_environment) ... ok
test_stop_does_not_take_mission (test_dispatcher.DispatcherTests.test_stop_does_not_take_mission) ... ok
test_success_and_prompt_context_and_redaction (test_dispatcher.DispatcherTests.test_success_and_prompt_context_and_redaction) ... ok
test_termination_retries_three_times_and_reports_final_error (test_dispatcher.DispatcherTests.test_termination_retries_three_times_and_reports_final_error) ... ok
test_timeout_kills_process_group (test_dispatcher.DispatcherTests.test_timeout_kills_process_group) ... ok

----------------------------------------------------------------------
Ran 10 tests in 5.960s

OK
test_C1_idempotent_load_and_privileges_rls (tests.test_concurrencia_pg.PostgreSQLConcurrency.test_C1_idempotent_load_and_privileges_rls) ... ok
test_C2_single_mission_20_racers_30_rounds (tests.test_concurrencia_pg.PostgreSQLConcurrency.test_C2_single_mission_20_racers_30_rounds) ... ok
test_C3_50_missions_8_workers_drain_without_duplicates (tests.test_concurrencia_pg.PostgreSQLConcurrency.test_C3_50_missions_8_workers_drain_without_duplicates) ... ok
test_C4_max_parallel_never_exceeds_two (tests.test_concurrencia_pg.PostgreSQLConcurrency.test_C4_max_parallel_never_exceeds_two) ... ok
test_C5_old_fence_loses_race (tests.test_concurrencia_pg.PostgreSQLConcurrency.test_C5_old_fence_loses_race) ... ok
test_C6_recover_same_expired_leases_concurrently (tests.test_concurrencia_pg.PostgreSQLConcurrency.test_C6_recover_same_expired_leases_concurrently) ... ok
test_C7_three_real_dispatchers (tests.test_concurrencia_pg.PostgreSQLConcurrency.test_C7_three_real_dispatchers) ... ok

----------------------------------------------------------------------
Ran 7 tests in 31.125s

OK
test_X1_idempotency_same_key_race_10_connections_20_rounds (tests.test_extras_pg.ExtrasPostgresTests.test_X1_idempotency_same_key_race_10_connections_20_rounds) ... ok
test_X2_concurrent_budget_accounting_and_project_scoped_stop (tests.test_extras_pg.ExtrasPostgresTests.test_X2_concurrent_budget_accounting_and_project_scoped_stop) ... ok
test_X3_project_isolation_and_child_environment (tests.test_extras_pg.ExtrasPostgresTests.test_X3_project_isolation_and_child_environment) ... ok
test_X4_kill_after_take_before_exec_blocks_without_starting_agent (tests.test_extras_pg.ExtrasPostgresTests.test_X4_kill_after_take_before_exec_blocks_without_starting_agent) ... ok

----------------------------------------------------------------------
Ran 4 tests in 7.964s

OK
```

## Pendiente de probar

- Codex real.
- Sandbox bajo systemd.
- Base de producción.
