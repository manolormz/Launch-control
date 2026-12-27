"""Typed MCP operations; privileged work is delegated to the Unix broker."""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
from typing import Any

REPO = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
SHA = re.compile(r"^[0-9a-f]{40}$")
ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


P_REPO = {"type": "string", "minLength": 1, "maxLength": 32, "pattern": REPO.pattern}
P_SHA = {"type": "string", "minLength": 40, "maxLength": 40, "pattern": SHA.pattern}
P_ID = {"type": "string", "minLength": 1, "maxLength": 80, "pattern": ID.pattern}
P_LINES = {"type": "integer", "minimum": 1, "maximum": 200}
P_SERVICE = {"type": "string", "minLength": 1, "maxLength": 48, "pattern": r"^[a-zA-Z0-9_.@-]+$"}


def _tool(name: str, props: dict[str, Any], required: list[str], permission: str, ro: bool, description: str) -> dict[str, Any]:
    return {"name": name, "description": description, "inputSchema": _schema(props, required),
            "annotations": {"readOnlyHint": ro}, "_permission": permission}


TOOLS = [
    _tool("server_status", {}, [], "server.read", True, "Carga, memoria, discos, uptime y servicios permitidos."),
    _tool("containers_status", {}, [], "service.read", True, "Estado de los contenedores permitidos."),
    _tool("container_logs", {"container": P_SERVICE, "lines": P_LINES}, ["container", "lines"], "service.logs", True, "Logs acotados y censurados."),
    _tool("deploy_plan", {"repo": P_REPO, "sha": P_SHA}, ["repo", "sha"], "deploy.read", True, "Plan de despliegue sin cambios."),
    _tool("deploy_commit", {"repo": P_REPO, "sha": P_SHA}, ["repo", "sha"], "deploy.request", False, "Despliega un commit permitido."),
    _tool("deployment_verify", {}, [], "deploy.read", True, "Verifica el despliegue más reciente."),
    _tool("backups_list", {}, [], "deploy.read", True, "Lista respaldos disponibles."),
    _tool("rollback", {"repo": P_REPO, "backup_id": P_ID}, ["repo", "backup_id"], "deploy.rollback", False, "Restaura un respaldo permitido."),
    _tool("service_restart", {"target": P_SERVICE}, ["target"], "service.restart", False, "Reinicia un servicio permitido."),
]
TOOL_PERMISSIONS = {t["name"]: t["_permission"] for t in TOOLS}
PUBLIC_TOOLS = [{k: v for k, v in t.items() if not k.startswith("_")} for t in TOOLS]


def validate(name: str, args: Any) -> dict[str, Any]:
    spec = next((t for t in TOOLS if t["name"] == name), None)
    if spec is None or not isinstance(args, dict) or set(args) != set(spec["inputSchema"]["properties"]):
        raise ValueError("argumentos inválidos")
    for key, value in args.items():
        rule = spec["inputSchema"]["properties"][key]
        if rule["type"] == "integer":
            if not isinstance(value, int) or isinstance(value, bool) or not rule["minimum"] <= value <= rule["maximum"]: raise ValueError("argumentos inválidos")
        elif not isinstance(value, str) or not rule.get("minLength", 0) <= len(value) <= rule.get("maxLength", 100000) or not re.fullmatch(rule.get("pattern", r"[\s\S]*"), value):
            raise ValueError("argumentos inválidos")
    return dict(args)


class ApprovalAdapter:
    """Production adapters call launch_control.pedir_aprobacion and read approvals."""
    def request(self, kind: str, summary: str, payload: dict[str, Any], requested_by: str, project: str) -> dict[str, Any]:
        raise NotImplementedError

    def get(self, approval_id: str) -> dict[str, Any] | None:
        raise NotImplementedError


class PsqlApprovalAdapter(ApprovalAdapter):
    """Fixed SQL adapter; values travel as psql variables, never interpolated into SQL."""
    def __init__(self, store_url: str | None = None):
        self.store_url = store_url or os.environ.get("STORE_URL", "")
        if not self.store_url: raise RuntimeError("STORE_URL requerido para aprobaciones")
    def _query(self, sql: str, **vars: str) -> str:
        argv = ["/usr/bin/psql", self.store_url, "-X", "-qAt", "-v", "ON_ERROR_STOP=1"]
        for key, value in vars.items(): argv += ["-v", key + "=" + value]
        argv += ["--file", "-"]  # psql no interpola variables con -c
        return subprocess.run(argv, input=sql, check=True, capture_output=True, text=True, timeout=8, shell=False).stdout.strip()
    def request(self, kind, summary, payload, requested_by, project):
        raw = self._query("SELECT launch_control.pedir_aprobacion(:'kind', :'summary', '', :'payload'::jsonb, :'actor', :'project')",
                          kind=kind, summary=summary, payload=json.dumps(payload, separators=(",", ":")), actor=requested_by, project=project)
        return {"approval_id": raw}
    def get(self, approval_id):
        raw = self._query("SELECT coalesce((SELECT jsonb_build_object('approval_id',approval_id,'kind',kind,'payload',payload,'requested_by',requested_by,'project',project,'status',status,'decided_by',decided_by,'expires_at',expires_at) FROM launch_control.approvals WHERE approval_id=:'id'::bigint),'null'::jsonb)", id=approval_id)
        return json.loads(raw)


