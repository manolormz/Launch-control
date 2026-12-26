import json
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from ops import OpsApplication, validate
from ops_broker import OpsBroker, redact


class Grants:
    def allowed(self, operator, project, permission): return True


class Approvals:
    def __init__(self): self.rows = {}; self.i = 1
    def request(self, kind, summary, payload, requested_by, project):
        aid = str(self.i); self.i += 1
        self.rows[aid] = {"approval_id": aid, "kind": kind, "summary": summary, "payload": payload,
                          "requested_by": requested_by, "project": project, "status": "pending", "decided_by": None}
        return {"approval_id": aid}
    def get(self, aid): return self.rows.get(aid)


class OpsTests(unittest.TestCase):
    def test_strict_validation_rejects_shell_and_path_injection(self):
        for val in ("postulador-mx;id", "$(id)", "../x"):
            with self.assertRaises(ValueError): validate("deploy_plan", {"repo": val, "sha": "a" * 40})
        with self.assertRaises(ValueError): validate("deploy_plan", {"repo": "postulador-mx", "sha": "a" * 40, "cmd": "id"})

    def test_log_censor_patterns(self):
        out = redact("Authorization: Bearer abcdef password=hunter2 https://u:p@x.test sk-abcdefghijk ghp_abcdefghij eyJabcdefghijklm a@b.com")
        for secret in ("abcdef", "hunter2", "u:p", "sk-abcdefghijk", "ghp_abcdefghij", "eyJabcdefghijklm", "a@b.com"):
            self.assertNotIn(secret, out)

    def _fixture(self, test_commands=None, fail_verify=False):
        tmp = tempfile.TemporaryDirectory(); root = Path(tmp.name)
        checkout = root / "git"; checkout.mkdir();
        def git(*args): return subprocess.run(["git", "-C", str(checkout), *args], check=True, capture_output=True, text=True)
        git("init", "-b", "main"); git("config", "user.email", "test@example.invalid"); git("config", "user.name", "Test")
        (checkout / "src").mkdir(); (checkout / "src/run.js").write_text("export const version = 1;\n")
        git("add", "."); git("commit", "-m", "initial"); old = git("rev-parse", "HEAD").stdout.strip()
        (checkout / "src/run.js").write_text("export const version = 2;\n")
        git("add", "."); git("commit", "-m", "next"); new = git("rev-parse", "HEAD").stdout.strip()
        git("update-ref", "refs/remotes/origin/main", new)
        host, container = root / "host", root / "container"; host.mkdir(); container.mkdir()
        (host / "run.js").write_text("export const version = 1;\n"); (container / "run.js").write_text("export const version = 1;\n")
        deployed = root / "DEPLOYED"; deployed.write_text(old + "\n")
        cfg = {"repos": {"postulador-mx": {"id": "postulador-mx", "checkout": str(checkout), "branch": "main", "deployed_file": str(deployed),
                "host_src": str(host), "container_src": str(container), "backup_dir": str(root / "backups"), "stage_dir": str(root), "test_commands": test_commands or []}}, "containers": {}, "services": {}}
        # test runner for git only; no external services or network are used.
        def runner(argv, **kwargs):
            if argv[0] == "/usr/bin/git":
                if "fetch" in argv: return subprocess.CompletedProcess(argv, 0, "", "")
                if "apply" in argv: argv = ["git", *argv[1:]]
                else: argv = ["git", "-C", str(checkout), *argv[3:]]
            return subprocess.run(argv, **kwargs)
        return tmp, cfg, runner, old, new, host, container, deployed

    def test_plan_approval_execute_verify_and_rollback_in_temp_repo(self):
        tmp, cfg, runner, old, new, host, container, deployed = self._fixture()
        self.addCleanup(tmp.cleanup)
        rows = {}
        def lookup(aid): return rows.get(aid)
        broker = OpsBroker(cfg, runner, approval_lookup=lookup)
        apps = Approvals()
        app = OpsApplication(broker, apps, Grants())
        plan = app.dispatch("ana", "deploy_plan", {"repo": "postulador-mx", "sha": new})
        self.assertTrue(plan["on_branch"]); self.assertTrue(plan["patch_clean"])
        result = app.dispatch("ana", "deploy_commit", {"repo": "postulador-mx", "sha": new})
        self.assertEqual(result["status"], "deployed")
        self.assertTrue(deployed.read_text().startswith(new + " "))
        self.assertIn("operador ana", deployed.read_text())
        self.assertTrue(broker.op_deployment_verify({})["md5_match"])
        backup = result["backup_id"]
        app.dispatch("ana", "rollback", {"repo": "postulador-mx", "backup_id": backup})
        self.assertEqual(deployed.read_text().split()[0], old)

    def test_approval_owner_payload_expiry_and_reuse(self):
        tmp, cfg, runner, old, new, *_ = self._fixture(); self.addCleanup(tmp.cleanup)
        rows = {"x": {"approval_id": "x", "status": "approved", "decided_by": "owner", "requested_by": "ana", "payload": {"repo": "postulador-mx", "sha": new}}}
        broker = OpsBroker(cfg, runner, approval_lookup=rows.get)
        self.assertEqual(broker.call("deploy_execute", {"repo": "postulador-mx", "sha": new, "_approval": {"id": "x"}})["status"], "deployed")
        with self.assertRaises(PermissionError): broker.call("deploy_execute", {"repo": "postulador-mx", "sha": new, "_approval": {"id": "x"}})
        rows["bad"] = {**rows["x"], "approval_id": "bad", "decided_by": "ana"}
        with self.assertRaises(PermissionError): broker.call("deploy_execute", {"repo": "postulador-mx", "sha": new, "_approval": {"id": "bad"}})
        rows["other"] = {**rows["x"], "approval_id": "other", "payload": {"repo": "postulador-mx", "sha": old}}
        with self.assertRaises(PermissionError): broker.call("deploy_execute", {"repo": "postulador-mx", "sha": new, "_approval": {"id": "other"}})

    def test_repo_not_allowlisted(self):
        broker = OpsBroker({"repos": {}})
        with self.assertRaises(ValueError): broker.op_deploy_plan({"repo": "other", "sha": "a" * 40})

    def test_policy_defaults_to_none_and_peer_owner_fail_closed(self):
        tmp, cfg, runner, old, new, *_ = self._fixture(); self.addCleanup(tmp.cleanup)
        broker = OpsBroker(cfg, runner)
        result = broker.call("deploy_commit", {"repo": "postulador-mx", "sha": new})
        self.assertEqual(result["status"], "deployed")
        for policy in ("peer", "owner"):
            cfg["approval"] = {"deploy": policy}
            with self.assertRaises(PermissionError): broker.call("deploy_commit", {"repo": "postulador-mx", "sha": old})

    def test_expired_approval_and_failed_test_leave_host_untouched(self):
        tmp, cfg, runner, old, new, host, container, deployed = self._fixture([["/bin/false"]]); self.addCleanup(tmp.cleanup)
        expired = {"approval_id": "expired", "status": "approved", "decided_by": "owner", "requested_by": "ana",
                   "payload": {"repo": "postulador-mx", "sha": new}, "expires_at": "2000-01-01T00:00:00+00:00"}
        broker = OpsBroker(cfg, runner, approval_lookup=lambda _: expired)
        before = (host / "run.js").read_text()
        with self.assertRaises(PermissionError): broker.call("deploy_execute", {"repo": "postulador-mx", "sha": new, "_approval": {"id": "expired"}})
        # A current approval reaches the failing staged test; production files and marker stay unchanged.
        expired["expires_at"] = None
        with self.assertRaises(subprocess.CalledProcessError): broker.call("deploy_execute", {"repo": "postulador-mx", "sha": new, "_approval": {"id": "expired"}})
        self.assertEqual((host / "run.js").read_text(), before)
        self.assertEqual(deployed.read_text().strip(), old)

    def test_sha_outside_branch_is_not_deployable(self):
        tmp, cfg, runner, old, new, *_ = self._fixture(); self.addCleanup(tmp.cleanup)
        checkout = Path(cfg["repos"]["postulador-mx"]["checkout"])
        subprocess.run(["git", "-C", str(checkout), "checkout", "--orphan", "detached"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(checkout), "rm", "-rf", "."], check=False, capture_output=True)
        (checkout / "src").mkdir(exist_ok=True); (checkout / "src/run.js").write_text("export const version = 99;\n")
        subprocess.run(["git", "-C", str(checkout), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(checkout), "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "orphan"], check=True, capture_output=True)
        orphan = subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        plan = OpsBroker(cfg, runner).op_deploy_plan({"repo": "postulador-mx", "sha": orphan})
        self.assertFalse(plan["on_branch"])

    def test_concurrent_deploy_lock_serializes(self):
        tmp, cfg, runner, old, new, *_ = self._fixture(); self.addCleanup(tmp.cleanup)
        broker = OpsBroker(cfg, runner, approval_lookup=lambda _: None)
        self.assertTrue(broker.lock.acquire(blocking=False)); self.assertFalse(broker.lock.acquire(blocking=False)); broker.lock.release()

    def test_failure_after_host_substitution_restores_all_targets(self):
        tmp, cfg, runner, old, new, host, container, deployed = self._fixture(); self.addCleanup(tmp.cleanup)
        class FailAfterHost(OpsBroker):
            failed = False
            def _replace_files(self, source, destination):
                OpsBroker._replace_files(source, destination)
                if Path(destination) == host and not self.failed and (Path(source) / "run.js").read_text().endswith("2;\n"):
                    self.failed = True
                    raise OSError("injected after host substitution")
        broker = FailAfterHost(cfg, runner)
        result = broker.call("deploy_commit", {"repo": "postulador-mx", "sha": new})
        self.assertEqual(result["status"], "rolled_back")
        self.assertEqual((host / "run.js").read_text(), "export const version = 1;\n")
        self.assertEqual((container / "run.js").read_text(), "export const version = 1;\n")
        self.assertEqual(deployed.read_text().strip(), old)


if __name__ == "__main__": unittest.main()
