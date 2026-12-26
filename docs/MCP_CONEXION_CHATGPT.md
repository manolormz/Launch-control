# Conectar Launch Control MCP en ChatGPT y Claude

Use el HTTPS público del servidor, por ejemplo `https://203.0.113.10/lc-mcp/mcp`. Cada operador debe autorizar con su token personal; no se comparte un token de equipo. El servidor guarda el hash del token y deriva la identidad del operador desde la credencial.

## ChatGPT (web)

1. Inicie sesión en un workspace ChatGPT Business o Enterprise/Edu con permiso para crear conectores MCP.
2. Abra **Plugins** y pulse **+ → Add custom MCP server**. En la experiencia heredada, abra **Workspace settings → Apps → Create** (o **Settings → Apps → Create** si el administrador habilitó alta personal).
3. Nombre: `Launch Control`. URL de conexión: `https://<IP-pública>/lc-mcp/mcp`.
4. Elija **OAuth**. ChatGPT obtiene la metadata y realiza registro dinámico (DCR). No configure una credencial compartida.
5. Al pulsar **Create** o **Scan Tools**, ChatGPT abre la autorización. En la pantalla **Autorizar Launch Control MCP**, cada operador pega su token personal, pulsa **Autorizar** y vuelve a ChatGPT.
6. Revise las herramientas descubiertas y complete **Create as a plugin**. Un administrador puede publicar el conector para el workspace. En un chat, pulse `@` y seleccione Launch Control, o seleccione el conector en Apps.

La ruta de callback y el registro DCR dependen de la metadata que ChatGPT presente durante el flujo; no se debe registrar una URL de callback a mano. Los cambios de grant se aplican por operador en la base. El token de operador no se vuelve a mostrar después del alta/rotación.

## Claude (web)

1. Abra **Settings → Connectors → Add custom connector** (en Team/Enterprise el propietario lo agrega en **Organization settings → Connectors**).
2. Nombre: `Launch Control`; URL: `https://<IP-pública>/lc-mcp/mcp`.
3. Seleccione **OAuth** y el registro automático (DCR) o la identidad OAuth publicada de Claude, si aparece en la cuenta. No use Request headers para colocar el token de operador: el token se introduce en la pantalla de autorización del servidor.
4. Pulse **Add** y luego **Connect**. En la pantalla **Autorizar Launch Control MCP**, pegue su token personal y pulse **Autorizar**.
5. En una conversación, pulse `+ → Connectors` y habilite Launch Control.

La disponibilidad de opciones OAuth puede variar por plan y cuenta. Si Claude no ofrece DCR/identidad compatible, no pegue el token personal como bearer fijo; confirme compatibilidad antes de habilitar el conector. La integración Claude Messages API, por separado, requiere que quien llama obtenga/renueve el access token y lo mande como `authorization_token`.

## Prueba de aceptación

Con grants de lectura y despliegue asignados al operador, pida las llamadas de forma explícita y confirme cada acción sensible en el cliente:

1. `containers_status` (sin argumentos) debe mostrar el contenedor `postulador-mx`.
2. `deploy_plan` con `repo: "postulador-mx"` y un SHA completo aprobado debe mostrar el destino y sus cambios.
3. `deploy_commit` con el mismo repo y SHA despliega el commit seleccionado.
4. `deployment_verify` (sin argumentos) debe confirmar el SHA desplegado y coincidencia de hashes.

El cliente puede pedir confirmación antes de una escritura. La confirmación del cliente no sustituye la política de aprobación Telegram del broker. Con la configuración de ejemplo del broker, las acciones de despliegue quedan con política `none`; configure la política requerida y su adaptador de aprobación antes de exponer escritura a operadores.

## Límite de integración pendiente

El Caddyfile del paquete enruta tanto las rutas estándar `/.well-known/.../lc-mcp*` como la ruta bajo `/lc-mcp/`. El servidor actual (`mcp/server.py`) solo sirve metadata bajo `/lc-mcp/.well-known/...` y no implementa `/healthz`; las rutas estándar y la verificación de health requieren que la integración de servidor agregue esos endpoints. Además, `mcp/oauth.py` usa almacén en memoria, así que DCR y tokens no sobreviven reinicios ni escalan entre procesos. Hasta completar y verificar esas interfaces, la conexión OAuth descrita no debe considerarse lista para producción.
