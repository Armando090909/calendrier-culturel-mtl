"""Fermetures vérifiées : « Fermé (dates) » sur les expositions et sorties (25 déc. 2026)."""
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class TestFermetures(unittest.TestCase):
    def test_fermetures(self):
        import collecte
        ev = [{"date": "2026-12-26", "lieu": "Centre des sciences de Montréal", "titre": "x"},
              {"date": "2026-12-26", "lieu": "Musée des beaux-arts de Montréal", "titre": "y"}]
        ex = [{"debut": "2026-10-01", "fin": "2027-02-14", "lieu": "Musée des beaux-arts de Montréal", "titre": "z"},
              {"debut": "2027-01-02", "fin": "2027-03-01", "lieu": "Pointe-à-Callière", "titre": "w"},
              {"debut": "2026-12-01", "fin": "2027-01-10", "lieu": "Biodôme | Espace pour la vie", "titre": "v"}]
        collecte.marquer_fermetures(ev, ex, date(2026, 12, 25))
        self.assertTrue(ev[0]["ferme"]["txt"].startswith("Fermé depuis le 22 nov."))
        self.assertNotIn("ferme", ev[1])
        self.assertEqual(ex[0]["ferme"]["txt"], "Fermé le 25 déc. et le 1er janv. (jours fériés)")
        self.assertEqual(ex[0]["ferme"]["en"], "Closed Dec. 25 and Jan. 1")
        self.assertNotIn("ferme", ex[1])
        self.assertEqual(ex[2]["ferme"]["dates"], ["2026-12-25"])


if __name__ == "__main__":
    unittest.main()
