"""Allowlisted privileged broker. Wire routes and paths only from root-owned config."""
from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import json
import logging
import os
import re
import shutil
import socket
import sys
import subprocess
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

OPS = {"server_status", "containers_status", "container_logs", "deploy_plan", "deploy_commit", "deploy_execute",
       "deployment_verify", "backups_list", "rollback", "rollback_execute", "service_restart", "service_restart_execute", "applications_tail", "applications_stats"}
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
REDACT = [
    (re.compile(r"(?i)(authorization\s*:\s*(?:bearer|basic)\s+)[^\s,;]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(authorization\s*:\s*)[^\r\n]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(https?://)[^/@\s:]+:[^/@\s]+@"), r"\1[REDACTED]@"),
    (re.compile(r"(?i)\b(password|passwd|token|secret|api[_-]?key)\b([\s=:]+)[^\s,;]+"), r"\1\2[REDACTED]"),
    (re.compile(r"\b(?:sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{8,}|eyJ[A-Za-z0-9_-]{12,})\b"), "[REDACTED]"),
    (re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I), "[EMAIL]"),
    (re.compile(r"(?<!\d)\+?\d[\d ()-]{7,}\d(?!\d)"), "[PHONE]"),
    (re.compile(r"(?i)\b\d{1,6}\s+(?:[A-Za-z0-9.'-]+\s+){0,5}(?:street|st\.?|avenue|ave\.?|road|rd\.?|calle|colonia|c\.p\.?)\b[^\n,;]*"), "[ADDRESS]"),
]


def redact(text: str) -> str:
    for pattern, replacement in REDACT: text = pattern.sub(replacement, text)
    text = re.sub(r"\bgithub_pat_[A-Za-z0-9_]{8,}\b", "[REDACTED]", text)
    text = re.sub(r"(?<!\d)\d{13,19}(?!\d)", "[REDACTED]", text)
    return text


def load_config(path: str = "/etc/launch-control/lc-ops.json") -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _run(argv: list[str], runner: Callable[..., Any], timeout: int = 30) -> str:
    result = runner(argv, check=False, capture_output=True, text=True, timeout=timeout, shell=False)
    return redact((result.stdout or "")[:65536])


