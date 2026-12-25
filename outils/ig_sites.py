"""Site officiel des lieux dont le compte Instagram n'a pas été trouvé (24 déc. 2026, accord d'Alexandre).

Deviner le nom du compte échoue souvent (« compte non trouvé »). Ici : une recherche web (outil de recherche de
l'API Claude, 2 recherches au plus par lieu) trouve le SITE OFFICIEL du lieu ; le recensement (ig_comptes.py)
lit ensuite le lien Instagram affiché sur ce site. Si le site n'en affiche pas, un compte vu dans les résultats
de recherche est proposé, mais retenu seulement après vérification par l'API de Meta (nom proche + Montréal).
Instagram.com, Facebook, etc. ne sont jamais ouverts par nous.

Résultat : outils/instagram/sites.json {nom: {site, instagram, ferme, hors_ile, cherche}} ; lu par
ig_comptes.candidats(). Hors du centre d'abord. Limite par séance : IG_MAX_SITES (70 par défaut).
"""
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "collecteur"))
sys.path.insert(0, str(RACINE / "outils"))
import connecteurs  # noqa: E402
import ia  # noqa: E402
import ig_comptes  # noqa: E402
from ig_decouverte import CENTRE, PERIPHERIE  # noqa: E402

SITES = RACINE / "outils/instagram/sites.json"
MAX_SITES = int(os.environ.get("IG_MAX_SITES", "70"))
JOURS_REVOIR = 60  # un lieu sans site trouvé est recherché de nouveau après 60 jours

CONSIGNE = """Trouve le site web OFFICIEL de ce lieu de Montréal (Québec) : « {nom} »{quartier}.
C'est un lieu où il y a des événements (bar, salle, café, galerie, centre culturel, collectif ou soirée).
Règles :
- « site » : le site du lieu lui-même (son propre nom de domaine). PAS Facebook, Instagram, Google, Yelp,
  TripAdvisor, une billetterie, un guide, un journal ou un annuaire. Aucun site officiel trouvé : null.
- « instagram » : le nom du compte Instagram officiel du lieu (sans @) s'il apparaît clairement dans les
  résultats de recherche ; sinon null. N'invente jamais un nom de compte.
- « ferme » : true seulement si une source fiable dit que le lieu a fermé définitivement.
- « hors_ile » : true si le lieu n'est pas sur l'île de Montréal (Laval, Longueuil, Rive-Sud, etc.).
- Si plusieurs lieux portent ce nom, prends celui de l'île de Montréal.
Réponds seulement en JSON : {{"site": ..., "instagram": ..., "ferme": false, "hors_ile": false, "source": "adresse de la page qui le confirme"}}"""


def a_chercher(sites: dict) -> list[dict]:
    comptes = json.loads(ig_comptes.SORTIE.read_text()) if ig_comptes.SORTIE.exists() else {}
    auj = date.today()
    out = []
    for c in ig_comptes.candidats():
        nom = c["nom"]
        e = comptes.get(nom, {}).get("etat", "")
        if c.get("url") or c.get("instagram") or not (e.startswith("compte non trouvé") or e.startswith("pas de lien")):
            continue
        deja = sites.get(nom)
        if deja and (deja.get("site") or deja.get("instagram") or deja.get("ferme") or deja.get("hors_ile")
                     or deja.get("cherche", "") > (auj - timedelta(days=JOURS_REVOIR)).isoformat()):
            continue
        out.append(c)
    q = lambda c: c.get("quartier") or ""  # noqa: E731
    out.sort(key=lambda c: 0 if PERIPHERIE.search(q(c)) else (2 if CENTRE.search(q(c)) or not q(c) else 1))
    return list({c["nom"]: c for c in out}.values())


def nettoyer(r: dict) -> dict:
    site = (r.get("site") or "").strip()
    if site and (not site.startswith("http") or connecteurs.interdit(site)
                 or any(p in site for p in ig_comptes.PLATEFORMES)):
        site = ""
    h = (r.get("instagram") or "").strip().lstrip("@").split("/")[-1].lower() if r.get("instagram") else ""
    if h and not ig_comptes.re.fullmatch(r"[a-z0-9_.]{2,30}", h):
        h = ""
    return {"site": site or None, "instagram": h or None, "ferme": bool(r.get("ferme")),
            "hors_ile": bool(r.get("hors_ile")), "source": (r.get("source") or "")[:200]}


def main():
    sites = json.loads(SITES.read_text()) if SITES.exists() else {}
    liste = a_chercher(sites)[:MAX_SITES]
    print(f"{len(liste)} lieux à chercher")
    for i, c in enumerate(liste, 1):
        quartier = f" (quartier : {c['quartier']})" if c.get("quartier") and c["quartier"] != "Montréal" else ""
        try:
            r = nettoyer(ia.lire_json(ia.chercher_web(CONSIGNE.format(nom=c["nom"], quartier=quartier), 2)))
        except Exception as e:
            print(f"{c['nom']} : échec ({str(e)[:120]})")
            if "API 4" in str(e) and "429" not in str(e):
                break  # clé refusée ou crédit épuisé : inutile de continuer
            continue
        sites[c["nom"]] = dict(r, cherche=date.today().isoformat())
        print(f"{c['nom']} → site={r['site']} ig={r['instagram']} ferme={r['ferme']} hors_ile={r['hors_ile']}")
        if i % 10 == 0:
            SITES.write_text(json.dumps(sites, ensure_ascii=False, indent=1))
    SITES.write_text(json.dumps(sites, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