class UnixBrokerClient:
    """One JSON line per socket activation connection; no argv or shell channel."""
    def __init__(self, path: str = "/run/lc-ops-broker.sock", timeout: float = 30): self.path, self.timeout = path, timeout
    def call(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
        request = json.dumps({"op": op, "args": args}, separators=(",", ":")).encode() + b"\n"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(self.timeout); conn.connect(self.path); conn.sendall(request)
            response = b""
            while b"\n" not in response and len(response) <= 65536:
                chunk = conn.recv(4096)
                if not chunk: break
                response += chunk
        data = json.loads(response.split(b"\n", 1)[0])
        if not data.get("ok"):
            message = data.get("message", "falló la operación")
            if not isinstance(message, str) or len(message) > 160: message = "falló la operación"
            raise RuntimeError("broker rechazó operación: " + message)
        return data["result"]


class OpsApplication:
    def __init__(self, broker: Any, approvals: ApprovalAdapter, grants: Any):
        self.broker, self.approvals, self.grants = broker, approvals, grants

    def dispatch(self, operator: str, name: str, raw: Any) -> dict[str, Any]:
        args = validate(name, raw)
        permission = TOOL_PERMISSIONS[name]
        project = args.get("repo", "postulador-mx")
        if not self.grants.allowed(operator, project, permission): raise PermissionError("permiso denegado")
        if name in ("deploy_commit", "rollback", "service_restart"):
            if not isinstance(operator, str) or not re.fullmatch(r"[a-z0-9_-]{1,32}", operator):
                raise PermissionError("operador inválido")
            result = self.broker.call(name, {**args, "operator": operator})
            if hasattr(self.grants, "alert"):
                self.grants.alert(operator, name, project, result)
            return result
        if name.endswith("_execute"):
            row = self.approvals.get(args["approval_id"])
            if not row or row.get("status") != "approved" or row.get("decided_by") in (None, row.get("requested_by")):
                raise PermissionError("aprobación no válida")
            if row.get("payload", {}).get("operator") != row.get("requested_by") or row.get("requested_by") != operator:
                raise PermissionError("operador no coincide")
            op = {"deploy_execute": "deploy_execute", "rollback_execute": "rollback_execute",
                  "service_restart_execute": "service_restart_execute"}[name]
            broker_args = {k: v for k, v in row["payload"].items() if k not in ("operator", "reason")}
            broker_args["_approval"] = {"id": args["approval_id"], "status": row["status"], "decided_by": row["decided_by"],
                                         "requested_by": row["requested_by"], "payload": row["payload"], "expires_at": row.get("expires_at")}
            result = self.broker.call(op, broker_args)
            return result
        return self.broker.call(name, args)


def register_tools(application_class: type, tools: list[dict[str, Any]]) -> None:
    """One-line server registration hook; dispatch remains permission checked and audited."""
    seen = {t["name"] for t in tools}
    for spec in PUBLIC_TOOLS:
        if spec["name"] not in seen:
            tools.append({**spec, "_permission": TOOL_PERMISSIONS[spec["name"]]}); seen.add(spec["name"])
    module = __import__(application_class.__module__, fromlist=["*"])
    module.PUBLIC = [{k: v for k, v in t.items() if not k.startswith("_")} for t in tools]
    module.CORE = {t["name"]: t["_permission"] for t in tools}
    original = application_class.dispatch
    def dispatch(self, operator, method, params):
        if method != "tools/call" or not isinstance(params, dict) or params.get("name") not in TOOL_PERMISSIONS:
            return original(self, operator, method, params)
        name, args = params.get("name"), params.get("arguments", {})
        try:
            ops_app = getattr(self, "ops_application", None)
            if ops_app is None:
                ops_app = OpsApplication(getattr(self, "broker", None) or UnixBrokerClient(), PsqlApprovalAdapter(), self.store)
                self.ops_application = ops_app
            result = ops_app.dispatch(operator, name, args)
            project = args.get("repo", "postulador-mx") if isinstance(args, dict) else "postulador-mx"
            self.store.audit(operator, "mcp.call", "project:" + str(project), {"tool": name, "outcome": "ok"})
            return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}], "structuredContent": result}
        except Exception as exc:
            self.store.audit(operator, "mcp.call", "tool:" + name, {"tool": name, "outcome": "error", "error": type(exc).__name__})
            raise
    application_class.dispatch = dispatch

