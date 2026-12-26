"""Minimal stdlib Streamable HTTP MCP server for Launch Control read tools."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse
from html import escape
try:
    from .oauth import OAuthServer, MemoryOAuthStore
    from .ops import register_tools
except ImportError:  # direct script execution
    from oauth import OAuthServer, MemoryOAuthStore
    from ops import register_tools


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class MemoryStore:
    """Injectable example store. Production adapter must query launch_control."""
    def __init__(self, token_hashes: dict[str, str], grants: dict[str, set[tuple[str, str]]], data: dict[str, Any]):
        self.token_hashes = token_hashes  # operator -> SHA-256 digest; no plaintext tokens
        self.grants = grants
        self.data = data
        self.audit_rows: list[dict[str, Any]] = []
        self.alert_rows: list[dict[str, Any]] = []

    def authenticate(self, bearer: str) -> str | None:
        digest = token_digest(bearer)
        return next((op for op, saved in self.token_hashes.items()
                     if hmac.compare_digest(digest, saved)), None)

    def allowed(self, operator: str, project: str, operation: str) -> bool:
        return (project, operation) in self.grants.get(operator, set()) or ("*", operation) in self.grants.get(operator, set())

    def audit(self, actor: str, action: str, scope: str, detail: dict[str, Any]) -> None:
        # Production implementation inserts into launch_control.audit.
        self.audit_rows.append({"actor": actor, "action": action, "scope": scope, "detail": detail})

    def alert(self, operator: str, operation: str, project: str, detail: dict[str, Any]) -> None:
        self.alert_rows.append({"operator": operator, "operation": operation, "project": project, **detail})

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

    def alert(self, operator: str, operation: str, project: str, detail: dict[str, Any]) -> None:
        message = json.dumps({"operator": operator, "operation": operation, "project": project, **detail}, ensure_ascii=False)
        self._query("INSERT INTO launch_control.alerts(severity,fleet_id,kind,message,delivered,acked) VALUES ('info',:'project',:'operation',:'message',false,false)", project=project, operation=operation, message=message)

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


def make_handler(app: MCPApplication, oauth: OAuthServer | None = None, allow_static: bool = False) -> type[BaseHTTPRequestHandler]:
    limiter = {}
    class Handler(BaseHTTPRequestHandler):
        server_version = "lc-mcp/0.1"
        def do_POST(self):
            path = urlparse(self.path).path
            local_path = path[len(oauth.prefix):] if oauth and oauth.prefix and path.startswith(oauth.prefix + "/") else path
            if oauth and local_path == "/register":
                try: self._json(201, oauth.register(self._body()))
                except ValueError as exc: self._oauth_error(str(exc))
                return
            if oauth and local_path == "/token":
                try: self._json(200, oauth.token(self._body()))
                except ValueError as exc: self._oauth_error(str(exc))
                return
            if oauth and local_path == "/authorize":
                try:
                    form = self._body(form=True)
                    dest = oauth.authorize_post(form.get("csrf", ""), form.get("operator_token", ""))
                    self.send_response(303); self.send_header("Location", dest); self.end_headers()
                except ValueError: self._html(400, "Autorización no válida")
                return
            if path != (oauth.prefix + "/mcp" if oauth else "/mcp"):
                self.send_error(404); return
            auth = self.headers.get("Authorization", "")
            bearer = auth[7:] if auth.startswith("Bearer ") else ""
            operator = oauth.authenticate(bearer) if oauth and bearer else None
            if operator is None and allow_static and bearer: operator = app.store.authenticate(bearer)
            if operator is None:
                self.send_response(401); challenge = 'Bearer'
                if oauth: challenge += ', resource_metadata="' + oauth.base + '/.well-known/oauth-protected-resource"'
                self.send_header("WWW-Authenticate", challenge); self.end_headers(); return
            now = __import__("time").monotonic()
            identity = (operator, self.client_address[0])
            events = [t for t in limiter.get(identity, []) if now - t < 60]
            if len(events) >= 60:
                self.send_response(429); self.send_header("Retry-After", "60"); self.end_headers(); return
            events.append(now); limiter[identity] = events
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
        def _body(self, form=False):
            n = int(self.headers.get("Content-Length", "0"))
            if n > 16384: raise ValueError("invalid_request")
            raw = self.rfile.read(n).decode()
            if form: return {k:v[0] for k,v in parse_qs(raw).items()}
            value = json.loads(raw)
            if not isinstance(value, dict): raise ValueError("invalid_request")
            return value
        def _oauth_error(self, error):
            data = json.dumps({"error": error if error in ("invalid_grant", "invalid_client_metadata", "invalid_redirect_uri", "registration_limit", "temporarily_unavailable", "unsupported_grant_type", "invalid_request", "access_denied") else "invalid_request"}).encode()
            self.send_response(400); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
        def _html(self, status, message):
            data = ("<!doctype html><meta charset=utf-8><title>Launch Control</title><p>"+escape(message)+"</p>").encode()
            self.send_response(status); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(data))); self._security(); self.end_headers(); self.wfile.write(data)
        def _security(self):
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.send_header("X-Frame-Options", "DENY"); self.send_header("X-Content-Type-Options", "nosniff"); self.send_header("Referrer-Policy", "no-referrer"); self.send_header("Cache-Control", "no-store")
        def do_GET(self):
            if not oauth: self.send_error(404); return
            path = urlparse(self.path).path
            local_path = path[len(oauth.prefix):] if oauth.prefix and path.startswith(oauth.prefix + "/") else path
            if local_path == "/.well-known/oauth-protected-resource": self._json(200, oauth.resource_metadata); return
            if local_path == "/.well-known/oauth-authorization-server": self._json(200, oauth.server_metadata); return
            if local_path == "/authorize":
                try:
                    q = {k:v[0] for k,v in parse_qs(urlparse(self.path).query).items()}
                    csrf = oauth.begin(q, self.client_address[0])
                    body = ('<!doctype html><meta charset=utf-8><title>Launch Control MCP</title><h1>Autorizar Launch Control MCP</h1><p>Servidor MCP remoto de Launch Control.</p><form method="post" action="'+oauth.prefix+'/authorize"><input type="hidden" name="csrf" value="'+escape(csrf, quote=True)+'"><label>Token personal <input type="password" name="operator_token" required autocomplete="off"></label><button>Autorizar</button></form>').encode()
                    self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(body))); self._security(); self.end_headers(); self.wfile.write(body)
                except ValueError: self._html(400, "Solicitud no válida")
                return
            self.send_error(404)
        def log_message(self, fmt, *args):
            # Never log headers, bodies, query strings, or tokens.
            return
    return Handler


def serve(host: str, port: int, app: MCPApplication) -> None:
    store = MemoryOAuthStore()
    store.operator_check = app.store.authenticate
    store.operator_check_for_id = lambda operator: operator in getattr(app.store, "token_hashes", {})
    public = os.environ.get("LC_MCP_PUBLIC_URL")
    oauth = OAuthServer(store, public) if public else None
    ThreadingHTTPServer((host, port), make_handler(app, oauth, os.environ.get("LC_MCP_ALLOW_STATIC_BEARER") == "1")).serve_forever()


register_tools(MCPApplication, TOOLS)
