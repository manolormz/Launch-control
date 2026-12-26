# Autenticación MCP

## OAuth y almacenamiento

`PostgresOAuthStore` implementa el contrato de `MemoryOAuthStore` contra `STORE_URL` usando exclusivamente `/usr/bin/psql`, `shell=False`, timeout y SQL constante con variables psql (`:'nombre'`). Los bearer tokens y códigos solo se devuelven al cliente; PostgreSQL conserva sus hashes SHA-256. Los códigos se consumen con `UPDATE ... RETURNING`, los refresh rotan en una función SQL bloqueada por fila, y la reutilización revoca toda la familia. Los operadores inactivos no autentican access ni refresh tokens. Los intentos y nonces CSRF son persistentes; el registro de clientes usa bloqueo asesor para hacer cumplir el máximo en paralelo. `db/mcp_oauth.sql` es idempotente y deja permisos a `lc_mcp` solo si el rol existe.

## Integración de arranque

En `mcp/main.py`, importar `PostgresOAuthStore` y pasar `oauth_store=PostgresOAuthStore()` a `serve`; en la firma `serve` de `mcp/server.py`, añadir el parámetro opcional `oauth_store=None` y crear `OAuthServer(oauth_store, public, allowed_redirects=...)` en vez de `MemoryOAuthStore`. El proceso debe tener `STORE_URL`, `LC_MCP_PUBLIC_URL` y una clave aleatoria de al menos 32 bytes en `LC_MCP_STATE_KEY`. La clave se comparte entre instancias y reinicios y no se escribe en logs.

Línea de integración en `mcp/main.py`: cambiar la llamada de arranque a `serve("127.0.0.1", int(os.environ.get("LC_MCP_PORT", "8765")), app, oauth_store=PostgresOAuthStore())`. En `mcp/server.py`, usar el argumento recibido para construir `OAuthServer(oauth_store, public, allowed_redirects=redirects)`.

La llamada concreta del constructor es:

```python
from .oauth_pg import PostgresOAuthStore
# dentro de serve(...):
oauth = OAuthServer(PostgresOAuthStore(), public, allowed_redirects=redirects)
```

La integración HTTP queda en `mcp/server.py` (archivo fuera del alcance de esta entrega): en GET `/authorize`, después de `csrf = oauth.begin(...)`, añadir `Set-Cookie: ` + `oauth.csrf_cookie_header(csrf)`. En POST `/authorize`, antes de `oauth.authorize_post(...)`, exigir `oauth.verify_csrf_cookie(self.headers.get("Cookie", ""), form.get("csrf", ""))`; ante false responder 400. La cookie usa `Secure`, `HttpOnly`, `SameSite=Strict`, ruta `/authorize`, firma HMAC, diez minutos y nonce de un solo uso persistido. El valor oculto del formulario debe coincidir con la cookie.

## Redirect URIs

Por defecto solo se acepta exactamente `https://chatgpt.com/connector_platform_oauth_redirect`. Se pueden añadir URI completos exactos con `LC_MCP_OAUTH_REDIRECTS`, separados por comas; no se permiten dominios o prefijos. La documentación oficial de Anthropic confirma OAuth para su MCP Connector y que el cliente API gestiona la obtención/renovación del token, pero no especifica callback universal; por eso los callbacks Claude no se activan por defecto. [Documentación oficial Anthropic MCP Connector](https://docs.anthropic.com/en/docs/agents-and-tools/mcp-connector).

El callback ChatGPT está documentado como `https://chatgpt.com/connector_platform_oauth_redirect`. [OAuth y callbacks OpenAI](https://developers.openai.com/plugins/build/auth).

## Flujo y límites

El servidor publica metadata OAuth, DCR, authorization code + PKCE S256, códigos de 60 s, access de 15 min y refresh de 30 días con rotación. `LC_MCP_PUBLIC_URL` define issuer y prefijo HTTPS público. La identidad sale solo del token personal comprobado por hash en `launch_control.mcp_operators`; no se acepta identidad desde argumentos MCP. Nada de SQL, comandos, rutas o credenciales libres. No se implementan cuentas, Workday ni contraseñas.

Los errores no contienen tokens, hashes ni código. Se auditan solo resultados de herramientas ya saneados; el flujo OAuth no escribe credenciales en auditoría. Static bearer continúa apagado salvo configuración deliberada.
