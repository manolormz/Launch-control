import json
import os
import socket
import socketserver
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.client import HTTPConnection
from pathlib import Path


class BrokerHandler(socketserver.StreamRequestHandler):
    def handle(self):
        request = json.loads(self.rfile.readline())
        op = request["op"]
        result = ({"status": "deployed", "sha": request.get("args", {}).get("sha")} if op == "deploy_commit" else
                  {"current": "0" * 40, "target": request.get("args", {}).get("sha"), "files": ["src/a.py"], "on_branch": True, "patch_clean": True}) if op in ("deploy_commit", "deploy_plan") else [
            {"at": "2026-12-26T00:00:00Z", "portal": "example", "title": "Engineer", "company": "Example", "location": "CDMX", "status": "new", "detail": "safe"}
        ]
        self.wfile.write((json.dumps({"ok": True, "result": result}) + "\n").encode())


class MCPProcessSmoke(unittest.TestCase):
    def test_oauth_http_catalog_tools_and_rate_limit(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sock_path = str(root / "broker.sock")
            class UnixServer(socketserver.ThreadingUnixStreamServer):
                daemon_threads = True
            broker = UnixServer(sock_path, BrokerHandler)
            bt = threading.Thread(target=broker.serve_forever, daemon=True); bt.start()
            psql = root / "psql"
            state = root / "psql-state.json"
            psql.write_text('''#!/usr/bin/env python3
import json,os,sys
a=sys.argv[1:]; sql=sys.stdin.read() if "--file" in a else a[-1]
v={a[i+1].split("=",1)[0]:a[i+1].split("=",1)[1] for i,x in enumerate(a[:-1]) if x=="--set"}
state=os.environ["SMOKE_STATE"]
open(os.environ["SMOKE_TRACE"],"a").write(sql+"\\n")
if "json_agg(json_build_object" in sql: print(json.dumps([{"id":"client-smoke","uris":["https://chatgpt.com/connector_platform_oauth_redirect"]}]))
elif "mcp_oauth_register" in sql: print("client-smoke")
elif "mcp_operators WHERE token_hash" in sql: print("alice" if v.get("h")=="" else "alice")
elif "mcp_operators WHERE operator_id" in sql: print("1")
elif "t.kind='access'" in sql: print("alice")
elif "mcp_oauth_attempt_allowed" in sql: print("t")
elif "INSERT INTO launch_control.mcp_oauth_csrf" in sql: print("1")
elif "INSERT INTO launch_control.mcp_oauth_codes" in sql:
 json.dump({"client_id":v["cid"],"redirect_uri":v["uri"],"code_challenge":v["challenge"],"operator_id":v["op"],"exp":float(v["exp"])},open(state,"w"))
elif "UPDATE launch_control.mcp_oauth_codes SET consumed_at" in sql:
 print(json.dumps(json.load(open(state))))
elif "SELECT operator_id FROM launch_control.mcp_operators" in sql: print("alice")
elif "SELECT EXISTS(SELECT 1 FROM launch_control.mcp_grants" in sql: print("t")
else: print("")
''')
            psql.chmod(0o755)
            port_sock = socket.socket(); port_sock.bind(("127.0.0.1", 0)); port = port_sock.getsockname()[1]; port_sock.close()
            env = dict(os.environ, LC_MCP_LISTEN=f"127.0.0.1:{port}", LC_MCP_PUBLIC_URL="https://smoke.invalid/lc-mcp",
                       LC_MCP_STATE_KEY="smoke-state-key-at-least-thirty-two-bytes", STORE_URL="postgresql://simulated/only",
                       LC_OPS_SOCKET=sock_path, LC_MCP_PSQL_BIN=str(psql), SMOKE_STATE=str(state), LC_MCP_APPROVAL_POLICY='{"deploy_commit":"none"}')
            trace = root / "psql.trace"; env["SMOKE_TRACE"] = str(trace)
            server_log = (root / "server.log").open("w+")
            proc = subprocess.Popen(["python3", "-m", "mcp.main"], cwd=Path(__file__).parent.parent,
                                    env=env, stdout=subprocess.DEVNULL, stderr=server_log)
            def cleanup():
                if proc.poll() is None: proc.terminate()
                try: proc.wait(timeout=3)
                except subprocess.TimeoutExpired: proc.kill(); proc.wait(timeout=3)
                server_log.close(); broker.shutdown(); broker.server_close(); broker_thread_join(bt)
            self.addCleanup(cleanup)
            def request(method, path, body=None, headers=None):
                conn = HTTPConnection("127.0.0.1", port, timeout=3)
                conn.request(method, path, body, headers or {}); response = conn.getresponse()
                result = response.status, dict(response.getheaders()), response.read(); conn.close(); return result
            for _ in range(60):
                try:
                    status, _, _ = request("GET", "/healthz")
                    if status == 200: break
                except OSError: time.sleep(.05)
            self.assertEqual(status, 200)
            self.assertEqual(request("GET", "/.well-known/oauth-authorization-server/lc-mcp")[0], 200)
            self.assertEqual(request("GET", "/.well-known/oauth-protected-resource/lc-mcp")[0], 200)
            uri = "https://chatgpt.com/connector_platform_oauth_redirect"
            status, _, raw = request("POST", "/lc-mcp/register", json.dumps({"redirect_uris": [uri]}), {"Content-Type": "application/json"})
            self.assertEqual(status, 201); client = json.loads(raw)["client_id"]
            verifier = "v" * 43
            import base64, hashlib
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            query = urllib.parse.urlencode({"client_id": client, "redirect_uri": uri, "code_challenge": challenge, "code_challenge_method": "S256"})
            status, headers, raw = request("GET", "/lc-mcp/authorize?" + query)
            self.assertEqual(status, 200); csrf = raw.decode().split('name="csrf" value="', 1)[1].split('"', 1)[0]
            cookie = headers["Set-Cookie"].split(";", 1)[0]
            status, headers, _ = request("POST", "/lc-mcp/authorize", urllib.parse.urlencode({"csrf": csrf, "operator_token": "personal"}),
                                         {"Content-Type": "application/x-www-form-urlencoded", "Cookie": cookie})
            self.assertEqual(status, 303)
            # The fake database returns a fixed authorization code grant on consumption.
            status, _, raw = request("POST", "/lc-mcp/token", json.dumps({"grant_type": "authorization_code", "code": "x", "client_id": client,
                                   "redirect_uri": uri, "code_verifier": verifier}), {"Content-Type": "application/json"})
            self.assertEqual(status, 200, raw.decode()); token = json.loads(raw)["access_token"]
            auth = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
            def rpc(method, params=None, rid=1):
                obj = {"jsonrpc": "2.0", "id": rid, "method": method}
                if params is not None: obj["params"] = params
                return request("POST", "/lc-mcp/mcp", json.dumps(obj), auth)
            self.assertEqual(rpc("initialize")[0], 200)
            status, _, raw = rpc("tools/list"); self.assertEqual(status, 200)
            names = [x["name"] for x in json.loads(raw)["result"]["tools"]]
            expected = {"fleet_status", "fleet_set", "budget_status", "budget_set", "flags", "missions_list", "mission_status",
                        "mission_create", "mission_cancel", "mission_approve", "mission_reject", "mission_retry", "applications_recent",
                        "applications_stats", "request_confirm", "request_execute", "mission_create_request", "mission_cancel_request",
                        "mission_approve_request", "mission_reject_request", "mission_retry_request", "fleet_set_request", "budget_set_request",
                        "flags_request", "server_status", "containers_status", "container_logs", "deploy_plan", "deploy_commit",
                        "deployment_verify", "backups_list", "rollback", "service_restart"}
            self.assertEqual(len(names), 33); self.assertEqual(set(names), expected)
            self.assertEqual(rpc("tools/call", {"name": "applications_recent", "arguments": {"limit": 2}})[0], 200)
            status, _, raw = rpc("tools/call", {"name": "deploy_plan", "arguments": {"repo": "postulador-mx", "sha": "a" * 40}}, rid=2)
            if status != 200: server_log.flush()
            self.assertEqual(status, 200, raw.decode() + "\n" + (root / "server.log").read_text()); self.assertIn(b"on_branch", raw)
            status, _, raw = rpc("tools/call", {"name": "deploy_commit", "arguments": {"repo": "postulador-mx", "sha": "a" * 40}}, rid=3)
            self.assertEqual(status, 200); self.assertIn(b"deployed", raw)
            trace_text = trace.read_text()
            self.assertIn("INSERT INTO launch_control.alerts", trace_text)
            self.assertIn("INSERT INTO launch_control.audit", trace_text)
            statuses = [rpc("tools/list", rid=10+i)[0] for i in range(62)]
            self.assertIn(429, statuses)


def broker_thread_join(thread):
    thread.join(timeout=2)


if __name__ == "__main__": unittest.main()
