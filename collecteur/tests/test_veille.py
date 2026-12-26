"""Sources muettes mises en veille, revues chaque mois, éliminées après un an (25 déc. 2026)."""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class TestVeille(unittest.TestCase):
    def test_veille(self):
        import autoentretien as a
        with tempfile.TemporaryDirectory() as d, mock.patch.object(a, "F_VEILLE", Path(d) / "v.json"):
            f = Path(d) / "v.json"
            auto = {"X (découverte)": {"url": "u", "ajoute": "2026-10-01", "dernier_ok": "2026-11-01"},
                    "Y (découverte)": {"url": "w", "ajoute": "2026-12-01", "dernier_ok": "2026-12-20"}}
            j = a.veille(auto, {}, date(2026, 12, 25))
            self.assertNotIn("X (découverte)", auto)
            self.assertIn("Y (découverte)", auto)
            self.assertTrue(any("mise en veille" in l for l in j))
            self.assertEqual(json.loads(f.read_text())["sources"]["X (découverte)"]["depuis"], "2026-11-01")
            a.veille(auto, {}, date(2027, 1, 23))  # un mois plus tard : relue à l'essai
            self.assertEqual(auto["X (découverte)"]["essai_veille"], "2027-01-23")
            a.veille(auto, {"X (découverte)": {"evenements": 4}}, date(2027, 1, 26))  # elle revient
            self.assertNotIn("essai_veille", auto["X (découverte)"])
            self.assertNotIn("X (découverte)", json.loads(f.read_text())["sources"])

    def test_elimination(self):
        import autoentretien as a
        with tempfile.TemporaryDirectory() as d, mock.patch.object(a, "F_VEILLE", Path(d) / "v.json"):
            f = Path(d) / "v.json"
            f.write_text(json.dumps({"sources": {"Z": {"cfg": {"url": "z"}, "depuis": "2025-12-01", "verifie": "2026-12-20"}}}))
            j = a.veille({}, {}, date(2026, 12, 25))
            v = json.loads(f.read_text())
            self.assertEqual(v["sources"], {})
            self.assertEqual(v["elimines"][0]["nom"], "Z")
            self.assertTrue(any("éliminée" in l for l in j))


if __name__ == "__main__":
    unittest.main()
