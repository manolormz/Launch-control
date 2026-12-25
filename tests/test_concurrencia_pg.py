"""Concurrencia real contra el PostgreSQL efímero indicado en PG_TEST_URL.txt."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse, urlunparse

ROOT = Path(__file__).resolve().parents[1]
URL_FILE = ROOT / 'PG_TEST_URL.txt'
_BASE_URL = URL_FILE.read_text().strip() if URL_FILE.exists() else None
URL = urlunparse(urlparse(_BASE_URL)._replace(path='/final_c')) if _BASE_URL else None
PSQL = '/usr/bin/psql'


def psql(sql, *, user=None, timeout=30, check=True):
    cmd = [PSQL, '-X', '-qAt', '-v', 'ON_ERROR_STOP=1']
    if user:
        cmd += ['-U', user]
    cmd += [URL, '-c', sql]
    result = subprocess.run(cmd, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=timeout, check=False)
    if check and result.returncode:
        # Never include argv/connection URL in unittest failures.
        raise RuntimeError(f'psql falló ({result.returncode}): {result.stderr[-1200:]}')
    return result


def scalar(sql):
    return psql(sql).stdout.strip()


def sqlq(value):
    return "'" + str(value).replace("'", "''") + "'"


@unittest.skipUnless(URL_FILE.exists(), 'falta PG_TEST_URL.txt')
class PostgreSQLConcurrency(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not Path(PSQL).is_file():
            raise RuntimeError('/usr/bin/psql no disponible')
        # Guardrail: la suite solo acepta el endpoint local expresamente indicado.
        parsed = urlparse(URL)
        if parsed.hostname != '127.0.0.1' or parsed.port != 55432 or not parsed.path.strip('/'):
            raise RuntimeError('PG_TEST_URL.txt no apunta al PostgreSQL local autorizado')
        info = scalar("SELECT current_setting('server_version_num')::int")
        if int(info) < 170000 or int(info) >= 180000:
            raise RuntimeError('el servidor de prueba no es PostgreSQL 17')
        cls.dbname = parsed.path.strip('/')

    def setUp(self):
        psql('DROP SCHEMA IF EXISTS launch_control CASCADE')
        psql((ROOT / 'db/schema_base.sql').read_text())
        psql((ROOT / 'db/missions.sql').read_text())
        psql("INSERT INTO launch_control.mission_projects(project,max_parallel) VALUES ('p', 100)")

    def tearDown(self):
        psql('DROP SCHEMA IF EXISTS launch_control CASCADE')

    def create(self, n=1, *, max_parallel=100):
        psql(f"UPDATE launch_control.mission_projects SET max_parallel={max_parallel} WHERE project='p'")
        ids = []
        for i in range(n):
            raw = scalar("SELECT launch_control.mision_crear('p'," + sqlq(f'm{i}') + ", 'do it', 'tester')::text")
            ids.append(json.loads(raw)['mission_id'])
        return ids

    def take(self, worker, lease=120):
        r = psql('SELECT launch_control.mision_tomar(' + sqlq(worker) + f',{lease})::text', check=False)
        if r.returncode:
            return {'error': r.stderr}
        return json.loads(r.stdout.strip()) if r.stdout.strip() and r.stdout.strip() != '' else None

    def test_C1_idempotent_load_and_privileges_rls(self):
        for role in ('anon', 'authenticated', 'lc_agent'):
            psql(f"DO $$ BEGIN CREATE ROLE {role} NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$")
        psql((ROOT / 'db/missions.sql').read_text())
        functions = "SELECT p.oid FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='launch_control' AND (p.proname LIKE 'mision%' OR p.proname='misiones_recuperar')"
        for role, expected in [('anon', '0'), ('authenticated', '0'), ('lc_agent', None)]:
            actual = scalar(f"SELECT count(*) FROM ({functions}) f(oid) WHERE has_function_privilege({sqlq(role)}, oid, 'EXECUTE')")
            if expected is not None:
                self.assertEqual(actual, expected, role)
            else:
                total = scalar(f"SELECT count(*) FROM ({functions}) f(oid)")
                self.assertEqual(actual, total, role)
        psql('GRANT USAGE ON SCHEMA launch_control TO lc_agent')
        self.create()
        self.assertEqual(scalar("SET ROLE lc_agent; SELECT count(*) FROM launch_control.missions"), '0')

    def test_C2_single_mission_20_racers_30_rounds(self):
        for round_n in range(30):
            mid, = self.create()
            gate = threading.Barrier(20)
            def run(i):
                gate.wait()
                return self.take(f'c2-{round_n}-{i}')
            with ThreadPoolExecutor(max_workers=20) as pool:
                rows = list(pool.map(run, range(20)))
            wins = [x for x in rows if x]
            self.assertEqual(len(wins), 1, (round_n, wins))
            self.assertEqual(wins[0]['mission']['mission_id'], mid)
            self.assertEqual(int(scalar(f'SELECT attempts FROM launch_control.missions WHERE mission_id={mid}')), 1)
            self.assertEqual(int(scalar(f'SELECT count(*) FROM launch_control.mission_attempts WHERE mission_id={mid}')), 1)
            psql(f'DELETE FROM launch_control.mission_events WHERE mission_id={mid}; DELETE FROM launch_control.mission_attempts WHERE mission_id={mid}; DELETE FROM launch_control.missions WHERE mission_id={mid}')

    def test_C3_50_missions_8_workers_drain_without_duplicates(self):
        ids = set(self.create(50))
        def worker(i):
            wins = []
            while True:
                row = self.take(f'c3-{i}')
                if not row:
                    return wins
                wins.append(row['mission']['mission_id'])
        with ThreadPoolExecutor(max_workers=8) as pool:
            got = sum(pool.map(worker, range(8)), [])
        self.assertEqual(set(got), ids)
        self.assertEqual(len(got), len(set(got)))
        self.assertEqual(int(scalar('SELECT count(*) FROM launch_control.mission_attempts')), 50)

    def test_C4_max_parallel_never_exceeds_two(self):
        self.create(100, max_parallel=2)
        stop = threading.Event()
        samples = []
        def monitor():
            while not stop.is_set():
                samples.append(int(scalar("SELECT count(*) FROM launch_control.missions WHERE project='p' AND status='running'")))
                time.sleep(.003)
        mon = threading.Thread(target=monitor)
        mon.start()
        def run(i):
            return self.take(f'c4-{i}', 30)
        try:
            with ThreadPoolExecutor(max_workers=10) as pool:
                list(pool.map(run, range(10)))
        finally:
            stop.set(); mon.join()
        maximum = max(samples, default=0)
        self.assertLessEqual(maximum, 2, f'max observado running={maximum}')

    def test_C5_old_fence_loses_race(self):
        mid, = self.create()
        a = self.take('worker-A', 1); self.assertIsNotNone(a)
        psql(f"UPDATE launch_control.missions SET lease_until=now()-interval '1 second' WHERE mission_id={mid}")
        psql('SELECT launch_control.misiones_recuperar()')
        b = self.take('worker-B'); self.assertIsNotNone(b)
        barrier = threading.Barrier(2)
        def finish(worker, attempt):
            barrier.wait()
            return psql('SELECT launch_control.mision_terminar(' + ','.join([
                str(mid), sqlq(worker), str(attempt), sqlq('ok'), '0', sqlq('ok'), sqlq(''), sqlq('done')]) + ')', check=False)
        with ThreadPoolExecutor(max_workers=2) as pool:
            ra = pool.submit(finish, 'worker-A', a['attempt_n'])
            rb = pool.submit(finish, 'worker-B', b['attempt_n'])
            x, y = ra.result(), rb.result()
        self.assertNotEqual(x.returncode, 0)
        self.assertIn('asignación perdida', x.stderr)
        self.assertEqual(y.returncode, 0)

    def test_C6_recover_same_expired_leases_concurrently(self):
        ids = self.create(10)
        with ThreadPoolExecutor(max_workers=10) as pool:
            taken = list(pool.map(lambda i: self.take(f'c6-{i}', 1), range(10)))
        self.assertEqual(sum(bool(x) for x in taken), 10)
        psql("UPDATE launch_control.missions SET lease_until=now()-interval '1 second' WHERE status='running'")
        gate = threading.Barrier(5)
        def recover(_):
            gate.wait()
            return int(scalar('SELECT launch_control.misiones_recuperar()'))
        with ThreadPoolExecutor(max_workers=5) as pool:
            counts = list(pool.map(recover, range(5)))
        self.assertEqual(sum(counts), 10)
        self.assertEqual(int(scalar("SELECT count(*) FROM launch_control.mission_attempts WHERE outcome='lost'")), 10)
        self.assertEqual(int(scalar("SELECT count(*) FROM launch_control.mission_events WHERE kind='lease_lost'")), 10)
        for mid in ids:
            self.assertEqual(int(scalar(f"SELECT count(*) FROM launch_control.mission_events WHERE mission_id={mid} AND kind='lease_lost'")), 1)

    def test_C7_three_real_dispatchers(self):
        ids = self.create(12, max_parallel=20)
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            psql_wrap = td / 'psql-wrap'
            test_url_file = td / 'test-url'
            test_url_file.write_text(URL + '\n')
            psql_wrap.write_text('#!/usr/bin/env python3\nimport os,sys\nfrom pathlib import Path\nu=Path(os.environ["TEST_URL_FILE"]).read_text().strip()\na=sys.argv[1:]\nif a and a[0].startswith("postgresql://"): a=a[1:]\nos.execv("/usr/bin/psql", ["/usr/bin/psql",u,*a])\n')
            psql_wrap.chmod(0o755)
            codex = td / 'fake-codex'
            codex.write_text('#!/usr/bin/env python3\nimport pathlib,time\ntime.sleep(1)\npathlib.Path("REPORT.md").write_text("ESTADO: RESUELTO\\n")\n')
            codex.chmod(0o755)
            env = os.environ.copy()
            env.update({'TEST_URL_FILE': str(test_url_file), 'PSQL_BIN': str(psql_wrap), 'CODEX_BIN': str(codex),
                        'MISSIONS_DIR': str(td / 'missions'), 'STORE_ENV': str(td / 'store.env'),
                        'TIME_SCALE': '0.01', 'POLL_SECONDS': '0.05', 'MAX_PARALLEL': '4', 'LEASE_SECONDS': '60'})
            (td / 'store.env').write_text('STORE_URL=' + URL + '\n')
            procs = [subprocess.Popen([str(ROOT / 'bin/lc-missions'), 'service'], env=env,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for _ in range(3)]
            try:
                deadline = time.monotonic() + 90
                while time.monotonic() < deadline:
                    done = int(scalar("SELECT count(*) FROM launch_control.missions WHERE status='review'"))
                    if done == 12:
                        break
                    if any(p.poll() is not None for p in procs):
                        self.fail('un dispatcher terminó inesperadamente')
                    time.sleep(.1)
                self.assertEqual(int(scalar("SELECT count(*) FROM launch_control.missions WHERE status='review'")), 12)
                self.assertEqual(int(scalar('SELECT count(*) FROM launch_control.mission_attempts')), 12)
                self.assertEqual(int(scalar('SELECT count(DISTINCT mission_id) FROM launch_control.mission_attempts')), 12)
            finally:
                for proc in procs:
                    proc.terminate()
                for proc in procs:
                    try: proc.wait(timeout=5)
                    except subprocess.TimeoutExpired: proc.kill(); proc.wait()
            self.assertTrue(all(p.poll() is not None for p in procs))
