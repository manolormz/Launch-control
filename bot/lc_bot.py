#!/usr/bin/env python3
"""
Launch Control — bot de Telegram (control plane bidireccional).

- Comandos (Manolo -> sistema): /status /fleets /set /enable /disable /kill /resume /alerts /runs /approvals /help
- Aprobaciones (sistema -> Manolo -> sistema): inserta en launch_control.approvals -> el bot empuja con botones
  Aprobar/Rechazar -> el solicitante lee approvals.status.
- Notificaciones (sistema -> Manolo): empuja launch_control.alerts nuevas.

Sin dependencias externas: urllib (HTTP a Telegram) + psql (STORE_URL) por subprocess.
Config por entorno (lee /etc/launch-control/telegram.env y store.env):
  TELEGRAM_BOT_TOKEN        token de @BotFather
  TELEGRAM_ALLOWED_CHAT_IDS lista separada por comas de chat_id permitidos (el bot ignora a cualquier otro)
  STORE_URL                 postgresql://... del proyecto enterprise (esquema launch_control)
Seguridad: NO ejecuta shell arbitrario desde Telegram. Solo comandos whitelisted. Solo responde a chat_id permitidos.
"""
import json, os, subprocess, sys, time, urllib.parse, urllib.request

API = "https://api.telegram.org/bot{}/{}"


def load_env(path):
    out = {}
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return out


CFG = {}
for p in ("/etc/launch-control/store.env", "/etc/launch-control/telegram.env"):
    CFG.update(load_env(p))
