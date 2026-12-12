"""Réparation automatique d'adresse : jamais une autre ville, des spectacles scolaires ou des open mics (12 déc. 2026)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class TestCandidats(unittest.TestCase):
    def test_permis(self):
        from autoentretien import candidat_permis as ok
        self.assertFalse(ok("https://ma.to/venue/wiggleroommtl", "https://ma.to/events/philadelphia"))
        self.assertTrue(ok("https://ma.to/venue/wiggleroommtl", "https://ma.to/venue/wiggleroommtl/events"))
        self.assertFalse(ok("https://www.dansedanse.ca/fr/spectacles", "https://www.dansedanse.ca/fr/education/spectacles-scolaires"))
        self.assertFalse(ok("https://www.lebordel.ca/", "https://lebordel.ca/spectacles/open-mic/"))
        self.assertTrue(ok("https://www.theatrerialto.ca/", "https://www.theatrerialto.ca/calendrier"))
        self.assertTrue(ok("https://cinemapublic.ca/", "https://cinemapublic.ca/horaire/"))


if __name__ == "__main__":
    unittest.main()
