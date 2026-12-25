import json
from datetime import date

import autoentretien as a


def test_veille(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "F_VEILLE", tmp_path / "v.json")
    auto = {"X (découverte)": {"url": "u", "ajoute": "2026-10-01", "dernier_ok": "2026-11-01"},
            "Y (découverte)": {"url": "w", "ajoute": "2026-12-01", "dernier_ok": "2026-12-20"}}
    j = a.veille(auto, {}, date(2026, 12, 25))
    assert "X (découverte)" not in auto and "Y (découverte)" in auto and any("mise en veille" in l for l in j)
    v = json.loads((tmp_path / "v.json").read_text())
    assert v["sources"]["X (découverte)"]["depuis"] == "2026-11-01"
    # un mois plus tard : relue à l'essai
    a.veille(auto, {}, date(2027, 1, 23))
    assert auto["X (découverte)"]["essai_veille"] == "2027-01-23"
    # des événements pendant l'essai : elle revient
    a.veille(auto, {"X (découverte)": {"evenements": 4}}, date(2027, 1, 26))
    assert "essai_veille" not in auto["X (découverte)"]
    assert "X (découverte)" not in json.loads((tmp_path / "v.json").read_text())["sources"]


def test_elimination(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "F_VEILLE", tmp_path / "v.json")
    (tmp_path / "v.json").write_text(json.dumps({"sources": {"Z": {"cfg": {"url": "z"}, "depuis": "2025-12-01",
                                                                   "verifie": "2026-12-20"}}}))
    j = a.veille({}, {}, date(2026, 12, 25))
    v = json.loads((tmp_path / "v.json").read_text())
    assert v["sources"] == {} and v["elimines"][0]["nom"] == "Z" and any("éliminée" in l for l in j)
