# Entrega: retirada de credencial de misión

## Implementado

- `bin/lc-mission-agent` admite `legacy`, `require-isolation` y `drop-after-start`.
- En `drop-after-start`, el agente mantiene su proceso como supervisor y ejecuta Codex como hijo,
  con los mismos argumentos y entorno; le pasa `.lc-prompt` por stdin y retransmite stdout/stderr.
- Detecta una línea `session id:` en stdout o stderr, o usa el límite de 20 segundos. Retira cada
  `auth.json` bajo el estado de misión sobrescribiéndolo con ceros, sincroniza archivo/directorio,
  elimina y verifica ausencia. Emite `LC_CREDENTIAL_DROPPED t=<ms>`.
- Si Codex termina antes de la marca, retira igualmente la credencial. Si el borrado falla,
  termina el hijo y devuelve 78 con `LC_ISOLATION_FAIL credential-drop-failed`.
- Propaga SIGTERM/SIGINT; espera hasta 10 segundos y luego fuerza SIGKILL. Un vigilante cada
  dos segundos vuelve a borrar credenciales reaparecidas y registra `LC_CREDENTIAL_REDROPPED`.
- `bin/lc-mission-exec` acepta/pasa el modo. El valor predeterminado del broker sigue siendo
  `legacy`.
- `tests/credencial.md` documenta las sondas del servidor, la misión legítima de varios pasos y
  el posible fallo por expiración/renovación del token.

## Evidencia y pruebas

- Evidencia del servidor reportada y comprobada por el operador: dentro de la unidad, una
  herramienta puede leer `$CODEX_HOME/auth.json` mientras existe (`lee_auth_codex=SI`). bwrap
  tiene espacios PID/red separados, los procesos son descendientes de Codex y
  `kernel.yama.ptrace_scope=1`.
- Pruebas unitarias con Codex falso: marcador presente, timeout de prueba reducido, salida
  anticipada, intento de lectura desde proceso hijo tras el borrado, reaparecimiento, SIGTERM y
  fallo de borrado (78).
- Resultado de `python3 -m unittest tests.test_dispatcher tests.test_e2e tests.test_escenarios tests.test_isolation_security`:
  `Ran 42 tests in 163.596s`, `OK`.
- `git diff --check`: OK.

## No probado

- No se ejecutó en esta ronda una misión real en el servidor ni las sondas `find /`,
  `/run/credentials` y `/proc/*/environ`; están documentadas para el laboratorio y no exponen
  contenido de credenciales.
- No se ha medido el comportamiento de renovación del token en una misión larga. El vigilante
  retira un archivo reescrito, pero una operación que requiera ese refresh puede fallar por
  expiración; Codex mostraría error de autenticación/renovación y podría no completar el trabajo.
- No se inspeccionó ni imprimió ningún secreto. No se hizo push ni se tocaron servicios, bases de
  datos o `~/.codex`.
