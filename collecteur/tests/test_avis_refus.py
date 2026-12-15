"""Courriel de refus du formulaire : un message prêt à transférer, jamais d'adresse courriel (15 déc. 2026)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "outils"))


class TestAvisRefus(unittest.TestCase):
    def test_corps(self):
        import avis_propositions as a
        p = {"titre": "FestiRanch", "date": "2026-12-20", "lieu": "La Fermette Urbaine", "raison": "lieu à Brossard",
             "message": "Merci pour votre proposition ! Elle a lieu à Brossard, hors de l'île de Montréal."}
        c = a.corps(p)
        self.assertIn("Message à transférer", c)
        self.assertIn("Brossard, hors de l'île", c)
        self.assertNotIn("@", c)
        self.assertIn("lieu à Brossard", a.corps(dict(p, message="")))  # message par défaut avec la raison


if __name__ == "__main__":
    unittest.main()
