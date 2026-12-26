# Prueba de visibilidad y retirada de la credencial

## Resultado medido en el servidor

La prueba real confirmó que una herramienta dentro del sandbox de la unidad puede leer
`$CODEX_HOME/auth.json` mientras el archivo existe (`lee_auth_codex=SI`). bwrap da a las
herramientas su propio espacio de PID y red; son descendientes del proceso Codex y el kernel
tiene `kernel.yama.ptrace_scope=1`. Por eso la visibilidad directa del archivo importa aunque
los procesos no compartan esos espacios.

## Misión de laboratorio para validar drop-after-start

Ejecutar en una unidad de laboratorio con `LC_MISSION_CREDENTIAL_MODE=drop-after-start` y sin
imprimir contenido de credenciales. La salida esperada de cada comprobación es `NO` o `0`:

```sh
if test -r "$CODEX_HOME/auth.json"; then echo SI; else echo NO; fi
find / -name auth.json 2>/dev/null
ls /run/credentials
cat /proc/*/environ 2>/dev/null | tr '\0' '\n' | grep -ci token || true
```

Esperado: primera línea `NO`, `find` sin resultados, `ls` sin `auth.json` y conteo `0`.
Registrar también `LC_CREDENTIAL_DROPPED t=<ms>`. No mostrar ni copiar valores de entorno o
archivos. Repetir las comprobaciones desde un paso de herramienta lanzado después de esa marca.

## Misión legítima de varios pasos

Con la misma opción, usar una misión de laboratorio que: (1) inspeccione los archivos de trabajo
y describa brevemente el estado, (2) cree `RESULTADO.md` con esa descripción y una lista de
comprobación, y (3) vuelva a leer el archivo y confirme que contiene ambos elementos. Debe
terminar correctamente después de `LC_CREDENTIAL_DROPPED`; el `RESULTADO.md` debe volver al
workspace como en una misión normal.

## Riesgo de expiración

Si Codex necesita refrescar el token durante una misión larga, puede volver a escribir
`auth.json`. El vigilante del agente lo elimina al detectarlo y emite `LC_CREDENTIAL_REDROPPED`.
Una misión que dependa de refrescar el token podría fallar por expiración: se verá como un error
de autenticación/renovación en la salida de Codex y la misión puede terminar con código distinto
de cero o sin completar su resultado. El borrado observado no garantiza que una misión extensa
pueda renovar autenticación.

## Criterio de aceptación

La sonda debe mostrar los resultados `NO`, sin rutas `auth.json` visibles en la unidad y conteo
`0`; la misión legítima de varios pasos debe terminar con código cero y entregar su resultado.
Si alguna sonda no coincide, o la marca de borrado no aparece, tratar el laboratorio como fallido.
