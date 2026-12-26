# Conectar Launch Control MCP

## ChatGPT (servidor remoto personalizado)

1. Instalar la unidad sin iniciarla, configurar `STORE_URL` y `LC_MCP_PUBLIC_URL=https://<IP-pública>/lc-mcp` en `/etc/launch-control/lc-mcp.env` (modo `0600`).
2. En ChatGPT, abrir **Settings → Apps → Advanced settings**, habilitar developer mode; luego **Create app / Add custom MCP server**, ingresar la URL `/lc-mcp/mcp` y elegir OAuth. Los nombres pueden variar según workspace.
3. ChatGPT consulta metadata y registra su cliente mediante DCR. Al primer uso aparece el formulario Launch Control. Pegar el token personal del operador y autorizar; no compartirlo.
4. Verificar `tools/list` y una lectura permitida. Cada persona usa un token propio.
5. Prueba de aceptación: `deploy_plan` y `deploy_commit` de `postulador-mx` con un SHA permitido; luego `containers_status` y `deployment_verify`. Confirmar alerta al dueño con operador, SHA anterior/nuevo, respaldo y reversa.

Redirect URI estándar OpenAI: `https://chatgpt.com/connector_platform_oauth_redirect`. Si la interfaz muestra callback específico, usar exactamente ese dominio en `LC_MCP_OAUTH_REDIRECT_DOMAINS`.

## Claude

La documentación disponible de Anthropic cubre **Claude API MCP Connector**, no confirma un setup OAuth de usuario en Claude Desktop/web. Para API, obtener el access token mediante el flujo del MCP Inspector (o cliente OAuth compatible) y pasar su valor en `authorization_token`; gestionar refresh antes de cada llamada. URL `https://<IP-pública>/lc-mcp/mcp`. No pegar el token personal del operador en `authorization_token`: es el access token OAuth emitido para ese operador.

Para un producto Claude con OAuth interactivo, registrar únicamente el redirect URI exacto que muestre esa interfaz y añadir su hostname a la allowlist configurable. No hay un callback Anthropic universal publicado en la guía citada.

## Configuración y operación

- `LC_MCP_PUBLIC_URL`: URL HTTPS base con prefijo público, sin slash final.
- `LC_MCP_ALLOW_STATIC_BEARER=1`: compatibilidad opcional con bearer antiguo; default apagado.
- `LC_MCP_OAUTH_REDIRECT_DOMAINS`: hostnames HTTPS extra separados por coma; defaults `chatgpt.com,claude.ai`.
- El fragmento `deploy/Caddyfile.lc-mcp` usa `handle_path` y elimina `/lc-mcp` antes de reenviar a loopback.
- Revisar [MCP_AUTENTICACION.md](MCP_AUTENTICACION.md) antes de habilitar usuarios.

Fuentes: [OpenAI custom MCP](https://developers.openai.com/api/docs/guides/custom-mcp-server), [OpenAI auth](https://developers.openai.com/plugins/build/auth), [Anthropic MCP Connector](https://docs.anthropic.com/en/docs/agents-and-tools/mcp-connector).
