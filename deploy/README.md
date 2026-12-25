# Despliegue del motor de misiones aislado

El despachador `lc-missions` conserva el acceso a Supabase. Habla con el broker root por un socket Unix
`0660 root:atalaya`; el broker valida IDs numéricos y lanza una unidad transitoria con nombre fijo.
Esto conserva `NoNewPrivileges=true` en el despachador y evita sudoers/polkit amplios. El broker solo
acepta `run/stop`, IDs y opciones enumeradas; deriva todas las rutas internamente.

1. Revisa `sudo deploy/aplicar.sh --dry-run`.
2. Con la autorización de despliegue correspondiente, ejecuta `sudo deploy/aplicar.sh`. Instala binarios,
   unidades, crea `/var/lib/lc-mission/work` como `lc-mission:lc-mission` modo `0700`, y habilita el socket.
   No inicia ni habilita `lc-missions.service`.
3. Antes de iniciar el despachador, confirma que `lc-mission` existe sin grupos, que `/home/atalaya/.codex/auth.json`
   es legible por root, y que el kernel/systemd aceptan `IPAddressDeny`, `IPAddressAllow`, `ProtectProc` y credenciales.
   No muestres el archivo de autenticación.
4. Ejecuta las pruebas reales descritas en `tests/aislamiento.md`. El socket broker puede quedar habilitado mientras
   `lc-missions.service` permanece detenido y deshabilitado.
5. El inicio de `lc-missions.service` es un paso operativo aparte. `--arrancar` existe por compatibilidad y lo
   habilita e inicia; no usarlo en un despliegue que deba conservar el estado detenido/deshabilitado.

## Reversa

`sudo deploy/reversa.sh --dry-run` enumera acciones. La reversa autorizada detiene/deshabilita ambos units,
retira los tres binarios y las unidades del broker/despachador. Conserva los datos de misión y las tablas salvo
que se solicite explícitamente `--borrar-datos`. No restaura automáticamente archivos previos; están en el backup
fechado creado por `aplicar.sh`.

## Límite de credenciales y red

systemd entrega `auth.json` como credencial al proceso Codex mediante `LoadCredential`, en un `CODEX_HOME`
privado. Esto evita que el proceso agente lea el `/home/atalaya/.codex/auth.json` original. No es una frontera
contra herramientas que Codex lance: comparten UID, namespace y entorno con el motor, y podrían leer la credencial
del directorio `/run/credentials` o inspeccionar el entorno. La mitigación es usar una credencial dedicada de
alcance y presupuesto mínimos, rotarla y no montar la carpeta de credenciales original. Para separación fuerte
se necesita que Codex soporte un broker de autenticación inaccesible a los procesos tool.

Cada unidad usa `DynamicUser=yes`, por lo que las misiones concurrentes reciben UID de host distintos.
Para misión `network=false`, systemd deniega todas las IP excepto las direcciones resueltas para
`api.openai.com`, `auth.openai.com`, `chatgpt.com` y al resolver configurado, necesarios para Codex. Es una allowlist por IP calculada al iniciar
cada misión. Las herramientas heredan esa excepción: no pueden llegar a internet arbitrariamente, pero técnicamente
podrían conectar a esas IPs o al resolver. Misión `network=true` recibe salida IP general.
