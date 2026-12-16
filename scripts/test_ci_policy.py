"""Test the release gate and receipt matching without network access."""
import unittest
from unittest.mock import patch
from ci_policy import requires_live, tunnel_sections, tunnel_changed
from finish_release import require_public, REPO
from pathlib import Path
from tempfile import TemporaryDirectory

class PolicyTest(unittest.TestCase):
    previous = {"tag":"v1.13.0.2","upstreamTag":"v1.13.0","sourceCommit":"a"*40,"upstreamSha256":"b"*64}
    def test_new_upstream_requires_live(self):
        self.assertTrue(requires_live(self.previous,"v1.13.1","a"*40,"b"*64))
    def test_replaced_asset_requires_live(self):
        self.assertTrue(requires_live(self.previous,"v1.13.0","a"*40,"c"*64))
    def test_missing_previous_requires_live(self):
        self.assertTrue(requires_live(None,"v1.13.0","a"*40,"b"*64))
    @patch("ci_policy.git")
    @patch("ci_policy.tunnel_changed")
    def test_unchanged_tunnel_does_not_gate(self,changed,git):
        changed.return_value=False
        self.assertFalse(requires_live(self.previous,"v1.13.0","a"*40,"b"*64))
        changed.return_value=True
        self.assertTrue(requires_live(self.previous,"v1.13.0","a"*40,"b"*64))
    def test_removing_loopback_policy_requires_live(self):
        with TemporaryDirectory() as directory:
            root=Path(directory)
            (root/"patches").mkdir()
            for name in ("apply_patch.py", "update_access.py", "reverse-integration.patch", "ci-tests.patch"):
                (root/"patches"/name).write_text("", encoding="utf8")
            with patch("ci_policy.ROOT", root), patch("ci_policy.prior_file", side_effect=lambda ref, path: "force loopback" if path.endswith("apply_localhost.py") else ""):
                self.assertTrue(tunnel_changed("previous"))
            with patch("ci_policy.ROOT", root), patch("ci_policy.prior_file", return_value=""):
                self.assertFalse(tunnel_changed("previous"))
    def test_new_patch_tunnel_changes_gate_live_checks(self):
        for name in ("accessibility-control", "navigation-verification", "host-navigation-sync", "portable-regression", "update-install-notification", "privacy-model-migration", "model-management-sync"):
            with self.subTest(name=name), TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "patches").mkdir()
                for script in ("apply_patch.py", "update_access.py"):
                    (root / "patches" / script).write_text("", encoding="utf8")
                target = root / "patches" / (name + ".patch")
                path = "app/src/main/kotlin/BrcReverseConnection.kt"
                target.write_text(f"diff --git a/{path} b/{path}\n+change\n", encoding="utf8")
                with patch("ci_policy.ROOT", root), patch("ci_policy.prior_file", return_value=""):
                    self.assertTrue(tunnel_changed("previous"))
                with patch("ci_policy.ROOT", root), patch("ci_policy.prior_file", side_effect=lambda ref, path: target.read_text(encoding="utf8") if path.endswith(name + ".patch") else ""):
                    self.assertFalse(tunnel_changed("previous"))
    def test_migration_change_requires_live(self):
        with TemporaryDirectory() as directory:
            root=Path(directory)
            (root/"patches").mkdir()
            (root/"migration").mkdir()
            for name in ("apply_patch.py","update_access.py"):
                (root/"patches"/name).write_text("",encoding="utf8")
            (root/"migration/resolutions.py").write_text("changed",encoding="utf8")
            with patch("ci_policy.ROOT", root), patch("ci_policy.prior_file", return_value=""):
                self.assertTrue(tunnel_changed("previous"))

    def test_only_production_tunnel_patch_sections_gate(self):
        text="diff --git a/app/src/main/foo/CloudflareTunnelProvider.kt b/app/src/main/foo/CloudflareTunnelProvider.kt\n+change\n"
        text+="diff --git a/app/src/test/CloudflareTunnelIntegrationTest.kt b/app/src/test/CloudflareTunnelIntegrationTest.kt\n+test\n"
        self.assertEqual(len(tunnel_sections(text)),1)

    def test_control_lifecycle_changes_gate_live_checks(self):
        for name in ("McpServerService", "ControlSession", "ControlPreferences", "LoggedToolRegistration", "McpToolRegistration"):
            path = "app/src/main/kotlin/" + name + ".kt"
            text = f"diff --git a/{path} b/{path}\n+change\n"
            self.assertEqual(len(tunnel_sections(text)), 1)

class PublicReleasePolicyTest(unittest.TestCase):
    @patch("finish_release.api")
    def test_explicit_public_repository_allowed(self, api):
        api.return_value={"full_name":REPO,"visibility":"public","private":False}
        require_public({})
        api.assert_called_once_with(f"repos/{REPO}",{})

    @patch("finish_release.api")
    def test_unexpected_visibility_or_identity_denied(self, api):
        for record in (
            {"full_name":REPO,"visibility":"private","private":True},
            {"full_name":REPO,"visibility":"internal","private":True},
            {"full_name":"other/repo","visibility":"public","private":False},
            {"full_name":REPO,"visibility":"public","private":True},
            {},
        ):
            with self.subTest(record=record):
                api.return_value=record
                with self.assertRaises(RuntimeError):
                    require_public({})

if __name__=="__main__":
    unittest.main()
