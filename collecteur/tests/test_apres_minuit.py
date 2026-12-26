import collecte


def test_apres_minuit():
    ev = [{"date": "2027-01-01", "heure": "01:00", "titre": "NYE"}, {"date": "2026-12-31", "heure": "22:00", "titre": "a"},
          {"date": "2026-12-31", "heure": "06:00", "titre": "matin"}, {"date": "2026-12-31", "titre": "sans heure"}]
    assert collecte.apres_minuit(ev) == 1
    nye = [e for e in ev if e["titre"] == "NYE"][0]
    assert nye["date"] == "2026-12-31" and nye["nuit"] and nye["heure"] == "01:00"
    assert [e["titre"] for e in ev] == ["matin", "a", "sans heure", "NYE"] or ev[-1]["titre"] == "NYE"
    assert collecte.apres_minuit(ev) == 0  # pas décalé deux fois
