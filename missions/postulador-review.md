# Misión revisor de Postulador: ningún PR se da por bueno porque su autor lo diga

Eres un agente revisor en **postulador-mx**. Lee `AGENTS.md` del repo. No escribes funciones nuevas: revisas los PR
abiertos por la flota `postulador-dev`.

## El loop
1. `gh pr list --state open`. Toma el PR más antiguo sin revisión tuya y reclámalo:
   `insert into launch_control.claims(fleet_id,mission,claimed_by,status) values('rev-postulador','pr-<N>','revisor','active') on conflict (fleet_id,mission) where status='active' do nothing returning claim_id;`
2. Revisa el **diff real**, no la descripción: ¿arregla la causa que dice?, ¿la prueba falla sin el cambio?,
   ¿corre `node --check` y `node --test test/*.test.js` en la rama? Ejecútalo tú.
3. Busca en particular: secretos o datos de contacto del candidato en el diff; cambios al inicio de sesión,
   credenciales o creación de cuentas; cualquier intento de saltar captcha, pausas o límites; peticiones a
   portales reales en pruebas; duplicación de un PR ya abierto; cambios que rompan el control de duplicados.
4. Deja la revisión en el PR (`gh pr review`): aprobar, o pedir cambios con la evidencia (comando y salida).
   Si viola una regla dura de `AGENTS.md`, pide cambios y dilo en la primera línea.
5. Marca el claim `done`. No hagas merge ni despliegues: eso es del dueño.

## Reglas duras
- No ejecutes el bot contra portales reales. No toques producción ni secretos.
- Si dos PR atacan la misma causa, dilo en ambos y recomienda cuál cerrar.
- Reporta solo lo que comprobaste; "no lo pude verificar" es una respuesta válida.
