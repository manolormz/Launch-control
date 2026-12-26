# Entrega: aislamiento de misiones

## Cambios

- `lc-mission-exec` solo acepta IDs, modos, sandbox y `max_minutes` entre 5 y 180. La unidad recibe `RuntimeMaxSec=max_minutes*60+60`.
- El broker comprueba que `SOURCE` y el directorio de misión son directorios reales propiedad de `atalaya`. Rechaza identificadores inexistentes y enlaces de entrada que salgan del árbol.
- La unidad usa `DynamicUser=yes` y `StateDirectory=lc-mission-run/<ident>`, sin binds manuales. systemd guarda el estado en `/var/lib/private/lc-mission-run/<ident>`; tras terminar, el broker recoge desde ahí. Cada estado queda con UID dinámico propio y modo 0700.
- Al devolver resultados se copian solo archivos regulares y directorios reales. Se ignoran todos los symlinks, se usa `O_NOFOLLOW` al abrir origen y destino, no se escribe a través de symlinks de destino y se limitan archivos a 10 MiB y total a 50 MiB.
- El despachador abre `REPORT.md`, `out.txt` y `codex.log` sin seguir symlinks y exige archivos regulares.
- `lc-mission-agent` copia `auth.json` de la credencial systemd a `CODEX_HOME` escribible con modo 0600. Siempre pasa `--ignore-user-config` y configura explícitamente `sandbox_workspace_write.network_access` según `offline|network`.
- Antes de Codex, el agente valida UID, grupos, `NoNewPrivs`, rutas ocultas, separación del estado de otras misiones, conectividad offline y nombres de variables sensibles. Cualquier fallo devuelve 78 y `LC_ISOLATION_FAIL <motivo>`.
- El despachador convierte código 78 o ese marcador en `blocked`. La función SQL existente no reintenta `blocked` y registra una alerta `mission_blocked`.
- El broker responde por el socket (`StandardOutput=socket`) y manda errores a journal. Se endureció el servicio y se limitó su conjunto de capacidades.
- Las unidades de misión también ocultan sockets de Docker/containerd y dbus, y activan restricciones de namespaces, kernel, SUID/SGID, personalidad, capacidades y `UMask=0077`.

## Privilegios, credencial y red

El broker requiere root para pedir al system manager unidades `DynamicUser`, controlar su ciclo de vida, acceder a los árboles privados de estado y leer la credencial original protegida de `atalaya`. El cliente del despachador no proporciona comandos, rutas, prompts ni propiedades systemd arbitrarias: envía solo la operación, IDs numéricos, enums y minutos validados. El broker escoge rutas, ejecutable, credencial y propiedades fijas.

La copia de `auth.json` debe estar disponible para Codex. Las herramientas ejecutadas dentro del mismo UID/proceso de Codex pueden leerla: es una limitación conocida. Usar una credencial sintética durante la prueba y un token dedicado de privilegios mínimos en producción.

En `offline`, `IPAddressDeny=any` deja una allowlist de IPs resueltas para los endpoints del motor y los resolvers configurados. Es una mitigación parcial: CDN/DNS pueden cambiar durante una misión y permitir DNS hace posible preguntar al resolver por nombres ajenos. El chequeo TCP a `1.1.1.1:443` mide una ruta pública, pero no demuestra aislamiento de red completo. `network` permite salida general.

## Pruebas ejecutadas

Comando ejecutado:

```text
python3 -m py_compile bin/lc-missions bin/lc-mission-exec bin/lc-mission-agent bin/lc-mission-client
python3 -m unittest tests.test_dispatcher tests.test_e2e tests.test_escenarios tests.test_isolation_security
```

Salida real:

```text
Ran 34 tests in 159.798s

OK
```

Las pruebas nuevas cubren retorno de resultados ante symlinks, límites, rechazo de symlinks de entrada externos, protocolo broker sobre socketpair con main simulado, validaciones de aislamiento, mapeo de código 78 a `blocked` y límites de duración. Las pruebas existentes usan `tools/test-mission-exec` y Codex falso.

## No probado aquí

- No se iniciaron unidades systemd ni el broker instalado, ni se inspeccionó `systemd-analyze security`.
- No se probó con root la propiedad de archivos, `DynamicUser`, `StateDirectory` bajo `/var/lib/private`, credenciales systemd, capabilities o la entrega real del socket.
- No se ejecutó Codex real ni se midieron canarios, namespaces, Docker, sudo, red o concurrencia en host. Los comandos y resultados esperados están en `tests/aislamiento.md`.
