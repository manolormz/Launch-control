# Launch Control OS — arquitectura, brechas y plan

Primer entregable del requerimiento maestro de Manolo (2026-12-25): arquitectura técnica, inventario de brechas,
backlog priorizado, estimación de recursos y plan de implementación. Autor: Claude. Para revisión de Manolo y ChatGPT.

Las cifras de esfuerzo son estimaciones, no compromisos. Lo marcado "verificado" se comprobó contra el servidor
o la base el 2026-12-25; lo demás es diseño.

## 1. Resumen

- Launch Control hoy **regula cuántos agentes corren por flota** y tiene freno, topes, presupuesto y aprobaciones
  por Telegram. No tiene misiones individuales, ni API, ni MCP, ni memoria, ni tablero.
- La brecha que más estorba hoy es una sola: **una IA sin terminal no puede lanzar una misión concreta ni leer su
  resultado**. Por eso el orden es P0 (reconstruible y seguro) → P1 (operaciones tipadas + MCP) → P2 (motor de
  misiones). Lo demás se construye encima.
- Decisión central de diseño: **la base de datos es el plano de control**. Cada operación es una función SQL con
  permisos, auditoría e idempotencia; la API, el MCP, la CLI, Telegram y el tablero son capas delgadas sobre esas
  mismas funciones. Así la paridad entre canales sale del diseño y no de la disciplina.

## 2. Arquitectura propuesta

```
ChatGPT / Claude / otras IA        Telegram        Tablero        CLI
          |                           |               |            |
          +------------ MCP remoto + API REST (misma capa) --------+
                                  |
                 Funciones SQL tipadas  (esquema launch_control)
        permisos por operador y proyecto · idempotencia · auditoría · nivel de riesgo
                                  |
   Tablas: operadores, proyectos, workers, flotas, misiones, intentos, eventos,
           claims, presupuestos, aprobaciones, auditoría, memoria
                                  |
              Despachador en cada worker (servicio systemd)
     toma misiones con lease · crea worktree · corre el agente en sandbox
     reporta latido, log y resultado · respeta kill, topes y presupuesto
                                  |
                  Codex · Gemini · otros motores
```

Decisiones y por qué:

| Decisión | Razón |
|---|---|
| Postgres (Supabase) como plano de control | Ya es donde viven flotas, flags y aprobaciones; las dos IA ya tienen conector SQL. |
| Operaciones como funciones `SECURITY DEFINER` con verificación de operador | Un cliente no puede saltarse permisos ni auditoría escribiendo tablas a mano. |
| Despachador que **jala** trabajo (no recibe comandos) | Funciona con el worker detrás de un firewall, sobrevive reinicios y escala a varios servidores. |
| Sin shell arbitrario en la API | Las operaciones de infraestructura son un catálogo cerrado (reiniciar servicio X, ver log Y). La terminal libre queda como herramienta del integrador, con aprobación. |
| Agentes con sandbox y sin llaves de producción | Hoy corren con `--dangerously-bypass-approvals-and-sandbox` y token de GitHub amplio (verificado). Se corrige en P0. |
| MCP y REST generados del mismo catálogo de herramientas | Una herramienta se declara una vez: nombre, esquema, permisos, riesgo, tiempo máximo, si pide aprobación. |

Pendiente de verificar antes de construir P1: requisitos actuales de autenticación de los conectores remotos de
ChatGPT y de Claude (OAuth, descubrimiento, transporte). No se asume compatibilidad; se prueba desde cada cliente.

## 3. Inventario de brechas

| Capacidad | Hoy | Brecha |
|---|---|---|
| Flotas: subir, bajar, apagar | Funciona por SQL, CLI y Telegram (verificado: 11 flotas, todas apagadas) | Sin permisos por operador; cualquiera con SQL cambia cualquier flota. |
| Freno global y por proyecto | Funciona | Sin freno por agente. |
| Presupuesto | Agente-minutos por día con paro automático (verificado) | No mide tokens ni costo; sin proyección. |
| Aprobaciones del dueño | Funcionan por Telegram | Nada obliga a pedirlas; depende de que la misión lo diga. |
| Misiones individuales | No existen. Una flota repite un solo archivo de misión | Motor completo: cola, estados, intentos, reintento con diagnóstico, cancelación. |
| Resultados y logs | Archivos sueltos en el servidor | No consultables sin terminal. |
| Reasignación de fallos | Por convención en el texto de la misión (issues + claims) | Sin mecanismo; nadie detecta ciclos improductivos. |
| Aislamiento de agentes | Worktree por agente | Sandbox apagado y credenciales amplias. |
| API / MCP | No existen | Todo P1. |
| Repo = producción | Parcial. Faltan lanzadores, 3 misiones, `lc-budget`, `lc-notify`, `lc_sql`, 3 servicios y 9 configuraciones; `schema.sql` difiere de la base real (verificado) | Reconciliar y versionar. |
| Varios servidores | Un solo worker | Registro de workers y despacho por capacidad. |
| Memoria compartida | No existe (hay `AGENTS.md` y documentos sueltos) | P4. |
| Observabilidad | Latidos por flota, alertas, janitor de disco | Sin métricas por agente ni por misión. |
| Tablero | No existe | P5. |
| Respaldo y recuperación | Sin procedimiento probado | P6. |

