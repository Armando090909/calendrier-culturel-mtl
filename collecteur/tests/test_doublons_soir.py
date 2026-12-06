"""Doublons du même soir (5 déc. 2026) : Songkick ou Sorstu sous un autre titre, page anglaise et française."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from normalisation import doublons_du_jour  # noqa: E402


def ev(titre, lieu, source, url, heure="20:00", date="2026-12-10"):
    return {"titre": titre, "lieu": lieu, "source": source, "url": url, "heure": heure, "date": date, "discipline": "musique"}


class TestDoublonsSoir(unittest.TestCase):
    def test_songkick_sous_un_autre_titre(self):
        g, _ = doublons_du_jour([ev("Voisinages – Le Vent du Nord", "Quai 5160", "ville", "https://montreal.ca/e/1", "19:30"),
                                 ev("Le Vent du Nord @ Quai 5160", "Quai 5160", "songkick", "https://songkick.com/c/1", "19:30")])
        self.assertEqual([e["titre"] for e in g], ["Voisinages – Le Vent du Nord"])

    def test_page_anglaise_et_francaise(self):
        g, _ = doublons_du_jour([ev("Le Messie de Haendel", "Maison symphonique", "salles", "https://www.placedesarts.com/evenement/le-messie"),
                                 ev("Handel's Messiah", "Maison symphonique", "salles", "https://www.placedesarts.com/en/event/handels-messiah")])
        self.assertEqual([e["titre"] for e in g], ["Le Messie de Haendel"])

    def test_deux_salles_du_meme_complexe_restent(self):
        g, _ = doublons_du_jour([ev("Casse-Noisette", "Salle Wilfrid-Pelletier", "salles", "https://www.placedesarts.com/evenement/casse"),
                                 ev("Handel's Messiah", "Maison symphonique", "salles", "https://www.placedesarts.com/en/event/handels-messiah")])
        self.assertEqual(len(g), 2)

    def test_deux_concerts_meme_heure_sans_agregateur_restent(self):
        g, _ = doublons_du_jour([ev("Groupe A", "La Sala Rossa", "salles", "https://casadelpopolo.com/a"),
                                 ev("Groupe B", "La Sala Rossa", "salles", "https://casadelpopolo.com/b")])
        self.assertEqual(len(g), 2)


if __name__ == "__main__":
    unittest.main()
