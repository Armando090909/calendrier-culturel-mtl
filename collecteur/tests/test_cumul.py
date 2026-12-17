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

    def test_series_et_abandon(self):
        import collecte
        anc = [{"titre": "Glenn Gould", "debut": "2027-01-22", "fin": "2027-05-15"},
               {"titre": "Vieux", "debut": "2026-11-01", "fin": "2027-02-01", "absent_depuis": "2026-11-20"}]
        tout, n = collecte.cumuler([{"titre": "Hedda Gabler", "debut": "2027-01-20"}], anc, "2026-12-17", cle_date="debut")
        self.assertEqual(n, 1)
        self.assertEqual(tout[-1]["titre"], "Glenn Gould")
        self.assertEqual(tout[-1]["absent_depuis"], "2026-12-17")
        _, n = collecte.cumuler([{"titre": "CELEBRATION", "date": "2026-12-19"}],
                                [{"titre": "CELEBRATION - Le meilleur party dansant", "date": "2026-12-19"}], "2026-12-17")
        self.assertEqual(n, 0)  # titre reformulé : pas de doublon


if __name__ == "__main__":
    unittest.main()
