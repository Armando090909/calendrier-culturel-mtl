import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import connecteurs  # noqa: E402

FICHE = ('<html><head><meta name="description" content="Menu du site">'
         '<script type="application/ld+json">{"@type": "Event", "name": "In Waves", "startDate": "2026-11-30",'
         ' "description": "Sous le soleil de la Californie du Sud, deux ados amoureux affrontent un coup du sort."}'
         '</script></head><body></body></html>')


class FichesDesSeances(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        connecteurs.FICHES_RESUMES = Path(self.tmp.name) / "fiches.json"
        connecteurs.BLOQUEES.clear()

    def tearDown(self):
        self.tmp.cleanup()

    def test_url_de_seance_remplacee_par_la_fiche_du_film(self):
        evs = [connecteurs.brut(titre="Jim Queen — séance", date="2026-12-02",
                                url="https://cinemapublic.ca/seances/jim-queen-2026-12-02-2115")]
        cfg = {"url": "https://cinemapublic.ca/",
               "url_fiche": [r"/seances/([a-z0-9-]+?)-\d{4}-\d{2}-\d{2}-\d{4}/?$", r"/films/\1/"]}
        connecteurs.fiches_des_seances(evs, cfg)
        self.assertEqual(evs[0]["url"], "https://cinemapublic.ca/films/jim-queen/")

    def test_resume_par_le_pi_ou_mis_sur_sa_liste(self):
        u = "https://www.cinematheque.qc.ca/fr/cinema/in-waves/"
        cfg = {"url": "https://www.cinematheque.qc.ca/fr/programmation/", "resume_fiche": True, "par_le_pi": True}
        evs = [connecteurs.brut(titre="In Waves", date="2026-11-30", url=u)]
        ancien = connecteurs.page_mac
        try:
            connecteurs.page_mac = lambda url: None  # pas encore lue par le Pi : mise sur sa liste, séance gardée
            connecteurs.fiches_des_seances(evs, cfg)
            self.assertIn(u, connecteurs.BLOQUEES)
            self.assertEqual(evs[0]["description"], "")
            connecteurs.page_mac = lambda url: FICHE  # lue par le Pi : le synopsis des données structurées
            connecteurs.fiches_des_seances(evs, cfg)
            self.assertTrue(evs[0]["description"].startswith("Sous le soleil"))
            # mémoire : une autre séance du même film reçoit le résumé sans relire la page
            connecteurs.page_mac = lambda url: None
            evs2 = [connecteurs.brut(titre="In Waves", date="2026-12-01", url=u)]
            connecteurs.fiches_des_seances(evs2, cfg)
            self.assertTrue(evs2[0]["description"].startswith("Sous le soleil"))
        finally:
            connecteurs.page_mac = ancien

    def test_synopsis_sans_donnees_structurees(self):  # page envoyée par le Pi : scripts retirés
        html = ('<html><head><meta name="description" content="La Cinémathèque québécoise, musée de l’image en mouvement">'
                '</head><body><dt>Durée</dt><dd>91 min</dd><h3>Synopsis</h3>'
                '<p>Sous le soleil de la Californie du Sud, deux ados amoureux affrontent un coup du sort.</p></body></html>')
        self.assertTrue(connecteurs._description_fiche(html).startswith("Sous le soleil"))

    def test_description_generale_du_site_ecartee(self):
        cfg = {"url": "https://cinemapublic.ca/", "resume_fiche": True}
        evs = [connecteurs.brut(titre=f"F{i}", date="2026-12-01", url=f"https://cinemapublic.ca/films/f{i}/") for i in range(3)]
        ancien = connecteurs.telecharger
        try:
            connecteurs.telecharger = lambda u, *_a, **_k: type("R", (), {"text": '<meta name="description" '
                                                                           'content="Le Cinéma Public, pour un cinéma vivant à Montréal">'})()
            connecteurs.fiches_des_seances(evs, cfg)
        finally:
            connecteurs.telecharger = ancien
        self.assertEqual([e["description"] for e in evs], ["", "", ""])

    def test_page_de_programmation_ignoree(self):
        cfg = {"url": "https://www.cinematheque.qc.ca/fr/programmation/", "resume_fiche": True, "par_le_pi": True}
        evs = [connecteurs.brut(titre="X", date="2026-11-30", url="https://www.cinematheque.qc.ca/fr/programmation/")]
        connecteurs.fiches_des_seances(evs, cfg)
        self.assertNotIn(cfg["url"], connecteurs.BLOQUEES)


if __name__ == "__main__":
    unittest.main()
