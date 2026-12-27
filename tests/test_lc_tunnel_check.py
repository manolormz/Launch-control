import sys
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from datetime import datetime, timezone, timedelta

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
import lc_tunnel_check as check


class TunnelTests(unittest.TestCase):
    def test_atalaya_health_port(self):
        self.assertEqual(check.parse_args([]).health_port, 8766)
        self.assertEqual(check.parse_args(["--health-port", "8080"]).health_port, 8080)

    def test_control(self):
        now = datetime.now(timezone.utc)
        for minutes, status, ok in [(0, "ok", True), (6, "ok", False), (0, "unknown", False)]:
            sample = {"status": status, "observed_at": (now - timedelta(minutes=minutes)).isoformat()}
            self.assertEqual(check.recent_ok(sample), ok)
        self.assertFalse(check.recent_ok({"status": "ok"}))

    def test_oauth(self):
        base = "https://example.org/lc-mcp"
        r = {"resource": base + "/mcp", "authorization_servers": [base]}
        m = {"issuer": base, "token_endpoint": base + "/token",
             "authorization_endpoint": base + "/authorize", "registration_endpoint": base + "/register",
             "code_challenge_methods_supported": ["S256"]}
        self.assertTrue(check.oauth_ok(r, m))
        for field in m:
            self.assertFalse(check.oauth_ok(r, {**m, field: None}))
        self.assertFalse(check.oauth_ok({**r, "resource": "other"}, m))

    def test_key_metadata_only(self):
        with patch.object(check.os, "stat") as stat, patch("builtins.open", side_effect=AssertionError):
            for mode, size, expected in [(0o100640, 1, "presente_sin_validar"),
                                         (0o100640, 0, "vacio"),
                                         (0o100644, 1, "revisar_permisos"),
                                         (0o120640, 1, "revisar_permisos")]:
                stat.return_value = Mock(st_mode=mode, st_uid=0, st_size=size)
                self.assertEqual(check.key_status(), expected)

    def test_no_redirect(self):
        with patch.object(check.http.client, "HTTPConnection") as conn:
            conn.return_value.getresponse.return_value.status = 302
            self.assertEqual(check.get(8765, "/test"), {})
            conn.assert_called_once_with("127.0.0.1", 8765, timeout=3)

    def test_missing_control_plane(self):
        with patch.object(check, "get", return_value={"ready": True, "data": "canary"}), \
             patch.object(check, "key_status", return_value="vacio"), \
             patch.object(check.subprocess, "run", return_value=Mock(returncode=0)):
            result = check.diagnose(8766)
            self.assertFalse(result["control_plane_ok_ultimos_5_min"])
            self.assertFalse(result["oauth_local_coherente"])
            self.assertNotIn("canary", str(result))


if __name__ == "__main__":
    unittest.main()