class OpsBroker:
    def __init__(self, config: dict[str, Any], runner: Callable[..., Any] = subprocess.run,
                 approval_validator: Callable[[dict[str, Any]], bool] | None = None,
                 approval_lookup: Callable[[str], dict[str, Any] | None] | None = None):
        self.config, self.runner = config, runner
        self.approval_validator = approval_validator or self._valid_approval
        self.approval_lookup = approval_lookup
        self.lock = threading.Lock()
        self.used: set[str] = set()

    def _git(self, cfg, args, **kwargs):
        checkout = cfg["checkout"]
        env_cfg = cfg.get("git_env", {})
        env = {"HOME": env_cfg.get("HOME", "/home/atalaya"),
               "PATH": env_cfg.get("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"),
               "GIT_TERMINAL_PROMPT": "0"}
        argv = ["/usr/bin/git", "-c", "safe.directory=" + checkout, *args]
        return self.runner(argv, env=env, shell=False, **kwargs)

    @staticmethod
    def _safe_error(exc):
        raw = str(exc).lower()
        if "apply" in raw or "patch" in raw: return "parche no aplica"
        if "test" in raw or "node" in raw: return "prueba falló"
        if "ancestor" in raw or "origin/" in raw or "fuera de rama" in raw: return "SHA fuera de origin/main"
        return "falló la operación"

    @contextmanager
    def _deploy_lock(self, cfg):
        # Accept=yes starts a fresh process for every connection, so a thread lock
        # cannot serialize deployments. Keep one flock file in the state directory.
        root = Path(cfg.get("state_dir", cfg.get("stage_dir", "/var/lib/lc-ops")))
        root.mkdir(parents=True, exist_ok=True)
        with (root / "deploy.lock").open("a+") as lockfile:
            fcntl.flock(lockfile.fileno(), fcntl.LOCK_EX)
            try: yield
            finally: fcntl.flock(lockfile.fileno(), fcntl.LOCK_UN)

    @staticmethod
    def _valid_approval(a: dict[str, Any]) -> bool:
        try:
            expires = a.get("expires_at")
            return (a.get("status") == "approved" and bool(a.get("decided_by")) and
                    a.get("decided_by") != a.get("requested_by") and
                    (expires is None or dt.datetime.fromisoformat(expires.replace("Z", "+00:00")) > dt.datetime.now(dt.timezone.utc)))
        except (ValueError, TypeError, AttributeError): return False

    def _repo(self, name: str) -> dict[str, Any]:
        if not isinstance(name, str) or name not in self.config.get("repos", {}): raise ValueError("repo no listado")
        return self.config["repos"][name]

    def _container(self, name: str) -> dict[str, Any]:
        if not isinstance(name, str) or name not in self.config.get("containers", {}): raise ValueError("contenedor no listado")
        return self.config["containers"][name]

    def call(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
        if op not in OPS or not isinstance(args, dict): raise ValueError("operación inválida")
        if op in ("applications_tail", "applications_stats"):
            expected = {"limit"} if op == "applications_tail" else set()
            if set(args) != expected: raise ValueError("argumentos inválidos")
            return getattr(self, "op_" + op)(args)
        args = dict(args)
        approval = args.pop("_approval", None)
        legacy_approval_ops = ("deploy_execute", "rollback_execute", "service_restart_execute")
        policy_op = {"deploy_commit": "deploy", "rollback": "rollback", "service_restart": "restart"}.get(op)
        if policy_op:
            policy = self.config.get("approval", {}).get(policy_op, "none")
            if policy not in ("none", "peer", "owner"): raise ValueError("política de aprobación inválida")
            # peer/owner policy is closed until a durable approval row is supplied.
            if policy != "none": raise PermissionError("aprobación requerida")
            op = {"deploy_commit": "deploy_execute", "rollback": "rollback_execute", "service_restart": "service_restart_execute"}[op]
        if op in legacy_approval_ops:
            if policy_op and self.config.get("approval", {}).get(policy_op, "none") == "none":
                approval = None
            elif policy_op:
                raise PermissionError("aprobación requerida")
            else:
                approval = approval
        if op in legacy_approval_ops and not policy_op:
            if not isinstance(approval, dict) or not self.approval_lookup:
                raise PermissionError("broker requiere consulta de aprobación")
            approval = self.approval_lookup(str(approval.get("id", "")))
            if not approval or not self.approval_validator(approval): raise PermissionError("aprobación inválida o caducada")
            aid = str(approval.get("approval_id", approval.get("id", "")))
            if aid in self.used: raise PermissionError("aprobación reutilizada")
            payload = approval.get("payload", {})
            if any(payload.get(k) != v for k, v in args.items()): raise PermissionError("payload no coincide")
            self.used.add(aid)
        try:
            method = getattr(self, "op_" + op)
            result = method(args)
            logging.info("operation=%s outcome=ok", op)
            return result
        except Exception as exc:
            logging.warning("operation=%s outcome=error type=%s", op, type(exc).__name__)
            raise

    def op_server_status(self, args):
        services = {}
        for unit in self.config.get("services", {}):
            active = self.runner(["/usr/bin/systemctl", "is-active", unit], check=False, capture_output=True, text=True, timeout=10, shell=False)
            enabled = self.runner(["/usr/bin/systemctl", "is-enabled", unit], check=False, capture_output=True, text=True, timeout=10, shell=False)
            services[unit] = {"active": (active.stdout or "").strip(), "enabled": (enabled.stdout or "").strip()}
        return {"load": os.getloadavg(), "memory": _run(["/usr/bin/free", "-b"], self.runner),
                "disks": _run(["/usr/bin/df", "-P"], self.runner),
                "uptime": _run(["/usr/bin/uptime", "-p"], self.runner), "services": services}

    def op_containers_status(self, args):
        out = []
        for name, cfg in self.config.get("containers", {}).items():
            raw = _run(["/usr/bin/docker", "inspect", "--format", "{{json .State}}|{{.Config.Image}}", cfg["name"]], self.runner, 10).strip()
            state, _, image = raw.partition("|")
            deployed = Path(cfg["host_deployed"]).read_text().strip() if cfg.get("host_deployed") and Path(cfg["host_deployed"]).exists() else None
            out.append({"container": name, "state": json.loads(state), "image": image, "deployed": deployed})
        return {"containers": out}

    def op_container_logs(self, args):
        cfg = self._container(args.get("container")); lines = args.get("lines")
        if not isinstance(lines, int) or isinstance(lines, bool) or not 1 <= lines <= 200: raise ValueError("líneas inválidas")
        text = _run(["/usr/bin/docker", "logs", "--tail", str(lines), cfg["name"]], self.runner, 10)
        return {"container": args["container"], "lines": redact(text).splitlines()[-lines:]}

    def op_deploy_plan(self, args):
        cfg = self._repo(args.get("repo")); sha = args.get("sha", "")
        if not isinstance(sha, str) or not SHA_RE.fullmatch(sha): raise ValueError("SHA inválido")
        cwd = cfg["checkout"]
        self._git(cfg, ["-C", cwd, "fetch", "origin", cfg.get("branch", "main")], check=True, capture_output=True, text=True, timeout=120)
        current = Path(cfg["deployed_file"]).read_text().split()[0]
        target = self._git(cfg, ["-C", cwd, "rev-parse", "--verify", sha + "^{commit}"], check=True, capture_output=True, text=True, timeout=30).stdout.strip()
        ancestor = self._git(cfg, ["-C", cwd, "merge-base", "--is-ancestor", target, "origin/" + cfg.get("branch", "main")], check=False, capture_output=True, text=True, timeout=15).returncode == 0
        files = self._git(cfg, ["-C", cwd, "diff", "--name-only", current, target], check=True, capture_output=True, text=True, timeout=30).stdout.splitlines()
        clean = self._git(cfg, ["-C", cwd, "diff", "--check", current, target], check=False, capture_output=True, text=True, timeout=15).returncode == 0
        return {"current": current, "target": target, "files": files, "on_branch": ancestor, "patch_clean": clean}

    def _backup(self, cfg: dict[str, Any], sha: str) -> str:
        root = Path(cfg["backup_dir"]); root.mkdir(parents=True, exist_ok=True)
        ident = sha[:12] + "-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        dest = root / ident; dest.mkdir(mode=0o700)
        shutil.copytree(cfg["host_src"], dest / "host", symlinks=True)
        if cfg.get("container_src"):
            shutil.copytree(cfg["container_src"], dest / "container", symlinks=True)
        (dest / "DEPLOYED").write_text(Path(cfg["deployed_file"]).read_text() if Path(cfg["deployed_file"]).exists() else "")
        return ident

    def _deploy(self, cfg: dict[str, Any], sha: str, operator: str = "broker") -> dict[str, Any]:
        if cfg.get("docker_deploy"):
            return self._deploy_docker(cfg, sha, operator)
        if not SHA_RE.fullmatch(sha): raise ValueError("SHA inválido")
        with self._deploy_lock(cfg):
            plan = self.op_deploy_plan({"repo": cfg["id"], "sha": sha})
            if not plan["on_branch"] or not plan["patch_clean"]: raise ValueError("destino fuera de rama o parche inválido")
            backup = self._backup(cfg, sha)
            stage = Path(tempfile.mkdtemp(prefix="lc-ops-stage-", dir=cfg.get("stage_dir")))
            replaced = False
            try:
                shutil.copytree(cfg["host_src"], stage / "src", dirs_exist_ok=True, symlinks=True)
                # Apply only the tracked diff over a production copy; preserve untracked config/data.
                work = stage / "work"; work.mkdir()
                new_src = work / "src"; shutil.copytree(cfg["host_src"], new_src, symlinks=True)
                patch = self._git(cfg, ["-C", cfg["checkout"], "diff", "--binary", plan["current"], sha, "--", "src"], check=True, capture_output=True, text=False, timeout=60).stdout
                self._git(cfg, ["-C", str(work), "apply", "--check"], input=patch, check=True, capture_output=True, text=False, timeout=60)
                self._git(cfg, ["-C", str(work), "apply"], input=patch, check=True, capture_output=True, text=False, timeout=60)
                tests = cfg.get("test_commands", [])
                for argv in tests:
                    result = self.runner([str(x) for x in argv], cwd=new_src, check=True, capture_output=True,
                                         text=True, timeout=300, shell=False)
                # Container staging tests are represented by a separate local copy in safe test deployments.
                staged_container = stage / "container-src"
                if cfg.get("container_src"):
                    shutil.copytree(new_src, staged_container)
                self._verify_tree(new_src, staged_container if cfg.get("container_src") else None)
                host = Path(cfg["host_src"])
                replaced = True
                self._replace_files(new_src, host)
                if cfg.get("container_src"):
                    self._replace_files(new_src, Path(cfg["container_src"]))
                self._verify_tree(host, cfg.get("container_src"))
                Path(cfg["deployed_file"]).write_text(f"{sha} {dt.datetime.now(dt.timezone.utc).isoformat()} (parche vía lc-mcp; operador {operator})\n")
                (Path(cfg["backup_dir"]) / backup / "release.json").write_text(json.dumps({"sha": sha, "backup": backup}))
                return {"status": "deployed", "previous_sha": plan["current"], "sha": sha, "backup_id": backup,
                        "rollback": "rollback(repo, backup_id)"}
            except Exception as exc:
                if replaced:
                    saved = Path(cfg["backup_dir"]) / backup
                    for label, key in (("host", "host_src"), ("container", "container_src")):
                        if cfg.get(key) and (saved / label).exists():
                            dst = Path(cfg[key]); self._replace_files(saved / label, dst)
                    (Path(cfg["deployed_file"])).write_text((saved / "DEPLOYED").read_text())
                    return {"status": "rolled_back", "backup_id": backup, "error": type(exc).__name__}
                raise
            finally: shutil.rmtree(stage, ignore_errors=True)

    def _deploy_docker(self, cfg: dict[str, Any], sha: str, operator: str = "broker") -> dict[str, Any]:
        """Patch only src onto a production copy; execute validation in Docker."""
        if not isinstance(sha, str) or not SHA_RE.fullmatch(sha): raise ValueError("SHA inválido")
        with self._deploy_lock(cfg):
            plan = self.op_deploy_plan({"repo": cfg["id"], "sha": sha})
            if not plan["on_branch"]: raise ValueError("SHA fuera de origin/main")
            current, checkout = plan["current"], cfg["checkout"]
            changed = self._git(cfg, ["-C", checkout, "diff", "--name-only", current, sha, "--", "src"], check=True, capture_output=True, text=True, timeout=30).stdout.splitlines()
            if not changed or any(not x.startswith("src/") or ".." in Path(x).parts for x in changed):
                raise ValueError("lista de archivos inválida")
            container = self._container(cfg["container_id"]); cname = container["name"]
            backup_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "-" + current[:12]
            backup = Path(cfg["backup_dir"]) / cfg["id"] / backup_id
            backup.mkdir(parents=True, mode=0o700)
            shutil.copytree(cfg["host_src"], backup / "host")
            marker = Path(cfg["deployed_file"]).read_text()
            (backup / "DEPLOYED").write_text(marker)
            docker = cfg.get("docker_bin", "/usr/bin/docker")
            self.runner([docker, "exec", cname, "cp", "-a", "/app/src", "/app/src.bak-" + backup_id], check=True, capture_output=True, text=True, timeout=30, shell=False)
            self.runner([docker, "cp", cname + ":/app/src.bak-" + backup_id, str(backup / "container")], check=True, capture_output=True, text=True, timeout=60, shell=False)
            stage = Path(tempfile.mkdtemp(prefix="lc-deploy-" + backup_id + "-", dir=cfg["state_dir"]))
            changed_started = False
            try:
                src = stage / "src"; shutil.copytree(cfg["host_src"], src)
                patch = self._git(cfg, ["-C", checkout, "diff", "--binary", current, sha, "--", "src"], check=True, capture_output=True, text=False, timeout=60).stdout
                for check in (True, False):
                    self._git(cfg, ["-C", str(stage), "apply"] + (["--check"] if check else []), input=patch, check=True, capture_output=True, text=False, timeout=60)
                # Materialize only allowlisted test files from the target commit.
                for rel in cfg["test_commands"]:
                    data = self._git(cfg, ["-C", checkout, "show", sha + ":" + rel], check=True, capture_output=True, text=False, timeout=30).stdout
                    dest = stage / rel; dest.parent.mkdir(parents=True, exist_ok=True); dest.write_bytes(data)
                self.runner([docker, "exec", cname, "mkdir", "-p", "/tmp/lc-deploy-" + backup_id], check=True, capture_output=True, text=True, timeout=30, shell=False)
                self.runner([docker, "cp", str(stage) + "/.", cname + ":/tmp/lc-deploy-" + backup_id + "/"], check=True, capture_output=True, text=True, timeout=60, shell=False)
                tempapp = "/tmp/lc-deploy-" + backup_id
                self.runner([docker, "exec", cname, "ln", "-s", "/app/node_modules", tempapp + "/node_modules"], check=True, capture_output=True, text=True, timeout=30, shell=False)
                self.runner([docker, "exec", cname, "node", "--test", *[tempapp + "/" + t for t in cfg["test_commands"]]], check=True, capture_output=True, text=True, timeout=300, shell=False)
                self.runner([docker, "exec", cname, "node", "--check", tempapp + "/src/run.js"], check=True, capture_output=True, text=True, timeout=60, shell=False)
                for rel in changed:
                    self.runner([docker, "exec", cname, "node", "--check", tempapp + "/" + rel], check=True, capture_output=True, text=True, timeout=30, shell=False)
                changed_started = True
                for rel in changed:
                    hostpath = Path(cfg["host_src"]) / rel.removeprefix("src/"); source = src / rel.removeprefix("src/")
                    if source.exists():
                        hostpath.parent.mkdir(parents=True, exist_ok=True)
                        tmp = hostpath.with_name(hostpath.name + ".lc-incoming-" + backup_id)
                        shutil.copy2(source, tmp); os.replace(tmp, hostpath)
                        self.runner([docker, "cp", str(source), cname + ":/app/" + rel], check=True, capture_output=True, text=True, timeout=60, shell=False)
                    else:
                        hostpath.unlink(missing_ok=True)
                        self.runner([docker, "exec", cname, "rm", "-f", "/app/" + rel], check=True, capture_output=True, text=True, timeout=30, shell=False)
                hashes = self._docker_md5(cfg, cname, changed)
                for rel in changed: self.runner([docker, "exec", cname, "node", "--check", "/app/" + rel], check=True, capture_output=True, text=True, timeout=30, shell=False)
                self.runner([docker, "exec", cname, "node", "--check", "/app/src/run.js"], check=True, capture_output=True, text=True, timeout=60, shell=False)
                if not isinstance(operator, str) or not re.fullmatch(r"[a-z0-9_-]{1,32}", operator): raise ValueError("operador inválido")
                deployed = f"{sha} {dt.datetime.now(dt.timezone.utc).isoformat()} (parche vía lc-mcp; operador {operator})\n"
                Path(cfg["deployed_file"]).write_text(deployed)
                self.runner([docker, "exec", cname, "sh", "-c", "printf '%s\\n' \"$1\" > /app/DEPLOYED", "lc", deployed.strip()], check=True, capture_output=True, text=True, timeout=30, shell=False)
                return {"status": "deployed", "previous_sha": current, "sha": sha, "files": changed, "backup_id": backup_id, "results": {"tests": "passed", "import": "passed", "node_check": "passed", "md5": hashes}}
            except Exception as exc:
                if not changed_started: raise
                for rel in changed:
                    p = rel.removeprefix("src/"); saved_host = backup / "host" / p; saved_ctr = backup / "container" / p
                    host_target = Path(cfg["host_src"]) / p
                    if saved_host.exists():
                        host_target.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(saved_host, host_target)
                    else: host_target.unlink(missing_ok=True)
                    if saved_ctr.exists():
                        self.runner([docker, "cp", str(saved_ctr), cname + ":/app/" + rel], check=True, capture_output=True, text=True, timeout=60, shell=False)
                    else:
                        self.runner([docker, "exec", cname, "rm", "-f", "/app/" + rel], check=True, capture_output=True, text=True, timeout=30, shell=False)
                Path(cfg["deployed_file"]).write_text(marker)
                try:
                    self.runner([docker, "exec", cname, "sh", "-c", "printf '%s\\n' \"$1\" > /app/DEPLOYED", "lc", marker.strip()],
                                check=True, capture_output=True, text=True, timeout=30, shell=False)
                except Exception: pass
                verification = self._docker_md5(cfg, cname, changed)
                return {"status": "rolled_back", "previous_sha": current, "sha": sha, "files": changed, "backup_id": backup_id, "rollback_automatico": True, "error": type(exc).__name__, "message": self._safe_error(exc), "md5": verification}
            finally: shutil.rmtree(stage, ignore_errors=True)

    def _docker_md5(self, cfg, cname, changed):
        result = {}
        for rel in changed:
            p = rel.removeprefix("src/")
            local_path = Path(cfg["host_src"]) / p
            if not local_path.exists():
                check = self.runner([cfg.get("docker_bin", "/usr/bin/docker"), "exec", cname, "test", "!", "-e", "/app/" + rel], check=False, capture_output=True, text=True, timeout=30, shell=False)
                result[rel] = {"host": None, "container": None, "match": check.returncode == 0}
                if check.returncode: raise RuntimeError("md5 host/container distinto")
                continue
            local = hashlib.md5(local_path.read_bytes()).hexdigest()
            output = self.runner([cfg.get("docker_bin", "/usr/bin/docker"), "exec", cname, "md5sum", "/app/" + rel], check=True, capture_output=True, text=True, timeout=30, shell=False)
            remote = output.stdout.split()[0]
            result[rel] = {"host": local, "container": remote, "match": local == remote}
            if local != remote: raise RuntimeError("md5 host/container distinto")
        return result

    @staticmethod
    def _replace_files(source: str | Path, destination: str | Path) -> None:
        source, destination = Path(source), Path(destination)
        destination.mkdir(parents=True, exist_ok=True)
        source_files = {p.relative_to(source) for p in source.rglob("*") if p.is_file()}
        for rel in source_files:
            target = destination / rel; target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + ".lc-incoming")
            shutil.copy2(source / rel, temporary); os.replace(temporary, target)
        for old in (p for p in destination.rglob("*") if p.is_file()):
            if old.name.endswith(".lc-incoming"): continue
            if old.relative_to(destination) not in source_files: old.unlink()

    @staticmethod
    def _verify_tree(host: str | Path, container: str | Path | None) -> dict[str, Any]:
        def hashes(root):
            return {str(p.relative_to(root)): hashlib.md5(p.read_bytes()).hexdigest() for p in Path(root).rglob("*") if p.is_file()}
        h = hashes(host); c = hashes(container) if container else h
        if h != c: raise RuntimeError("host/container md5 no coincide")
        return {"md5_match": True, "files": h}

    def op_deploy_execute(self, args):
        operator = args.get("operator", "broker")
        if not isinstance(operator, str) or not re.fullmatch(r"[a-z0-9_-]{1,32}", operator): raise ValueError("operador inválido")
        cfg = self._repo(args.get("repo")); return self._deploy(cfg, args.get("sha", ""), operator)

    @staticmethod
    def _md5_files(root):
        return {str(p.relative_to(root)): hashlib.md5(p.read_bytes()).hexdigest() for p in sorted(Path(root).rglob("*")) if p.is_file()}

    def op_deployment_verify(self, args):
        cfg = self._repo(args.get("repo", next(iter(self.config.get("repos", {})), "")))
        sha = Path(cfg["deployed_file"]).read_text().split()[0]
        if cfg.get("docker_deploy"):
            cname = self._container(cfg["container_id"])["name"]
            host = self._md5_files(cfg["host_src"])
            remote = self.runner([cfg.get("docker_bin", "/usr/bin/docker"), "exec", cname, "sh", "-c", "cd /app/src && find . -type f -print0 | sort -z | xargs -0 md5sum"], check=True, capture_output=True, text=True, timeout=30, shell=False).stdout
            remote_map = {}
            for line in remote.splitlines():
                digest, name = line.split(None, 1); remote_map[name.removeprefix("./")] = digest
            matches = {name: host.get(name) == digest for name, digest in remote_map.items()}
            imported = self.runner([cfg.get("docker_bin", "/usr/bin/docker"), "exec", cname, "node", "--check", "/app/src/run.js"], check=False, capture_output=True, text=True, timeout=60, shell=False)
            return {"sha": sha, "files": matches, "md5_match": bool(matches) and all(matches.values()), "import": imported.returncode == 0}
        result = self._verify_tree(cfg["host_src"], cfg.get("container_src")); return {"sha": sha, **result, "import": "not_configured"}

    def op_backups_list(self, args):
        cfg = self._repo(args.get("repo", next(iter(self.config.get("repos", {})), "")))
        root = Path(cfg["backup_dir"]) / cfg["id"] if cfg.get("docker_deploy") else Path(cfg["backup_dir"])
        return {"backups": sorted(p.name for p in root.iterdir() if p.is_dir()) if root.exists() else []}

    def op_rollback_execute(self, args):
        cfg = self._repo(args.get("repo", next(iter(self.config.get("repos", {})), ""))); ident = args.get("backup_id", "")
        if not re.fullmatch(r"(?:[0-9a-f]{12}-[0-9TZ]+|[0-9]{8}T[0-9]{6}(?:[0-9]{6})?Z-[0-9a-f]{12})", ident): raise ValueError("backup id inválido")
        root = Path(cfg["backup_dir"]) / cfg["id"] if cfg.get("docker_deploy") else Path(cfg["backup_dir"])
        src = root / ident
        if src.resolve().parent != root.resolve() or not (src / "host").is_dir(): raise ValueError("backup inexistente")
        if cfg.get("docker_deploy"):
            cname = self._container(cfg["container_id"])["name"]; docker = cfg.get("docker_bin", "/usr/bin/docker")
            host_root = Path(cfg["host_src"])
            # Mirror the backup trees so new files disappear and deleted files return.
            current_files = {p.relative_to(host_root) for p in host_root.rglob("*") if p.is_file()}
            backup_files = {p.relative_to(src / "container") for p in (src / "container").rglob("*") if p.is_file()} if (src / "container").exists() else set()
            if (src / "container").is_dir():
                live = self.config["repos"][args.get("repo", next(iter(self.config.get("repos", {})), ""))].get("container_src")
                if live: self._replace_files(src / "container", live)
            self._replace_files(src / "host", host_root)
            # Container operations are per file, with paths derived only from the fixed backup and host trees.
            for rel in sorted(backup_files | current_files):
                saved = src / "container" / rel
                if saved.exists(): self.runner([docker, "cp", str(saved), cname + ":/app/src/" + rel.as_posix()], check=True, capture_output=True, text=True, timeout=60, shell=False)
                else: self.runner([docker, "exec", cname, "rm", "-f", "/app/src/" + rel.as_posix()], check=True, capture_output=True, text=True, timeout=30, shell=False)
            marker = (src / "DEPLOYED").read_text(); Path(cfg["deployed_file"]).write_text(marker)
            self.runner([docker, "exec", cname, "sh", "-c", "printf '%s\\n' \"$1\" > /app/DEPLOYED", "lc", marker.strip()], check=True, capture_output=True, text=True, timeout=30, shell=False)
            return {"status": "restored", "backup_id": ident, "rollback_automatico": False}
        for label, key in (("host", "host_src"), ("container", "container_src")):
            if cfg.get(key) and (src / label).exists():
                dst = Path(cfg[key]); self._replace_files(src / label, dst)
        Path(cfg["deployed_file"]).write_text((src / "DEPLOYED").read_text())
        return {"status": "restored", "backup_id": ident}

    def op_applications_tail(self, args):
        limit = args.get("limit")
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100: raise ValueError("límite inválido")
        path = Path(self.config.get("applications_file", ""))
        if not path.is_file(): raise ValueError("archivo de postulaciones no disponible")
        rows = []
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in __import__("collections").deque(stream, maxlen=limit):
                try: row = json.loads(line)
                except (ValueError, TypeError): continue
                if not isinstance(row, dict): continue
                safe = {k: row.get(k, "") for k in ("at", "portal", "title", "company", "location", "status", "detail")}
                safe["detail"] = redact(str(safe["detail"]))[:200]
                for key in ("title", "company", "location", "portal", "status", "at"):
                    safe[key] = redact(str(safe[key]))[:200]
                rows.append(safe)
        return rows

    def op_applications_stats(self, args):
        now = dt.datetime.now(dt.timezone.utc); since = now.date() - dt.timedelta(days=13)
        path = Path(self.config.get("applications_file", ""))
        if not path.is_file(): raise ValueError("archivo de postulaciones no disponible")
        statuses, days = {}, {}
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try: row = json.loads(line)
                except ValueError: continue
                if not isinstance(row, dict): continue
                try: day = dt.datetime.fromisoformat(str(row.get("at", "")).replace("Z", "+00:00")).date()
                except ValueError: continue
                if since <= day <= now.date():
                    status = str(row.get("status", "unknown"))[:64]
                    statuses[status] = statuses.get(status, 0) + 1
                    key = day.isoformat(); days[key] = days.get(key, 0) + 1
        return {"by_status": statuses, "by_day": dict(sorted(days.items()))}

    def op_service_restart_execute(self, args):
        target = args.get("target")
        if target in self.config.get("containers", {}):
            name = self._container(target)["name"]; argv = ["/usr/bin/docker", "restart", name]
        elif target in self.config.get("services", {}): argv = ["/usr/bin/systemctl", "restart", target]
        else: raise ValueError("servicio no listado")
        return {"output": redact(_run(argv, self.runner, 60))}


