# Entrega: aislamiento de misiones

## Cambios

- `lc-missions` conserva Supabase y llama a un cliente de socket. El servicio mantiene `NoNewPrivileges=true`.
- Un broker root socket-activated valida el protocolo `run/stop`, IDs numéricos y enums. Evita sudoers/polkit
  de ámbito amplio y nunca recibe prompts en argumentos.
- Por misión, el broker crea `/var/lib/lc-mission/work/m<id>-a<n>` con modo `0700`, inicia una unidad transitoria
  con `DynamicUser=yes` y monta solo esa carpeta en `/mission`. Oculta `/var/lib/lc-mission`, `/home`, `/opt`,
  `/etc/launch-control`, Docker y el socket del broker. Cada misión concurrente recibe UID de host distinto.
- Las unidades usan `NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, `PrivateDevices`,
  grupos suplementarios vacíos, límites de memoria/CPU/tareas/tiempo, `KillMode=control-group` y filtro IP.
- Prompt, reporte, `out.txt`, bitácora y cambios del worktree regresan al despachador; solo él llama a Supabase.
- Se actualizan deploy y reversa. El despliegue normal deja `lc-missions.service` sin iniciar ni habilitar.
- Se añade `tests/aislamiento.md` con canarios, intentos de escape y caso legítimo.

## Autenticación y red

systemd carga `auth.json` como credencial del unit y Codex apunta su `CODEX_HOME` al directorio de credenciales.
Las herramientas no pueden abrir el auth.json original de atalaya. No se puede ocultar la copia a herramientas
que comparte UID/proceso con Codex: la herramienta puede leer el directorio de credenciales. Mitigación: token
dedicado de privilegios/presupuesto mínimos y rotación. Una garantía completa requiere soporte de Codex para un
broker de auth separado del proceso de herramientas.

Con `network=false`, el cgroup permite solo IPs resueltas de endpoints de Codex y el resolver del host; el resto
queda denegado. El motor conserva API y DNS; herramientas heredan esas excepciones limitadas. `network=true`
permite salida general. La allowlist se vuelve a resolver por misión, pero un cambio de DNS durante una misión
puede requerir reinicio.

## Verificación

- `python3 -m py_compile bin/lc-missions bin/lc-mission-exec bin/lc-mission-client`: ejecutado.
- `python3 -m unittest tests.test_dispatcher tests.test_e2e tests.test_escenarios`: 23 pruebas aprobadas.
- Las pruebas usan el ejecutor simulado `tools/test-mission-exec`; no lanzan systemd ni Codex real.
- No probé unidades systemd transitorias, canarios reales, filtro IP, namespaces, credencial cargada ni permisos
  root porque no tengo root y el despliegue está prohibido en esta sesión. La matriz real está en
  `tests/aislamiento.md`.
