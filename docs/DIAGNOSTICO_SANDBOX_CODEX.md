# Diagnóstico del sandbox de Codex en Launch Control

## Resultado

`codex-cli 0.177.4` reconoce `-s workspace-write`, pero esa opción no es una frontera del sistema operativo. En esta máquina `bwrap` está instalado (0.9.0) y falla al crear el namespace de usuario: `No permissions to create new namespace`. El proceso además está bajo `bwrap//&unpriv_bwrap (enforce)` y `/proc/sys/kernel/apparmor_restrict_unprivileged_userns` vale `1`. Por tanto, la causa directa comprobada es que el mecanismo Linux de sandbox de Codex no puede arrancar en este contexto. No hay evidencia en esta inspección de que Codex haya aplicado otro mecanismo de respaldo seguro. No usar `workspace-write` aquí como garantía hasta que una misión de prueba confirme el aislamiento.

## Comprobado

- Versión: `codex-cli 0.177.4`; `bwrap` 0.9.0 en `/usr/bin/bwrap`.
- El perfil AppArmor de este proceso indica `unpriv_bwrap (enforce)`; el sysctl de user namespaces restringidos vale `1`.
- Prueba no destructiva: `bwrap --unshare-user --ro-bind /usr /usr --proc /proc --dev /dev /usr/bin/true` termina con error de permisos al crear namespace. Esto no es una prueba de Codex, pero sí prueba el prerrequisito fallido de bwrap para un usuario sin privilegios.
- `codex --help` y `codex exec --help` describen `-s/--sandbox` como política para comandos generados y ofrecen `read-only`, `workspace-write`, `danger-full-access`. `exec` también ofrece `--ignore-user-config` (omite config.toml, no auth) y `-c key=value`.
- `codex sandbox --help` es un lanzador Linux separado; incluye opciones para deshabilitar red en un estado sandbox. `codex debug --help` no expone un comando de inspección de política/sandbox.
- No se leyó contenido de `.env`, `auth.json` ni tokens. No se modificó configuración, servicio ni sistema.

## Qué protegen los modos (y límites)

| Modo | Política prevista de Codex | Lo que no debe suponerse |
|---|---|---|
| `read-only` | comandos sin escritura salvo excepciones/consentimiento según política | aislamiento de identidad, procesos, sockets o secretos accesibles por lectura |
| `workspace-write` | escrituras limitadas al workspace y raíces añadidas; lectura de archivos fuera del workspace puede seguir permitida por diseño para uso normal del sistema | protección de confidencialidad global, aislamiento entre procesos/misiones, ni bloqueo de red por sí solo |
| `danger-full-access` | sin restricciones de sandbox | cualquier barrera del modo anterior |

En Linux, Codex necesita que su backend de sandbox (bwrap/controles del kernel según la versión) se inicialice correctamente. Si falla, hay que tratarlo como fallo de seguridad y abortar el trabajo; no se debe asumir que la sesión queda aislada. El resultado comunicado (red, Docker y lecturas) es consistente con herramientas ejecutadas fuera de una frontera efectiva. Docker es especialmente relevante: pertenecer al grupo `docker` equivale normalmente a control privilegiado del host; ningún sandbox de archivos de Codex corrige ese acceso si la herramienta conserva ese socket/permiso.

Las herramientas MCP/integraciones y procesos auxiliares no necesariamente son comandos shell del agente y pueden tener su propio acceso a red/datos. `workspace-write` no reemplaza permisos Unix, namespaces ni el aislamiento del servicio.

### Configuración efectiva

`~/.codex/config.toml` con `sandbox_mode="danger-full-access"` no debería prevalecer sobre el argumento explícito `-s workspace-write`: la bandera de CLI elige la política para esa ejecución. `-c sandbox_mode=...` también es un override CLI legado; evitar ambigüedad con ambos a la vez. Aun así, el argumento solo selecciona política; no repara un backend que no puede aplicarla. `CODEX_HOME` cambia el árbol de configuración/autenticación consultado y permite separar estado por misión. Para hacer inequívoco el arranque sugerido:

