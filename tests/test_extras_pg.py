"""Four regression probes against the disposable PostgreSQL 17 in PG_TEST_URL.txt."""
import importlib.util
import importlib.machinery
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
PSQL = "/usr/bin/psql"
URL_FILE = ROOT / "PG_TEST_URL.txt"
_BASE_URL = URL_FILE.read_text().strip() if URL_FILE.exists() else None
URL = urlparse(_BASE_URL)._replace(path="/final_x").geturl() if _BASE_URL else None


def psql(sql, *, check=True, env=None):
    url = URL
    result = subprocess.run(
        [PSQL, url, "-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-c", sql],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, timeout=60,
    )
    # Never allow a connection string from a driver diagnostic into unittest output.
    safe_err = result.stderr.replace(url, "[URL ocultada]")
    if check and result.returncode:
        raise AssertionError(f"psql terminó {result.returncode}: {safe_err}")
    return result.returncode, result.stdout.strip(), safe_err


def q(value):
    return "'" + str(value).replace("'", "''") + "'"


def create(project, title, *, key=None, repo=None):
    return json.loads(psql(
        f"select launch_control.mision_crear({q(project)},{q(title)},{q('prompt')},'pg-test',"
        f"NULL,5,5,2,'workspace-write',false,{q(key) if key else 'NULL'})::text"
    )[1])


def init_database():
    url = URL
    parsed = urlparse(url)
    if parsed.hostname != "127.0.0.1" or parsed.port != 55432 or parsed.path != "/final_x":
        raise RuntimeError("La suite extras requiere la base local final_x")
    psql("DROP SCHEMA IF EXISTS launch_control CASCADE")
    psql((ROOT / "db/schema_base.sql").read_text())
    psql((ROOT / "db/missions.sql").read_text())


