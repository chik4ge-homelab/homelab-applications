import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

path = Path(__file__).resolve().parents[1] / "minecraft-phase0-preflight.py"
spec = importlib.util.spec_from_file_location("phase0_preflight", path)
preflight = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preflight)


class PreflightTests(unittest.TestCase):
    def test_srv_uses_structured_weight(self):
        entry = {"records": [{"type": "SRV", "content": "0 25567 Example.org",
                              "data": {"priority": 0, "weight": 5, "port": 25567,
                                       "target": "Example.org."}}]}
        self.assertEqual(preflight.expected_records(entry), {("SRV", "0 5 25567 example.org")})

    @patch.object(preflight, "command")
    def test_dns_ignores_followed_cname(self, command):
        def query(*args):
            if "+short" in args:
                return "ns.example.org.\n"
            return (";; status: NOERROR,\n;; flags: qr aa;\n"
                    "mc.example.org. 60 IN CNAME target.example.org.\n"
                    "target.example.org. 60 IN A 192.0.2.1\n")
        command.side_effect = query
        self.assertEqual(preflight.dns_records({"zone": "example.org", "name": "mc.example.org"}),
                         {("CNAME", "target.example.org")})

    @patch.object(preflight, "command")
    def test_dns_rejects_non_authoritative_response(self, command):
        command.side_effect = ["ns.example.org.\n", ";; status: NOERROR,\n;; flags: qr;\n"]
        with self.assertRaisesRegex(ValueError, "Non-authoritative"):
            preflight.dns_records({"zone": "example.org", "name": "mc.example.org"})


if __name__ == "__main__":
    unittest.main()
