"""Sources lues mais vides : mises de côté (lues aux 2 semaines), revenues au 1er résultat, écartées après un an."""
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class TestDeCote(unittest.TestCase):
    def test_cycle(self):
        import collecte as c
        et = {}
        self.assertIsNone(c.suivre_de_cote(et, "S", 0, True, date(2027, 1, 1)))
        self.assertIsNone(c.suivre_de_cote(et, "S", 0, False, date(2027, 1, 5)))  # illisible : ne compte pas
        self.assertIsNone(c.suivre_de_cote(et, "S", 0, True, date(2027, 1, 8)))
        self.assertEqual(c.suivre_de_cote(et, "S", 0, True, date(2027, 1, 15)), "de_cote")
        self.assertEqual(et["S"]["rejet_le"], "2028-01-15")
        self.assertTrue(c.de_cote_pas_due(et["S"], date(2027, 1, 20)))
        self.assertFalse(c.de_cote_pas_due(et["S"], date(2027, 1, 29)))
        self.assertEqual(c.suivre_de_cote(et, "S", 4, True, date(2027, 1, 29)), "revenue")
        self.assertNotIn("S", et)

    def test_lot_decembre_et_rejet(self):
        import collecte as c
        et = {"S": {"premier_vide": "2026-11-20", "vides": 2}}
        self.assertEqual(c.suivre_de_cote(et, "S", 0, True, date(2026, 12, 11)), "de_cote")
        self.assertEqual(et["S"]["rejet_le"], "2027-10-01")
        self.assertIsNone(c.suivre_de_cote(et, "S", 0, True, date(2027, 9, 30)))
        self.assertEqual(c.suivre_de_cote(et, "S", 0, True, date(2027, 10, 1)), "ecartee")


if __name__ == "__main__":
    unittest.main()
