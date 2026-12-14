import unittest
from build import next_version_code, download
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from io import BytesIO
from hashlib import sha256

class VerifiedAssetTest(unittest.TestCase):
    def test_pinned_digest_is_required_for_changed_asset(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'fixture.apk'
            digest = sha256(b"approved").hexdigest()
            with patch("urllib.request.urlopen", return_value=BytesIO(b"changed")):
                with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                    download("https://example.invalid/app.apk", path, digest)
            with patch("urllib.request.urlopen", return_value=BytesIO(b"approved")):
                download("https://example.invalid/app.apk", path, digest)
            self.assertEqual(path.read_bytes(), b"approved")

class VersionCodeTest(unittest.TestCase):
    def test_existing_local_upgrade(self):
        self.assertEqual(next_version_code(20012670,20012685),20012689)
    def test_previous_release_monotonic(self):
        self.assertEqual(next_version_code(20012670,20012689),20012690)
    def test_upstream_monotonic(self):
        self.assertEqual(next_version_code(20012700,20012681),20012702)
    def test_overflow(self):
        with self.assertRaises(ValueError):
            next_version_code(2100000000,20012681)

if __name__=="__main__":
    unittest.main()
