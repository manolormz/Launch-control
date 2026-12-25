#!/usr/bin/env bash
set -uo pipefail
LC=/etc/launch-control
FLEET=atalaya-cdmx
STORE_URL="$(grep -E '^STORE_URL=' "$LC/store.env" 2>/dev/null | head -1 | cut -d= -f2- | tr -d '"')"
AGENT_URL="$(grep -E '^AGENT_URL=' "$LC/agent.env" 2>/dev/null | head -1 | cut -d= -f2- | tr -d '"')"
PSQL="$(command -v psql || echo /usr/bin/psql)"
# NANO = 60 conexiones. Dispara solo cerca del limite real o ante latencia SOSTENIDA.
CONN_HI=50; CONN_OK=40; LAT_HI=6000; LAT_OK=2500
MINCAP=3            # al degradar nunca por debajo de esto (sigue trabajando)
bad=0; ok=0
S(){ timeout 10 "$PSQL" "$STORE_URL" -tAc "$1" 2>/dev/null; }
A(){ timeout 12 "$PSQL" "$AGENT_URL" -tAc "$1" 2>/dev/null; }
setcap(){ S "update launch_control.fleets set health_cap=$1, breaker_reason='$2', breaker_at=now() where fleet_id='$FLEET'" >/dev/null 2>&1; S "insert into launch_control.audit(actor,action,scope,detail) values('breaker','set_health_cap','fleet:$FLEET',jsonb_build_object('cap',$1,'reason','$2'))" >/dev/null 2>&1; }
while true; do
  conns="$(A "select count(*) from pg_stat_activity where datname='postgres'")"; case "$conns" in (*[!0-9]*|'') conns=-1;; esac
  t0=$(date +%s%3N); A "select 1" >/dev/null 2>&1 && ok1=1 || ok1=0; t1=$(date +%s%3N); lat=$((t1-t0)); [ "$ok1" = 0 ] && lat=9999
  row="$(S "select coalesce(health_cap,max_n)||'|'||max_n from launch_control.fleets where fleet_id='$FLEET'")"
  cap="${row%%|*}"; maxn="${row#*|}"; case "$cap" in (*[!0-9]*|'') cap=$maxn;; esac; case "$maxn" in (*[!0-9]*|'') maxn=10;; esac
  if [ "$conns" -lt 0 ]; then
    :  # no pude medir: degrada seguro, no cambio
  elif [ "$conns" -ge "$CONN_HI" ] || [ "$lat" -ge "$LAT_HI" ]; then
    ok=0; bad=$((bad+1))
    if [ "$bad" -ge 2 ] && [ "$cap" -gt "$MINCAP" ]; then
      ncap=$(( cap/2 )); [ "$ncap" -lt "$MINCAP" ] && ncap=$MINCAP
      setcap "$ncap" "strained conns=$conns lat=${lat}ms"; bad=0
    fi
  elif [ "$conns" -le "$CONN_OK" ] && [ "$lat" -le "$LAT_OK" ]; then
    bad=0; ok=$((ok+1))
    if [ "$ok" -ge 2 ] && [ "$cap" -lt "$maxn" ]; then
      ncap=$(( cap+3 )); [ "$ncap" -gt "$maxn" ] && ncap=$maxn
      setcap "$ncap" "recovering conns=$conns lat=${lat}ms"; ok=0
    fi
  else bad=0; ok=0; fi
  echo "$(date -u +%FT%TZ) conns=$conns lat=${lat}ms cap=$cap/$maxn bad=$bad ok=$ok" >> /home/atalaya/.atalaya-agente/lc_breaker.log 2>/dev/null
  sleep 30
done
