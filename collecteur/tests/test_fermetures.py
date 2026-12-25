from datetime import date

import collecte


def test_fermetures():
    ev = [{"date": "2026-12-26", "lieu": "Centre des sciences de Montréal", "titre": "x"},
          {"date": "2026-12-26", "lieu": "Musée des beaux-arts de Montréal", "titre": "y"}]
    ex = [{"debut": "2026-10-01", "fin": "2027-02-14", "lieu": "Musée des beaux-arts de Montréal", "titre": "z"},
          {"debut": "2027-01-02", "fin": "2027-03-01", "lieu": "Pointe-à-Callière", "titre": "w"},
          {"debut": "2026-12-01", "fin": "2027-01-10", "lieu": "Biodôme | Espace pour la vie", "titre": "v"}]
    collecte.marquer_fermetures(ev, ex, date(2026, 12, 25))
    assert ev[0]["ferme"]["txt"].startswith("Fermé depuis le 22 nov.")
    assert "ferme" not in ev[1]
    assert ex[0]["ferme"]["txt"] == "Fermé le 25 déc. et le 1er janv. (jours fériés)"
    assert ex[0]["ferme"]["en"] == "Closed Dec. 25 and Jan. 1"
    assert "ferme" not in ex[1]
    assert ex[2]["ferme"]["dates"] == ["2026-12-25"]  # le 24 est passé
