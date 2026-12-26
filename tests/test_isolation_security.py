import importlib.util
import importlib.machinery
import contextlib
import io
import json
import os
import socket
import tempfile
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


if __name__ == "__main__": unittest.main()
