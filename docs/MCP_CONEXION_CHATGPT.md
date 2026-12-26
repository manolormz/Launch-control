# Conectar Launch Control MCP en ChatGPT

URL del servidor: `https://<dominio>/lc-mcp/mcp`. El servicio escucha solo en `127.0.0.1:8765`; Caddy enruta TLS. El alta OAuth usa DCR, authorization code con PKCE S256 y una credencial personal por operador. La identidad se resuelve desde el token y nunca desde argumentos MCP.

1. En ChatGPT, abra **Settings → Apps → Create** o la pantalla equivalente de conectores MCP del workspace.
2. Agregue `https://<dominio>/lc-mcp/mcp` y seleccione OAuth.
3. En **Autorizar Launch Control MCP**, pegue el token personal entregado al operador. El formulario protege el POST con nonce firmado HMAC, cookie `Secure`, `HttpOnly`, `SameSite=Strict` y consumo único.
4. Revise las herramientas descubiertas y habilite el conector en la conversación.

El callback aceptado por defecto es `https://chatgpt.com/connector_platform_oauth_redirect`. URI completos adicionales se configuran con `LC_MCP_OAUTH_REDIRECTS`, separados por comas. No se aceptan prefijos o dominios como regla general.

## Variables

- `STORE_URL`: base PostgreSQL existente, usada por el rol ya configurado (`lc_agent`).
- `LC_MCP_PUBLIC_URL`: origen HTTPS público, normalmente `https://<dominio>/lc-mcp`.
- `LC_MCP_LISTEN`: listener local `127.0.0.1:8765`.
- `LC_MCP_STATE_KEY`: clave estable aleatoria de al menos 32 bytes para firma CSRF.
- `LC_MCP_OAUTH_REDIRECTS`: lista opcional de callback OAuth exactos.
- `LC_MCP_APPROVAL_POLICY`: objeto JSON por operación MCP (`none`, `peer`, `owner`); sin valor, la política predeterminada es `none`.
- `LC_OPS_SOCKET`: socket Unix del broker, por defecto `/run/lc-ops-broker.sock`.

## Aceptación

Las herramientas `tools/list` incluyen el catálogo núcleo y el catálogo de operaciones, sin nombres repetidos. Revise `docs/MCP_HERRAMIENTAS.md` para entradas, permisos y aprobación. Con la configuración de ejemplo, `deploy_commit`, `rollback` y `service_restart` operan con política `none`; cada acción exitosa inserta una alerta en `launch_control.alerts` y queda auditada. El cliente puede pedir confirmación, pero eso no crea una aprobación del dueño.

El broker rechaza las políticas `peer` o `owner` si no recibe una aprobación durable válida. No se debe cambiar la política a esas modalidades hasta configurar esa ruta. Las herramientas de postulaciones solo leen el JSONL configurado y devuelven campos permitidos, con contacto y domicilio censurados.
