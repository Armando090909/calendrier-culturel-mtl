"""« Gratuit » gardé seulement si la fiche le dit, hors sources sûres (26 déc. 2026)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class TestGratuit(unittest.TestCase):
    def test_gratuit(self):
        import collecte
        ev = [{"titre": "Hommage à Vienne", "prix": "Gratuit", "source": "salles", "resume": "Concert du Nouvel An."},
              {"titre": "Jam", "prix": "Gratuit", "source": "salles", "resume": "Jam ouvert, entrée gratuite."},
              {"titre": "Conte", "prix": "Gratuit", "source": "ville"},
              {"titre": "Show", "prix": "25 $", "source": "salles"}]
        self.assertEqual(collecte.gratuit_douteux(ev), 1)
        self.assertNotIn("prix", ev[0])
        self.assertEqual([e.get("prix") for e in ev[1:]], ["Gratuit", "Gratuit", "25 $"])


if __name__ == "__main__":
    unittest.main()
