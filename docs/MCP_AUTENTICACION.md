# Autenticación MCP

El arranque de `mcp.main` construye `PostgresStore(STORE_URL)` y `PostgresOAuthStore(STORE_URL)`; no usa `MemoryOAuthStore` en producción. PostgreSQL conserva clientes, códigos, tokens, nonces CSRF e intentos. Solo se guardan hashes SHA-256 de credenciales bearer. Las consultas son fijas, los datos viajan en variables psql y subprocess usa `shell=False` con timeout.

Flujo: DCR limitado, authorization code de un uso con PKCE S256, access de 15 minutos y refresh de 30 días con rotación. La identidad proviene del token personal consultado en `launch_control.mcp_operators`. Al desactivar o rotar el operador, el trigger revoca tokens y elimina códigos activos.

El formulario `/authorize` entrega nonce firmado HMAC ligado a un cookie `Secure`, `HttpOnly`, `SameSite=Strict`, de 10 minutos. El POST compara cookie con el nonce y luego consume el nonce persistido antes de validar token. `LC_MCP_STATE_KEY` debe contener al menos 32 bytes, permanecer estable entre reinicios y no aparecer en logs.

El callback predeterminado es exactamente `https://chatgpt.com/connector_platform_oauth_redirect`. `LC_MCP_OAUTH_REDIRECTS` permite callbacks completos adicionales separados por coma; no se aceptan patrones de dominio. El issuer y los endpoints salen de `LC_MCP_PUBLIC_URL`, por ejemplo `https://host/lc-mcp`.

La unidad usa el rol ya descrito por `STORE_URL` (`lc_agent`); el instalador no crea roles. `db/mcp_auth.sql` y `db/mcp_oauth.sql` contienen GRANT mínimos si `lc_agent` existe y revocan `PUBLIC`, `anon` y `authenticated` sobre tablas y funciones MCP.
