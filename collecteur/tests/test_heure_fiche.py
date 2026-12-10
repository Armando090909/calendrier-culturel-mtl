"""Heure lue dans les données schema.org de la page d'un événement (10 déc. 2026)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import heure_fiche as h  # noqa: E402

PAGE = '<script type="application/ld+json">{"@type":"MusicEvent","name":"X","startDate":"2026-12-11T21:00:00-05:00"}</script>'


class TestHeureFiche(unittest.TestCase):
    def test_meme_jour(self):
        self.assertEqual(h.heure_dans_page(PAGE, "2026-12-11"), "21:00")

    def test_autre_jour_rien(self):
        self.assertIsNone(h.heure_dans_page(PAGE, "2026-12-12"))

    def test_minuit_pas_une_heure(self):
        self.assertIsNone(h.heure_dans_page(PAGE.replace("T21:00:00", "T00:00:00"), "2026-12-11"))


if __name__ == "__main__":
    unittest.main()
