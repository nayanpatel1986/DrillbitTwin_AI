import json
from pathlib import Path
import unittest

from services.enertwin_dgb import DIESEL_QUERY, DGB_UID, VALVES, dgb_query, valve_query


class GasSkidQueryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        catalog = json.loads((Path(__file__).parent / "services/enertwin_catalog.json").read_text(encoding="utf-8"))
        cls.panels = {p["id"]: p for d in catalog["dashboards"] if d["uid"] == DGB_UID for p in d["panels"]}

    def target(self, panel, ref):
        return next(t["query"] for t in self.panels[panel]["targets"] if t["refId"] == ref)

    def test_all_valves_require_paired_feedback(self):
        for panel, ref in ((7, "C"), (8, "B")):
            query = dgb_query(panel, ref, self.target(panel, ref))
            self.assertEqual(query.count("then -1"), 4)
            self.assertEqual(query.count('range(start: -1m)'), 4)
            for label in VALVES[panel]:
                self.assertIn(f'_field: "{label}"', query)
        outlet_query = dgb_query(7, "C", self.target(7, "C"))
        self.assertIn('else if r["Skid outlet shut off valve ESD-102 open feedback-Boolean"] and not r["Skid outlet shut off valve ESD-102 close feedback-Boolean"] then 1', outlet_query)

    def test_invalid_feedback_mapping_fails_closed(self):
        with self.assertRaises(ValueError):
            valve_query("", ["Valve"])

    def test_diesel_uses_deltas_and_requires_all_packs(self):
        query = dgb_query(6, "C", self.target(6, "C"))
        self.assertEqual(query, DIESEL_QUERY)
        for pack in range(1, 5):
            self.assertIn(f'"GS{pack} Fuel Consumption-Lt"', query)
        self.assertIn("nonNegative: true", query)
        self.assertIn("r.count == 4", query)
        self.assertIn("r.spacing == int(v: v.windowPeriod)", query)

    def test_unverified_efficiency_is_not_executed(self):
        self.assertEqual(dgb_query(9, "A", self.target(9, "A")), "")
        self.assertEqual(dgb_query(2, "E", self.target(2, "E")), self.target(2, "E"))
