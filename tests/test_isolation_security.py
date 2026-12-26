import importlib.util
import importlib.machinery
import contextlib
import io
import json
import os
import socket
import tempfile
import subprocess
import time
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

broker = load("lc_mission_exec_test", ROOT / "bin/lc-mission-exec")
dispatcher = load("lc_missions_test", ROOT / "bin/lc-missions")
agent = load("lc_mission_agent_test", ROOT / "bin/lc-mission-agent")


class BrokerCopyTests(unittest.TestCase):
    def test_return_ignores_symlinks_and_does_not_follow_destination_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, destination = root / "source", root / "destination"
            source.mkdir(); destination.mkdir()
            (source / "REPORT.md").write_text("ESTADO: RESUELTO")
            (source / "secret-link").symlink_to("/etc/launch-control/store.env")
            outside = root / "outside"
            (destination / "REPORT.md").symlink_to(outside)
            (source / "dir-link").symlink_to("/etc", target_is_directory=True)
            broker.collect_results(source, destination)
            self.assertTrue((destination / "secret-link").is_symlink() is False)
            self.assertTrue((destination / "dir-link").is_symlink() is False)
            self.assertTrue((destination / "REPORT.md").is_symlink())
            self.assertFalse(outside.exists())

    def test_return_enforces_per_file_and_total_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / "source"; dest = root / "dest"
            source.mkdir(); dest.mkdir()
            (source / "large").write_bytes(b"x" * 8)
            (source / "small").write_bytes(b"y" * 3)
            (source / "other").write_bytes(b"z" * 3)
            copied = broker.collect_results(source, dest, max_file=5, max_total=5)
            self.assertEqual(copied, 3)
            self.assertFalse((dest / "large").exists())
            self.assertLessEqual(sum(p.stat().st_size for p in dest.iterdir()), 5)

    def test_input_external_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / "source"; dest = root / "dest"
            source.mkdir(); dest.mkdir(); (source / "bad").symlink_to("/etc/passwd")
            with self.assertRaisesRegex(ValueError, "fuera del árbol"):
                broker.safe_copy(source, dest)

    def test_runtime_limit_validation_and_margin(self):
        self.assertEqual(broker.runtime_seconds("5"), 360)
        self.assertEqual(broker.runtime_seconds("180"), 10860)
        for value in ("4", "181"):
            with self.assertRaises(ValueError): broker.runtime_seconds(value)

    def test_socket_protocol_returns_reply_over_socketpair_with_simulated_main(self):
        client, server = socket.socketpair()
        observed = []
        def fake_main(argv):
            observed.extend(argv[1:])
            return 23
        def serve():
            with server.makefile("r", encoding="ascii") as inp, server.makefile("w", encoding="ascii") as out:
                self.assertEqual(broker.cli(["lc-mission-exec", "--socket"], inp, out, fake_main), 0)
        thread = threading.Thread(target=serve)
        thread.start()
        client.sendall(b'{"args":["run","12","2"]}\n')
        with client.makefile("r", encoding="ascii") as stream:
            response = stream.readline()
        thread.join(timeout=2); client.close(); server.close()
        self.assertEqual(response, "23\n")
        self.assertEqual(observed, ["run", "12", "2"])

    def test_source_must_be_owned_real_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / "source"; ident = source / "m1-a1"
            ident.mkdir(parents=True)
            broker.validate_source(source, ident, os.getuid())
            link = root / "alias"; link.symlink_to(source, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "inválido"):
                broker.validate_source(link, ident, os.getuid())


