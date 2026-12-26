# Conectar Launch Control en ChatGPT

## Antes de conectar

El servidor debe estar desplegado en un endpoint HTTPS estable, por ejemplo `https://<host>/lc-mcp/mcp`, y aceptar Streamable HTTP. Crear una credencial estática distinta por operador y conceder grants por proyecto/operación. No compartir token ni pegarlo en prompts, issues o logs. ChatGPT documenta SSE y Streamable HTTP; la autenticación puede ser OAuth, sin autenticación o mixta, y admite credenciales estáticas, CIMD y DCR según la configuración de la conexión.

1. En ChatGPT web, abrir **Plugins** y elegir **+ → Add custom MCP server** (la etiqueta puede variar por plan/versión).
2. Escribir nombre `Launch Control` y la URL HTTPS completa terminada en `/mcp`.
3. Configurar autenticación con la credencial estática individual emitida para ese operador. Si la interfaz solo ofrece OAuth para esa cuenta/plan, no pegar un bearer en otro campo: configurar OAuth 2.1 (Keycloak) como fase posterior.
4. Revisar la advertencia y confirmar la conexión. Inspeccionar que aparecen las cuatro herramientas de lectura con `readOnlyHint: true`.
5. Instalar la conexión y abrir una conversación nueva. Las políticas del plan/workspace pueden limitar quién crea o publica conexiones personalizadas.

Referencias oficiales: [Agregar servidor MCP personalizado](https://developers.openai.com/api/docs/guides/custom-mcp-server), [conectar servidores MCP personalizados en ChatGPT](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt), [conectar y probar un plugin](https://developers.openai.com/plugins/deploy/connect-chatgpt).

## Primera prueba de aceptación: postulador-mx

Solicitar en la conversación: “Consulta el estado del contenedor postulador-mx y dime la versión reportada”. El flujo de aceptación completo después del despliegue será: (1) desplegar un commit aprobado del repo autorizado, (2) consultar `containers_status`/`deployment_verify`, (3) comprobar que el contenedor está healthy/running, (4) consultar la versión y compararla con el SHA/tag desplegado, (5) revisar una fila de `launch_control.audit` que identifique al operador y las llamadas. El despliegue y cualquier reinicio deben obtener aprobación Telegram primero.

Esta entrega solo cubre la lectura MCP `postulador_status`, un ejecutor inyectable que llama `docker inspect` con argv fijo y una prueba simulada. También expone estado de flotas y misiones en el adapter inyectable. No despliega postulador-mx, no consulta Docker/Postgres reales, no implementa `deploy_commit`, `containers_status` completo, salud semántica ni `deployment_verify`, no integra Caddy/TLS/systemd ni almacén persistente de tokens/grants/auditoría. Por eso la prueba operativa completa requiere la siguiente fase de integración; la conexión de ChatGPT no debe considerarse aceptación de producción todavía.
