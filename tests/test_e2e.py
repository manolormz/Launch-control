import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "tools" / "psql-pglite.mjs"
DISPATCHER = ROOT / "bin" / "lc-missions"


class MissionE2ETest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = self.root / "pgdata"
        self.etc = self.root / "etc"
        self.etc.mkdir()
        self.missions = self.root / "missions"
        self.store = self.root / "store.env"
        self.store.write_text("STORE_URL=postgresql://test:fake@localhost/db\n")
        self.codex = self.root / "codex"
        self.write_codex()
        self.psql = self.root / "psql"
        self.psql.write_text(f'#!/bin/sh\nexec node "{WRAPPER}" "$@"\n')
        self.psql.chmod(0o755)
        self.env = os.environ.copy()
        self.env.update({"PGLITE_DIR": str(self.db), "PSQL_BIN": str(self.psql),
                         "CODEX_BIN": str(self.codex), "LC_DIR": str(self.etc),
                         "MISSION_EXECUTOR": str(ROOT / "tools/test-mission-exec"),
                         "STORE_ENV": str(self.store), "MISSIONS_DIR": str(self.missions),
                         "WORKER": "e2e-worker", "MAX_PARALLEL": "1", "TIME_SCALE": "0.02"})
        for sql_file in (ROOT / "db" / "schema_base.sql", ROOT / "db" / "missions.sql"):
            self.psql_call(sql_file.read_text())
        self.psql_call("""INSERT INTO launch_control.mission_projects(project,repo,enabled,max_parallel)
                          VALUES('lab',NULL,true,1);
                          INSERT INTO launch_control.flags(scope,kill) VALUES('global',false);""")

    def tearDown(self):
        self.tmp.cleanup()

    def write_codex(self):
        self.codex.write_text('''#!/usr/bin/env python3
import json, os, pathlib, subprocess, sys, time
prompt = sys.stdin.read()
settings = json.loads(pathlib.Path("fake-codex-settings.json").read_text())
pathlib.Path(settings["prompt_file"]).write_text(prompt)
mode = settings.get("mode", "ok")
if mode == "fail":
    print("diagnosis deliberada: falta un caso", file=sys.stderr); sys.exit(7)
if mode == "sleep":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    pathlib.Path(settings["child_pid"]).write_text(str(child.pid))
    while True: time.sleep(1)
pathlib.Path("REPORT.md").write_text("ESTADO: RESUELTO\\nIntegración e2e.\\n")
''')
        self.codex.chmod(0o755)

    def psql_call(self, sql):
        p = subprocess.run([str(self.psql), "postgresql://fake", "-X", "-qAt", "-c", sql],
                           env=self.env, text=True, capture_output=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout

    def create(self, title, prompt, max_attempts=2):
        raw = self.psql_call("select launch_control.mision_crear('lab',%s,%s,'e2e',NULL,5,5,%d,'workspace-write',NULL,NULL)::text" %
                             (self.quote(title), self.quote(prompt), max_attempts))
        return json.loads(raw)["mission_id"]

    @staticmethod
    def quote(s):
        return "'" + s.replace("'", "''") + "'"

    def state(self, mid):
        return json.loads(self.psql_call(f"select launch_control.mision_estado({mid},true)::text"))

    def run_dispatch(self, mode="ok", timeout=12):
        mid = int(self.psql_call("select mission_id from launch_control.missions where status='queued' order by mission_id limit 1"))
        env = self.env.copy()
        prompt_file = self.root / f"prompt-{time.time_ns()}.txt"
        workdir = self.missions / f"m{mid}-a1"
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / "fake-codex-settings.json").write_text(json.dumps({
            "mode": mode, "prompt_file": str(prompt_file), "child_pid": str(self.root / "child.pid")}))
        proc = subprocess.run([str(DISPATCHER), "--once"], env=env, cwd=self.root,
                              capture_output=True, text=True, timeout=timeout)
        return proc, prompt_file

    def test_success_and_retry_context(self):
        mid = self.create("éxito", "PROMPT ESPECIAL PARA LA PRUEBA", 2)
        proc, prompt_file = self.run_dispatch()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        state = self.state(mid)
        self.assertEqual(state["mission"]["status"], "review")
        self.assertIn("Integración e2e", state["mission"]["report"])
        self.assertEqual(state["attempts"][0]["outcome"], "ok")
        self.assertIn("PROMPT ESPECIAL PARA LA PRUEBA", prompt_file.read_text())

        mid = self.create("reintento", "PROMPT DEL REINTENTO", 2)
        proc, _ = self.run_dispatch("fail")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        state = self.state(mid)
        self.assertEqual(state["mission"]["status"], "queued")
        self.assertEqual(state["attempts"][0]["outcome"], "error")
        proc, prompt_file = self.run_dispatch("ok")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("diagnosis deliberada: falta un caso", prompt_file.read_text())
        self.assertIn("Intentos anteriores", prompt_file.read_text())

    def test_cancel_kill_and_stop(self):
        mid = self.create("cancelación", "dormir")
        env = self.env.copy()
        workdir = self.missions / f"m{mid}-a1"
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / "fake-codex-settings.json").write_text(json.dumps({
            "mode": "sleep", "prompt_file": str(self.root / "cancel-prompt"),
            "child_pid": str(self.root / "child.pid")}))
        proc = subprocess.Popen([str(DISPATCHER), "--once"], env=env, cwd=self.root,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline and not (self.root / "child.pid").exists(): time.sleep(0.02)
        self.assertTrue((self.root / "child.pid").exists(), "Codex falso no arrancó")
        self.psql_call(f"select launch_control.mision_cancelar({mid},'test')::text")
        out, err = proc.communicate(timeout=6)
        self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(self.state(mid)["mission"]["status"], "cancelled")
        child = int((self.root / "child.pid").read_text())
        stat = Path(f"/proc/{child}/stat")
        self.assertTrue(not stat.exists() or stat.read_text().split()[2] == "Z", "quedó hijo vivo")

        mid = self.create("kill global", "no debe correr")
        self.psql_call("update launch_control.flags set kill=true where scope='global'")
        proc, _ = self.run_dispatch()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.state(mid)["mission"]["status"], "queued")
        self.psql_call("update launch_control.flags set kill=false where scope='global'")
        (self.etc / "STOP").touch()
        proc, _ = self.run_dispatch()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.state(mid)["mission"]["status"], "queued")


if __name__ == "__main__":
    unittest.main()
