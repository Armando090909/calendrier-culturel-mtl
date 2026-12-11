"""Cinémas : une séance à venir que l'IA ne relève pas à la lecture suivante reste au calendrier (11 déc. 2026)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class TestCumul(unittest.TestCase):
    def test_cumul(self):
        import collecte
        anciens = [{"titre": "Marie Madeleine", "date": "2026-12-17", "heure": "19:00"},
                   {"titre": "The Doll", "date": "2026-12-12", "heure": "15:00"},
                   {"titre": "Vieux film", "date": "2026-12-01", "heure": "15:00"}]
        nouveaux = [{"titre": "The Doll", "date": "2026-12-12", "heure": "17:30"}]
        tout, n = collecte.cumuler(nouveaux, anciens, "2026-12-11")
        self.assertEqual(n, 1)  # Marie Madeleine gardée ; The Doll : nouvelle heure ; passé écarté
        self.assertEqual({(x["titre"], x["heure"]) for x in tout}, {("The Doll", "17:30"), ("Marie Madeleine", "19:00")})


if __name__ == "__main__":
    unittest.main()
