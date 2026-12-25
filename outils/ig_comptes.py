"""Recensement des comptes Instagram des salles (lecture seule, API officielle « Business Discovery » de Meta).

1. Candidats : sources de salles/théâtres/galeries (sources.yaml), lieux culturels de la Ville
   (outils/diag/fichiers/lieuxculturels.csv) et recherches manuelles (outils/instagram/candidats.yaml).
2. Compte Instagram : celui que la salle affiche sur SON site (lien instagram.com/xxx dans la page d'accueil
   ou la page lue) ou celui cité par une source publique (candidats.yaml). Instagram.com n'est jamais ouvert :
   on lit seulement le lien dans la page de la salle.
3. Vérification par l'API : compte professionnel ? actif ? ses publications ressemblent-elles à un calendrier
   (dates, heures, « ce soir », billets) ?

Résultat : outils/instagram/comptes.json (reprend là où il s'est arrêté ; un compte vérifié il y a moins de
14 jours n'est pas relu). Jeton : secret IG_LECTURE_JETON (jeton de page, lecture seulement).
Limite Meta (~200 appels/heure pour une app en développement) : pause entre les appels.
"""
import csv
import json
import os
import re
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests
import yaml

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "collecteur"))
import connecteurs  # noqa: E402  (telecharger : sites interdits exclus, robots.txt noté)

BASE = "https://graph.facebook.com/v26.0"
SORTIE = RACINE / "outils/instagram/comptes.json"
CANDIDATS = RACINE / "outils/instagram/candidats.yaml"
SITES = RACINE / "outils/instagram/sites.json"
PAUSE = float(os.environ.get("IG_PAUSE", "20"))
MAX_APPELS = int(os.environ.get("IG_MAX_APPELS", "600"))
CHEMINS_EXCLUS = {"p", "reel", "reels", "explore", "stories", "accounts", "tv", "about", "legal", "direct",
                  "developer", "sharer", "share", "web", "instagram", "_u", "ar"}
RE_IG = re.compile(r"instagram\.com/(?:_u/)?([A-Za-z0-9_.]{2,30})/?(?=[\"'?#<\s/]|$)", re.I)
RE_DATE = re.compile(
    r"\b(lun|mar|mer|jeu|ven|sam|dim)(\.|di)|\b(mon|tue|wed|thu|fri|sat|sun)(day)?\b|"
    r"\b\d{1,2}\s*(janv|f[ée]v|mars|avr|mai|juin|juil|ao[uû]t|sept|oct|nov|d[ée]c|jan|feb|apr|may|jun|jul|aug|sep)|"
    r"\b(janv|f[ée]v|avr|juil|sept|oct|nov|d[ée]c|jan|feb|apr|jun|jul|aug|sep)[a-zé]*\.?\s+\d{1,2}\b|"
    r"\b\d{1,2}\s?h(\s?\d{2})?\b|\b\d{1,2}(:\d{2})?\s?(pm|am)\b|\b\d{1,2}/\d{1,2}\b|"
    r"ce soir|tonight|demain|tomorrow|billets|tickets|doors|portes|line.?up|programmation|this week|cette semaine",
    re.I)


def candidats() -> list[dict]:
    out = []
    srcs = yaml.safe_load(open(RACINE / "collecteur/sources.yaml"))["sources"]
    for s in srcs:
        if s.get("cle") in ("salles", "theatre", "galeries") and s.get("url"):
            out.append({"nom": s.get("lieu") or s["nom"], "source": s["nom"], "url": s["url"].split("{")[0]})
    f = RACINE / "outils/diag/fichiers/lieuxculturels.csv"
    if f.exists():
        for r in csv.DictReader(open(f, encoding="utf-8")):
            sites = [u.strip() for u in (r.get("Site Internet") or "").split(",") if u.strip()]
            ig = [m.group(1) for u in sites for m in [RE_IG.search(u)] if m]
            web = [u for u in sites if not connecteurs.interdit(u)]
            out.append({"nom": r["Nom du lieu culturel municipal"], "quartier": r["Arrondissement"],
                        "source": "Ville (lieux culturels)", "url": web[0] if web else "",
                        "instagram": ig[0] if ig else ""})
    if CANDIDATS.exists():
        for c in yaml.safe_load(open(CANDIDATS)) or []:
            out.append(dict(c, source=c.get("source", "recherche")))
    # (24 déc. 2026) site officiel trouvé par recherche web (ig_sites.py) pour les lieux au compte introuvable
    sites = json.loads(SITES.read_text()) if SITES.exists() else {}
    for c in out:
        w = sites.get(c["nom"])
        if w and not c.get("url") and not c.get("instagram"):
            if w.get("ferme") or w.get("hors_ile"):
                c["exclu"] = "fermé" if w.get("ferme") else "hors de l'île"
            c.update(url=w.get("site") or "", instagram_web=w.get("instagram") or "", site_trouve=w.get("cherche"))
    return out


