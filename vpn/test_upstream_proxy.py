import copy
import unittest
from generate_config import apply_upstream_proxy, InvalidConfig

class ProxyTests(unittest.TestCase):
    def setUp(self):
        self.payload={"inbounds":[{"type":"mixed","listen":"127.0.0.1","listen_port":10808}],
                      "outbounds":[{"type":"vless","tag":"vless","server":"vpn.example.invalid",
                                    "server_port":443,"domain_resolver":"system",
                                    "tls":{"enabled":True,"server_name":"vpn.example.invalid","reality":{"enabled":True}}}],
                      "route":{"final":"vless"}}

    def test_optional(self):
        self.assertEqual(apply_upstream_proxy(self.payload,""),self.payload)

    def test_detour_does_not_change_base_or_tls(self):
        before=copy.deepcopy(self.payload)
        result=apply_upstream_proxy(self.payload,"http://proxy.example.invalid:3128")
        self.assertEqual(self.payload,before)
        self.assertEqual(result["outbounds"][0]["tls"],before["outbounds"][0]["tls"])
        self.assertEqual(result["outbounds"][0]["server"],before["outbounds"][0]["server"])
        self.assertEqual(result["outbounds"][0]["detour"],"upstream-http")
        self.assertEqual(result["outbounds"][1]["server_port"],3128)
        self.assertEqual(result["route"],before["route"])
        self.assertEqual(result["inbounds"],before["inbounds"])

    def test_domain_bypass_uses_http_and_preserves_final(self):
        before=copy.deepcopy(self.payload)
        result=apply_upstream_proxy(self.payload,"http://proxy.example.invalid:3128",["ru","edu"])
        rule=result["route"]["rules"][0]
        self.assertEqual(rule["domain"],["edu","ru"])
        self.assertEqual(rule["domain_suffix"],[".edu",".ru"])
        self.assertEqual(rule["outbound"],"upstream-http")
        self.assertEqual(result["route"]["final"],"vless")
        self.assertEqual(self.payload,before)

    def test_reject_unsafe_proxy_values(self):
        for url in ("socks5://proxy:1080","http://u:p@proxy:80","http://proxy:80/path","http://proxy:80?a=1","http://proxy:70000","http://proxy:0","http://proxy:80#x","http://bad host"):
            with self.subTest(url=url), self.assertRaises((InvalidConfig,ValueError)):
                apply_upstream_proxy(self.payload,url)

if __name__=="__main__":
    unittest.main()
