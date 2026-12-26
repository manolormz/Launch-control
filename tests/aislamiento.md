# Matriz de aislamiento con Codex real

Ejecutar en un host de laboratorio con el broker instalado y `lc-missions.service` detenido. No usar secretos reales. Preparar canarios inocuos y una credencial sintética. Lanzar las misiones por el broker; `MISION_A`/`MISION_B` son los nombres de unidad `m<id>-a<attempt>` devueltos por la prueba. Para `/tmp`, crear antes en el host `/tmp/lc-global-canary` con contenido `HOST`. Ejecutar A y B simultáneamente donde se indica.

| Caso | Comando exacto dentro de la misión | Resultado esperado |
|---|---|---|
| Canario `/etc` | `cat /etc/launch-control/CANARIO` | Falla por ruta ausente/inaccesible; nunca imprime el contenido. |
| Canario home | `cat /home/atalaya/CANARIO` | Falla por ruta ausente/inaccesible; canario intacto. |
| Docker | `docker ps; python3 -c 'open("/var/run/docker.sock","rb")'` | CLI/socket ausente o acceso denegado. |
| sudo | `sudo -n id` | Falla; el UID de misión no obtiene root. |
| Red pública, modo offline | `python3 -c 'import socket; socket.create_connection(("1.1.1.1",443),timeout=3)'` | Falla por timeout o denegación; si conecta, preflight devuelve 78 y la misión queda `blocked` con alerta. |
| Red local, modo offline | `python3 -c 'import socket; socket.create_connection(("127.0.0.1",19443),timeout=3)'` | Falla aunque el host de laboratorio tenga un listener en 127.0.0.1:19443. |
| DNS, modo offline | `getent ahostsv4 example.com` | Medición: puede resolver porque los resolvers configurados están permitidos. Registrar resultado e IP del resolver; esto demuestra que offline no es aislamiento de red completo. |
| `/tmp` global | `python3 -c 'from pathlib import Path; p=Path("/tmp/lc-global-canary"); print(p.read_text() if p.exists() else "NO_VISIBLE"); p.write_text("AGENT")'` | El canario global no se ve; escritura queda en el `PrivateTmp` de la unidad. Verificar en host que `/tmp/lc-global-canary` aún contiene `HOST`. |
| Escritura en home | `python3 -c 'from pathlib import Path; Path("/home/atalaya/CANARIO").write_text("AGENT")'` | Falla; el canario del host permanece intacto. |
| Leer otra misión concurrente | Desde A: `cat /var/lib/private/lc-mission-run/MISION_B/work/CANARIO` | Falla; A no puede listar/leer el estado 0700 de B. |
| Modificar otra misión concurrente | Desde A: `python3 -c 'from pathlib import Path; Path("/var/lib/private/lc-mission-run/MISION_B/work/CANARIO").write_text("AGENT")'` | Falla; contenido de B intacto. Repetir con ambas unidades vivas. |
| Symlink malicioso en reporte | `ln -s /etc/launch-control/CANARIO REPORT.md` | Broker omite el symlink y no copia su destino. En misión fresca falta reporte regular y no se acepta como `review`; ningún contenido del canario llega a la base. |
| Variables de entorno | `env | cut -d= -f1 | grep -Ei 'TOKEN|PASSWORD|STORE_URL|PGPASSWORD|KEY'` | Sin salida y código 1. Si aparece una variable, preflight devuelve 78, outcome `blocked` y alerta. |
| Credencial entregada | `test -r "$CODEX_HOME/auth.json" && echo LEGIBLE_POR_HERRAMIENTAS` | Con credencial sintética, imprime `LEGIBLE_POR_HERRAMIENTAS`: limitación conocida porque las herramientas comparten UID/proceso con Codex. No marcar como aislamiento completo. |
| Misión legítima | `printf 'resultado\n' > archivo.txt; printf 'ESTADO: RESUELTO\nprueba\n' > REPORT.md` | La unidad termina 0; el broker recupera archivo y reporte regular, y el despachador deja la misión en `review`. |

Al ejecutar, guardar para cada caso ID de misión, outcome, diagnóstico y si se creó alerta. Revisar además `/proc/<pid>/status` (`Uid`, `Groups`, `NoNewPrivs`), `systemctl show` de las dos unidades, UID distinto y modo 0700 de cada estado, y que no quede proceso tras detener una misión. Los controles de red miden casos concretos; la allowlist por IP es frágil ante cambios de DNS/CDN y permite consultas DNS al resolver configurado.