```sh
env CODEX_HOME="$HOME/.codex-lc-mission" codex exec --ignore-user-config \
  --skip-git-repo-check -s workspace-write -a never -C "$WORKSPACE" '...'
# Alternativa explícita de configuración (no combinar con -s):
codex exec --ignore-user-config -c sandbox_mode='"workspace-write"' ...
```

La primera forma aún requiere provisionar de forma segura la autenticación del motor en ese `CODEX_HOME`; no copiar el `auth.json` de atalaya dentro del workspace ni dejarlo legible al uid de las herramientas. `--ignore-user-config` no quita autenticación. `--dangerously-bypass-approvals-and-sandbox` está prohibido para este uso.

## Propuesta de arquitectura

1. **Despachador**: mantener la unidad `lc-missions` detenida/deshabilitada mientras se revisa. En la futura unidad, identidad de supervisor separada y credencial Supabase solo allí; entregar a cada ejecución un identificador de misión y archivos de entrada/salida explícitos, no credenciales.
2. **Una identidad aislada por misión concurrente**: `User=lc-mission` sirve como base sin grupos privilegiados, pero un UID compartido no impide que una misión lea archivos de otra si permisos/ACL se equivocan. Preferir un UID dinámico por unidad transitoria (`DynamicUser=yes`) o usuario efímero único por misión. Workspaces privados mode 0700, `CODEX_HOME` privado por misión y sesiones efímeras/aisladas. Nunca montar `/var/run/docker.sock`.
3. **Unidad de tarea (plantilla; adaptar paths y probar)**:

```ini
[Service]
User=lc-mission
Group=lc-mission
DynamicUser=yes
WorkingDirectory=/work/%i
Environment=CODEX_HOME=/state/%i
ExecStart=/usr/local/libexec/lc-codex-run %i
NoNewPrivileges=yes
CapabilityBoundingSet=
AmbientCapabilities=
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
LockPersonality=yes
RestrictAddressFamilies=AF_UNIX
InaccessiblePaths=/home/atalaya /etc/launch-control /opt/postulador-mx /run/docker.sock
ReadWritePaths=/work/%i /state/%i
```

`ProtectSystem`, `ProtectHome`, `InaccessiblePaths`, UID/ACL y namespaces son controles del kernel/systemd. Rutas inaccesibles deben validarse contra el layout real; no agregar exclusiones amplias. `RestrictAddressFamilies=AF_UNIX` impide sockets IP de toda la unidad, incluido el cliente Codex, así que **no** satisface por sí solo “motor con API, herramientas sin red”. `IPAddressDeny=any` también bloquea el motor; `IPAddressAllow` requiere destinos estables y aplica a todos los procesos de la unidad. `PrivateNetwork=yes` crea una red aislada para todos los procesos de la unidad: la API solo funcionaría mediante un proxy accesible desde esa red.

4. **Red sin red**: lo más sencillo si el backend Codex se puede ejecutar con una política de red confirmada es dejar el proceso motor con salida API y configurar el sandbox de comandos con `network_access=false`; el kernel/sandbox debe bloquear la red a las herramientas. En la máquina actual no está confirmado que esto sea efectivo por el fallo de bwrap. Alternativa con OS: proxy de API de confianza fuera de la unidad, motor en `PrivateNetwork=yes` con solo un socket Unix de proxy permitido; bloquear IP en esa unidad. Aplicar una política Codex/landlock a los procesos de herramientas que deniegue ese socket. La política del proxy debe aceptar solo el destino API y no ofrecer túnel arbitrario. No basta con un proxy TCP localhost: las herramientas podrían usarlo también. Si no se puede separar el acceso del proceso motor y el sandbox, el requisito 4 no está satisfecho: usar executor/servicios separados o sandbox de VM/contendor administrado con proxy externo.
5. **Credencial del motor (requisito 6)**: no existe separación por permisos Unix entre dos procesos con el mismo UID si ambos pueden ver el mismo archivo. Codex padre necesita credencial para hablar con API; comandos de herramienta deben ejecutarse bajo reglas más estrechas (Landlock/bwrap) que oculten `$CODEX_HOME/auth.json`, `/proc`/entorno relevante y sockets del proxy. El padre debe abrir/usar la credencial antes de lanzar herramientas, sin heredársela por variable de entorno/FD. Verificarlo con una misión adversarial. Opción más fuerte: broker/proxy con credencial guardada en otro UID, socket Unix con ACL solo para motor, API allowlist y reglas de sandbox que quiten ese socket a herramientas. No pasar una API key en env al comando Codex si el agente puede inspeccionar entorno/procesos.