class ExtrasPostgresTests(unittest.TestCase):
    def setUp(self):
        init_database()

    def tearDown(self):
        psql("DROP SCHEMA IF EXISTS launch_control CASCADE")

    def project(self, name, *, parallel=8, repo=None):
        psql(f"insert into launch_control.mission_projects(project,repo,max_parallel) values({q(name)},{q(repo) if repo else 'NULL'},{parallel})")
        psql(f"update launch_control.mission_projects set enabled=true where project={q(name)}")

    def test_X1_idempotency_same_key_race_10_connections_20_rounds(self):
        self.project("x1")
        all_errors = []
        mismatches = []
        for round_no in range(20):
            key = f"x1-race-{round_no}"
            barrier = threading.Barrier(10)

            def call(i):
                barrier.wait(timeout=20)
                sql = ("select launch_control.mision_crear('x1','mismo','prompt','pg-test',NULL,5,5,2,"
                       f"'workspace-write',false,{q(key)})::text")
                rc, out, err = psql(sql, check=False)
                if rc:
                    return ("ERROR", err)
                return (json.loads(out)["mission_id"], None)

            with ThreadPoolExecutor(max_workers=10) as pool:
                rows = list(pool.map(call, range(10)))
            errors = [e for _, e in rows if e]
            ids = [mid for mid, _ in rows if mid != "ERROR"]
            count = int(psql(f"select count(*) from launch_control.missions where idempotency_key={q(key)}")[1])
            if errors or len(ids) != 10 or len(set(ids)) != 1 or count != 1:
                all_errors.extend(errors[:3])
                mismatches.append({"round": round_no, "successful_ids": ids, "rows": count})
        summary = (f"{len(all_errors)} llamadas fallaron; ejemplo={(all_errors[0][:240] if all_errors else None)!r}; "
                   f"{len(mismatches)} rondas divergentes; ejemplo={mismatches[:2]!r}")
        if all_errors or mismatches:
            self.fail(summary)

    def test_X2_concurrent_budget_accounting_and_project_scoped_stop(self):
        self.project("x2-a", parallel=8)
        self.project("x2-b", parallel=2)
        psql("insert into launch_control.budgets(project,token_cap,tokens_used,auto_stop) values('x2-a',5,4,true),('x2-b',20,0,true)")
        mids = [create("x2-a", f"a-{i}")["mission_id"] for i in range(6)]
        for i in range(6):
            got = json.loads(psql(f"select launch_control.mision_tomar('x2w{i}',120)::text")[1])
            self.assertEqual(got["mission"]["mission_id"], mids[i])
        # Give all six attempts a deterministic one-minute duration; this avoids sleeping.
        psql("update launch_control.mission_attempts set started_at=now()-interval '30 seconds' where mission_id in (" + ",".join(map(str, mids)) + ")")
        barrier = threading.Barrier(6)

        def finish(mid):
            attempt = int(psql(f"select attempts from launch_control.missions where mission_id={mid}")[1])
            worker = psql(f"select lease_owner from launch_control.missions where mission_id={mid}")[1]
            barrier.wait(timeout=20)
            return psql(f"select launch_control.mision_terminar({mid},{q(worker)},{attempt},'ok',0,'','', 'done')::text", check=False)

        with ThreadPoolExecutor(max_workers=6) as pool:
            finishes = list(pool.map(finish, mids))
        self.assertTrue(all(rc == 0 for rc, _, _ in finishes), f"fallos al terminar: {finishes!r}")
        used = int(psql("select tokens_used from launch_control.budgets where project='x2-a'")[1])
        self.assertEqual(used, 10, f"tokens_used esperado 10 (4 iniciales + 6 minutos), real {used}")
        blocked_take = json.loads(psql("select coalesce(launch_control.mision_tomar('x2-blocked',120),'null')::text")[1])
        self.assertIsNone(blocked_take, "proyecto agotado todavía entrega una misión")
        other = create("x2-b", "other project")
        other_take = json.loads(psql("select launch_control.mision_tomar('x2-other',120)::text")[1])
        self.assertEqual(other_take["mission"]["mission_id"], other["mission_id"])

    def test_X3_project_isolation_and_child_environment(self):
        self.project("x3-a", parallel=1, repo="owner/repo-a")
        self.project("x3-b", parallel=1, repo="owner/repo-b")
        a1, a2, b1 = (create("x3-a", "a1")["mission_id"], create("x3-a", "a2")["mission_id"], create("x3-b", "b1")["mission_id"])
        take_a = json.loads(psql("select launch_control.mision_tomar('x3-a-worker',120)::text")[1])
        take_b = json.loads(psql("select launch_control.mision_tomar('x3-b-worker',120)::text")[1])
        self.assertEqual((take_a["mission"]["mission_id"], take_a["repo"]), (a1, "owner/repo-a"))
        self.assertEqual((take_b["mission"]["mission_id"], take_b["repo"]), (b1, "owner/repo-b"))
        self.assertIsNone(json.loads(psql("select coalesce(launch_control.mision_tomar('x3-a-worker2',120),'null')::text")[1]))
        psql("insert into launch_control.flags(scope,kill) values('project:x3-a',true)")
        self.assertIsNone(json.loads(psql("select coalesce(launch_control.mision_tomar('x3-a-worker3',120),'null')::text")[1]))
        psql("insert into launch_control.flags(scope,kill) values('project:x3-b',true)")
        b2 = create("x3-b", "b2")["mission_id"]
        self.assertIsNone(json.loads(psql("select coalesce(launch_control.mision_tomar('x3-b-killed',120),'null')::text")[1]))
        # A project A mission remains eligible while only project B is killed.
        psql("update launch_control.flags set kill=false where scope='project:x3-a'")
        psql(f"select launch_control.mision_terminar({a1},'x3-a-worker',1,'ok',0,'','', 'done')::text")
        take_a2 = json.loads(psql("select launch_control.mision_tomar('x3-a-worker3',120)::text")[1])
        self.assertEqual(take_a2["mission"]["mission_id"], a2)
        psql("update launch_control.flags set kill=false where scope='project:x3-b'")
        psql(f"select launch_control.mision_terminar({b1},'x3-b-worker',1,'ok',0,'','', 'done')::text")
        take_b2 = json.loads(psql("select launch_control.mision_tomar('x3-b-worker2',120)::text")[1])
        self.assertEqual(take_b2["mission"]["mission_id"], b2)

        # Give each dispatcher job its own project and work folder.
        self.project("x3-da", parallel=1)
        self.project("x3-db", parallel=1)
        da = create("x3-da", "dispatch a")["mission_id"]
        db = create("x3-db", "dispatch b")["mission_id"]
        # Run the real dispatcher twice with a fake Codex that records its process view.
        # Explicit poison variables represent credentials available to the service process.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            records = root / "records"
            records.mkdir()
            codex = root / "fake-codex"
            codex.write_text("#!/usr/bin/python3\nimport json,os,pathlib,sys\nprompt=sys.stdin.read()\npathlib.Path('REC_DIR_VALUE',str(os.getpid())+'.json').write_text(json.dumps({'argv':sys.argv,'cwd':os.getcwd(),'env':dict(os.environ)}))\npathlib.Path('REPORT.md').write_text('ESTADO: RESUELTO\\n')\n".replace("REC_DIR_VALUE", str(records)))
            codex.chmod(0o755)
            store_file = root / "store.env"
            store_file.write_text("STORE_URL=" + URL + "\n")
            env = os.environ.copy()
            env.update({"PSQL_BIN": PSQL, "STORE_ENV": str(store_file), "CODEX_BIN": str(codex),
                        "MISSIONS_DIR": str(root / "missions"), "LC_DIR": str(root / "lc"),
                        "TIME_SCALE": "0.01", "WORKER": "x3-dispatch"})
            Path(env["LC_DIR"]).mkdir()
            env.update({"GH_TOKEN": "test-secret", "GITHUB_TOKEN": "test-secret", "STORE_URL": "postgres://secret",
                        "PGPASSWORD": "test-secret", "SOME_KEY": "test-secret", "SOME_SECRET": "test-secret",
                        "SOME_PASSWORD": "test-secret"})
            for _ in range(2):
                run = subprocess.run([str(ROOT / "bin/lc-missions"), "--once"], env=env,
                                     cwd=root, capture_output=True, text=True, timeout=30)
                self.assertEqual(run.returncode, 0, run.stderr.replace(env["STORE_URL"], "[URL ocultada]"))
            payloads = [json.loads(p.read_text()) for p in records.iterdir()]
            self.assertEqual(len(payloads), 2)
            dirs = {Path(p["cwd"]).name for p in payloads}
            self.assertEqual(dirs, {f"m{da}-a1", f"m{db}-a1"})
            for payload in payloads:
                self.assertNotIn("--add-dir", payload["argv"])
                other_dirs = dirs - {Path(payload["cwd"]).name}
                argv_text = " ".join(payload["argv"])
                for other_dir in other_dirs:
                    self.assertNotIn(str(root / "missions" / other_dir), argv_text)
                child_env = payload["env"]
                bad = sorted(k for k in child_env if k in {"GH_TOKEN", "GITHUB_TOKEN", "STORE_URL", "PGPASSWORD"}
                             or k.startswith("PG") or k.endswith(("_KEY", "_SECRET", "_PASSWORD")))
                self.assertEqual(bad, [], f"credenciales heredadas: {bad}")

    def test_X4_kill_after_take_before_exec_blocks_without_starting_agent(self):
        self.project("x4", parallel=2)
        mid = create("x4", "must be stopped")["mission_id"]
        loader = importlib.machinery.SourceFileLoader("lc_missions_extras_under_test", str(ROOT / "bin/lc-missions"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        started = threading.Event()
        continue_prepare = threading.Event()
        launches = []
        module.LC_DIR = Path(tempfile.mkdtemp())
        module.PSQL_BIN = PSQL
        module.STORE_ENV = URL_FILE
        module.store_url = lambda: URL
        module.MISSIONS_DIR = module.LC_DIR / "missions"
        module.CODEX_BIN = "/bin/true"
        original_workdir = module.mission_workdir

        def slow_prepare(mission):
            result = original_workdir(mission)
            started.set()
            if not continue_prepare.wait(15):
                raise RuntimeError("test prep timed out")
            return result

        def record_run(mission, attempt_n, workdir, worker):
            launches.append((mission["mission_id"], str(workdir)))
            return "ok", 0, "ESTADO: RESUELTO", "ok", ""

        module.mission_workdir = slow_prepare
        module.run_process = record_run
        thread = threading.Thread(target=module.dispatch_once, args=("x4-worker",), daemon=True)
        thread.start()
        try:
            self.assertTrue(started.wait(10), "el despachador no llegó a preparar la misión")
            psql("insert into launch_control.flags(scope,kill) values('global',true)")
        finally:
            continue_prepare.set()
            thread.join(20)
            psql("update launch_control.flags set kill=false where scope='global'")
        self.assertFalse(thread.is_alive(), "despachador quedó bloqueado")
        state = json.loads(psql(f"select launch_control.mision_estado({mid},true)::text")[1])
        self.assertEqual(state["mission"]["status"], "blocked")
        self.assertEqual(launches, [], f"Codex se lanzó tras activar kill: {launches!r}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
