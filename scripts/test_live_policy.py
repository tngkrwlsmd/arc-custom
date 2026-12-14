import unittest
import xml.etree.ElementTree as ET
from live_policy import classify, verify_live, RATE_LIMIT

def suites(message=None, log="", ngrok_failure=False, cf_skip=False):
    cf=ET.Element("testsuite")
    c=ET.SubElement(cf,"testcase",classname="app.CloudflareTunnelIntegrationTest")
    if message:
        ET.SubElement(c,"failure",message=message)
    if cf_skip:
        ET.SubElement(c,"skipped")
    ET.SubElement(cf,"system-out").text=log
    ng=ET.Element("testsuite")
    n=ET.SubElement(ng,"testcase",classname="app.NgrokTunnelIntegrationTest")
    ET.SubElement(n,"failure" if ngrok_failure else "skipped")
    return [cf,ng]

class LivePolicyTest(unittest.TestCase):
    msg="org.opentest4j.AssertionFailedError: Tunnel startup failed: Error(message=Cloudflare HTTP 429: rate limited)"
    log="cloudflared: quick tunnel provisioning failed with status 429: [10000] Tunnelstore request failed"
    def test_pass(self):
        result=classify(suites(),0)
        self.assertEqual(verify_live(result)["status"],"passed")
        self.assertEqual(result["passed"],1)
    def test_external_limit_not_success(self):
        result=classify(suites(self.msg,self.log),1)
        self.assertEqual(result["status"],"external_unavailable")
        self.assertEqual(result["failures"],1)
        self.assertEqual(result["passed"],0)
        self.assertEqual(verify_live(result)["reason"],RATE_LIMIT)
    def test_unknown_failure_blocked(self):
        for msg,log,ng,exit_code in [
            ("unrelated assertion",self.log,False,1),
            (self.msg,"cloudflared: HTTP 429 from origin",False,1),
            (self.msg,self.log,True,1),
            (self.msg,self.log,False,2),
            (self.msg,self.log,False,0),
            (self.msg,self.log.replace("429","4290"),False,1),
        ]:
            with self.subTest(msg=msg,log=log,ng=ng,code=exit_code):
                with self.assertRaises(ValueError):
                    classify(suites(msg,log,ng),exit_code)
    def test_incomplete_report_blocked(self):
        with self.assertRaises(ValueError):
            classify(suites()[:1],0)
        with self.assertRaises(ValueError):
            classify(suites(cf_skip=True),0)
    def test_invalid_receipt_blocked(self):
        r=classify(suites(self.msg,self.log),1)
        for changes in [dict(reason="unknown"),dict(failures=0),dict(tests=1),dict(passed=1),dict(status="passed")]:
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    verify_live(dict(r,**changes))

if __name__ == "__main__":
    unittest.main()
