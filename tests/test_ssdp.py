import unittest
from bamboo import ssdp


class TestSSDP(unittest.TestCase):
    def test_parse_p2s_notify(self):
        pkt = (
            b"NOTIFY * HTTP/1.1\r\n"
            b"Location: 192.168.2.101\r\n"
            b"USN: 01P00X000000001\r\n"
            b"DevModel.bambu.com: N7\r\n"
            b"DevName.bambu.com: Studio-P2S\r\n"
            b"DevConnect.bambu.com: lan\r\n"
            b"\r\n"
        )
        res = ssdp.parse_ssdp_packet(pkt)
        self.assertIsNotNone(res)
        self.assertEqual(res["ip"], "192.168.2.101")
        self.assertEqual(res["serial"], "01P00X000000001")
        self.assertEqual(res["model"], "P2S")
        self.assertEqual(res["name"], "Studio-P2S")

    def test_ignore_non_bambu(self):
        self.assertIsNone(ssdp.parse_ssdp_packet(b"NOTIFY * HTTP/1.1\r\nLocation: 1.2.3.4\r\n"))

    def test_model_codes(self):
        self.assertEqual(ssdp.map_model_code("C12"), "P1S")
        self.assertEqual(ssdp.map_model_code("N1"), "A1 mini")
        self.assertEqual(ssdp.map_model_code("O1D"), "H2D")
        self.assertEqual(ssdp.map_model_code("Bambu Lab P2S"), "P2S")


if __name__ == "__main__":
    unittest.main()