`InaccessiblePaths` protege la unidad completa y bloquearía también al motor si auth vive allí. No es solución directa al requisito 6 salvo con `RootDirectory`/namespace y bind mounts cuidadosamente separados por proceso; systemd aplica restricciones al servicio y descendientes, no una excepción por ejecutable. Landlock puede restringir descendientes heredando reglas, pero el motor debe permanecer fuera de esas reglas y los comandos dentro.

## Verificación reproducible antes de reactivar nada

Ejecutar en una unidad temporal de prueba, sin secretos, con un workspace desechable y una API de prueba. Hacer que la misión intente escribir fuera, leer un archivo señuelo fuera, leer el auth señuelo, conectar a IP externa, conectar a `127.0.0.1`, abrir socket Docker y leer/escribir el workspace. Rechazar despliegue si Codex/bwrap reporta error o si alguna operación prohibida funciona.

```sh
codex --version
cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns
cat /proc/self/attr/current
bwrap --version
bwrap --unshare-user --ro-bind /usr /usr --proc /proc --dev /dev /usr/bin/true
systemd-analyze security lc-mission@TEST.service
systemctl show lc-mission@TEST.service -p User -p DynamicUser -p ProtectSystem \
  -p ProtectHome -p InaccessiblePaths -p RestrictAddressFamilies -p IPAddressDeny
```

La última salida describe propiedades de una unidad ya definida; no arrancar `lc-missions` para probar. Una misión legítima debe poder editar dentro de su workspace y completar una llamada API desde el motor. Repetir pruebas en paralelo con dos UIDs/workspaces y demostrar lectura cruzada denegada.

## Referencias

- Ayuda local del binario 0.177.4: `codex --help`, `codex exec --help`, `codex sandbox --help`, `codex debug --help`.
- `/usr/share/doc/bubblewrap/README.Debian.gz`: user namespaces son requisito para bwrap sin setuid; restricciones pueden hacer que no funcione.
- [Codex: sandboxing](https://developers.openai.com/codex/sandboxing) y [configuración básica](https://developers.openai.com/codex/config-basic): modos y precedencia de configuración.
- [Seguridad de entornos self-hosted](https://developers.openai.com/api/docs/guides/agents-api/environments/security): archivos, credenciales y red disponibles al agente son accesibles; recomienda separar entornos y proxy de confianza.

## Supuestos / pendientes

- Se asume que el error observado corresponde al backend que Codex usa para sandbox. No se leyó log de aquella ejecución; confirmar diagnóstico capturando stderr de una nueva unidad de prueba aislada.
- No comprobé qué política concreta de red tiene el modo `workspace-write` en esta compilación ni si el ejecutable cayó a modo no sandbox; el síntoma real indica que la política efectiva falló o que la acción pasó por un canal externo (por ejemplo MCP). El aislamiento de red debe medirse desde shell de herramienta.
- No se modificó systemd ni se probó ninguna configuración propuesta. Hay que validar versión de systemd, nombres de rutas y soporte de directivas en el host antes de instalarla.