Hallazgos de hoy que entran a P0:

1. `bin/lc-supervisor` y `bin/lc-notify` tienen la palabra `continve` donde debe decir `continue` (verificado en el
   servidor): con el archivo STOP presente, el supervisor no salta la vuelta como se pretendía.
2. `lc-notify` usa columnas del esquema viejo en parte de sus consultas; ChatGPT lo documentó en el PR #2.
3. `lc status` se queda colgado cuando se invoca desde la cola de comandos.
4. Hay un token de GitHub de alcance amplio en el servidor que todos los agentes heredan.

## 4. Backlog priorizado

### P0 — Reconstruible y seguro (antes de encender cualquier flota)

| # | Trabajo | Aceptación |
|---|---|---|
| 0.1 | Subir al repo todo lo que corre en el servidor, sin secretos | Un servidor nuevo se levanta solo con el repo más los `.env`. |
| 0.2 | `db/schema.sql` igual a la base real; revisar y fusionar PR #2 | `schema.sql` aplicado en una base vacía da las mismas columnas que producción. |
| 0.3 | Agentes con sandbox encendido y token de GitHub limitado al repo de su flota | Un agente no puede escribir fuera de su worktree ni en otro repo. |
| 0.4 | Corregir `continve`, el cuelgue de `lc status` y las consultas viejas de `lc-notify` | Prueba de cada uno. |
| 0.5 | Repo `postulador-mx` creado y flotas `postulador-dev` / `rev-postulador` probadas con 1 agente | Un PR real abierto y revisado por la flota revisora. |

### P1 — Operaciones tipadas y acceso desde chat

| # | Trabajo | Aceptación |
|---|---|---|
| 1.1 | Tabla de operadores (`claude`, `chatgpt`, `manolo`…) y permisos por proyecto | Una llamada sin operador válido o sin permiso se rechaza y queda auditada. |
| 1.2 | Funciones SQL: estado, proyectos, workers, flotas (listar, crear, cambiar, encender, apagar), presupuesto, aprobaciones, salud | Cada una con prueba y fila en auditoría. |
| 1.3 | Catálogo de herramientas con esquema, riesgo y necesidad de aprobación | El catálogo se consulta por SQL y por MCP. |
| 1.4 | Servidor MCP remoto + REST sobre esas funciones | ChatGPT y Claude, cada uno desde una conversación nueva, enumeran herramientas y encienden y apagan una flota de prueba. |

### P2 — Motor de misiones

| # | Trabajo | Aceptación |
|---|---|---|
| 2.1 | Tablas `misiones`, `intentos`, `eventos`; estados queued → assigned → running → review → completed, más blocked, retrying, failed, cancelled | Transiciones inválidas se rechazan. |
| 2.2 | Despachador en el worker: lease con vencimiento, latido por agente, log y reporte guardados en la base | Matar el despachador a media misión no la pierde ni la duplica. |
| 2.3 | Reintento con el diagnóstico del intento anterior, tope de reintentos, clasificación del error, escalamiento al dueño | Una misión que falla dos veces igual se detiene y avisa por Telegram. |
| 2.4 | Cancelación y verificación de que no quedan procesos huérfanos | `cancel` deja 0 procesos del intento. |
| 2.5 | Revisión independiente obligatoria antes de `completed` | El autor de un intento no puede aprobarlo. |

### P3 a P6

