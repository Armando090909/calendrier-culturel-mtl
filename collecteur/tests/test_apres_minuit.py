"""Sorties après minuit rangées à la soirée de la veille (26 déc. 2026, règle d'Alexandre)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class TestApresMinuit(unittest.TestCase):
    def test_apres_minuit(self):
        import collecte
        ev = [{"date": "2027-01-01", "heure": "01:00", "titre": "NYE"}, {"date": "2026-12-31", "heure": "22:00", "titre": "a"},
              {"date": "2026-12-31", "heure": "06:00", "titre": "matin"}, {"date": "2026-12-31", "titre": "sans heure"}]
        self.assertEqual(collecte.apres_minuit(ev), 1)
        self.assertEqual([e["titre"] for e in ev], ["matin", "a", "sans heure", "NYE"])
        self.assertEqual(ev[-1]["date"], "2026-12-31")
        self.assertTrue(ev[-1]["nuit"])
        self.assertEqual(collecte.apres_minuit(ev), 0)  # jamais décalé deux fois


if __name__ == "__main__":
    unittest.main()
