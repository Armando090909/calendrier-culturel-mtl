"""Connecteur Wix Events (Film Club du Montreal Art Center, 7 déc. 2026)."""
import sys
import unittest
from datetime import date
from pathlib import Path

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI.parent))
import connecteurs as c  # noqa: E402


class R:
    def __init__(self, t):
        self.text = t


class TestWix(unittest.TestCase):
    def test_heure_locale_et_titre(self):
        html = (ICI / "donnees" / "wix_film_club.html").read_text(encoding="utf-8")
        avant, c.telecharger = c.telecharger, lambda u, a="": R(html)
        try:
            ev, _ = c.wix_evenements({"url": "https://www.montrealartcenter.com/film-club", "lieu": "Montreal Art Center",
                                      "discipline": "cinema", "retirer": r"^projection\s*:\s*"}, date(2026, 12, 1), date(2027, 1, 31))
        finally:
            c.telecharger = avant
        self.assertEqual([(e["date"], e["heure"], e["titre"]) for e in ev], [("2026-12-11", "19:00", "Dune: Part 2")])
        self.assertTrue(ev[0]["url"].endswith("/event-details/projection-dune-part-2"))


if __name__ == "__main__":
    unittest.main()
