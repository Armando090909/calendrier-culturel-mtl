"""Expositions : les spectacles à l'affiche retournent dans leur discipline (26 déc. 2026)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class TestExposScene(unittest.TestCase):
    def test_reclasser(self):
        import collecte
        ex = [{"titre": "Louis-José Houde – Et jusqu'à la fin la beauté", "lieu": "Place des Arts", "discipline": "expo",
               "resume": "Spectacle d'humour stand-up de Louis-José Houde."},
              {"titre": "PICHICHI", "lieu": "Théâtre Aux Écuries", "discipline": "expo", "resume": "Une femme séparée de son bébé."},
              {"titre": "Lumino", "lieu": "Place des Arts", "discipline": "expo", "resume": "Installation lumineuse extérieure."},
              {"titre": "Le théâtre imaginaire de Ouled Saïd - Sfiya", "lieu": "Benny Fab", "discipline": "expo"},
              {"titre": "Alycia Dufour – Les Estropiades", "lieu": "DARE-DARE", "discipline": "expo",
               "resume": "Fragments poétiques, entre colère, humour et joie."},
              {"titre": "Café Campus et Petit Campus - spectacles", "lieu": "Café Campus", "discipline": "expo"}]
        g = collecte.reclasser_expos(ex)
        self.assertEqual([x["discipline"] for x in g], ["humour", "theatre", "expo", "expo", "expo"])
        self.assertNotIn("Café Campus et Petit Campus - spectacles", [x["titre"] for x in g])


if __name__ == "__main__":
    unittest.main()
