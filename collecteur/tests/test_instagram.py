import json
import sys
from datetime import date
from pathlib import Path

import connecteurs

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "outils"))


def test_regles_publication():
    from ig_lecture import publiable
    auj = date(2026, 12, 19)
    assert publiable({"date": "2027-01-10", "certitude": "haute", "deduction": "aucune"}, auj)
    assert publiable({"date": "2026-12-20", "certitude": "moyenne", "deduction": "date_relative"}, auj)
    assert publiable({"date": "2026-12-29", "certitude": "moyenne", "deduction": "recurrence"}, auj)
    assert not publiable({"date": "2027-01-12", "certitude": "moyenne", "deduction": "recurrence"}, auj)
    assert not publiable({"date": "2027-01-02", "certitude": "moyenne", "deduction": "devine"}, auj)


def test_connecteur(tmp_path, monkeypatch):
    f = Path(connecteurs.__file__).parent / "cache" / "instagram_lecture.json"
    ancien = f.read_text() if f.exists() else None
    try:
        f.write_text(json.dumps({"date": "2026-12-19", "evenements": [
            {"titre": "Aglaé", "date": "2026-12-20", "heure": "20:00", "lieu": "Le Billy", "discipline": "musique",
             "lien": "https://www.instagram.com/p/x/", "resume": "Concert.", "prix": None},
            {"titre": "Passé", "date": "2026-12-01", "lieu": "Le Billy"}]}))
        evs, series = connecteurs.instagram({"cle_source": "salles"}, date(2026, 12, 19), date(2027, 2, 17))
        assert [e["titre"] for e in evs] == ["Aglaé"] and evs[0]["heure"] == "20:00" and evs[0]["source"] == "salles"
        evs, _ = connecteurs.instagram({"cle_source": "salles"}, date(2026, 12, 30), date(2027, 2, 17))
        assert evs == []  # lecture de plus de 3 jours
    finally:
        if ancien is None:
            f.unlink()
        else:
            f.write_text(ancien)