| Fase | Contenido | Nota |
|---|---|---|
| P3 | Catálogo de operaciones de infraestructura: servicios, contenedores, logs, despliegue y rollback, GitHub (PR, revisión) | Catálogo cerrado; lo irreversible pide aprobación. |
| P4 | Memoria por proyecto, métricas por misión y agente, costo medido contra estimado | La memoria empieza como documentos versionados con búsqueda de texto. |
| P5 | Tablero web y móvil sobre la misma API; resumen diario por Telegram | Ninguna acción exclusiva del tablero. |
| P6 | Segundo worker, respaldos, prueba de restauración, RPO y RTO escritos | |

## 5. Qué no entra, o entra con límites

- **Terminal libre para cualquier IA.** Se ofrece un catálogo de operaciones, no un shell. Una terminal sin
  restricción convierte cualquier texto que un agente lea en una orden posible sobre el servidor.
- **Administración de secretos desde el chat.** Las IA manejan referencias y rotaciones solicitadas; los valores
  nunca pasan por una conversación.
- **Saltar protecciones de terceros.** Captcha, bloqueos anti-bot y límites de consulta se respetan en todas las
  misiones, igual que hoy.
- **Límites de cada cliente.** Si ChatGPT o Claude no permiten cierto tipo de conector u operación, se documenta
  en la matriz de cobertura como "bloqueada por dependencia externa".

## 6. Estimación de recursos

| Fase | Agentes en paralelo | Duración estimada | Riesgo principal |
|---|---|---|---|
| P0 | 2 a 3 | 2 a 3 días | Reconciliar el esquema sin romper el bot de Telegram. |
| P1 | 3 a 4 | 1 a 2 semanas | Autenticación del MCP remoto en cada cliente. |
| P2 | 4 a 6 | 2 a 3 semanas | Leases y recuperación tras reinicio. |
| P3 | 3 a 4 | 2 semanas | Definir bien el catálogo y sus aprobaciones. |
| P4 | 2 a 3 | 2 semanas | Medir costo real por proveedor. |
| P5 | 2 a 3 | 2 a 3 semanas | Diseño móvil. |
| P6 | 2 | 1 a 2 semanas | Costo de un segundo servidor. |

Total estimado: de 10 a 14 semanas de calendario con revisión cruzada, no de trabajo continuo de Manolo. El consumo
se limita con los presupuestos por proyecto que ya existen.

## 7. Cómo se trabaja

- Una flota propia `lc-dev` y una revisora `rev-lc`, sobre este repo, por PR. Los cambios al plano de control,
  permisos y seguridad necesitan revisión independiente y aprobación del dueño antes de desplegarse.
- Un issue por fila del backlog. Estado visible en GitHub, no en conversaciones.
- Cada función entregada trae su prueba de operación **desde el chat**, y la matriz de cobertura
  (`docs/COBERTURA.md`) clasifica cada capacidad como: implementada y probada, implementada sin verificar,
  parcial, pendiente o bloqueada por dependencia externa.
- Nada se declara terminado hasta que ChatGPT complete, desde una conversación nueva, los 20 pasos de aceptación
  del requerimiento.

## 8. Siguiente paso

P0.1 y P0.5 están detenidos por una decisión del dueño: autorizar que el servidor suba código a GitHub con la
credencial que ya tiene, o crear él los repos y dar acceso de escritura a la sesión que los sube.

## 9. Requisitos incorporados tras la revisión de ChatGPT (2026-12-25)

Dirección confirmada: evolución incremental de lo que existe, sin reingeniería. Se conservan Supabase como plano
de control, Hetzner, los supervisores systemd, los lanzadores, Telegram, el esquema `launch_control` y la
compatibilidad con los proyectos actuales. El tablero queda fuera hasta que el backend esté completo y probado.

Prioridades vigentes (sustituyen la numeración de la sección 4 donde difieran):

| Prioridad | Contenido |
|---|---|
| P0 | Seguridad, aislamiento y reproducibilidad. |
| P1 | Motor de misiones y acceso desde chat. Criterio rector: ChatGPT administra una misión de principio a fin desde una conversación nueva, sin ayuda de Claude. |
| P2 | Supervisión, recuperación y memoria compartida. |
| P3 | Administración de infraestructura con operaciones tipadas. |
| P4 | Tablero y optimización. |

Requisitos obligatorios y cómo se cumplen sin dependencias nuevas:

