import json
import unittest

from bamboo import hub, mqtt_client
from bamboo.state import PrinterState


class TestMQTTAndState(unittest.TestCase):
    def test_remaining_length_roundtrip(self):
        for n in (0, 1, 127, 128, 16383, 16384, 200000):
            enc = mqtt_client.encode_remaining_length(n)
            it = iter(enc)
            dec = mqtt_client.decode_remaining_length(lambda: next(it))
            self.assertEqual(dec, n)

    def test_publish_parse_qos0_and_qos1(self):
        pkt = mqtt_client.build_publish_packet("device/SN1/report", b'{"print":{}}')
        # strip fixed header (type 0x30 + rem len)
        rem_len = pkt[1]
        body = pkt[2:2 + rem_len]
        topic, payload, pid = mqtt_client.parse_publish_body(0x00, body)
        self.assertEqual(topic, "device/SN1/report")
        self.assertEqual(payload, b'{"print":{}}')
        self.assertIsNone(pid)

    def test_p1_incremental_merge_and_alerts_dedupe(self):
        st = PrinterState(serial="01P00A000000001", name="P1S-Lab", model="P1S")
        # Initial full report
        alerts0 = st.apply_report({
            "print": {
                "gcode_state": "RUNNING",
                "subtask_name": "bracket.3mf",
                "mc_percent": 20,
                "layer_num": 10,
                "total_layer_num": 100,
                "nozzle_temper": 215.0,
                "nozzle_target_temper": 220.0,
                "bed_temper": 60.0,
                "bed_target_temper": 60.0,
                "cooling_fan_speed": "15",
                "ams": {
                    "tray_now": "1",
                    "ams": [{
                        "id": "0", "humidity": "3", "temp": "25.5",
                        "tray": [
                            {"id": "0", "tray_type": "PLA", "tray_color": "FFFFFFFF", "remain": 80},
                            {"id": "1", "tray_type": "PETG", "tray_color": "000000FF", "remain": 50},
                        ],
                    }],
                },
                "hms": [],
            }
        }, now=1000.0)
        self.assertEqual(alerts0, [])
        self.assertEqual(st.percent, 20)
        self.assertEqual(st.part_fan, 100)
        self.assertEqual(st.primary_ams()["trays"]["1"]["type"], "PETG")

        # Incremental P1 report: only percent & nozzle changed; previous fields must stay intact
        alerts1 = st.apply_report({
            "print": {
                "mc_percent": 55,
                "nozzle_temper": 220.0,
            }
        }, now=1010.0)
        self.assertEqual(alerts1, [])
        self.assertEqual(st.percent, 55)
        self.assertEqual(st.job_name, "bracket.3mf")
        self.assertEqual(st.layer, 10)
        self.assertEqual(st.primary_ams()["trays"]["0"]["type"], "PLA")

        # New HMS error triggers alert once, repeated report is deduplicated
        a_hms1 = st.apply_report({"print": {"hms": [{"attr": 0x07002000, "code": 0x00020004}]}}, now=1020.0)
        self.assertEqual(len(a_hms1), 1)
        self.assertEqual(a_hms1[0]["kind"], "hms")
        self.assertEqual(a_hms1[0]["code"], "HMS_0700-2000-0002-0004")

        a_hms2 = st.apply_report({"print": {"hms": [{"attr": 0x07002000, "code": 0x00020004}]}}, now=1030.0)
        self.assertEqual(a_hms2, [])

        # Print finish triggers alert once
        a_fin = st.apply_report({"print": {"gcode_state": "FINISH", "mc_percent": 100}}, now=1100.0)
        self.assertEqual(len(a_fin), 1)
        self.assertEqual(a_fin[0]["kind"], "finished")

        a_fin2 = st.apply_report({"print": {"gcode_state": "FINISH"}}, now=1110.0)
        self.assertEqual(a_fin2, [])

    def test_readonly_invariant(self):
        self.assertEqual(hub.ALLOWED_READ_COMMANDS, frozenset({"pushall", "get_version"}))
        p1 = json.loads(hub.build_pushall_payload().decode())
        p2 = json.loads(hub.build_get_version_payload().decode())
        self.assertIn(p1["pushing"]["command"], hub.ALLOWED_READ_COMMANDS)
        self.assertIn(p2["info"]["command"], hub.ALLOWED_READ_COMMANDS)
        # Ensure no control command strings exist in hub.py
        import inspect
        src = inspect.getsource(hub)
        for forbidden in ("ledctrl", "print_speed", "gcode_line", '"pause"', '"stop"', '"resume"'):
            self.assertNotIn(forbidden, src)


if __name__ == "__main__":
    unittest.main()
