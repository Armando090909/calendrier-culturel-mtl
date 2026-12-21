import normalisation as n
from collecte import FESTIVALS_HORS_ILE
from normalisation import plat


def test_disciplines():
    assert n.ajuster_discipline("fete", "Parapapam", "", "Maison symphonique") == "musique"
    assert n.ajuster_discipline("social", "Décembre – Québec Issime en concert") == "musique"
    assert n.ajuster_discipline("conference", "Curiosa : fantasmer le passé — exposition") == "expo"
    assert n.ajuster_discipline("danse", "CLARA & CASSE-NOISETTE dans la Satosphère", "", "SAT") == "cinema"
    assert n.ajuster_discipline("fete", "Party du Jour de l'An") == "fete"


def test_kaleidoscopes_hors_ile():
    assert FESTIVALS_HORS_ILE.search(plat("Erika Hagen — Festival Kaléidoscopes"))
    assert not FESTIVALS_HORS_ILE.search(plat("Kaléidoscope de Noël au Monument-National"))
