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


if __name__ == "__main__":
    unittest.main()
