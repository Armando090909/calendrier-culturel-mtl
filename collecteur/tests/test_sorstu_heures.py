"""Triangulation du 13 déc. 2026 : heures improbables de sorstu, salles hors de l'île, marchés aux puces."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class TestTriangulation13(unittest.TestCase):
    def test_sorstu(self):
        from collecte import sans_heures_sorstu
        ev = [{"titre": "Charles Brunet", "lieu": "Salle X", "date": "2026-12-19", "heure": "20:00", "source": "salles"},
              {"titre": "Charles Brunet", "lieu": "Salle X", "date": "2026-12-19", "heure": "10:00", "source": "sorstu"},
              {"titre": "Charles Brunet", "lieu": "Salle X", "date": "2026-12-19", "heure": "20:00", "source": "sorstu"},
              {"titre": "Trio Java", "lieu": "Bar Y", "date": "2026-12-13", "heure": "21:00", "source": "sorstu"}]
        out = sans_heures_sorstu(ev)
        self.assertEqual([(e["heure"], e["source"]) for e in out], [("20:00", "salles"), ("20:00", "sorstu"), ("21:00", "sorstu")])

    def test_hors_ile(self):
        from collecte import SALLES_HORS_ILE
        from connecteurs import plat
        self.assertTrue(SALLES_HORS_ILE.search(plat("Fonderie 1901")))
        self.assertTrue(SALLES_HORS_ILE.search(plat("Salle Albert-Rousseau")))
        self.assertFalse(SALLES_HORS_ILE.search(plat("Pub West Shefford")))  # 1562, av. du Mont-Royal Est (mtl.org)
        self.assertFalse(SALLES_HORS_ILE.search(plat("La Chapelle Scènes contemporaines")))

    def test_marches(self):
        from normalisation import est_non_culturel
        self.assertTrue(est_non_culturel("Pop Winter Flea Market", ""))
        self.assertTrue(est_non_culturel("Holiday Market at the Plaza", ""))


if __name__ == "__main__":
    unittest.main()
