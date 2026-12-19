from ia import _decisions


def test_objet_seul():
    assert _decisions({"i": 0, "publier": True, "raison": "bal"}, 1) == {0: (True, "bal", "")}


def test_i_texte_et_absent():
    assert _decisions([{"i": "1", "publier": "false", "raison": "x", "message": "m"}], 2) == {1: (False, "x", "m")}
    assert _decisions([{"publier": True, "raison": "ok"}], 1) == {0: (True, "ok", "")}


def test_hors_limites_ignore():
    assert _decisions([{"i": 5, "publier": True}], 2) == {}


def test_uqam_pavillon_sherbrooke():
    import normalisation as n
    assert not n.hors_ile("UQAM - Pavillon Sherbrooke (SH) · Montréal")
    assert n.hors_ile("Salle Maurice-O'Bready · Sherbrooke")
