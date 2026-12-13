"""Test the release gate and receipt matching without network access."""
import unittest
from unittest.mock import patch
from ci_policy import requires_live, tunnel_sections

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
    def test_only_production_tunnel_patch_sections_gate(self):
        text="diff --git a/app/src/main/foo/CloudflareTunnelProvider.kt b/app/src/main/foo/CloudflareTunnelProvider.kt\n+change\n"
        text+="diff --git a/app/src/test/CloudflareTunnelIntegrationTest.kt b/app/src/test/CloudflareTunnelIntegrationTest.kt\n+test\n"
        self.assertEqual(len(tunnel_sections(text)),1)

if __name__=="__main__":
    unittest.main()
