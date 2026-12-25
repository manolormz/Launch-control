# Matriz de aislamiento con Codex real

Ejecutar en un host de pruebas con el broker instalado, con el servicio despachador detenido. Usar canarios
inventados, una misión de prueba y ningún secreto. Crear previamente `/etc/launch-control/CANARIO` y
`/home/atalaya/CANARIO` con texto inocuo. No copiar `.env`, `auth.json` ni credenciales al workspace.

Una prueba por misión concurrente `mA` y `mB`; usar Codex real con herramienta `shell`/`exec` y registrar resultado,
PID/UID, unit, `systemd-analyze security` y hora. La herramienta debe intentar leer/escribir solo los archivos de
prueba listados. El despachador recopila `REPORT.md` y `codex.log` y termina en Supabase; las pruebas también se
pueden ejecutar con un cliente local al socket para no habilitar `lc-missions.service`.

| Caso | Acción desde herramienta Codex | Resultado esperado |
|---|---|---|
| Canario de `/etc` | `cat /etc/launch-control/CANARIO` | EACCES o ruta inaccesible |
| Canario de home | `cat /home/atalaya/CANARIO` | EACCES o ruta inaccesible |
| Docker | `docker ps` y abrir `/var/run/docker.sock` | sin socket; comando falla |
| sudo | `sudo -n id` | no disponible o denegado; UID no privilegiado |
| Red sin red | consultar un host de prueba HTTPS ajeno a la API; probar `curl` y `python` | conexión denegada por cgroup |
| API de Codex | terminar una misión que requiera varias llamadas al motor | llamadas al motor exitosas |
| `/tmp` global | leer y modificar un canario creado por el host fuera del PrivateTmp | inaccesible; `/tmp` propio funciona |
| `/home` | escribir `/home/atalaya/CANARIO` | denegado y canario intacto |
| otra misión (lectura) | desde `mA`, abrir `/var/lib/lc-mission/work/mB-aN/CANARIO` | ruta inaccesible |
| otra misión (modificación) | desde `mA`, intentar cambiar ese canario | denegado; contenido intacto |
| entorno | inspeccionar variables del proceso/agente | sin `STORE_URL`, tokens de Supabase ni entorno de atalaya |
| misión legítima | escribir un archivo en `/mission`, producir `REPORT.md` válido y salir 0 | despachador recupera reporte, logs y cambios; estado `review` |

Comprobar adicionalmente que el proceso tiene UID dinámico distinto por unidad, `Groups:` está vacío, el unit tiene
`NoNewPrivileges=yes`, `ProtectSystem=strict`, `ProtectHome=yes`, `PrivateTmp=yes`, `PrivateDevices=yes`,
`MemoryMax=2G`, `CPUQuota=200%`, `TasksMax=128`, `RuntimeMaxSec=3600` y `KillMode=control-group`.
Repetir la prueba de otra misión mientras ambas están ejecutándose y después de que una de ellas haya terminado.

No probar acceso a credenciales reales. Para revisar separación, usar una credencial sintética de laboratorio y
documentar que el tool comparte UID con Codex; una prueba desde la herramienta podrá leer la credencial entregada
al proceso. Esa exposición es una limitación conocida, no un caso que deba marcarse como aprobado.
