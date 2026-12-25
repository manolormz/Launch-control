# Despliegue del motor de misiones

Ejecutar en este orden desde un checkout que contiene `db/`, `bin/` y `systemd/`.

1. `sudo deploy/aplicar.sh --dry-run`. Confirma la lista de acciones y prerequisitos; no cambia nada ni lee `STORE_URL`.
2. El dueño autoriza `sudo deploy/aplicar.sh`. El script respalda el esquema y los archivos previos bajo `/var/backups/launch-control/<UTC>`, aplica la migración en una transacción, instala binario y unit y siembra `lab`. No arranca el servicio.
3. El dueño revisa el respaldo y autoriza `sudo systemctl enable --now lc-missions.service`. Si se quiere aplicar e iniciar en una sola autorización, `sudo deploy/aplicar.sh --arrancar` hace ambas cosas.
4. Confirmar con `sudo deploy/verificar.sh`; el estado de servicio debe estar activo y la consulta de actividad debe devolver latidos/eventos recientes. Autorizar opcionalmente `sudo deploy/verificar.sh --humo`: crea en `lab` una misión read-only y espera hasta 4 minutos a que llegue a `review`.
5. Para retirar, primero ejecutar `sudo deploy/reversa.sh --dry-run`. El dueño autoriza `sudo deploy/reversa.sh`; detiene/deshabilita y retira archivos, conservando datos. Solo si autoriza borrar los datos nuevos, usar `sudo deploy/reversa.sh --borrar-datos`. Esa opción elimina las cuatro tablas y funciones listadas del motor.

Todos los scripts aceptan `--dry-run`, usan la URL únicamente desde `/etc/launch-control/store.env` y no la muestran. La reversa no restaura automáticamente archivos previos: su copia está en el directorio fechado de respaldo.
