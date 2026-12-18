"""Mémoire des résumés : une lecture sans résumé ne fait plus perdre celui qu'on avait (18 déc. 2026)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class TestMemoireResumes(unittest.TestCase):
    def test_cycle(self):
        import collecte as c
        memo = {}
        avant = [{"titre": "Full Gisèle", "date": "2026-12-20", "lieu": "Cabaret Mado",
                  "resume": "Cabaret humoristique mené par une drag queen."}]
        c.memoriser_resumes(avant, memo, "2026-12-14")
        apres = [{"titre": "Full Gisèle", "date": "2026-12-20", "lieu": "Cabaret Mado", "resume": None}]
        self.assertEqual(c.completer_resumes_memoire(apres, memo), 1)
        self.assertIn("drag queen", apres[0]["resume"])
        c.memoriser_resumes([], memo, "2026-12-21")  # date passée : oubliée
        self.assertEqual(memo, {})


if __name__ == "__main__":
    unittest.main()
