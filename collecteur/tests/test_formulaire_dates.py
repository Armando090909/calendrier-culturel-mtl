"""Dates du formulaire écrites en lettres (11 déc. 2026 : des propositions approuvées n'apparaissaient pas)."""
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class TestDatesFormulaire(unittest.TestCase):
    def test_formats(self):
        from connecteurs import _date_formulaire as f
        a = date(2026, 12, 11)
        self.assertEqual(f("2026-12-18", a), date(2026, 12, 18))
        self.assertEqual(f("18/12/2026", a), date(2026, 12, 18))
        self.assertEqual(f("18 décembre 2026", a), date(2026, 12, 18))
        self.assertEqual(f("Vendredi 18 déc.", a), date(2026, 12, 18))
        self.assertEqual(f("1er février", a), date(2027, 2, 1))
        self.assertEqual(f("January 15, 2027", a), date(2027, 1, 15))
        self.assertIsNone(f("bientôt", a))


if __name__ == "__main__":
    unittest.main()
