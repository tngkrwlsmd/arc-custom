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

    def test_retry_429_and_503_with_retry_after(self):
        from urllib.error import HTTPError
        from email.message import Message
        headers=Message()
        headers["Retry-After"]="25"
        blocked=HTTPError("https://example.invalid",429,"Too Many Requests",headers,None)
        unavailable=HTTPError("https://example.invalid",503,"Unavailable",None,None)
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"asset.jar"
            with patch("urllib.request.urlopen",side_effect=[blocked,unavailable,BytesIO(b"verified")]) as call, patch("build.time.sleep") as sleep:
                download("https://example.invalid/asset.jar",path,sha256(b"verified").hexdigest())
                self.assertEqual(call.call_count,3)
                self.assertEqual([c.args[0] for c in sleep.call_args_list],[25,20])
            self.assertEqual(path.read_bytes(),b"verified")
            self.assertFalse(path.with_name(path.name+".part").exists())

    def test_permanent_http_failure_is_not_retried(self):
        from urllib.error import HTTPError
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"asset.jar"
            error=HTTPError("https://example.invalid",404,"Not Found",None,None)
            with patch("urllib.request.urlopen",side_effect=error) as call, patch("build.time.sleep") as sleep:
                with self.assertRaises(HTTPError):
                    download("https://example.invalid/asset.jar",path)
                self.assertEqual(call.call_count,1)
                sleep.assert_not_called()
            self.assertFalse(path.exists())
            self.assertFalse(path.with_name(path.name+".part").exists())

    def test_retries_are_bounded_and_preserve_existing_file(self):
        from urllib.error import URLError
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"asset.jar"
            path.write_bytes(b"existing")
            with patch("urllib.request.urlopen",side_effect=URLError("offline")) as call, patch("build.time.sleep") as sleep:
                with self.assertRaises(URLError):
                    download("https://example.invalid/asset.jar",path)
                self.assertEqual(call.call_count,4)
                self.assertEqual([c.args[0] for c in sleep.call_args_list],[10,20,40])
            self.assertEqual(path.read_bytes(),b"existing")
            self.assertFalse(path.with_name(path.name+".part").exists())

    def test_checksum_failure_does_not_replace_or_retry(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"asset.jar"
            path.write_bytes(b"existing")
            with patch("urllib.request.urlopen",return_value=BytesIO(b"changed")) as call, patch("build.time.sleep") as sleep:
                with self.assertRaisesRegex(ValueError,"checksum mismatch"):
                    download("https://example.invalid/asset.jar",path,sha256(b"approved").hexdigest())
                self.assertEqual(call.call_count,1)
                sleep.assert_not_called()
            self.assertEqual(path.read_bytes(),b"existing")
            self.assertFalse(path.with_name(path.name+".part").exists())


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
