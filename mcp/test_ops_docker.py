import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from ops_broker import OpsBroker


class DockerDeployIntegration(unittest.TestCase):
    def test_real_git_and_fake_docker_copy_and_validate(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); repo = root / "repo"; repo.mkdir()
            def git(*args):
                return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)
            git("init", "-b", "main"); git("config", "user.name", "Fixture"); git("config", "user.email", "fixture@invalid.test")
            (repo / "src").mkdir(); (repo / "src/run.js").write_text("export const n=1;\n"); (repo / "src/delete.js").write_text("remove me\n")
            (repo / "test").mkdir(); (repo / "test/a.test.js").write_text("// allowlisted suite\n")
            git("add", "."); git("commit", "-m", "old"); old = git("rev-parse", "HEAD").stdout.strip()
            (repo / "src/run.js").write_text("export const n=2;\n"); (repo / "src/delete.js").unlink(); (repo / "src/new.js").write_text("new file\n"); git("add", "-A"); git("commit", "-m", "new")
            new = git("rev-parse", "HEAD").stdout.strip(); git("update-ref", "refs/remotes/origin/main", new)
            git("remote", "add", "origin", str(repo))
            host = root / "host-src"; host.mkdir(); (host / "run.js").write_text("export const n=1;\n"); (host / "delete.js").write_text("remove me\n")
            ctr = root / "container"; (ctr / "app/src").mkdir(parents=True); (ctr / "app/src/run.js").write_text("export const n=1;\n"); (ctr / "app/src/delete.js").write_text("remove me\n")
            (ctr / "app/node_modules").mkdir(); (ctr / "tmp").mkdir()
            marker = root / "DEPLOYED"; marker.write_text(old + " original\n")
            fake = root / "docker"
            fake.write_text('''#!/usr/bin/env python3
import hashlib, os, shutil, sys
from pathlib import Path
base=Path(os.environ["FAKE_CONTAINER"]); a=sys.argv[1:]
def cp(src,dst):
    if ":" in src and not src.startswith("/"): src=str(base / src.split(":",1)[1].lstrip("/"))
    if ":" in dst and not dst.startswith("/"): dst=str(base / dst.split(":",1)[1].lstrip("/"))
    s=Path(src.rstrip(".")) if src.endswith("/.") else Path(src); d=Path(dst.rstrip("/"))
    d.parent.mkdir(parents=True,exist_ok=True)
    if s.is_dir(): shutil.copytree(s,d,dirs_exist_ok=True)
    else: shutil.copy2(s,d)
if a[0]=="cp": cp(a[1],a[2]); sys.exit(0)
if a[0]=="exec":
 c=a[1]; q=a[2:]
 if q[0]=="cp": cp(str(base / q[-2].lstrip("/")),str(base / q[-1].lstrip("/"))); sys.exit(0)
 if q[0]=="mkdir": (base / q[-1].lstrip("/")).mkdir(parents=True,exist_ok=True); sys.exit(0)
 if q[0]=="ln": (base / q[-1].lstrip("/")).symlink_to(base / q[-2].lstrip("/")); sys.exit(0)
 if q[0]=="md5sum":
  p=base / q[-1].lstrip("/"); print(hashlib.md5(p.read_bytes()).hexdigest(),q[-1]); sys.exit(0)
 if q[0]=="rm":
  (base / q[-1].lstrip("/")).unlink(missing_ok=True); sys.exit(0)
 if q[0]=="test": sys.exit(0 if not (base / q[-1].lstrip("/")).exists() else 1)
 if q[0]=="sh":
  (base / "app/DEPLOYED").write_text(q[-1]+"\\n"); sys.exit(0)
 if q[0]=="node" and len(q)>2 and q[1]=="--check" and q[-1].startswith("/app/src/") and os.environ.get("FAIL_ONCE"):
  flag=Path(os.environ["FAIL_ONCE"])
  if not flag.exists(): flag.write_text("failed"); sys.exit(9)
  sys.exit(0)
 if q[0]=="node": sys.exit(0)
sys.exit(0)
''')
            fake.chmod(0o755)
            cfg = {"repos": {"postulador-mx": {"id":"postulador-mx", "checkout":str(repo), "branch":"main", "docker_deploy":True,
                    "container_id":"postulador-mx", "host_src":str(host), "deployed_file":str(marker), "backup_dir":str(root/"backups"),
                    "state_dir":str(root/"state"), "docker_bin":str(fake), "test_commands":["test/a.test.js"]}},
                   "containers":{"postulador-mx":{"name":"postulador-mx-postulador-1"}}, "services":{}}
            os.environ["FAKE_CONTAINER"] = str(ctr)
            self.addCleanup(os.environ.pop, "FAKE_CONTAINER", None)
            result = OpsBroker(cfg).op_deploy_execute({"repo":"postulador-mx", "sha":new, "operator":"ana"})
            self.assertEqual(result["status"], "deployed", result)
            self.assertEqual((host/"run.js").read_text(), "export const n=2;\n")
            self.assertEqual((ctr/"app/src/run.js").read_text(), "export const n=2;\n")
            self.assertTrue((host/"new.js").exists()); self.assertFalse((host/"delete.js").exists())
            self.assertTrue((ctr/"app/src/new.js").exists()); self.assertFalse((ctr/"app/src/delete.js").exists())
            self.assertEqual(result["results"]["md5"]["src/run.js"]["match"], True)
            rollback = OpsBroker(cfg).op_rollback_execute({"repo": "postulador-mx", "backup_id": result["backup_id"]})
            self.assertEqual(rollback["status"], "restored")
            self.assertFalse((host/"new.js").exists()); self.assertEqual((host/"delete.js").read_text(), "remove me\n")
            self.assertFalse((ctr/"app/src/new.js").exists()); self.assertEqual((ctr/"app/src/delete.js").read_text(), "remove me\n")
            self.assertEqual(marker.read_text(), old + " original\n")
            fail_once = root / "fail-once"; os.environ["FAIL_ONCE"] = str(fail_once)
            self.addCleanup(os.environ.pop, "FAIL_ONCE", None)
            automatic = OpsBroker(cfg).op_deploy_execute({"repo": "postulador-mx", "sha": new, "operator": "ana"})
            self.assertEqual(automatic["status"], "rolled_back")
            self.assertFalse((host/"new.js").exists()); self.assertEqual((host/"delete.js").read_text(), "remove me\n")
            self.assertFalse((ctr/"app/src/new.js").exists()); self.assertEqual((ctr/"app/src/delete.js").read_text(), "remove me\n")
            self.assertEqual(marker.read_text(), old + " original\n")


if __name__ == "__main__": unittest.main()
