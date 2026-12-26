import json
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

from server import FixedExecutor, MCPApplication, MemoryStore, PsqlStore, make_handler, token_digest


class FakeExecutor(FixedExecutor):
    def __init__(self): self.calls = 0
    def postulador_status(self):
        self.calls += 1
        return {"version": "test", "running": True}


class MCPTests(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore(
            {"ana": token_digest("ana-token"), "bea": token_digest("bea-token")},
            {"ana": {("kentra", "fleet.read"), ("kentra", "mission.read"), ("postulador", "service.read")},
             "bea": set()},
            {"fleets": {"kentra": [{"fleet_id": "k", "desired_n": 1}]},
             "missions": [{"mission_id": 9, "project": "kentra", "status": "running"}]})
        self.executor = FakeExecutor()
        self.app = MCPApplication(self.store, self.executor)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.app, allow_static=True))
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True); self.thread.start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close(); self.thread.join()

    def post(self, payload, token=None):
        c = HTTPConnection("127.0.0.1", self.port)
        headers = {"Content-Type": "application/json"}
        if token: headers["Authorization"] = "Bearer " + token
        c.request("POST", "/mcp", json.dumps(payload), headers)
        response = c.getresponse(); result = response.status, response.read()
        c.close(); return result

    def test_missing_token_is_401(self):
        self.assertEqual(self.post({"jsonrpc": "2.0", "id": 1, "method": "initialize"})[0], 401)

    def test_other_operator_without_permission_is_denied_and_audited(self):
        status, body = self.post({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                  "params": {"name": "fleet_state", "arguments": {"project": "kentra"}}}, "bea-token")
        self.assertEqual(status, 403); self.assertIn(b"sin permiso", body)
        self.assertEqual(self.store.audit_rows[-1]["outcome"] if "outcome" in self.store.audit_rows[-1] else self.store.audit_rows[-1]["detail"]["outcome"], "denied")

    def test_unknown_tool_is_error_and_audited(self):
        status, body = self.post({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                  "params": {"name": "shell", "arguments": {"command": "id"}}}, "ana-token")
        self.assertEqual(status, 200); self.assertIn(b"herramienta inexistente", body)
        self.assertEqual(self.store.audit_rows[-1]["detail"]["outcome"], "not_found")

    def test_reads_and_audits_each_successful_call(self):
        for i, name, args in [(4, "fleet_state", {"project": "kentra"}),
                              (5, "missions_list", {"project": "kentra"}),
                              (6, "mission_status", {"project": "kentra", "mission_id": 9}),
                              (7, "postulador_status", {})]:
            status, body = self.post({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                                      "params": {"name": name, "arguments": args}}, "ana-token")
            self.assertEqual(status, 200, body)
        self.assertEqual(len(self.store.audit_rows), 4)

    def test_tool_parameters_never_reach_executor(self):
        status, _ = self.post({"jsonrpc": "2.0", "id": 8, "method": "tools/call",
                              "params": {"name": "postulador_status", "arguments": {"command": "echo pwn"}}}, "ana-token")
        self.assertEqual(status, 400)
        self.assertEqual(self.executor.calls, 0)
        status, _ = self.post({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                              "params": {"name": "postulador_status", "arguments": {}}}, "ana-token")
        self.assertEqual(status, 200)
        self.assertEqual(self.executor.calls, 1)

    def test_psql_adapter_uses_static_argv_without_shell(self):
        calls = []
        class Result: stdout = "operator-1\n"
        def fake_run(argv, **kwargs):
            calls.append((argv, kwargs)); return Result()
        db = PsqlStore("postgresql://test.invalid/db", run=fake_run)
        self.assertEqual(db.authenticate("token-with-;DROP TABLE"), "operator-1")
        argv, kwargs = calls[0]
        self.assertFalse(kwargs["shell"])
        self.assertIn("digest=" + token_digest("token-with-;DROP TABLE"), argv)
        self.assertTrue(argv[-1].startswith("SELECT operator_id FROM launch_control.mcp_operators"))

    def test_initialize_and_tools_list(self):
        self.assertEqual(self.post({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, "ana-token")[0], 200)
        _, body = self.post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, "ana-token")
        tools = json.loads(body)["result"]["tools"]
        self.assertEqual(len(tools), 16)
        self.assertEqual(sum(bool(t["annotations"]["readOnlyHint"]) for t in tools), 10)


if __name__ == "__main__": unittest.main()
