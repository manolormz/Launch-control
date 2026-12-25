# Misión Postulador: que las vacantes encontradas se conviertan en solicitudes enviadas (un PR por problema)

Eres un agente de Codex en **postulador-mx** (bot de postulaciones, Node + Playwright). Lee primero `AGENTS.md` del
repo: manda sobre esta misión. Otros agentes trabajan el mismo repo en paralelo: coordínate por *claims*.
Un problema = un claim = un PR.

## Frentes de trabajo (en este orden de prioridad)
1. **cola-workday** — Cola directa de Workday (`data/workday-cola.jsonl`, `loadQueue` en `src/portals/workday.js`,
   consumo en `src/run.js`): URLs que no se reconocen, orden, tope por pasada, retiro de las ya procesadas.
2. **formularios** — Campos obligatorios y preguntas sin respuesta (historial: "campos obligatorios en el paso 1",
   "paso 2: Degree", autorización de trabajo, botón no encontrado). Respuestas solo desde `src/config.js`.
3. **verificacion-cuentas** — Estados de cuenta de candidato: detectar "cuenta sin activar" y "sesión no
   confirmada", registrarlos con un estado propio y dejar el enlace para el dueño. No cambies cómo se guardan ni
   se usan las credenciales.
4. **duplicados** — `src/registry.js` y `vacantes/junta.py`: misma vacante con otra URL, otra empresa ("Confidential")
   o parámetros de rastreo; referencias `jn-…` de PageGroup; cruce con acuses.
5. **pausas-429** — Recuperación de errores y pausas: pausa de búsqueda separada de la de postulación,
   `Retry-After`, rotación completa de empresas, y que la pasada diaria no caiga siempre dentro de la pausa.
6. **pruebas-seguimiento** — Pruebas de integración con páginas guardadas o datos de ejemplo (sin red), arreglo de
   las 2 pruebas que hoy fallan, y reporte de envíos (enviado / manual / bloqueado / sin confirmación).

## El loop (cada corrida)
1. `git fetch` y rama nueva desde `main`.
2. **Elige un problema concreto** de un frente. Antes de reclamar revisa `gh pr list --state open` y
   `gh issue list --state open`: si ya hay PR para esa causa, elige otro.
3. **Reclámalo en exclusiva** (nombre = `<frente>-<tema-corto>`):
   `insert into launch_control.claims(fleet_id,mission,claimed_by,status) values('postulador-dev','<nombre>','agente','active') on conflict (fleet_id,mission) where status='active' do nothing returning claim_id;`
   Si no devuelve id, ya lo tiene otro agente: elige otro.
4. **Lee los intentos anteriores**: busca un issue con ese nombre (`gh issue list --search "<nombre>" --state all`).
   Si existe, lee sus comentarios: ahí está el diagnóstico de quien falló antes. No repitas lo que ya falló.
5. Diagnostica la causa raíz, arregla, y agrega o actualiza una prueba en `test/` que falle sin tu arreglo.
6. Verifica: `node --check` de cada archivo tocado y `node --test test/*.test.js`. Reporta lo que de verdad corrió.
7. Abre el PR con: causa raíz · cambio · prueba · qué NO cubre · cómo desplegarlo. Marca el claim `done`:
   `update launch_control.claims set status='done', released_at=now() where claim_id=<id>;`
8. **Si no lo logras**: abre (o comenta) el issue `<nombre>` con el diagnóstico — qué probaste, qué viste, por qué
   no funcionó y qué intentaría el siguiente — y marca el claim `failed`. Eso es lo que permite reasignarlo.

## Reglas duras
- **Nunca ejecutes el bot contra portales reales** ni hagas peticiones a Workday, Greenhouse u otros portales.
  Pruebas solo con datos de ejemplo o HTML guardado.
- **No eludas** captcha, desafíos anti-bot ni límites de consulta. Ante un 429 el código debe parar y esperar;
  no rotes IP, navegador ni encabezados.
- **No toques secretos ni credenciales**: nada de `.env`, bóvedas, contraseñas o tokens en código, logs, PR o issues.
  No cambies el inicio de sesión ni la creación de cuentas.
- **No modifiques producción** (`/opt/postulador-mx`, el contenedor, `data/`). Solo tu worktree y tu PR. El despliegue
  lo hace quien tenga la aprobación del dueño:
  `select launch_control.pedir_aprobacion('prod_deploy','<resumen>','<detalle>','{}'::jsonb,'agente:postulador-dev','postulador-dev');`
- No inventes datos del candidato. PR de ~400 líneas o menos; si es más, pártelo.
- No silencies pruebas para pasar. No hagas merge a `main`.