PLATEFORMES = ("ma.to", "lepointdevente", "eventbrite", "tickettailor", "showpass", "universe.com", "songkick",
               "bandsintown", "linktr.ee", "tuxedo", "ticketmaster", "admission", "zeffy", "dice.fm", "sors-tu",
               "askapunk", "montreal.ca", "donnees.montreal", "google.com", "wixsite", "squarespace",
               "restomontreal", "themain.com", "mtl.org", "timeout.com", "facebook.com")


def handles_du_site(url: str, nom: str) -> list[str]:
    """Comptes Instagram affichés sur la page lue, sinon sur l'accueil du site de la salle.
    Sur une plateforme partagée (billetterie, agrégateur), l'accueil est celui de la plateforme : jamais lu, et
    un compte trouvé sur la page doit ressembler au nom de la salle."""
    trouves = []
    p = urlparse(url)
    plateforme = any(x in p.netloc for x in PLATEFORMES)
    pages = [url] if plateforme else list(dict.fromkeys([url, f"{p.scheme}://{p.netloc}/"]))
    for u in pages:
        try:
            html = connecteurs.telecharger(u, "text/html").text
        except Exception:
            continue
        for m in RE_IG.finditer(html):
            h = m.group(1).rstrip(".").lower()
            if h not in CHEMINS_EXCLUS and h not in trouves:
                trouves.append(h)
        if trouves:
            break
    if plateforme or len(trouves) > 1:
        trouves = [h for h in trouves if proche(nom, h)] or ([] if plateforme else trouves)
    return trouves


def proche(nom: str, h: str) -> int:
    """Ressemblance grossière entre le nom de la salle et le compte (pour choisir parmi plusieurs liens)."""
    mots = [w for w in re.findall(r"[a-z0-9]+", nom.lower().translate(str.maketrans("éèêëàâäîïôöûüç", "eeeeaaaiioouuc")))
            if len(w) > 2 and w not in ("les", "the", "bar", "cafe", "salle", "theatre", "montreal", "mtl")]
    return sum(w in h.replace("_", "").replace(".", "") for w in mots)


