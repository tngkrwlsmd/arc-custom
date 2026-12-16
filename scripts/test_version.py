import unittest
from build import next_version_code, download, resolve_slf4j, MAVEN_CENTRAL_ENDPOINTS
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


class MavenDependencyTest(unittest.TestCase):
    version="2.0.6"
    name="slf4j-api-2.0.6.jar"
    data=b"approved dependency fixture"
    digest=sha256(data).hexdigest()

    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.dest=self.root/self.name
        self.gradle=self.root/"gradle"
        for p in (patch.dict("build.SLF4J_SHA256",{self.version:self.digest},clear=True),
                  patch.dict("build.os.environ",{"GRADLE_USER_HOME":str(self.gradle)}),
                  patch("build.Path.home",return_value=self.root)):
            p.start()
            self.addCleanup(p.stop)

    def cache_path(self):
        return self.gradle/"caches/arc-verified-dependencies"/self.digest/self.name

    def test_verified_gradle_cache_avoids_network(self):
        cached=self.gradle/"caches/modules-2/files-2.1/org.slf4j/slf4j-api"/self.version/"sha1"/self.name
        cached.parent.mkdir(parents=True)
        cached.write_bytes(self.data)
        with patch("build.download") as download_call:
            self.assertEqual(resolve_slf4j(self.version,self.dest),self.dest)
            download_call.assert_not_called()
        self.assertEqual(self.dest.read_bytes(),self.data)
        self.assertEqual(self.cache_path().read_bytes(),self.data)

    def test_corrupt_cache_falls_back_to_pinned_mirror(self):
        cached=self.cache_path()
        cached.parent.mkdir(parents=True)
        cached.write_bytes(b"corrupt")
        with patch("urllib.request.urlopen",return_value=BytesIO(self.data)) as request:
            resolve_slf4j(self.version,self.dest)
            self.assertEqual(request.call_count,1)
            self.assertTrue(request.call_args.args[0].startswith(MAVEN_CENTRAL_ENDPOINTS[0]))
        self.assertEqual(cached.read_bytes(),self.data)
        self.assertFalse(self.dest.with_name(self.name+".part").exists())

    def test_404_then_rate_limit_then_success(self):
        from urllib.error import HTTPError
        not_found=HTTPError("https://example.invalid",404,"Not Found",{},None)
        limited=HTTPError("https://example.invalid",429,"Too Many Requests",{},None)
        with patch("urllib.request.urlopen",side_effect=[not_found,*[limited]*4,BytesIO(self.data)]) as request, patch("build.time.sleep"):
            resolve_slf4j(self.version,self.dest)
            self.assertEqual(request.call_count,6)
            for endpoint, index in zip(MAVEN_CENTRAL_ENDPOINTS,(0,1,5)):
                self.assertTrue(request.call_args_list[index].args[0].startswith(endpoint))
        self.assertEqual(self.dest.read_bytes(),self.data)
        self.dest.unlink()
        with patch("build.download") as download_call:
            resolve_slf4j(self.version,self.dest)
            download_call.assert_not_called()

    def test_wrong_mirror_bytes_fail_closed(self):
        with patch("urllib.request.urlopen",return_value=BytesIO(b"wrong")) as request:
            with self.assertRaisesRegex(ValueError,"checksum mismatch"):
                resolve_slf4j(self.version,self.dest)
            self.assertEqual(request.call_count,1)
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.cache_path().exists())
        self.assertFalse(self.dest.with_name(self.name+".part").exists())

    def test_all_endpoints_unavailable_leave_no_partial_file(self):
        from urllib.error import URLError
        with patch("urllib.request.urlopen",side_effect=URLError("offline")) as request, patch("build.time.sleep"):
            with self.assertRaisesRegex(RuntimeError,"Maven dependency unavailable"):
                resolve_slf4j(self.version,self.dest)
            self.assertEqual(request.call_count,4*len(MAVEN_CENTRAL_ENDPOINTS))
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.dest.with_name(self.name+".part").exists())
        self.assertFalse(self.cache_path().exists())

    def test_unreviewed_version_is_rejected_without_network(self):
        with patch("build.download") as download_call:
            with self.assertRaisesRegex(ValueError,"Unreviewed SLF4J version"):
                resolve_slf4j("9.9.9",self.root/"slf4j-api-9.9.9.jar")
            download_call.assert_not_called()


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
