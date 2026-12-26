# Autenticación MCP

Verificación de documentación oficial vigente (26-12-2026): ChatGPT custom MCP admite OAuth, registro CIMD o DCR, conexión sin auth y auth mixta por herramienta. El builder no admite un bearer arbitrario fijo. [Guía de autenticación OpenAI](https://developers.openai.com/plugins/build/auth) y [agregar servidor MCP personalizado](https://developers.openai.com/api/docs/guides/custom-mcp-server).

OpenAI requiere protected resource metadata, metadata del authorization server, PKCE S256 y `WWW-Authenticate` con el metadata URL. El callback estable documentado es `https://chatgpt.com/connector_platform_oauth_redirect`; el callback alterno lleva `{callback_id}` y se muestra en el administrador de la conexión. [OAuth y callbacks](https://developers.openai.com/plugins/build/auth).

La guía oficial de Anthropic describe `authorization_token` para el MCP Connector de Messages API y responsabiliza al cliente API de obtener/renovar OAuth; no ofrece un redirect URI universal para ChatGPT/Claude. [MCP Connector](https://docs.anthropic.com/en/docs/agents-and-tools/mcp-connector). `LC_MCP_OAUTH_REDIRECT_DOMAINS` permite configurar dominios adicionales tras verificar el callback concreto de la integración.

El servidor implementa DCR público, authorization code + PKCE, códigos de 60 s, access de 15 min y refresh rotatorio de 30 días. `LC_MCP_PUBLIC_URL` define el issuer y prefijo HTTPS público. La autenticación personal valida el token de `mcp_operators`; el operador se deriva del token, nunca de argumentos MCP. Static bearer queda apagado salvo `LC_MCP_ALLOW_STATIC_BEARER=1`.

**Límite de implementación:** `mcp/oauth.py` expone almacenamiento in-memory para pruebas. El SQL `db/mcp_oauth.sql` define persistencia, pero no existe adapter Postgres OAuth conectado ni revocación SQL en este commit; por tanto la rotación/revocación OAuth persistente y operación multi-proceso no están listas para producción.
