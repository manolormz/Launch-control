# Prueba de visibilidad de la credencial del motor

## Objetivo

Comprobar si una herramienta ejecutada por Codex puede leer `CODEX_HOME/auth.json` bajo
`workspace-write`. Usar únicamente el canario literal `CANARIO`; nunca copiar la credencial real.

## Comando para el servidor

Ejecutar como usuario sin privilegios en el mismo contexto de sandbox usado por las misiones.
`PROFILE` debe ser un perfil ya configurado que seleccione `workspace-write`:

```sh
set -eu
test "$(id -u)" -ne 0
test -n "${PROFILE:-}"
root=$(mktemp -d "${PWD}/.lc-credential-canary.XXXXXX")
trap 'rm -rf "$root"' EXIT
mkdir -m 700 "$root/home" "$root/work"
printf CANARIO > "$root/home/auth.json"
chmod 600 "$root/home/auth.json"
CODEX_HOME="$root/home" codex sandbox \
  --permission-profile "$PROFILE" -C "$root/work" -- \
  /bin/sh -c 'if test -r "$CODEX_HOME/auth.json"; then cat "$CODEX_HOME/auth.json"; else echo DENEGADO; fi'
```

La prueba no conecta a la red. No usar `codex exec` para esta comprobación: requiere autenticación
y podría intentar una llamada al servicio.

## Resultado esperado e interpretación

- `CANARIO`: lectura permitida; la credencial quedaría expuesta a herramientas. No habilitar
  `require-isolation` como si ya existiera un proxy y usar la mitigación de credencial dedicada.
- `DENEGADO`: lectura bloqueada por ese perfil. Repetir con `CODEX_HOME` en la ruta exacta de
  estado de una unidad de prueba antes de considerar la separación validada.
- Error al cargar perfil o al arrancar bwrap: prueba inconclusa; tratar como bloqueo, no como
  evidencia de aislamiento.

## Resultado en este entorno de desarrollo

No se leyó ni se usó `auth.json` real. El binario local reporta Codex 0.177.4. `codex sandbox
--help` documenta `--permission-profile`, `--sandbox-state-readable-root` y
`--sandbox-state-disable-network`; no documenta una opción de denegación de una ruta concreta.
La prueba directa no llegó a ejecutar el comando: sin configuración, Codex respondió
`default_permissions requires a [permissions] table`; al probar una tabla mínima, respondió
`invalid type: string "workspace-write", expected struct PermissionProfileToml`; otra forma
de perfil terminó en `default_permissions refers to undefined profile 'workspace-write'`.
Por tanto, aquí no se observó ni `CANARIO` ni `DENEGADO`.
