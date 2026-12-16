import unittest
import xml.etree.ElementTree as ET
from live_policy import classify, verify_live, RATE_LIMIT, DNS_UNPUBLISHED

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

    def dns_evidence(self):
        hosts=["alpha-beta-gamma.trycloudflare.com","delta-epsilon-zeta.trycloudflare.com"]
        lines=[]
        for attempt,host in enumerate(hosts,1):
            lines.extend([
                'cloudflared: {"message":"Your quick Tunnel has been created! Visit it at ..."}',
                'cloudflared: {"message":"Registered tunnel connection"}',
                *["Independent DNS/HTTPS check failed: curl exit 6"]*6,
                f"Quick Tunnel DNS unavailable on allocation {attempt}: Failed to fetch tunnel URL after 6 attempts: {host} (the DNS name of the tunnel never resolved)",
                f"Quick Tunnel DNS publication proof allocation={attempt} host={host} cloudflare=3 google=3 control=ok",
                f"Quick Tunnel allocation stopped={attempt}",
            ])
        message=f"app.CloudflareTunnelIntegrationTest$UnpublishedTunnelDns: Failed to fetch tunnel URL after 6 attempts: {hosts[1]} (the DNS name of the tunnel never resolved)"
        return message,"\n".join(lines)

    def test_proven_dns_publication_outage_not_a_pass(self):
        message,log=self.dns_evidence()
        report=suites(message)
        ET.SubElement(report[0],"system-err").text=log
        receipt=classify(report,1)
        self.assertEqual(receipt["reason"],DNS_UNPUBLISHED)
        self.assertEqual(receipt["status"],"external_unavailable")
        self.assertEqual(receipt["failures"],1)
        self.assertEqual(receipt["passed"],0)
        self.assertEqual(verify_live(receipt)["reason"],DNS_UNPUBLISHED)

    def test_incomplete_dns_proof_blocks_release(self):
        message,log=self.dns_evidence()
        for changed in [
            log.replace("cloudflare=3 google=3","cloudflare=2 google=3",1),
            log.replace("control=ok","control=failed",1),
            log.replace('cloudflared: {"message":"Registered tunnel connection"}',"",1),
            log.replace("Quick Tunnel allocation stopped=1","",1),
            log.replace("curl exit 6","curl exit 7",1),
            log.replace("alpha-beta-gamma","delta-epsilon-zeta"),
            log.replace("allocation=2","allocation=1"),
            log.split("Quick Tunnel allocation stopped=1")[0],
        ]:
            with self.subTest(log=changed[-100:]):
                with self.assertRaises(ValueError):
                    classify(suites(message,changed),1)
        with self.assertRaises(ValueError):
            classify(suites(message.replace("UnpublishedTunnelDns","AssertionError"),log),1)
        with self.assertRaises(ValueError):
            classify(suites(message.replace("delta-epsilon-zeta","another-host"),log),1)
        with self.assertRaises(ValueError):
            classify(suites(message,log,ngrok_failure=True),1)
        with self.assertRaises(ValueError):
            classify(suites(message,log),0)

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
