"""La LIMM (ligue d'improvisation musicale) est de la musique, pas de l'humour (Alexandre, 6 déc. 2026)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import normalisation as n  # noqa: E402


class TestLimm(unittest.TestCase):
    def test_limm_musique(self):
        self.assertEqual(n.ajuster_discipline("humour", "LIMM 26-27 : match 3"), "musique")
        self.assertEqual(n.classer("Ligue d'improvisation musicale de Montréal"), "musique")

    def test_impro_theatrale_reste_humour(self):
        self.assertEqual(n.ajuster_discipline("humour", "Impro CIA - Coalition des improvisateurs anonymes"), "humour")

    def test_tohu_cirque(self):
        # 18 déc. 2026, Alexandre : Le Magicien d'Oz à la TOHU est du cirque
        self.assertEqual(n.ajuster_discipline("theatre", "Le Magicien d'Oz", "", "TOHU"), "cirque")
        self.assertEqual(n.ajuster_discipline("jeune", "Le Magicien d'Oz", "", "TOHU"), "cirque")
        self.assertEqual(n.ajuster_discipline("theatre", "Le Magicien d'Oz", "", "Théâtre Outremont"), "theatre")

    def test_fermeture(self):
        # 18 déc. 2026 : « Closed - Happy Holidays! » n'est pas une sortie
        self.assertTrue(n.est_non_culturel("Closed - Happy Holidays!"))
        self.assertTrue(n.est_non_culturel("Fermé pour les Fêtes"))
        self.assertFalse(n.est_non_culturel("Closer : concert de Noël"))