class IsolationCheckTests(unittest.TestCase):
    STATUS_OK = "Groups:\t\nNoNewPrivs:\t1\n"

    def test_each_gate_fails_closed(self):
        self.assertEqual(agent.check_uid(0, {0}), "uid")
        self.assertTrue(agent.check_groups("Groups:\t1 2\n").startswith("supplementary-groups"))
        self.assertEqual(agent.check_nnp("NoNewPrivs:\t0\n"), "no-new-privileges")
        with tempfile.TemporaryDirectory() as tmp:
            readable = Path(tmp) / "visible"
            readable.write_text("canary")
            self.assertEqual(agent.check_hidden([str(readable)]), "path-accessible:" + str(readable))
            (Path(tmp) / "m2-a1").mkdir()
            self.assertEqual(agent.check_other_state(tmp, own="m1-a1"), "other-state-accessible:m2-a1")
            self.assertIsNone(agent.check_other_state(tmp, own="m2-a1"))
        self.assertEqual(agent.check_environment({"MY_TOKEN": "x"}), "sensitive-environment")
        class Connected:
            def close(self): pass
        self.assertEqual(agent.check_offline("offline", lambda *a, **k: Connected()), "offline-network-connected")

    def test_clean_environment_and_denied_network_pass_their_checks(self):
        def denied(*args, **kwargs): raise OSError("denied")
        self.assertIsNone(agent.check_environment({"PATH": "/bin"}))
        self.assertIsNone(agent.check_offline("offline", denied))
        self.assertIsNone(agent.check_offline("network", lambda *a, **k: object()))

    def test_dispatcher_maps_isolation_failure_to_blocked(self):
        self.assertEqual(dispatcher.isolation_block(78, "LC_ISOLATION_FAIL uid\n"),
                         ("blocked", "LC_ISOLATION_FAIL uid"))
        self.assertEqual(dispatcher.isolation_block(78, ""),
                         ("blocked", "LC_ISOLATION_FAIL código 78"))
        self.assertIsNone(dispatcher.isolation_block(1, "normal error"))

    def test_dispatcher_reader_rejects_symlink_and_non_regular(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); regular = root / "regular"; regular.write_text("ok")
            self.assertEqual(dispatcher.read_regular(regular, 10), b"ok")
            link = root / "link"; link.symlink_to(regular)
            with self.assertRaises(OSError): dispatcher.read_regular(link, 10)
            fifo = root / "fifo"; os.mkfifo(fifo)
            # O_NONBLOCK prevents a malformed FIFO from hanging the check.
            with self.assertRaises(OSError): dispatcher.read_regular(fifo, 10)

    def test_auth_credential_is_copied_private_and_regular(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); cred = root / "credential"; cred.mkdir()
            (cred / "auth.json").write_text('{"synthetic":true}')
            home = root / "state" / "codex-home"
            agent.prepare_auth(str(cred), str(home))
            self.assertEqual((home / "auth.json").read_text(), '{"synthetic":true}')
            self.assertEqual((home / "auth.json").stat().st_mode & 0o777, 0o600)
            self.assertEqual(home.stat().st_mode & 0o777, 0o700)

    def test_require_credential_isolation_fails_closed_before_codex(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage, work, state = (root / name for name in ('stage', 'work', 'state'))
            stage.mkdir(); (stage / '.lc-prompt').write_text('probe')
            output = io.StringIO()
            with contextlib.redirect_stderr(output):
                result = agent.run(str(stage), str(work), str(state), '/no/codex',
                                   'workspace-write', 'offline', credentials=None,
                                   checks=False, credential_mode='require-isolation')
            self.assertEqual(result, 78)
            self.assertFalse(work.exists())
            self.assertIn('LC_ISOLATION_FAIL credential-isolation-unavailable', output.getvalue())

    def test_credential_mode_rejects_unknown_value(self):
        result = agent.run('/missing', '/missing-work', '/missing-state', '/no/codex',
                           'workspace-write', 'offline', checks=False,
                           credential_mode='unsafe')
        self.assertEqual(result, 2)

    def run_fake(self, script, timeout='0.5', patch_drop=None):
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name); stage, work, state, cred = [root / n for n in ('stage','work','state','cred')]
        stage.mkdir(); work.mkdir(); state.mkdir(); cred.mkdir()
        (stage / '.lc-prompt').write_text('probe')
        (cred / 'auth.json').write_text('secret-canary')
        codex = root / 'codex'
        codex.write_text('#!/bin/sh\n' + script)
        codex.chmod(0o755)
        (state / 'codex-home').mkdir()
        agent.prepare_auth(str(cred), str(state / 'codex-home'))
        old = agent.drop_auth
        if patch_drop: agent.drop_auth = patch_drop
        try:
            output = io.StringIO()
            old_home = os.environ.get('CODEX_HOME')
            os.environ['CODEX_HOME'] = str(state / 'codex-home')
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                result = agent.run(str(stage), str(work), str(state), str(codex), 'workspace-write', 'offline',
                                   checks=False, credential_mode='drop-after-start')
            if old_home is None: os.environ.pop('CODEX_HOME', None)
            else: os.environ['CODEX_HOME'] = old_home
            return tmp, result, output.getvalue(), state
        finally:
            if old_home is None: os.environ.pop('CODEX_HOME', None)
            else: os.environ['CODEX_HOME'] = old_home
            agent.drop_auth = old

    def test_drop_after_session_marker_and_tool_child_cannot_read(self):
        tmp, result, output, state = self.run_fake('echo "session id: x"\nsleep 0.1\n/bin/sh -c \'test -r "$CODEX_HOME/auth.json" && exit 9 || exit 0\'\n')
        try:
            self.assertEqual(result, 0); self.assertIn('LC_CREDENTIAL_DROPPED t=', output)
            self.assertFalse((state / 'codex-home' / 'auth.json').exists())
        finally: tmp.cleanup()

    def test_drop_after_timeout_without_marker(self):
        tmp, result, output, state = self.run_fake('sleep 0.8\n')
        try:
            self.assertEqual(result, 0); self.assertIn('LC_CREDENTIAL_DROPPED t=', output)
            self.assertFalse((state / 'codex-home' / 'auth.json').exists())
        finally: tmp.cleanup()

    def test_early_child_exit_still_drops_credential(self):
        tmp, result, output, state = self.run_fake('exit 0\n', timeout='30')
        try:
            self.assertEqual(result, 0); self.assertIn('LC_CREDENTIAL_DROPPED t=', output)
            self.assertFalse((state / 'codex-home' / 'auth.json').exists())
        finally: tmp.cleanup()

    def test_reappearing_auth_is_removed_by_watchdog(self):
        script = 'echo "session id: x"\n(sleep 0.2; printf renewed > "$CODEX_HOME/auth.json") &\nsleep 2.5\n'
        tmp, result, output, state = self.run_fake(script)
        try:
            self.assertEqual(result, 0); self.assertIn('LC_CREDENTIAL_REDROPPED', output)
            self.assertFalse((state / 'codex-home' / 'auth.json').exists())
        finally: tmp.cleanup()

    def test_drop_failure_kills_child_and_returns_78(self):
        def fail_drop(_state): raise OSError('injected')
        tmp, result, output, _state = self.run_fake('echo "session id: x"\nsleep 20\n', patch_drop=fail_drop)
        try:
            self.assertEqual(result, 78); self.assertIn('LC_ISOLATION_FAIL credential-drop-failed', output)
        finally: tmp.cleanup()

    def test_sigterm_is_forwarded_to_codex_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); stage, work, state = root/'stage', root/'work', root/'state'
            stage.mkdir(); (stage/'.lc-prompt').write_text('probe')
            codex = root/'codex'
            codex.write_text('#!/usr/bin/python3\nimport os,time\nopen(os.environ["LC_TEST_READY"],"w").close()\ntime.sleep(30)\n')
            codex.chmod(0o755)
            driver = root/'driver.py'
            driver.write_text('import importlib.machinery,importlib.util,sys\n'
                              'l=importlib.machinery.SourceFileLoader("a",sys.argv[1]);s=importlib.util.spec_from_loader("a",l);a=importlib.util.module_from_spec(s);l.exec_module(a)\n'
                              'sys.exit(a.run(sys.argv[2],sys.argv[3],sys.argv[4],sys.argv[5],"workspace-write","offline",checks=False,credential_mode="drop-after-start"))\n')
            ready = root/'ready'; env = os.environ.copy(); env['LC_TEST_READY'] = str(ready)
            proc = subprocess.Popen(['/usr/bin/python3', str(driver), str(ROOT/'bin/lc-mission-agent'),
                                     str(stage), str(work), str(state), str(codex)],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
            deadline = time.monotonic() + 3
            while not ready.exists() and proc.poll() is None and time.monotonic() < deadline: time.sleep(.02)
            self.assertTrue(ready.exists())
            proc.send_signal(15)
            _out, _err = proc.communicate(timeout=3)
            self.assertEqual(proc.returncode, 128 + 15)


if __name__ == "__main__": unittest.main()
