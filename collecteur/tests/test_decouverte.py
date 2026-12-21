import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "outils"))


def test_mots_et_deja():
    import ig_decouverte as g
    ens = [g.mots("Le Billy"), g.mots("Bar Le Record")]
    assert g.deja("LE BILLY", ens) and g.deja("Billy", ens)
    assert not g.deja("Bar Jamrock", ens)


def test_priorite_quartiers():
    import ig_decouverte as g
    assert g.PERIPHERIE.search("Bar de quartier à Verdun") and g.PERIPHERIE.search("Hochelaga-Maisonneuve")
    assert g.CENTRE.search("Plateau Mont-Royal") and not g.PERIPHERIE.search("Plateau Mont-Royal")
