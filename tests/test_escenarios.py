import json
import os
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "tools" / "psql-pglite.mjs"
DISPATCHER = ROOT / "bin" / "lc-missions"


class EscenariosAutonomia(unittest.TestCase):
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
        self.write_psql_wrapper()
        self.env = os.environ.copy()
        self.env.update({"PGLITE_DIR": str(self.db), "PSQL_BIN": str(self.psql), "CODEX_BIN": str(self.codex),
                         "MISSION_EXECUTOR": str(ROOT / "tools/test-mission-exec"),
                         "LC_DIR": str(self.etc), "STORE_ENV": str(self.store), "MISSIONS_DIR": str(self.missions),
                         "WORKER": "scenario-worker", "MAX_PARALLEL": "1", "TIME_SCALE": "0.01",
                         "LEASE_SECONDS": "1", "PROMPT_FILE": str(self.root / "prompt.txt"),
                         "CHILD_PID": str(self.root / "child.pid"), "CODEX_PID": str(self.root / "codex.pid"), "CODEX_PGID": str(self.root / "codex.pgid"), "MODE_FILE": str(self.root / "mode")})
        self.psql_call((ROOT / "db/schema_base.sql").read_text())
        self.psql_call((ROOT / "db/missions.sql").read_text())
        self.psql_call("""INSERT INTO launch_control.mission_projects(project,repo,enabled,max_parallel) VALUES('lab',NULL,true,1);
          INSERT INTO launch_control.flags(scope,kill) VALUES('global',false);
          INSERT INTO launch_control.budgets(project,token_cap,tokens_used,auto_stop) VALUES('lab',0,0,false);""")

    def tearDown(self):
        self.kill_pidfile()
        self.tmp.cleanup()

    def write_psql_wrapper(self):
        self.psql.write_text(f'''#!/bin/sh
exec node "{WRAPPER}" "$@"
''')
        self.psql.chmod(0o755)

    def write_codex(self):
        self.codex.write_text('''#!/usr/bin/env python3
import json, os, pathlib, signal, subprocess, sys, time
prompt=sys.stdin.read()
settings=json.loads(pathlib.Path("fake-codex-settings.json").read_text())
pathlib.Path(settings["prompt_file"]).write_text(prompt)
pathlib.Path(settings["codex_pid"]).write_text(str(os.getpid()))
pathlib.Path(settings["codex_pgid"]).write_text(str(os.getpgrp()))
mode=settings.get("mode", "ok")
if mode == "selfkill": os.kill(os.getpid(), signal.SIGKILL)
if mode == "fail-advance":
 pathlib.Path("AVANCE.txt").write_text("avance persistido")
 print("diagnosis: falta revisar", file=sys.stderr); sys.exit(7)
if mode == "sleep" or mode == "sleep-advance" or mode == "brief":
 if mode == "sleep-advance": pathlib.Path("AVANCE.txt").write_text("avance persistido")
 duration="2" if mode == "brief" else "120"
 child=subprocess.Popen([sys.executable,"-c",f"import time; time.sleep({duration})"])
 pathlib.Path(settings["child_pid"]).write_text(str(child.pid))
 if mode != "brief":
  while True: time.sleep(1)
 child.wait()
pathlib.Path("REPORT.md").write_text("ESTADO: RESUELTO\\nescenario ok\\n")
''')
        self.codex.chmod(0o755)

    def psql_call(self, sql):
        p = subprocess.run([str(self.psql), "postgresql://fake", "-X", "-qAt", "-c", sql], env=self.env,
                           text=True, capture_output=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout

    @staticmethod
    def q(value):
        return "'" + value.replace("'", "''") + "'"

    def create(self, title, max_attempts=2):
        raw = self.psql_call(f"select launch_control.mision_crear('lab',{self.q(title)},{self.q(title)},'scenario',NULL,5,5,{max_attempts},'workspace-write',NULL,NULL)::text")
        return json.loads(raw)["mission_id"]

    def state(self, mid):
        return json.loads(self.psql_call(f"select launch_control.mision_estado({mid},true)::text"))

    def run_once(self, mode="ok", timeout=12):
        raw = self.psql_call("select row_to_json(m)::text from launch_control.missions m where status in ('queued','running') order by mission_id limit 1")
        if raw:
            row = json.loads(raw)
            self.configure_agent(row["mission_id"], mode, int(row["attempts"]) + 1)
        return subprocess.run([str(DISPATCHER), "--once"], env=self.env, cwd=self.root, text=True,
                              capture_output=True, timeout=timeout)

    def configure_agent(self, mid, mode="ok", attempt=1):
        workdir = self.missions / f"m{mid}-a{attempt}"
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / "fake-codex-settings.json").write_text(json.dumps({
            "mode": mode, "prompt_file": self.env["PROMPT_FILE"], "child_pid": self.env["CHILD_PID"],
            "codex_pid": self.env["CODEX_PID"], "codex_pgid": self.env["CODEX_PGID"]}))

    def wait_state(self, mid, status, timeout=12):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.state(mid)["mission"]["status"] == status:
                return self.state(mid)
            time.sleep(.05)
        self.fail(f"misión {mid} no llegó a {status}")

    def assert_pid_dead(self):
        for pidfile in (Path(self.env["CHILD_PID"]), Path(self.env["CODEX_PID"])):
            if not pidfile.exists():
                continue
            pid = int(pidfile.read_text())
            end = time.monotonic() + 2
            while time.monotonic() < end:
                stat = Path(f"/proc/{pid}/stat")
                if not stat.exists() or stat.read_text().split()[2] == "Z":
                    break
                time.sleep(.02)
            else:
                self.fail(f"codex falso {pid} sigue vivo")

    def kill_pidfile(self):
        try:
            pid = int(Path(self.env["CHILD_PID"]).read_text())
            os.kill(pid, signal.SIGKILL)
        except (OSError, ValueError, AttributeError):
            pass

    def test_E1_agent_sigkill_requeues(self):
        mid = self.create("E1")
        self.run_once("selfkill")
        state = self.state(mid)
        self.assertEqual(state["mission"]["status"], "queued")
        self.assertEqual(state["attempts"][0]["outcome"], "error")
        self.assert_pid_dead()

    def test_E2_dispatcher_restart_loses_old_attempt(self):
        mid = self.create("E2")
        self.configure_agent(mid, "sleep")
        proc = subprocess.Popen([str(DISPATCHER), "--once"], env=self.env, cwd=self.root,
                                start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        end = time.monotonic() + 8
        while time.monotonic() < end and not Path(self.env["CHILD_PID"]).exists(): time.sleep(.02)
        self.assertTrue(Path(self.env["CHILD_PID"]).exists(), "agente no arrancó")
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=4)
        # Codex aísla su grupo para cancelaciones; el supervisor del servicio
        # también termina ese grupo al retirar el cgroup de la instancia.
        try: os.killpg(int(Path(self.env["CODEX_PGID"]).read_text()), signal.SIGKILL)
        except (OSError, ValueError): pass
        self.assert_pid_dead()
        time.sleep(1.15)
        self.run_once("ok")
        state = self.state(mid)
        self.assertEqual(state["mission"]["status"], "review")
        self.assertEqual([a["outcome"] for a in state["attempts"]], ["lost", "ok"])
        self.assert_pid_dead()

    def test_E3_two_once_claim_only_once(self):
        mid = self.create("E3")
        self.run_once("ok")
        self.run_once("ok")
        state = self.state(mid)
        self.assertEqual(state["mission"]["status"], "review")
        self.assertEqual(len(state["attempts"]), 1)
        self.assert_pid_dead()

    def test_E4_old_fence_cannot_finish_new_attempt(self):
        mid = self.create("E4")
        first = json.loads(self.psql_call("select launch_control.mision_tomar('old',1)::text"))
        self.psql_call(f"update launch_control.missions set lease_until=now()-interval '2 seconds' where mission_id={mid}")
        self.psql_call("select launch_control.misiones_recuperar()")
        second = json.loads(self.psql_call("select launch_control.mision_tomar('new',1)::text"))
        with self.assertRaisesRegex(AssertionError, "asignación perdida"):
            self.psql_call(f"select launch_control.mision_terminar({mid},'old',{first['attempt_n']},'ok',0,'stale','', 'stale')::text")
        state = self.state(mid)
        self.assertEqual(state["mission"]["lease_owner"], "new")
        self.assertEqual(state["mission"]["attempts"], second["attempt_n"])
        self.assertIsNone(state["attempts"][1]["ended_at"])
        self.assert_pid_dead()

    def test_E5_retry_carries_files_and_diagnosis(self):
        mid = self.create("E5")
        self.run_once("fail-advance")
        self.assertEqual(self.state(mid)["mission"]["status"], "queued")
        self.run_once("ok")
        state = self.state(mid)
        self.assertEqual(state["mission"]["status"], "review")
        self.assertEqual((self.missions / f"m{mid}-a2" / "AVANCE.txt").read_text(), "avance persistido")
        self.assertIn("diagnosis: falta revisar", Path(self.env["PROMPT_FILE"]).read_text())
        self.assert_pid_dead()

    def test_E6_cancel_running_kills_group(self):
        mid = self.create("E6")
        self.configure_agent(mid, "sleep")
        proc = subprocess.Popen([str(DISPATCHER), "--once"], env=self.env, cwd=self.root)
        end = time.monotonic() + 8
        while time.monotonic() < end and not Path(self.env["CHILD_PID"]).exists(): time.sleep(.02)
        self.assertTrue(Path(self.env["CHILD_PID"]).exists())
        self.psql_call(f"select launch_control.mision_cancelar({mid},'scenario')::text")
        proc.wait(timeout=8)
        self.assertEqual(self.state(mid)["mission"]["status"], "cancelled")
        self.assert_pid_dead()

    def test_E7_budget_blocks_running_and_accounts_minutes(self):
        mid = self.create("E7")
        self.configure_agent(mid, "sleep")
        proc = subprocess.Popen([str(DISPATCHER), "--once"], env=self.env, cwd=self.root)
        end = time.monotonic() + 8
        while time.monotonic() < end and not Path(self.env["CHILD_PID"]).exists(): time.sleep(.02)
        self.assertTrue(Path(self.env["CHILD_PID"]).exists())
        queued = self.create("E7 queued")
        self.psql_call("update launch_control.budgets set token_cap=1,tokens_used=1,auto_stop=true where project='lab'")
        proc.wait(timeout=8)
        state = self.state(mid)
        self.assertEqual(state["mission"]["status"], "blocked")
        self.assertEqual(state["attempts"][0]["outcome"], "blocked")
        self.assertEqual(self.state(queued)["mission"]["status"], "queued")
        self.assertTrue(json.loads(self.psql_call("select exists(select 1 from launch_control.alerts where kind='mission_blocked')::text")))
        self.assert_pid_dead()
        self.psql_call(f"select launch_control.mision_cancelar({queued},'scenario')::text")
        # Una terminación normal factura ceil(minutos) en budgets.
        mid2 = self.create("E7 budget accounting")
        self.psql_call("update launch_control.budgets set auto_stop=false,token_cap=100,tokens_used=0 where project='lab'")
        self.run_once("ok")
        used = int(self.psql_call("select tokens_used::text from launch_control.budgets where project='lab'"))
        self.assertGreaterEqual(used, 1)
        self.assertEqual(self.state(mid2)["mission"]["status"], "review")

    def test_E8_temporary_and_permanent_control_plane_disconnect(self):
        mid = self.create("E8 temporary")
        fail = self.root / "fail-heartbeats"
        count = self.root / "fail-count"
        wrapper = self.root / "flaky-psql"
        wrapper.write_text(f'''#!/usr/bin/env python3
import os,sys,subprocess
q=sys.argv[-1] if sys.argv else ''
marker={str(fail)!r}; countfile={str(count)!r}
if 'mision_latido' in q and os.path.exists(marker):
 n=int(open(countfile).read()) if os.path.exists(countfile) else 0
 if n==1:
  open(countfile,'w').write(str(n+1)); print('red temporal',file=sys.stderr); sys.exit(1)
 open(countfile,'w').write(str(n+1))
os.execv({str(self.psql)!r},[{str(self.psql)!r}]+sys.argv[1:])
''')
        wrapper.chmod(0o755)
        self.env["PSQL_BIN"] = str(wrapper)
        self.configure_agent(mid, "brief")
        Path(fail).touch()
        proc = subprocess.Popen([str(DISPATCHER), "--once"], env=self.env, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        end = time.monotonic() + 8
        while time.monotonic() < end and not Path(self.env["CHILD_PID"]).exists(): time.sleep(.02)
        self.assertTrue(Path(self.env["CHILD_PID"]).exists())
        # Dos errores y luego el plano vuelve; el agente termina por sí solo.
        out, err = proc.communicate(timeout=10)
        self.assertEqual(self.state(mid)["mission"]["status"], "review", err)
        self.assertTrue(self.state(mid)["mission"]["report"])
        self.assert_pid_dead()
        # La variante permanente pierde la conexión solo en heartbeats y debe matar el grupo.
        self.env["PSQL_BIN"] = str(self.psql)
        mid2 = self.create("E8 permanent")
        never = self.root / "never"
        wrapper.write_text(f'''#!/usr/bin/env python3
import os,sys
q=sys.argv[-1] if sys.argv else ''
marker={str(never)!r}
if 'mision_latido' in q:
 if not os.path.exists(marker): open(marker,'w').write('1')
 else: print('sin red',file=sys.stderr); sys.exit(1)
os.execv({str(self.psql)!r},[{str(self.psql)!r}]+sys.argv[1:])
''')
        wrapper.chmod(0o755)
        self.env["PSQL_BIN"] = str(wrapper)
        self.configure_agent(mid2, "sleep")
        proc = subprocess.Popen([str(DISPATCHER), "--once"], env=self.env, cwd=self.root, stderr=subprocess.PIPE, text=True)
        end = time.monotonic() + 8
        while time.monotonic() < end and not Path(self.env["CHILD_PID"]).exists(): time.sleep(.02)
        self.assertTrue(Path(self.env["CHILD_PID"]).exists())
        _, err = proc.communicate(timeout=10)
        state = self.state(mid2)
        self.assertIn("sin conexión con el plano de control", state["attempts"][0]["diagnosis"])
        self.assertEqual(state["mission"]["status"], "queued")
        self.assertIn("latido falló", err)
        self.assert_pid_dead()

    def test_E9_global_kill_prevents_take_and_stops_running(self):
        blocked = self.create("E9 queued")
        self.psql_call("update launch_control.flags set kill=true where scope='global'")
        self.run_once("ok")
        self.assertEqual(self.state(blocked)["mission"]["status"], "queued")
        self.psql_call("update launch_control.flags set kill=false where scope='global'")
        self.psql_call(f"select launch_control.mision_cancelar({blocked},'scenario')::text")
        running = self.create("E9 running")
        self.configure_agent(running, "sleep")
        proc = subprocess.Popen([str(DISPATCHER), "--once"], env=self.env, cwd=self.root)
        end = time.monotonic() + 8
        while time.monotonic() < end and not Path(self.env["CHILD_PID"]).exists(): time.sleep(.02)
        self.assertTrue(Path(self.env["CHILD_PID"]).exists())
        self.psql_call("update launch_control.flags set kill=true where scope='global'")
        proc.wait(timeout=8)
        state = self.state(running)
        self.assertEqual(state["mission"]["status"], "blocked")
        self.assertEqual(state["attempts"][0]["outcome"], "blocked")
        self.psql_call("update launch_control.flags set kill=false where scope='global'")
        self.assert_pid_dead()

    def test_project_kill_stops_only_its_project(self):
        active = self.create("project kill active")
        self.psql_call("insert into launch_control.mission_projects(project,repo,enabled,max_parallel) values('other',null,true,1)")
        other = json.loads(self.psql_call("select launch_control.mision_crear('other','other mission','do other','scenario',null,5,5,2,'workspace-write',false,null)::text"))["mission_id"]
        self.configure_agent(active, "sleep")
        proc = subprocess.Popen([str(DISPATCHER), "--once"], env=self.env, cwd=self.root)
        end = time.monotonic() + 8
        while time.monotonic() < end and not Path(self.env["CHILD_PID"]).exists(): time.sleep(.02)
        self.assertTrue(Path(self.env["CHILD_PID"]).exists())
        self.psql_call("insert into launch_control.flags(scope,kill) values('project:lab',true) on conflict(scope) do update set kill=true")
        proc.wait(timeout=8)
        self.assertEqual(self.state(active)["mission"]["status"], "blocked")
        self.configure_agent(other, "ok")
        self.run_once("ok")
        self.assertEqual(self.state(other)["mission"]["status"], "review")
        self.psql_call("update launch_control.flags set kill=false where scope='project:lab'")
        self.assert_pid_dead()

    def test_E10_service_finishes_three_without_operator_calls(self):
        mids = [self.create(f"E10 {i}") for i in range(3)]
        for mid in mids:
            self.configure_agent(mid, "ok")
        proc = subprocess.Popen([str(DISPATCHER)], env=self.env, cwd=self.root, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            time.sleep(12)
        finally:
            proc.terminate()
            try: proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill(); proc.wait(timeout=3)
        for mid in mids:
            self.assertEqual(self.state(mid)["mission"]["status"], "review")
        self.assert_pid_dead()


if __name__ == "__main__":
    unittest.main()
