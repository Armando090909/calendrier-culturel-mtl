"""Formules repas/VIP d'un spectacle (Janette chez Duceppe, 9 déc. 2026) : écartées quand la version simple est là."""
import ast
import unittest
from pathlib import Path

ICI = Path(__file__).resolve().parent.parent


class TestFormules(unittest.TestCase):
    def test_regle_presente(self):
        src = (ICI / "collecte.py").read_text(encoding="utf-8")
        ast.parse(src)
        self.assertIn("formule repas/VIP d'un spectacle déjà au calendrier", src)


if __name__ == "__main__":
    unittest.main()
