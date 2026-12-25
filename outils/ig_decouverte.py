"""Découverte automatique de nouvelles salles (20 déc. 2026, Alexandre : « maximiser le nombre d'événements,
spécialement dans les quartiers moins desservis »). Une fois par semaine, après la lecture Instagram.

Pistes (toutes par des voies autorisées) :
  A. Boule de neige Instagram : comptes mentionnés (@…) dans les publications lues chaque jour (mentions.json).
  B. OpenStreetMap (données ouvertes, licence ODbL) : théâtres, centres d'arts, salles, cinémas, galeries, clubs,
     bars et cafés « musique live » de l'île. Une fois par mois.
  C. Lieux des agendas déjà publiés (docs/data.json) sans source ni compte connu.
Les nouveaux lieux vont dans outils/instagram/candidats.yaml, puis le recensement (ig_comptes.py) trouve et vérifie
leur compte par l'API officielle. Les comptes actifs qui publient des dates sont ajoutés à la lecture quotidienne
(outils/instagram/lecture.txt), d'abord ceux hors du centre-ville et du Plateau, au plus AJOUTS_MAX par semaine.
Rapport : outils/instagram/decouverte.md.
"""
import json
from collections import Counter
import os
import re
import sys
import unicodedata
from datetime import date, timedelta
from pathlib import Path

import requests
import yaml

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "outils"))
sys.path.insert(0, str(RACINE / "collecteur"))
import ig_comptes  # noqa: E402
from normalisation import hors_ile  # noqa: E402

DOSSIER = RACINE / "outils/instagram"
ETAT = DOSSIER / "decouverte.json"
AJOUTS_MAX = int(os.environ.get("AJOUTS_MAX", "60"))  # (21 déc. 2026, Alexandre : « doubler l'effort »)
JOURS_ENTRE = int(os.environ.get("JOURS_ENTRE", "3"))  # deux passages par semaine
OVERPASS = "https://overpass-api.de/api/interpreter"
CENTRE = re.compile(r"ville-marie|centre-ville|downtown|plateau|mile.?end|quartier latin|village|vieux-montr|"
                    r"quartier des spectacles|old montreal|milton.?parc", re.I)
PERIPHERIE = re.compile(r"verdun|saint-henri|st-henri|pointe-saint-charles|psc|c[oô]te-saint-paul|ville-[ée]mard|"
                        r"hochelaga|homa|maisonneuve|mercier|rosemont|petite-patrie|villeray|saint-michel|parc-ex|"
                        r"ahuntsic|cartierville|montr[ée]al-nord|rivi[eè]re-des-prairies|pointe-aux-trembles|anjou|"
                        r"saint-l[ée]onard|lasalle|lachine|ndg|notre-dame-de-gr[aâ]ce|c[oô]te-des-neiges|"
                        r"saint-laurent|west island|pointe-claire|dorval|kirkland|pierrefonds|beaconsfield|"
                        r"griffintown|petite-bourgogne|little burgundy|outremont|mile-ex|petite-italie|little italy",
                        re.I)