def serve_one(sock: socket.socket, broker: OpsBroker) -> None:
    data = b""
    while b"\n" not in data and len(data) <= 65536:
        chunk = sock.recv(4096)
        if not chunk: break
        data += chunk
    try:
        msg = json.loads(data.split(b"\n", 1)[0])
        if set(msg) != {"op", "args"}: raise ValueError("mensaje inválido")
        answer = broker.call(msg["op"], msg["args"])
        result = {"ok": True, "result": answer}
    except Exception as exc: result = {"ok": False, "error": type(exc).__name__, "message": broker._safe_error(exc)}
    sock.sendall((json.dumps(result, ensure_ascii=False)[:65536] + "\n").encode())


def serve_stdio(broker: OpsBroker) -> int:
    """systemd Accept=yes hands the connected Unix socket to stdin/stdout."""
    line = sys.stdin.buffer.readline(65537)
    try:
        if len(line) > 65536: raise ValueError("mensaje demasiado grande")
        msg = json.loads(line)
        if not isinstance(msg, dict) or set(msg) != {"op", "args"}: raise ValueError("mensaje inválido")
        answer = broker.call(msg["op"], msg["args"])
        result = {"ok": True, "result": answer}
    except Exception as exc: result = {"ok": False, "error": type(exc).__name__, "message": broker._safe_error(exc)}
    sys.stdout.write(json.dumps(result, ensure_ascii=False)[:65536] + "\n"); sys.stdout.flush()
    return 0


def main() -> int:
    path = os.environ.get("LC_OPS_CONFIG", "/etc/launch-control/lc-ops.json")
    store_url = os.environ.get("STORE_URL", "")
    def approval_lookup(approval_id: str):
        if not re.fullmatch(r"[1-9][0-9]{0,17}", approval_id) or not store_url: return None
        sql = "SELECT coalesce((SELECT jsonb_build_object('approval_id',approval_id,'kind',kind,'payload',payload,'requested_by',requested_by,'project',project,'status',status,'decided_by',decided_by,'expires_at',expires_at) FROM launch_control.approvals WHERE approval_id=:'id'::bigint),'null'::jsonb)"
        result = subprocess.run(["/usr/bin/psql", store_url, "-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-v", "id=" + approval_id, "-f", "-"], input=sql, check=True, capture_output=True, text=True, timeout=8, shell=False)
        return json.loads(result.stdout)
    broker = OpsBroker(json.loads(Path(path).read_text()), approval_lookup=approval_lookup)
    return serve_stdio(broker)


if __name__ == "__main__": raise SystemExit(main())