CFG.update({k: v for k, v in os.environ.items() if k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_ALLOWED_CHAT_IDS", "STORE_URL")})

TOKEN = CFG.get("TELEGRAM_BOT_TOKEN", "")
STORE = CFG.get("STORE_URL", "")
ALLOWED = {c.strip() for c in CFG.get("TELEGRAM_ALLOWED_CHAT_IDS", "").split(",") if c.strip()}
PSQL = "/usr/bin/psql"


def tg(method, **params):
    data = urllib.parse.urlencode({k: (json.dumps(v) if isinstance(v, (dict, list)) else v)
                                   for k, v in params.items() if v is not None}).encode()
    try:
        with urllib.request.urlopen(API.format(TOKEN, method), data=data, timeout=70) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        sys.stderr.write("tg error %s: %s\n" % (method, e))
        return {"ok": False}


def db(sql):
    """Ejecuta SQL en el store y devuelve filas como listas de columnas (texto)."""
    try:
        out = subprocess.run([PSQL, STORE, "-tAF", "\x1f", "-c", sql],
                             capture_output=True, text=True, timeout=20)
        if out.returncode != 0:
            sys.stderr.write("db error: %s\n" % out.stderr.strip())
            return None
        rows = [ln.split("\x1f") for ln in out.stdout.splitlines() if ln != ""]
        return rows
    except Exception as e:
        sys.stderr.write("db exc: %s\n" % e)
        return None


def dbx(sql):
    """Ejecuta SQL sin devolver filas (update/insert)."""
    r = db(sql)
    return r is not None


def q(s):
    return (s or "").replace("'", "''")


def allowed(chat_id):
    return str(chat_id) in ALLOWED


def send(chat_id, text, **kw):
    return tg("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML", **kw)


# ---------------- comandos ----------------
def cmd_status(chat_id, args):
    rows = db("select fleet_id, project, desired_n, max_n, coalesce(health_cap,max_n), "
              "least(desired_n,max_n,coalesce(health_cap,max_n)), enabled from launch_control.fleets order by fleet_id")
    gk = db("select coalesce(bool_or(kill),false) from launch_control.flags where scope='global'")
    killg = gk and gk[0][0] == "t"
    if rows is None:
        return send(chat_id, "⚠️ No pude leer el store.")
    lines = ["<b>Launch Control</b>  kill_global=%s" % ("SÍ" if killg else "no"), "<pre>"]
    lines.append("%-18s %-10s %3s %3s %3s %3s %s" % ("FLEET", "PROJ", "des", "max", "cap", "eff", "on"))
    for r in rows:
        lines.append("%-18s %-10s %3s %3s %3s %3s %s" % (r[0][:18], r[1][:10], r[2], r[3], r[4], r[5],
                                                         "✓" if r[6] == "t" else "·"))
    lines.append("</pre>")
    return send(chat_id, "\n".join(lines))


def cmd_set(chat_id, args):
    if len(args) != 2 or not args[1].isdigit():
        return send(chat_id, "Uso: <code>/set &lt;fleet&gt; &lt;n&gt;</code>")
    ok = dbx("update launch_control.fleets set desired_n=%s, updated_at=now() where fleet_id='%s'"
             % (int(args[1]), q(args[0])))
    return send(chat_id, ("✅ %s → desired_n=%s" % (args[0], args[1])) if ok else "⚠️ falló")


def cmd_toggle(chat_id, args, on):
    if len(args) != 1:
        return send(chat_id, "Uso: <code>/%s &lt;fleet&gt;</code>" % ("enable" if on else "disable"))
    ok = dbx("update launch_control.fleets set enabled=%s, updated_at=now() where fleet_id='%s'"
             % ("true" if on else "false", q(args[0])))
    return send(chat_id, ("✅ %s %s" % (args[0], "habilitada" if on else "deshabilitada")) if ok else "⚠️ falló")


def cmd_kill(chat_id, args):
    dbx("insert into launch_control.flags(scope,kill) values('global',true) "
        "on conflict (scope) do update set kill=true, updated_at=now()")
    return send(chat_id, "🛑 <b>KILL GLOBAL</b> activo. Todas las flotas bajan a 0.")


def cmd_resume(chat_id, args):
    dbx("update launch_control.flags set kill=false, updated_at=now() where scope='global'")
    return send(chat_id, "▶️ Reanudado (kill global off).")


def cmd_alerts(chat_id, args):
    rows = db("select to_char(created_at,'MM-DD HH24:MI'), severity, coalesce(fleet_id,'-'), "
              "left(coalesce(message,''),80) from launch_control.alerts order by alert_id desc limit 10")
    if not rows:
        return send(chat_id, "Sin alertas recientes.")
    ic = {"info": "ℹ️", "warn": "⚠️", "error": "⛔", "critical": "🔥"}
    body = "\n".join("%s <b>%s</b> %s — %s" % (ic.get(r[1], "•"), r[2], r[0], r[3]) for r in rows)
    return send(chat_id, "<b>Alertas</b>\n" + body)


def cmd_runs(chat_id, args):
    rows = db("select fleet_id, to_char(started_at,'MM-DD HH24:MI'), coalesce(note,'') "
              "from launch_control.runs order by run_id desc limit 10")
    if not rows:
        return send(chat_id, "Sin corridas recientes.")
    return send(chat_id, "<b>Corridas</b>\n" + "\n".join("· %s %s %s" % (r[0], r[1], r[2]) for r in rows))


def cmd_approvals(chat_id, args):
    rows = db("select approval_id, kind, summary from launch_control.approvals "
              "where status='pending' order by approval_id")
    if not rows:
        return send(chat_id, "No hay aprobaciones pendientes. ✅")
    for r in rows:
        announce_approval(r[0], chat_id, r[1], r[2])
    return {"ok": True}


def cmd_help(chat_id, args):
    return send(chat_id,
        "<b>Launch Control</b>\n"
        "/status — flotas\n/set &lt;fleet&gt; &lt;n&gt; — fija agentes\n"
        "/enable /disable &lt;fleet&gt;\n/kill /resume — switch global\n"
        "/alerts /runs — últimos eventos\n/approvals — pendientes de aprobar")


CMDS = {"status": cmd_status, "set": cmd_set, "kill": cmd_kill, "resume": cmd_resume,
        "alerts": cmd_alerts, "runs": cmd_runs, "approvals": cmd_approvals,
        "help": cmd_help, "start": cmd_help, "fleets": cmd_status,
        "enable": lambda c, a: cmd_toggle(c, a, True),
        "disable": lambda c, a: cmd_toggle(c, a, False)}


# ---------------- aprobaciones ----------------
def announce_approval(aid, chat_id, kind, summary, detail=None):
    txt = "🔐 <b>Aprobación #%s</b> (%s)\n%s" % (aid, kind, summary)
    if detail:
        txt += "\n<pre>%s</pre>" % detail[:500]
    kb = {"inline_keyboard": [[{"text": "✅ Aprobar", "callback_data": "ap:%s" % aid},
                               {"text": "❌ Rechazar", "callback_data": "rj:%s" % aid}]]}
    res = send(chat_id, txt, reply_markup=kb)
    if res.get("ok"):
        mid = res["result"]["message_id"]
        dbx("update launch_control.approvals set announced_at=now(), chat_id='%s', message_id=%s "
            "where approval_id=%s" % (q(str(chat_id)), mid, aid))


def handle_callback(cb):
    chat_id = cb["message"]["chat"]["id"]
    if not allowed(chat_id):
        return
    data = cb.get("data", "")
    action, _, aid = data.partition(":")
    if action not in ("ap", "rj") or not aid.isdigit():
        return
    status = "approved" if action == "ap" else "rejected"
    dbx("update launch_control.approvals set status='%s', decided_by='%s', decided_at=now() "
        "where approval_id=%s and status='pending'" % (status, q(str(chat_id)), int(aid)))
    tg("answerCallbackQuery", callback_query_id=cb["id"], text="Registrado: %s" % status)
    mark = "✅ APROBADO" if status == "approved" else "❌ RECHAZADO"
    try:
        tg("editMessageText", chat_id=chat_id, message_id=cb["message"]["message_id"],
           text=cb["message"].get("text", "") + "\n\n<b>%s</b>" % mark, parse_mode="HTML")
    except Exception:
        pass


# ---------------- notificador ----------------
def notifier():
    # alertas nuevas
    rows = db("select alert_id, severity, coalesce(fleet_id,'-'), left(coalesce(message,''),120) "
              "from launch_control.alerts where notified_at is null order by alert_id limit 20")
    ic = {"info": "ℹ️", "warn": "⚠️", "error": "⛔", "critical": "🔥"}
    for r in (rows or []):
        for cid in ALLOWED:
            send(cid, "%s <b>%s</b> [%s] %s" % (ic.get(r[1], "•"), r[2], r[1], r[3]))
        dbx("update launch_control.alerts set notified_at=now() where alert_id=%s" % r[0])
    # aprobaciones pendientes no anunciadas
    pend = db("select approval_id, kind, summary, coalesce(detail,'') from launch_control.approvals "
              "where status='pending' and announced_at is null order by approval_id limit 10")
    for r in (pend or []):
        for cid in ALLOWED:
            announce_approval(r[0], cid, r[1], r[2], r[3] or None)


# ---------------- loop ----------------
def main():
    if not TOKEN or not STORE or not ALLOWED:
        sys.stderr.write("faltan TELEGRAM_BOT_TOKEN / STORE_URL / TELEGRAM_ALLOWED_CHAT_IDS\n")
        sys.exit(1)
    row = db("select update_id from launch_control.bot_state where id=1")
    offset = int(row[0][0]) + 1 if row and row[0][0] else 0
    tg("deleteWebhook")  # usamos long-polling
    last_notify = 0
    while True:
        upd = tg("getUpdates", offset=offset, timeout=30, allowed_updates=["message", "callback_query"])
        for u in upd.get("result", []):
            offset = u["update_id"] + 1
            dbx("update launch_control.bot_state set update_id=%s, updated_at=now() where id=1" % u["update_id"])
            if "callback_query" in u:
                handle_callback(u["callback_query"]); continue
            msg = u.get("message") or {}
            chat_id = (msg.get("chat") or {}).get("id")
            text = (msg.get("text") or "").strip()
            if chat_id is None:
                continue
            if not allowed(chat_id):
                send(chat_id, "🚫 No autorizado. Tu chat_id: <code>%s</code>" % chat_id)
                continue
            if not text.startswith("/"):
                continue
            parts = text.split()
            name = parts[0][1:].split("@")[0].lower()
            handler = CMDS.get(name)
            if handler:
                try:
                    handler(chat_id, parts[1:])
                except Exception as e:
                    send(chat_id, "⚠️ error: %s" % e)
            else:
                send(chat_id, "Comando desconocido. /help")
        now = time.time()
        if now - last_notify >= 10:
            notifier(); last_notify = now


if __name__ == "__main__":
    main()
