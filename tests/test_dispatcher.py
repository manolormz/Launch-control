import json
import os
import signal
import subprocess
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bin" / "lc-missions"


class DispatcherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.state = self.root / "state.json"
        self.store = self.root / "store.env"
        self.store.write_text("STORE_URL=postgresql://test:fake@localhost/db\n")
        self.done = self.root / "done.json"
        self.pidfile = self.root / "child.pid"
        self.write_fake_psql()
        self.write_fake_codex()
        self.env = os.environ.copy()
        self.env.update({"LC_DIR": str(self.root / "etc"),
                         "MISSIONS_DIR": str(self.root / "missions"),
                         "STORE_ENV": str(self.store), "PSQL_BIN": "psql", "CODEX_BIN": "codex",
                         "MISSION_EXECUTOR": str(ROOT / "tools/test-mission-exec"),
                         "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
                         "STATE_FILE": str(self.state),
                         "DONE_FILE": str(self.done), "CHILD_PID": str(self.pidfile),
                         "TERM_COUNT_FILE": str(self.root / "term-count"),
                         "WORKER": "test-worker", "TIME_SCALE": "0.03"})
        self.env["LC_DIR"] = str(self.root / "etc")
        Path(self.env["LC_DIR"]).mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def write_fake_psql(self):
        path = self.bin / "psql"
        path.write_text('''#!/usr/bin/env python3
import json, os, re, sys
s = json.load(open(os.environ["STATE_FILE"]))
q = sys.argv[-1]
fn = q.split("select ", 1)[-1].split("(", 1)[0]
if fn.endswith("misiones_recuperar"):
    out = {}
elif fn.endswith("mision_tomar"):
    out = {"mission": s.get("mission"), "attempt_id": 9,
           "attempt_n": s.get("mission", {}).get("n", 1), "repo": s.get("repo")}
elif fn.endswith("mision_estado"):
    out = s.get("state", {})
elif fn.endswith("mision_latido"):
    s["heartbeats"] = s.get("heartbeats", 0) + 1
    open(os.environ["STATE_FILE"], "w").write(json.dumps(s))
    out = {"cancel": s.get("cancel", False), "reason": "cancel" if s.get("cancel") else None}
elif fn.endswith("mision_terminar"):
    count_file = os.environ.get("TERM_COUNT_FILE")
    if count_file:
        count = int(open(count_file).read()) if os.path.exists(count_file) else 0
        count += 1
        open(count_file, "w").write(str(count))
        if count <= int(os.environ.get("TERM_FAILS", "0")):
            print("fallo temporal de red", file=sys.stderr); sys.exit(1)
    args = q[q.index("(")+1:q.rindex(")")]
    vals = re.findall(r"'(?:''|[^'])*'|NULL|true|false|-?\\d+", args)
    vals = [v[1:-1].replace("''", "'") if v.startswith("'") else v for v in vals]
    s["finished"] = vals
    open(os.environ["DONE_FILE"], "w").write(json.dumps(vals))
    out = {"ok": True}
else:
    out = {}
print(json.dumps(out))
''')
        path.chmod(0o755)

    def write_fake_codex(self):
        path = self.bin / "codex"
        path.write_text('''#!/usr/bin/env python3
import json, os, pathlib, signal, subprocess, sys, time
prompt = sys.stdin.read()
pathlib.Path("prompt.saved").write_text(prompt)
settings = json.loads(pathlib.Path("fake-codex-settings.json").read_text())
mode = settings.get("mode", "ok")
if mode == "ok":
    pathlib.Path("REPORT.md").write_text("ESTADO: RESUELTO\\nPrueba simulada.\\n")
    print("token=supersecret https://alice:pw@host/x")
elif mode == "fail":
    print("fallo deliberado", file=sys.stderr); sys.exit(7)
elif mode == "sleep":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    pathlib.Path(settings["child_pid"]).write_text(str(child.pid))
    while True: time.sleep(1)
''')
        path.chmod(0o755)

    def launch(self, mission=None, mode="ok", stop=False, cancel=False, state=None):
        mission = mission or {"mission_id": 41, "n": 2, "title": "test", "prompt": "Haz la tarea",
                              "acceptance": "Debe pasar\\n\\nNota de reintento: cubrir borde", "max_minutes": 5,
                              "project": "lab", "requested_by": "test", "sandbox": "workspace-write", "network": False}
        state = state or {"mission": mission, "state": {"attempts": [
            {"n": 1, "diagnosis": "faltó un caso", "log_tail": "error previo"}]}}
        self.state.write_text(json.dumps(state))
        if stop:
            Path(self.env["LC_DIR"], "STOP").touch()
        if cancel:
            # First heartbeat occurs quickly under TIME_SCALE; fake SQL sees cancel.
            state["cancel"] = True
            self.state.write_text(json.dumps(state))
        attempt = int(mission.get("n", 1))
        workdir = self.root / "missions" / f"m{mission['mission_id']}-a{attempt}"
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / "fake-codex-settings.json").write_text(json.dumps({
            "mode": mode, "child_pid": str(self.pidfile)}))
        return subprocess.run([str(SCRIPT), "--once"], env=self.env, cwd=self.root,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=8)

    def result(self):
        return json.loads(self.done.read_text())

    def test_success_and_prompt_context_and_redaction(self):
        self.launch()
        vals = self.result()
        self.assertEqual(vals[3], "ok")
        self.assertIn("ESTADO: RESUELTO", vals[5])
        prompt = (self.root / "missions/m41-a2/prompt.saved").read_text()
        self.assertIn("faltó un caso", prompt)
        self.assertIn("cubrir borde", prompt)
        self.assertNotIn("supersecret", vals[5])
        self.assertNotIn("alice:pw", vals[5])

    def test_failure_is_error_with_diagnosis(self):
        self.launch(mode="fail")
        vals = self.result()
        self.assertEqual(vals[3], "error")
        self.assertIn("exit code 7", vals[7])

    def test_termination_retries_three_times_and_reports_final_error(self):
        self.env["TERM_FAILS"] = "3"
        proc = self.launch()
        self.assertIn("mision_terminar falló tras 3 intentos", proc.stderr)
        self.assertEqual(int(Path(self.env["TERM_COUNT_FILE"]).read_text()), 3)

    def test_timeout_kills_process_group(self):
        self.env["TIME_SCALE"] = "0.001"
        self.launch(mode="sleep", mission={"mission_id": 41, "n": 3, "prompt": "sleep", "project": "lab", "title": "sleep",
                    "requested_by": "test", "network": False, "max_minutes": 5, "sandbox": "workspace-write"})
        vals = self.result()
        self.assertEqual(vals[3], "timeout")
        self.assert_child_gone()

    def test_cancel_kills_process_group(self):
        # Trigger cancellation after launch by flipping state once the fake starts.
        self.state.write_text(json.dumps({"mission": {"mission_id": 41, "n": 4, "prompt": "sleep", "project": "lab", "title": "sleep",
            "requested_by": "test", "network": False, "max_minutes": 5, "sandbox": "workspace-write"}, "state": {}}))
        workdir = self.root / "missions/m41-a4"
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / "fake-codex-settings.json").write_text(json.dumps({
            "mode": "sleep", "child_pid": str(self.pidfile)}))
        proc = subprocess.Popen([str(SCRIPT), "--once"], env=self.env, cwd=self.root)
        deadline = time.time() + 4
        while time.time() < deadline and not self.pidfile.exists(): time.sleep(0.02)
        state = json.loads(self.state.read_text()); state["cancel"] = True
        self.state.write_text(json.dumps(state))
        proc.wait(timeout=5)
        self.assertEqual(self.result()[3], "cancelled")
        self.assert_child_gone()

    def assert_child_gone(self):
        child = int(self.pidfile.read_text())
        # A terminated process can briefly remain as a zombie; /proc state Z is dead.
        deadline = time.time() + 2
        while time.time() < deadline:
            stat = Path(f"/proc/{child}/stat")
            if not stat.exists() or stat.read_text().split()[2] == "Z": return
            time.sleep(0.03)
        self.fail(f"child {child} sigue vivo")

    def test_startup_guard_rejects_bypass_string_in_source(self):
        import runpy
        module = runpy.run_path(str(SCRIPT), run_name="lc_dispatcher_test")
        bypass = "--dangerously-" + "bypass-approvals-and-sandbox"
        with mock.patch.dict(os.environ):
            os.environ.pop("LC_ALLOW_UNSAFE", None)
            with self.assertRaisesRegex(SystemExit, "bypass"):
                module["startup_guard"]("cmd = " + repr(bypass))

    def test_stop_does_not_take_mission(self):
        self.launch(stop=True)
        self.assertFalse(self.done.exists())


    def test_missing_or_invalid_sandbox_is_blocked(self):
        for value in (None, "unsafe"):
            mission = {"mission_id": 41, "n": 1, "project": "lab", "title": "x", "prompt": "x",
                       "requested_by": "test", "network": False, "max_minutes": 5}
            if value is not None: mission["sandbox"] = value
            self.launch(mission=mission)
            self.assertEqual(self.result()[3], "blocked")
            self.assertIn("sandbox", self.result()[7])

    def test_missing_codex_is_blocked(self):
        self.env["MISSION_EXECUTOR"] = str(self.root / "not-installed")
        self.launch()
        self.assertEqual(self.result()[3], "blocked")
        self.assertIn("ejecutor", self.result()[7])

    def test_startup_guard_rejects_unsafe_environment(self):
        self.env["LC_ALLOW_UNSAFE"] = ""
        proc = subprocess.run([str(SCRIPT), "--once"], env=self.env, cwd=self.root,
                              capture_output=True, text=True, timeout=5)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("LC_ALLOW_UNSAFE", proc.stderr)


if __name__ == "__main__":
    unittest.main()