def plat(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return re.sub(r"[^a-z0-9 ]", " ", "".join(c for c in s if not unicodedata.combining(c)))


VIDES = set("le la les de du des d l bar pub the montreal mtl salle theatre cafe club and et st saint centre "
            "espace maison culture culturel inc".split())


def mots(s: str) -> frozenset:
    return frozenset(w for w in plat(s).split() if len(w) > 2 and w not in VIDES)


def connus() -> tuple[list[frozenset], set[str]]:
    noms, comptes = [], set()
    for s in yaml.safe_load(open(RACINE / "collecteur/sources.yaml"))["sources"]:
        noms += [s.get("lieu") or "", s["nom"]]
    # (pas collecteur/lieux.json : il contient aussi les salles vues seulement dans les agendas, justement à chercher)
    for c in yaml.safe_load(open(DOSSIER / "candidats.yaml")) or []:
        noms.append(c["nom"])
        if c.get("instagram"):
            comptes.add(c["instagram"].lstrip("@").lower())
    for nom, v in json.loads((DOSSIER / "comptes.json").read_text()).items():
        noms.append(nom)
        for h in [v.get("instagram")] + (v.get("autres_liens") or []):
            if h:
                comptes.add(h.lower())
    return [m for m in (mots(n) for n in noms) if m], comptes


def deja(nom: str, ensembles: list[frozenset]) -> bool:
    m = mots(nom)
    return not m or any(m <= k or k <= m for k in ensembles)


def osm(ensembles) -> list[dict]:
    requete = """[out:json][timeout:180];
area["name"="Île de Montréal"]["place"="island"]->.ile;
(
  nwr["amenity"~"^(theatre|arts_centre|nightclub|music_venue|events_venue|cinema|concert_hall)$"](area.ile);
  nwr["tourism"="gallery"](area.ile);
  nwr["amenity"~"^(bar|pub|cafe|restaurant|biergarten)$"]["live_music"~"^(yes|regular)$"](area.ile);
);
out center tags;"""
    erreur = None
    for serveur in (OVERPASS, "https://overpass.kumi.systems/api/interpreter",
                    "https://overpass.private.coffee/api/interpreter"):  # serveurs publics d'Overpass (21 déc. : le 1er injoignable)
        try:
            r = requests.post(serveur, data={"data": requete}, timeout=240,
                              headers={"User-Agent": "ccmtl.ca calendrier culturel (info@ccmtl.ca)"})
            r.raise_for_status()
            break
        except Exception as e:
            erreur = e
    else:
        raise erreur
    out = []
    for el in r.json().get("elements", []):
        t = el.get("tags", {})
        nom = t.get("name") or t.get("name:fr")
        if not nom or deja(nom, ensembles) or t.get("disused") or t.get("opening_hours") == "closed":
            continue
        ville = t.get("addr:city", "")
        if ville and hors_ile(ville):
            continue
        quartier = t.get("addr:suburb") or t.get("addr:neighbourhood") or ville or ""
        lat = el.get("lat") or (el.get("center") or {}).get("lat")
        lon = el.get("lon") or (el.get("center") or {}).get("lon")
        if not quartier and lat and lon and 45.495 <= lat <= 45.535 and -73.60 <= lon <= -73.545:
            quartier = "centre"
        ig = t.get("contact:instagram") or t.get("instagram") or ""
        m = re.search(r"instagram\.com/([A-Za-z0-9_.]{2,30})", ig)
        ig = (m.group(1) if m else ig.lstrip("@")).strip("/ ").lower()
        site = t.get("website") or t.get("contact:website") or t.get("url") or ""
        c = {"nom": nom, "quartier": quartier, "reference": "OpenStreetMap (ODbL)", "type_osm": t.get("amenity") or t.get("tourism")}
        if re.fullmatch(r"[a-z0-9_.]{2,30}", ig or ""):
            c.update(instagram=ig, source_instagram="OpenStreetMap (étiquette contact:instagram)")
        elif site.startswith("http"):
            c["url"] = site
        else:
            c["chercher"] = True
        out.append(c)
        ensembles.append(mots(nom))
    return out


def par_mentions(comptes_connus: set[str], limite: int = 40) -> list[dict]:
    f = DOSSIER / "mentions.json"
    if not f.exists():
        return []
    m = json.loads(f.read_text())
    top = sorted(((h, v) for h, v in m.items() if h not in comptes_connus and v["n"] >= 2), key=lambda x: -x[1]["n"])
    return [{"nom": f"@{h}", "instagram": h, "source_instagram": "mentionné par " + ", ".join(v["par"][:3]),
             "mention": v["n"]} for h, v in top[:limite]]


def des_agendas(ensembles) -> list[dict]:
    d = json.loads((RACINE / "docs/data.json").read_text())
    compte = {}
    for e in d.get("events", []):
        lieu = e.get("lieu") or ""
        if e.get("source") in ("ville", "formulaire") or re.search(r"biblioth|library|en ligne|online|place des festivals", lieu, re.I):
            continue  # déjà couverts par la Ville ou le formulaire ; pas de compte à chercher
        if lieu and lieu != "Lieu à confirmer" and not deja(lieu, ensembles):
            compte[lieu] = compte.get(lieu, 0) + 1
    out = []
    # hors du centre d'abord (quartiers moins desservis), puis par nombre d'événements
    quartier = {e.get("lieu"): " ".join(str(e.get(k) or "") for k in ("adresse", "quartier", "lieu")) for e in d.get("events", [])}
    for lieu, n in sorted(compte.items(), key=lambda x: (0 if PERIPHERIE.search(quartier.get(x[0], "")) else 1, -x[1])):
        if n >= 2:
            out.append({"nom": lieu, "chercher": True, "reference": f"agendas du site ({n} événements)"})
            ensembles.append(mots(lieu))
    return out[:60]


def promouvoir(auj: date) -> list[tuple]:
    comptes = json.loads((DOSSIER / "comptes.json").read_text())
    f = DOSSIER / "lecture.txt"
    lignes = f.read_text().splitlines()
    lus = {l.strip() for l in lignes}
    lim = (auj - timedelta(days=30)).isoformat()
    # (25 déc.) un même compte pour plusieurs lieux = chaîne ou réseau (ex. @cineplexmovies pour 7 cinémas) :
    # jamais promu ; un compte déjà lu sous un autre nom n'est pas ajouté deux fois
    nb = Counter(v.get("instagram") for v in comptes.values() if v.get("instagram"))
    deja = {v.get("instagram") for n, v in comptes.items() if n.strip() in lus}
    bons = []
    for nom, v in comptes.items():
        h = v.get("instagram")
        if h in deja or nb[h] >= 3:
            continue
        if nom.strip() in lus or v.get("etat") != "ok" or (v.get("derniere_pub") or "") < lim or (v.get("score_dates") or 0) < 0.5:
            continue
        texte = " ".join(str(v.get(k) or "") for k in ("quartier", "bio", "nom_ig"))
        if nom.startswith("@") and not ig_comptes.RE_LOCAL.search(texte):
            continue  # compte mentionné : seulement s'il se dit à Montréal
        rang = 0 if PERIPHERIE.search(texte) else (2 if CENTRE.search(texte) else 1)
        bons.append((rang, -(v.get("pubs_30j") or 0), nom, v.get("instagram"), v.get("quartier") or ""))
        deja.add(h)
    bons.sort()
    choisis = bons[:AJOUTS_MAX]
    if choisis:
        f.write_text("\n".join(lignes + [f"# ajoutés par la découverte du {auj}"] + [c[2] for c in choisis]) + "\n")
    return choisis



def veille_lecture(auj: date) -> list[str]:
    """(25 déc. 2026, règle d'Alexandre) Un compte de la lecture quotidienne sans publication depuis 60 jours sort de
    la lecture et va dans outils/instagram/en_veille.md (liste gardée). Le recensement le revoit chaque mois ; s'il
    publie de nouveau, promouvoir() le remet dans la lecture. Après un an sans rien : éliminé (ig_comptes.inactifs)."""
    comptes = {n.strip(): v for n, v in json.loads((DOSSIER / "comptes.json").read_text()).items()}
    f = DOSSIER / "lecture.txt"
    lignes = f.read_text().splitlines()
    lim = (auj - timedelta(days=60)).isoformat()
    sortis = []
    garde = []
    for l in lignes:
        v = comptes.get(l.strip())
        if v and v.get("etat") == "ok" and v.get("derniere_pub") and v["derniere_pub"] < lim:
            sortis.append(l.strip())
            continue
        garde.append(l)
    if sortis:
        f.write_text("\n".join(garde) + "\n")
    lignes_md = ["# Comptes Instagram en veille (aucune publication récente)", "",
                 "Revus une fois par mois ; reviennent dans la lecture s'ils publient de nouveau ; "
                 "éliminés après un an sans publication.", "",
                 "| Lieu | Compte | Dernière publication | Inactif depuis | État |", "|---|---|---|---|---|"]
    for n, v in sorted(comptes.items(), key=lambda x: x[1].get("derniere_pub") or ""):
        if v.get("inactif_depuis") or str(v.get("etat", "")).startswith("éliminé"):
            lignes_md.append(f"| {n} | @{v.get('instagram')} | {v.get('derniere_pub') or '—'} | "
                             f"{v.get('inactif_depuis', '—')} | {v.get('etat')} |")
    (DOSSIER / "en_veille.md").write_text("\n".join(lignes_md) + "\n")
    return sortis

def main():
    auj = date.today()
    etat = json.loads(ETAT.read_text()) if ETAT.exists() else {}
    if os.environ.get("FORCER") != "1" and etat.get("derniere", "") > (auj - timedelta(days=JOURS_ENTRE)).isoformat():
        print("Découverte déjà faite cette semaine.")
        return
    ensembles, comptes_connus = connus()
    nouveaux, notes = [], []
    nouveaux += par_mentions(comptes_connus)
    notes.append(f"mentions Instagram : {len(nouveaux)}")
    if etat.get("osm", "") <= (auj - timedelta(days=28)).isoformat():
        try:
            o = osm(ensembles)
            nouveaux += o
            etat["osm"] = auj.isoformat()
            notes.append(f"OpenStreetMap : {len(o)}")
        except Exception as e:
            notes.append(f"OpenStreetMap en échec : {str(e)[:150]}")
    a = des_agendas(ensembles)
    nouveaux += a
    notes.append(f"lieux des agendas : {len(a)}")
    if nouveaux:
        with open(DOSSIER / "candidats.yaml", "a", encoding="utf-8") as f:
            f.write(f"# --- Découverte automatique du {auj} (outils/ig_decouverte.py)\n")
            for c in nouveaux:
                f.write("- " + json.dumps(c, ensure_ascii=False) + "\n")
    try:  # (24 déc.) site officiel des lieux au compte introuvable, par recherche web
        import ig_sites
        ig_sites.main()
        notes.append("recherche du site officiel des lieux au compte introuvable : faite")
    except Exception as e:
        notes.append(f"recherche des sites officiels en échec : {str(e)[:150]}")
    ig_comptes.main()  # trouve et vérifie les comptes (nouveaux d'abord vérifiés, anciens revus tous les 14 jours)
    choisis = promouvoir(auj)
    mis_en_veille = veille_lecture(auj)
    etat["derniere"] = auj.isoformat()
    ETAT.write_text(json.dumps(etat, ensure_ascii=False, indent=1))
    lignes = [f"# Découverte de nouvelles salles — {auj}", "", "Pistes : " + " ; ".join(notes), "",
              f"## Ajoutés à la lecture quotidienne ({len(choisis)})", ""]
    lignes += [f"- {nom} (@{h}) — {q or 'quartier inconnu'}" + (" — hors centre" if r == 0 else "")
               for r, _, nom, h, q in choisis]
    lignes += ["", f"## Sortis de la lecture, mis en veille ({len(mis_en_veille)}) — liste complète : en_veille.md", ""]
    lignes += [f"- {n}" for n in mis_en_veille]
    lignes += ["", f"## Nouvelles pistes ({len(nouveaux)})", ""] + [f"- {c['nom']} — {c.get('reference') or c.get('source_instagram')}" for c in nouveaux]
    (DOSSIER / "decouverte.md").write_text("\n".join(lignes) + "\n")
    print("\n".join(lignes[:40]))


if __name__ == "__main__":
    main()