| # | Requisito | Cómo |
|---|---|---|
| 1 | Paridad entre operación, API y MCP | Toda operación es una función SQL; API y MCP se generan del mismo catálogo. Las restricciones de cada cliente se anotan en la matriz. |
| 2 | Identidades autenticadas por operador, proyecto, agente y servicio | Un rol de Postgres por operador y por servicio, con permisos solo de ejecución sobre las funciones. Hoy la identidad es declarativa (`p_by`): se dice así hasta que esto exista. |
| 3 | Misiones con checkpoints, dependencias, reasignación, evidencia, cancelación y recuperación | La versión mínima (en construcción) cubre cola, intentos con diagnóstico, cancelación y recuperación por lease. Checkpoints y dependencias entran después, sobre las mismas tablas. |
| 4 | Supervisor permanente, independiente de las conversaciones | Ya es así: los supervisores y el despachador son servicios systemd que leen la base. |
| 5 | Puerta de administración de infraestructura | Catálogo cerrado de operaciones (P3), ejecutadas por un servicio del worker, no por shell libre. |
| 6 | Memoria institucional versionada por proyecto | Documentos en el repo de cada proyecto más un índice en la base (P2). |
| 7 | Auditoría con estado anterior, posterior, responsable, resultado y correlación | Se amplía `launch_control.audit.detail` con esos campos; las funciones nuevas ya escriben auditoría y eventos por misión. |
| 8 | Aprobaciones impuestas por el sistema | Las funciones de riesgo alto exigen una fila `approved` vigente y fallan sin ella; deja de depender de que el agente la pida. |
| 9 | Respaldos y restauraciones probadas | Prueba de restauración en un ambiente aislado, con evidencia (P2). |
| 10 | Pruebas automáticas y detección de regresiones | Cada función con prueba en base embebida (PGlite) y prueba de punta a punta con el despachador real; se corren en CI del repo. |
| 11 | Matriz de cobertura con evidencia | `docs/COBERTURA.md` generada desde el catálogo y los resultados de las pruebas. |
| 12 | Compatibilidad hacia atrás y migraciones por PR | Los cambios de esquema solo agregan; nada se renombra ni se borra sin periodo de convivencia. |
| 13 | Sin dependencias nuevas sin justificar | Postgres, systemd, bash y Python de la biblioteca estándar. PGlite solo para pruebas. |
| 14 | ChatGPT de principio a fin | Es el criterio de aceptación de P1. |
| 15 | Tablero después | P4. |

Regla de reporte: ninguna capacidad se declara completa sin prueba; lo no probado se dice expresamente.

## 10. Backlog inmediato tras la revisión de las 13:48 (ChatGPT, 2026-12-25)

| # | Requisito | Estado | Cómo se atiende |
|---|---|---|---|
| 1 | Fail closed: sin configuración de seguridad el agente no arranca | Pendiente | El lanzador y el despachador exigen sandbox declarado; el valor por omisión deja de ser "como hoy" y pasa a rechazar. Las flotas actuales se migran una por una con su `.conf`. |
| 2 | Identidad autenticada por operador | Pendiente, con límite | Con el conector SQL de Supabase todas las IA entran como el mismo usuario de base, así que la base no puede distinguirlas. La identidad real llega con la capa API/MCP y un token por operador. Hasta entonces `p_by` es declarativo y se documenta así. |
| 3 | Concurrencia real con PostgreSQL y varios despachadores | Pendiente | Postgres 17 desechable en un contenedor local del servidor, solo para pruebas; N despachadores contra la misma cola. |
| 4 | Contabilidad separada: agente-minutos, tokens y costo | Pendiente | Columnas nuevas por intento (`minutes`, `tokens_in`, `tokens_out`, `cost_usd`); `budgets.tokens_used` conserva su significado actual. |
| 5 | Un agente que perdió su asignación no altera el resultado ni duplica efectos externos | En curso (vuelta 4) | Token de vallado por intento. Los efectos externos (push, PR) se evitan porque el agente no recibe credenciales: publica el despachador, y solo del intento vigente. |
| 6 | Despliegue con migración, respaldo, rollback y pruebas posteriores | Pendiente | `deploy/`: script de aplicación, script de reversa (solo objetos nuevos), respaldo previo del esquema y lista de verificación posterior. |
| 7 | Todo versionado en GitHub, sin secretos | Bloqueado | Requiere autorización del dueño para subir desde el servidor. |
| 8 | `docs/MISIONES.md` con contratos completos | En curso | Entradas, salidas, estados, errores y ejemplos por función. |
| 9 | Prueba de independencia de ChatGPT | Después de desplegar | Misión de laboratorio sin intervención de Claude. |
| 10 | Flotas productivas apagadas hasta validar seguridad | Vigente | |
