#!/usr/bin/env python3
"""Diagnóstico local de Launch Control. No instala, reinicia ni muestra secretos."""
import argparse
import http.client
import json
import os
import stat
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from urllib.parse import urlsplit

KEY = "/etc/launch-control/tunnel/api-key"


def key_status():
    try:
        info = os.stat(KEY, follow_symlinks=False)
    except PermissionError:
        return "sin_permiso"
    except FileNotFoundError:
        return "ausente"
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o137:
        return "revisar_permisos"
    if not info.st_size:
        return "vacio"
    return "presente_sin_validar"


def get(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        if response.status != 200:
            return {}
        data = json.loads(response.read(262144))
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError, http.client.HTTPException, RecursionError):
        return {}
    finally:
        conn.close()


def recent_ok(component):
    if not isinstance(component, dict) or component.get("status") != "ok":
        return False
    try:
        observed = datetime.fromisoformat(str(component.get("observed_at")).replace("Z", "+00:00"))
        age = datetime.now(timezone.utc) - observed
        return timedelta(0) <= age <= timedelta(minutes=5)
    except (TypeError, ValueError, OverflowError):
        return False


def oauth_ok(resource, metadata):
    base = metadata.get("issuer")
    if not isinstance(base, str) or not base.startswith("https://"):
        return False
    try:
        url = urlsplit(base)
        if not url.hostname or url.username or url.password or url.query or url.fragment:
            return False
    except ValueError:
        return False
    return (resource.get("resource") == base + "/mcp"
            and resource.get("authorization_servers") == [base]
            and metadata.get("authorization_endpoint") == base + "/authorize"
            and metadata.get("registration_endpoint") == base + "/register"
            and metadata.get("token_endpoint") == base + "/token"
            and isinstance(metadata.get("code_challenge_methods_supported"), list)
            and "S256" in metadata["code_challenge_methods_supported"])


def diagnose(port):
    health = get(port, "/health?details=true")
    components = health.get("components")
    control = components.get("control-plane") if isinstance(components, dict) else None
    return {
        "archivo_llave": key_status(),
        "servicio_activo": subprocess.run(
            ["/usr/bin/systemctl", "is-active", "--quiet", "lc-tunnel.service"],
            capture_output=True, timeout=5).returncode == 0,
        "cliente_listo": health.get("ready") is True,
        "control_plane_ok_ultimos_5_min": recent_ok(control),
        "oauth_local_coherente": oauth_ok(
            get(8765, "/.well-known/oauth-protected-resource/mcp"),
            get(8765, "/.well-known/oauth-authorization-server")),
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--health-port", type=int, default=8766, help="Salud de lc-tunnel en Atalaya (por defecto %(default)s)")
    args = parser.parse_args(argv)
    if not 1 <= args.health_port <= 65535:
        parser.error("Puerto inválido")
    return args


if __name__ == "__main__":
    args = parse_args()
    try:
        result = diagnose(args.health_port)
    except (OSError, subprocess.SubprocessError):
        sys.exit("No se pudo verificar el servicio local")
    print(json.dumps(result, ensure_ascii=False))
    # Una señal local favorable todavía requiere una llamada autenticada desde ChatGPT.
    sys.exit(0 if result["archivo_llave"] == "presente_sin_validar" and all(result.values()) else 1)
