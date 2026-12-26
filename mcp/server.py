"""Minimal stdlib Streamable HTTP MCP server for Launch Control read tools."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class MemoryStore:
    """Injectable example store. Production adapter must query launch_control."""
    def __init__(self, token_hashes: dict[str, str], grants: dict[str, set[tuple[str, str]]], data: dict[str, Any]):
        self.token_hashes = token_hashes  # operator -> SHA-256 digest; no plaintext tokens
        self.grants = grants
        self.data = data
        self.audit_rows: list[dict[str, Any]] = []

    def authenticate(self, bearer: str) -> str | None:
        digest = token_digest(bearer)
        return next((op for op, saved in self.token_hashes.items()
                     if hmac.compare_digest(digest, saved)), None)

    def allowed(self, operator: str, project: str, operation: str) -> bool:
        return (project, operation) in self.grants.get(operator, set()) or ("*", operation) in self.grants.get(operator, set())

    def audit(self, actor: str, action: str, scope: str, detail: dict[str, Any]) -> None:
        # Production implementation inserts into launch_control.audit.
        self.audit_rows.append({"actor": actor, "action": action, "scope": scope, "detail": detail})

    def fleet_state(self, project: str) -> Any:
        return self.data["fleets"].get(project, [])

    def missions(self, project: str) -> Any:
        return [m for m in self.data["missions"] if m["project"] == project]

    def mission_status(self, project: str, mission_id: int) -> Any:
        return next((m for m in self.missions(project) if m["mission_id"] == mission_id), None)


class PsqlStore(MemoryStore):
    """Production stdlib adapter using fixed psql SQL and psql-quoted variables."""
    def __init__(self, store_url: str | None = None, psql: str = "/usr/bin/psql",
                 run: Callable[..., Any] = subprocess.run):
        self.store_url = store_url or os.environ.get("STORE_URL", "")
        if not self.store_url:
            raise ValueError("STORE_URL requerido")
        self.psql, self._run = psql, run

    def _query(self, sql: str, **variables: str) -> str:
        argv = [self.psql, self.store_url, "-X", "-qAt", "-v", "ON_ERROR_STOP=1"]
        for key, value in variables.items():
            if not key.isidentifier(): raise ValueError("variable SQL inválida")
            argv += ["-v", f"{key}={value}"]
        argv += ["-c", sql]
        result = self._run(argv, check=True, capture_output=True, text=True, timeout=5, shell=False)
        return result.stdout.strip()

    def authenticate(self, bearer: str) -> str | None:
        raw = self._query("SELECT operator_id FROM launch_control.mcp_operators WHERE active AND token_hash=:'digest' LIMIT 1", digest=token_digest(bearer))
        return raw or None

    def allowed(self, operator: str, project: str, operation: str) -> bool:
        raw = self._query("SELECT EXISTS (SELECT 1 FROM launch_control.mcp_grants WHERE operator_id=:'operator' AND active AND operation=:'operation' AND (project=:'project' OR project='*'))", operator=operator, project=project, operation=operation)
        return raw == "t"

    def audit(self, actor: str, action: str, scope: str, detail: dict[str, Any]) -> None:
        self._query("INSERT INTO launch_control.audit(actor,action,scope,detail) VALUES (:'actor',:'action',:'scope',:'detail'::jsonb)", actor=actor, action=action, scope=scope, detail=json.dumps(detail, ensure_ascii=False))

    def fleet_state(self, project: str) -> Any:
        raw = self._query("SELECT coalesce(jsonb_agg(to_jsonb(f) ORDER BY fleet_id),'[]'::jsonb) FROM launch_control.fleets f WHERE project=:'project'", project=project)
        return json.loads(raw)

    def missions(self, project: str) -> Any:
        raw = self._query("SELECT coalesce(jsonb_agg(to_jsonb(m)-'prompt' ORDER BY priority DESC,created_at),'[]'::jsonb) FROM launch_control.missions m WHERE project=:'project'", project=project)
        return json.loads(raw)

    def mission_status(self, project: str, mission_id: int) -> Any:
        raw = self._query("SELECT coalesce((SELECT to_jsonb(m)-'prompt' FROM launch_control.missions m WHERE project=:'project' AND mission_id=:'mission_id'::bigint),'null'::jsonb)", project=project, mission_id=str(mission_id))
        return json.loads(raw)


class FixedExecutor:
    """A fixed action interface: callers cannot supply argv, command, or shell text."""
    def postulador_status(self) -> dict[str, Any]:
        raise NotImplementedError


class DockerPostuladorExecutor(FixedExecutor):
    """Production fixed-command adapter. Never accepts caller-controlled argv."""
    def __init__(self, run: Callable[..., Any] = subprocess.run):
        self._run = run

    def postulador_status(self) -> dict[str, Any]:
        result = self._run(
            ["/usr/bin/docker", "inspect", "--format", "{{json .State}} {{.Config.Image}}", "postulador-mx-postulador-1"],
            check=True, capture_output=True, text=True, timeout=5, shell=False,
        )
        state_text, _, image = result.stdout.strip().partition(" ")
        return {"container": "postulador-mx-postulador-1", "state": json.loads(state_text), "version": image}


TOOLS = [
    {"name": "fleet_state", "description": "Estado de flotas del proyecto.",
     "inputSchema": {"type": "object", "properties": {"project": {"type": "string", "minLength": 1, "maxLength": 64}}, "required": ["project"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True}},
    {"name": "missions_list", "description": "Lista misiones del proyecto.",
     "inputSchema": {"type": "object", "properties": {"project": {"type": "string", "minLength": 1, "maxLength": 64}}, "required": ["project"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True}},
    {"name": "mission_status", "description": "Consulta el estado de una misión.",
     "inputSchema": {"type": "object", "properties": {"project": {"type": "string", "minLength": 1, "maxLength": 64}, "mission_id": {"type": "integer", "minimum": 1}}, "required": ["project", "mission_id"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True}},
    {"name": "postulador_status", "description": "Versión y estado del contenedor postulador-mx.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": True}},
]
TOOL_PERMISSIONS = {"fleet_state": "fleet.read", "missions_list": "mission.read",
                   "mission_status": "mission.read", "postulador_status": "service.read"}


class MCPApplication:
    def __init__(self, store: MemoryStore, executor: FixedExecutor):
        self.store, self.executor = store, executor

    def dispatch(self, operator: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method == "initialize":
            return {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}},
                    "serverInfo": {"name": "launch-control", "version": "0.1.0"}}
        if method == "notifications/initialized":
            return {}
        if method == "tools/list":
            return {"tools": TOOLS}
        if method != "tools/call":
            raise ValueError("método MCP desconocido")
        name, args = params.get("name"), params.get("arguments", {})
        spec = next((t for t in TOOLS if t["name"] == name), None)
        if spec is None:
            self.store.audit(operator, "mcp.call", "tool:unknown", {"tool": str(name)[:80], "outcome": "not_found"})
            raise LookupError("herramienta inexistente")
        if not isinstance(args, dict):
            self.store.audit(operator, "mcp.call", f"tool:{name}", {"outcome": "invalid_arguments"})
            raise ValueError("arguments debe ser objeto")
        expected = {
            "fleet_state": {"project"}, "missions_list": {"project"},
            "mission_status": {"project", "mission_id"}, "postulador_status": set(),
        }[name]
        if set(args) != expected or ("project" in args and
                (not isinstance(args["project"], str) or not args["project"] or len(args["project"]) > 64)):
            self.store.audit(operator, "mcp.call", f"tool:{name}", {"outcome": "invalid_arguments"})
            raise ValueError("argumentos inválidos")
        project = args.get("project", "postulador")
        operation = TOOL_PERMISSIONS[name]
        if not self.store.allowed(operator, project, operation):
            self.store.audit(operator, "mcp.call", f"project:{project}", {"tool": name, "outcome": "denied"})
            raise PermissionError("operador sin permiso para esta operación/proyecto")
        try:
            if name == "fleet_state":
                result = self.store.fleet_state(project)
            elif name == "missions_list":
                result = self.store.missions(project)
            elif name == "mission_status":
                if not isinstance(args["mission_id"], int) or isinstance(args["mission_id"], bool) or args["mission_id"] < 1:
                    raise ValueError("argumentos inválidos")
                result = self.store.mission_status(project, args["mission_id"])
            else:
                if args:
                    raise ValueError("postulador_status no acepta parámetros")
                result = self.executor.postulador_status()
            self.store.audit(operator, "mcp.call", f"project:{project}", {"tool": name, "outcome": "ok"})
            return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, default=str)}], "structuredContent": result}
        except Exception as exc:
            self.store.audit(operator, "mcp.call", f"project:{project}", {"tool": name, "outcome": "error", "error": type(exc).__name__})
            raise


def make_handler(app: MCPApplication) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "lc-mcp/0.1"
        def do_POST(self):
            if self.path != "/mcp":
                self.send_error(404); return
            auth = self.headers.get("Authorization", "")
            bearer = auth[7:] if auth.startswith("Bearer ") else ""
            operator = app.store.authenticate(bearer) if bearer else None
            if operator is None:
                self.send_response(401); self.send_header("WWW-Authenticate", "Bearer"); self.end_headers(); return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1 or length > 65536:
                    raise ValueError("tamaño JSON inválido")
                req = json.loads(self.rfile.read(length))
                if not isinstance(req, dict): raise ValueError("JSON-RPC debe ser objeto")
                method, params = req.get("method"), req.get("params", {})
                result = app.dispatch(operator, method, params)
                if "id" not in req:
                    self.send_response(202); self.end_headers(); return
                body = {"jsonrpc": "2.0", "id": req["id"], "result": result}
                self._json(200, body)
            except PermissionError as exc:
                self._rpc_error(403, req.get("id") if "req" in locals() else None, -32003, str(exc))
            except LookupError as exc:
                self._rpc_error(200, req.get("id") if "req" in locals() else None, -32601, str(exc))
            except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
                self._rpc_error(400, req.get("id") if "req" in locals() else None, -32602, str(exc))
            except Exception:
                self._rpc_error(500, req.get("id") if "req" in locals() else None, -32603, "error interno")
        def _rpc_error(self, status, request_id, code, message):
            self._json(status, {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}})
        def _json(self, status, body):
            data = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
        def log_message(self, fmt, *args):
            # Never log headers, bodies, query strings, or tokens.
            return
    return Handler


def serve(host: str, port: int, app: MCPApplication) -> None:
    ThreadingHTTPServer((host, port), make_handler(app)).serve_forever()

from ops import register_tools; register_tools(MCPApplication, TOOLS)