class Api:
    def __init__(self, jeton, ig):
        self.jeton, self.ig, self.appels = jeton, ig, 0

    def compte(self, h: str) -> dict:
        if self.appels >= MAX_APPELS:
            raise RuntimeError("quota de la séance atteint")
        champs = (f"business_discovery.username({h}){{username,name,biography,website,followers_count,media_count,"
                  f"media.limit(12){{caption,timestamp,media_type}}}}")
        r = requests.get(f"{BASE}/{self.ig}", params={"fields": champs, "access_token": self.jeton}, timeout=30)
        self.appels += 1
        usage = r.headers.get("x-app-usage") or "{}"
        try:
            pct = max(json.loads(usage).values() or [0])
        except Exception:
            pct = 0
        time.sleep(PAUSE if pct < 70 else 900)
        if not r.ok:
            e = r.json().get("error", {}) if r.headers.get("content-type", "").startswith("application/json") else {}
            if e.get("code") in (4, 17, 32, 613):
                raise RuntimeError(f"limite Meta atteinte : {e.get('message')}")
            return {"etat": "introuvable" if e.get("code") == 110 else "erreur", "detail": e.get("message", r.status_code)}
        bd = r.json().get("business_discovery", {})
        pubs = bd.get("media", {}).get("data", [])
        auj = datetime.now(timezone.utc)
        dates = [datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z") for m in pubs if m.get("timestamp")]
        avec_date = [m for m in pubs if RE_DATE.search(m.get("caption") or "")]
        return {"etat": "ok", "nom_ig": bd.get("name"), "bio": (bd.get("biography") or "")[:200],
                "site_ig": bd.get("website"), "abonnes": bd.get("followers_count"), "publications": bd.get("media_count"),
                "derniere_pub": max(dates).date().isoformat() if dates else None,
                "pubs_30j": sum((auj - d).days <= 30 for d in dates),
                "score_dates": round(len(avec_date) / len(pubs), 2) if pubs else 0,
                "exemple": ((avec_date or pubs or [{}])[0].get("caption") or "")[:160]}


RE_LOCAL = re.compile(r"montr[eé]al|\bmtl\b|qu[eé]bec|\bqc\b|verdun|saint-henri|st-henri|hochelaga|rosemont|villeray|"
                      r"plateau|mile.?end|ahuntsic|lachine|lasalle|ndg|notre-dame-de-gr[aâ]ce|pointe", re.I)


def norme(s: str) -> str:
    s = s.lower().translate(str.maketrans("éèêëàâäîïôöûüçù", "eeeeaaaiioouucu"))
    return re.sub(r"[^a-z0-9]", "", s)


def variantes(nom: str) -> list[str]:
    """Noms de compte plausibles pour un lieu connu seulement par son nom (aucun n'est retenu sans vérification)."""
    base = re.sub(r"\s*[|(–-].*$", "", nom)
    mots = [norme(w) for w in base.split() if norme(w)]
    sans_art = [w for w in mots if w not in ("le", "la", "les", "l", "the", "bar", "cafe")] or mots
    v = []
    for m in (mots, sans_art):
        j = "".join(m)
        v += [j, j + "mtl", "_".join(m), j + ".mtl", j + "_mtl"]
    return [h for h in dict.fromkeys(v) if 2 < len(h) <= 30][:6]


def correspond(nom: str, res: dict) -> bool:
    """Compte deviné accepté seulement si son nom reprend celui du lieu ET qu'il se situe à Montréal."""
    cles = [norme(w) for w in nom.split() if len(norme(w)) > 2 and norme(w) not in ("les", "the", "bar", "cafe", "pub")]
    nom_ig = norme(res.get("nom_ig") or "")
    local = RE_LOCAL.search(" ".join(str(res.get(k) or "") for k in ("bio", "site_ig", "nom_ig")))
    return bool(cles) and all(c in nom_ig for c in cles) and bool(local)


def sauver(etat):
    SORTIE.parent.mkdir(parents=True, exist_ok=True)
    SORTIE.write_text(json.dumps(etat, ensure_ascii=False, indent=1, sort_keys=True))


def pousser(msg):
    if os.environ.get("GITHUB_ACTIONS"):
        subprocess.run(f'git add {SORTIE} {SITES} && git commit -qm "{msg}" && git pull -q --rebase -X theirs origin main && git push -q',
                       shell=True)


def main():
    jeton, page = os.environ.get("IG_LECTURE_JETON"), os.environ.get("FACEBOOK_PAGE_ID")
    r = requests.get(f"{BASE}/{page}", params={"fields": "instagram_business_account{id}", "access_token": jeton}, timeout=30)
    api = Api(jeton, r.json()["instagram_business_account"]["id"])
    etat = json.loads(SORTIE.read_text()) if SORTIE.exists() else {}
    auj = date.today()
    faits = 0
    # jamais vérifiés d'abord (la limite de Meta ne doit pas les faire attendre derrière les revérifications)
    for c in sorted(candidats(), key=lambda c: c["nom"] in etat):
        cle = c["nom"]
        anc = etat.get(cle, {})
        neuf_site = c.get("site_trouve") and c["site_trouve"] >= anc.get("verifie", "")
        # (25 déc. 2026) compte inactif : revu une fois par mois ; éliminé après un an sans publication
        delai = 30 if anc.get("inactif_depuis") else 14
        if str(anc.get("etat", "")).startswith("éliminé") and not neuf_site:
            continue
        if anc.get("verifie") and date.fromisoformat(anc["verifie"]) > auj - timedelta(days=delai) and not neuf_site:
            continue
        fiche = {k: c.get(k) for k in ("source", "url", "quartier") if c.get(k)}
        if c.get("exclu"):
            etat[cle] = dict(fiche, etat=f"exclu : {c['exclu']} (recherche web)", verifie=auj.isoformat())
            continue
        if c.get("site_trouve"):
            # site officiel trouvé par recherche web : son lien Instagram d'abord ; sinon le compte vu dans les
            # résultats, retenu seulement si l'API confirme (nom proche du lieu + Montréal)
            proposes = handles_du_site(c["url"], cle) if c.get("url") else []
            try:
                if proposes:
                    proposes.sort(key=lambda h: -proche(cle, h))
                    res, h, origine = api.compte(proposes[0]), proposes[0], "site officiel (trouvé par recherche web)"
                elif c.get("instagram_web"):
                    h = c["instagram_web"]
                    res, origine = api.compte(h), "recherche web, vérifié par l'API (nom + Montréal)"
                    texte = " ".join(str(res.get(k) or "") for k in ("bio", "site_ig", "nom_ig"))
                    if res.get("etat") == "ok" and not ((proche(cle, h) or correspond(cle, res))
                                                        and RE_LOCAL.search(texte)):
                        res = {"etat": "compte de la recherche web écarté (nom ou ville ne correspond pas)"}
                else:
                    etat[cle] = dict(fiche, etat="site trouvé, sans lien Instagram", verifie=auj.isoformat())
                    continue
            except RuntimeError as e:
                print("arrêt :", e)
                break
            etat[cle] = dict(fiche, instagram=h, origine=origine, verifie=auj.isoformat(), **res)
            faits += 1
            print(f"{cle} → @{h} ({origine}) : {res.get('etat')}")
            continue
        if c.get("instagram"):
            proposes, origine = [c["instagram"].lstrip("@").lower()], c.get("source_instagram", c["source"])
        elif c.get("url"):
            proposes, origine = handles_du_site(c["url"], cle), "site de la salle"
        elif c.get("chercher"):
            trouve = None
            try:
                for h in variantes(cle):
                    res = api.compte(h)
                    if res.get("etat") == "ok" and correspond(cle, res):
                        trouve = (h, res)
                        break
            except RuntimeError as e:
                print("arrêt :", e)
                break
            if trouve:
                etat[cle] = dict(fiche, instagram=trouve[0], origine="nom deviné, vérifié par l'API (nom + Montréal)",
                                 verifie=auj.isoformat(), **trouve[1])
                faits += 1
                print(f"{cle} → @{trouve[0]} (deviné, vérifié)")
            else:
                etat[cle] = dict(fiche, etat="compte non trouvé (noms essayés : " + ", ".join(variantes(cle)) + ")",
                                 verifie=auj.isoformat())
            continue
        else:
            proposes, origine = [], ""
        if not proposes:
            etat[cle] = dict(fiche, etat="pas de lien Instagram trouvé", verifie=auj.isoformat())
            continue
        proposes.sort(key=lambda h: -proche(cle, h))
        try:
            res = api.compte(proposes[0])
        except RuntimeError as e:
            print("arrêt :", e)
            break
        etat[cle] = dict(fiche, instagram=proposes[0], autres_liens=proposes[1:4], origine=origine,
                         verifie=auj.isoformat(), **res)
        faits += 1
        print(f"{cle} → @{proposes[0]} : {res.get('etat')} {res.get('derniere_pub', '')} dates={res.get('score_dates', '')}")
        if faits % 25 == 0:
            sauver(etat)
            pousser(f"Comptes Instagram des salles ({faits})")
    inactifs(etat, auj)
    sauver(etat)
    pousser(f"Comptes Instagram des salles ({faits}, fin de séance)")


def inactifs(etat: dict, auj: date) -> None:
    """(25 déc. 2026, règle d'Alexandre) Compte sans publication depuis 30 jours : « inactif_depuis » noté, revu chaque
    mois ; de nouveau actif : la marque s'efface. Rien publié depuis un an : éliminé pour de bon (gardé pour mémoire)."""
    mois, an = (auj - timedelta(days=30)).isoformat(), (auj - timedelta(days=365)).isoformat()
    for v in etat.values():
        if v.get("etat") != "ok":
            continue
        d = v.get("derniere_pub") or ""
        if d >= mois:
            v.pop("inactif_depuis", None)
            continue
        v.setdefault("inactif_depuis", d or auj.isoformat())
        if (d or v["inactif_depuis"]) < an:
            v["etat"] = "éliminé : aucune publication depuis un an"
            v["elimine"] = auj.isoformat()


if __name__ == "__main__":
    main()
