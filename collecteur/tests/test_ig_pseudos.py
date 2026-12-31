import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "outils"))


class TestPseudos(unittest.TestCase):
    def test_pseudo(self):
        try:
            from ig_lecture import pseudo
        except ImportError as e:
            self.skipTest(f"ig_lecture non importable : {e}")
        self.assertEqual(pseudo("lastgenerationcanada"), "lastgenerationcanada")
        self.assertEqual(pseudo("cdhal.ddhh"), "cdhal.ddhh")
        self.assertEqual(pseudo("@Lad_Mtl"), "Lad_Mtl")
        self.assertIsNone(pseudo("Barfly"))
        self.assertIsNone(pseudo("Bar Datcha"))
        self.assertIsNone(pseudo("Beaconsfield – calendrier"))


    def test_annee_seule(self):
        try:
            from ig_lecture import annee_seule
        except ImportError as e:
            self.skipTest(f"ig_lecture non importable : {e}")
        ev = {"date": "2027-01-09", "publie_le": "2026-12-29", "deduction": "devine"}
        self.assertEqual(annee_seule(ev, "Rejoignez-nous au Square Phillips le 9 janvier à 14h"), "annee")
        self.assertEqual(annee_seule(ev, "Bientôt, restez à l'affût"), "devine")
        loin = {"date": "2027-09-09", "publie_le": "2026-12-29", "deduction": "devine"}
        self.assertEqual(annee_seule(loin, "le 9 septembre"), "devine")
        self.assertEqual(annee_seule({"deduction": "aucune"}, "le 9 janvier"), "aucune")


if __name__ == "__main__":
    unittest.main()
