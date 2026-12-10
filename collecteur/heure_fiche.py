"""Heure manquante lue sur la page de l'événement (10 déc. 2026, Alexandre : « toujours les mêmes qui n'ont pas d'heure »).

Pour les sorties des 14 prochains jours sans heure, avec une adresse d'événement précise (pas un accueil de site) :
on lit la page (robots.txt respecté par `telecharger`) et on prend l'heure dans les données schema.org Event
(startDate avec heure, même jour). Sans IA, sans deviner : pas d'heure écrite = rien. Mémo par adresse (30 jours).
"""
import json
import re
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlparse

import connecteurs

MEMO = Path(__file__).parent / "cache" / "heure_fiche.json"
EXCLUS = ("ra.co", "facebook.com", "instagram.com", "zeffy.com", "montreal.ca")  # règles du projet ; la Ville : le Pi


def _evenements(html: str):
    for o in connecteurs._objets_jsonld(html):
        t = o.get("@type")
        t = t if isinstance(t, list) else [t]
        if any(str(x).endswith("Event") for x in t) and o.get("startDate"):
            yield o


def heure_dans_page(html: str, jour: str) -> str | None:
    heures = set()
    for o in _evenements(html):
        dt = connecteurs._iso(str(o["startDate"]))
        if hasattr(dt, "hour") and dt.date().isoformat() == jour and (dt.hour, dt.minute) != (0, 0):
            heures.add(f"{dt.hour:02d}:{dt.minute:02d}")
    return heures.pop() if len(heures) == 1 else None  # plusieurs heures ce jour-là : on ne choisit pas


def completer(events: list, aujourd: date, lectures: int = 60) -> dict:
    try:
        memo = json.loads(MEMO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        memo = {}
    limite = (aujourd - timedelta(days=30)).isoformat()
    memo = {k: v for k, v in memo.items() if v.get("lu", "") >= limite}
    st = {"candidates": 0, "heures": 0, "pages lues": 0}
    fin = (aujourd + timedelta(days=14)).isoformat()
    for e in events:
        u = e.get("url") or ""
        p = urlparse(u)
        if e.get("heure") or not (aujourd.isoformat() <= e.get("date", "") <= fin) or len(p.path.strip("/")) < 3 \
                or any(p.netloc.endswith(x) for x in EXCLUS):
            continue
        st["candidates"] += 1
        cle = f"{u}|{e['date']}"
        if cle not in memo:
            if st["pages lues"] >= lectures:
                continue
            st["pages lues"] += 1
            try:
                memo[cle] = {"heure": heure_dans_page(connecteurs.telecharger(u, "text/html").text, e["date"]),
                             "lu": aujourd.isoformat()}
            except Exception:
                memo[cle] = {"heure": None, "lu": aujourd.isoformat()}
        h = memo[cle].get("heure")
        if h and re.match(r"\d\d:\d\d$", h):
            e["heure"] = h
            st["heures"] += 1
    if lectures:
        MEMO.write_text(json.dumps(memo, ensure_ascii=False), encoding="utf-8")
    return st
