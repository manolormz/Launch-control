import datetime as dt
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from ops_broker import OpsBroker


class BrokerApplicationsTests(unittest.TestCase):
    def test_git_uses_safe_directory_and_configured_minimal_environment(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); deployed = root / "DEPLOYED"; deployed.write_text("a" * 40 + "\n")
            calls = []
            def runner(argv, **kwargs):
                calls.append((argv, kwargs))
                output = "b" * 40 + "\n" if "rev-parse" in argv else ""
                return subprocess.CompletedProcess(argv, 0, output, "")
            cfg = {"repos": {"postulador-mx": {"checkout": str(root), "deployed_file": str(deployed), "branch": "main",
                   "git_env": {"HOME": "/home/atalaya", "PATH": "/usr/bin:/bin"}}}, "containers": {}, "services": {}}
            plan = OpsBroker(cfg, runner=runner).op_deploy_plan({"repo": "postulador-mx", "sha": "b" * 40})
            self.assertTrue(plan["on_branch"])
            self.assertGreaterEqual(len(calls), 5)
            for argv, kwargs in calls:
                self.assertEqual(argv[1:3], ["-c", "safe.directory=" + str(root)])
                self.assertEqual(kwargs["env"], {"HOME": "/home/atalaya", "PATH": "/usr/bin:/bin", "GIT_TERMINAL_PROMPT": "0"})
                self.assertFalse(kwargs["shell"])

    def test_tail_allowlist_redaction_and_stats_window(self):
        now = dt.datetime.now(dt.timezone.utc)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "applications.jsonl"
            rows = [
                {"at": (now - dt.timedelta(days=1)).isoformat(), "portal": "portal", "title": "Engineer", "company": "Example", "location": "CDMX", "status": "new", "detail": "email a@b.test phone 555-123-4567 street 12 Main Street", "email": "private@x.test", "address": "12 Main Street"},
                {"at": (now - dt.timedelta(days=20)).isoformat(), "portal": "old", "status": "old"},
            ]
            path.write_text("\n".join(json.dumps(x) for x in rows) + "\n")
            broker = OpsBroker({"applications_file": str(path), "repos": {}, "containers": {}, "services": {}})
            tail = broker.call("applications_tail", {"limit": 1})
            self.assertEqual(set(tail[0]), {"at", "portal", "title", "company", "location", "status", "detail"})
            self.assertNotIn("a@b.test", tail[0]["detail"]); self.assertNotIn("555-123-4567", tail[0]["detail"])
            self.assertNotIn("12 Main Street", tail[0]["detail"])
            stats = broker.call("applications_stats", {})
            self.assertEqual(stats["by_status"], {"new": 1}); self.assertEqual(sum(stats["by_day"].values()), 1)
            with self.assertRaises(ValueError): broker.call("applications_tail", {"limit": 101})

    def test_docker_md5_reads_completed_process_stdout(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); src = root / "src"; src.mkdir(); (src / "x.js").write_text("hello")
            digest = __import__("hashlib").md5(b"hello").hexdigest()
            seen = []
            def runner(argv, **kwargs):
                seen.append((argv, kwargs))
                return subprocess.CompletedProcess(argv, 0, digest + "  /app/src/x.js\n", "")
            broker = OpsBroker({"repos": {}, "containers": {}, "services": {}}, runner=runner)
            result = broker._docker_md5({"host_src": str(src)}, "container", ["src/x.js"])
            self.assertTrue(result["src/x.js"]["match"])
            self.assertFalse(seen[0][1].get("shell", True))


if __name__ == "__main__": unittest.main()
