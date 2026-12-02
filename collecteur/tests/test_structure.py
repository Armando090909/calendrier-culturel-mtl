"""Garde-fous de structure (1er déc. 2026) : du 6 au 30 novembre, une variable « ancien » réutilisée plus bas dans
main() a vidé l'étape des archives sans aucune erreur. Ces tests empêchent ce genre de bogue de revenir."""
import ast
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ICI = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ICI))

# Noms qui portent un état pour toute la collecte : affectés une seule fois dans main(), jamais réutilisés
PROTEGES = {"ancien", "aujourd", "fin", "lieux", "conf", "reglages", "rejets", "mac", "memo_v", "memo_ia", "memo_b",
            "memo_h", "corr", "notes", "n_arch", "st_liens", "festivals", "manuels", "noms_sources", "data"}


def affectations(fn: ast.FunctionDef) -> dict[str, list[int]]:
    """Lignes où chaque nom est affecté directement dans la fonction (sans les fonctions imbriquées)."""
    out: dict[str, list[int]] = {}

    def voir(n):
        for c in ast.iter_child_nodes(n):
            if isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                continue
            cibles = []
            if isinstance(c, ast.Assign):
                # « x = None » avant un try : une initialisation, pas une 2e affectation
                cibles = [] if isinstance(c.value, ast.Constant) and c.value.value is None else c.targets
            elif isinstance(c, (ast.AnnAssign, ast.AugAssign)):
                cibles = [c.target]
            elif isinstance(c, (ast.For, ast.AsyncFor, ast.With)):
                cibles = [c.target] if isinstance(c, (ast.For, ast.AsyncFor)) else [i.optional_vars for i in c.items if i.optional_vars]
            for t in cibles:
                for x in ast.walk(t):
                    if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store):
                        out.setdefault(x.id, []).append(c.lineno)
            voir(c)
    voir(fn)
    return out


class TestStructure(unittest.TestCase):
    def test_noms_proteges_affectes_une_seule_fois(self):
        arbre = ast.parse((ICI / "collecte.py").read_text(encoding="utf-8"))
        main = next(n for n in arbre.body if isinstance(n, ast.FunctionDef) and n.name == "main")
        aff = affectations(main)
        doubles = {n: aff[n] for n in PROTEGES if len(aff.get(n, [])) > 1}
        self.assertEqual(doubles, {}, "nom d'état réutilisé dans main() (risque de l'écraser sans erreur) : renommer")

    def test_archives_recoivent_la_publication_precedente(self):
        import collecte
        with tempfile.TemporaryDirectory() as t:
            sortie = Path(t) / "data.json"
            sortie.write_text(json.dumps({"events": [
                {"date": "2026-11-29", "heure": "20:00", "titre": "Concert passé", "lieu": "Salle X", "discipline": "musique",
                 "url": "https://x.ca/a", "source": "salles"},
                {"date": "2026-12-02", "heure": "20:00", "titre": "Concert à venir", "lieu": "Salle X", "discipline": "musique",
                 "url": "https://x.ca/b", "source": "salles"}]}), encoding="utf-8")
            n = collecte.archiver_publication_precedente(sortie, date(2026, 12, 1))
            self.assertEqual(n, 1)
            arch = json.loads((Path(t) / "archives" / "2026-11.json").read_text(encoding="utf-8"))
            self.assertEqual([e["titre"] for e in arch["events"]], ["Concert passé"])


if __name__ == "__main__":
    unittest.main()
