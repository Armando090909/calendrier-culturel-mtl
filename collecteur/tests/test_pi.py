"""Les pages des sources « par_le_pi » (ex. Cinémathèque québécoise) sont toujours sur la liste du Pi (11 déc. 2026 :
la liste était réécrite par chaque collecte et la Cinémathèque n'était plus lue — problème signalé plusieurs fois)."""
import sys
import unittest
from pathlib import Path

import yaml

ICI = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ICI))


class TestPi(unittest.TestCase):
    def test_toutes_les_pages_du_pi(self):
        import collecte
        sources = yaml.safe_load((ICI / "sources.yaml").read_text(encoding="utf-8"))["sources"]
        attendues = {s["url"] for s in sources if s.get("par_le_pi") and "{" not in s["url"]}
        self.assertTrue(attendues)
        self.assertEqual(collecte.pages_du_pi(sources), attendues)
        self.assertIn("https://www.cinematheque.qc.ca/fr/programmation/", attendues)

    def test_liste_ajoutee_a_chaque_collecte(self):
        src = (ICI / "collecte.py").read_text(encoding="utf-8")
        self.assertIn("connecteurs.BLOQUEES.update(pages_du_pi(sources))", src)


if __name__ == "__main__":
    unittest.main()
