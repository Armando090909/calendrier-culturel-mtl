"""Collecte quotidienne : lit toutes les sources, nettoie, et écrit docs/data.json.

Lancement : python collecteur/collecte.py
Variables d'environnement (facultatives) :
  ANTHROPIC_API_KEY      clé pour lire les pages ordinaires avec l'IA (sinon ces sources sont sautées)
  PROPOSITIONS_CSV_URL   feuille Google publiée en CSV : événements proposés par le public
  CALENDRIERS_CSV_URL    feuille Google publiée en CSV : calendriers ajoutés par les salles
  CONTACT                courriel du projet, envoyé à OpenStreetMap avec les recherches d'adresse
"""
from __future__ import annotations

import collections
import json
import time
import os
import re
import unicodedata
import sys
import signal
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).parent))
import agenda  # noqa: E402
import autoentretien  # noqa: E402
import archives  # noqa: E402
import decouverte  # noqa: E402
import festivals as fest  # noqa: E402
import geo  # noqa: E402
import ia  # noqa: E402
import qualite  # noqa: E402
from connecteurs import CONNECTEURS, sauver_memoire, calendriers_soumis, heure_page, resume_page, telecharger, texte_page  # noqa: E402
import connecteurs  # noqa: E402
from normalisation import PAS_DES_SALLES, Lieux, classer, corriger_heure_festapp, dans_ile, dedoublonner, disciplines_aussi, est_non_culturel, raison_non_culturel, ajuster_discipline, hors_ile, plat, style_musique, doublons_du_jour, doublons_expos  # noqa: E402

RACINE = Path(__file__).resolve().parent.parent
SORTIE = RACINE / "docs" / "data.json"
RAPPORT = RACINE / "docs" / "rapport.json"
LIEUX = Path(__file__).parent / "lieux.json"
SOURCES = Path(__file__).parent / "sources.yaml"
CACHE = Path(__file__).parent / "cache"
VOCATION_SALLES = {"cabaret mado": "humour", "wiggle room": "humour", "comedy nest": "humour", "bordel comedie": "humour",
                   "le studio jazz": "musique", "upstairs": "musique", "diese onze": "musique", "balattou": "musique"}
MANUELS = Path(__file__).parent / "manuels.json"  # programmes saisis à la main
MTL = ZoneInfo("America/Toronto")

JEUNE = re.compile(r"\b\d+\s*(à|a|-)\s*\d+\s*ans\b|jeune public|famille|enfants|tout-petits|\(\d+\s*ans", re.I)


# Textes et images : on ne reprend que ce qu'on a le droit de reprendre.
SOURCES_CONSENTANTES = {"formulaire", "calendrier", "ville"}  # salles qui envoient leurs données ; Ville = licence CC-BY


def _propre(t: str, n: int) -> str:
    t = re.sub(r"<[^>]+>", " ", t or "")
    t = re.sub(r"\s+", " ", t).strip()
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def details(b: dict) -> dict:
    """Résumé, prix, billetterie et image, selon ce que la source permet."""
    out = {}
    src = b.get("source", "")
    desc = b.get("resume") or b.get("description") or ""
    if desc:
        # Résumés écrits par l'IA : courts et originaux. Descriptions fournies par la salle ou la Ville : extrait court.
        out["resume"] = _propre(desc, 260 if src in SOURCES_CONSENTANTES else 200)
    if b.get("prix"):
        out["prix"] = _propre(str(b["prix"]), 40)
    if b.get("billets", "").startswith("http"):
        out["billets"] = b["billets"]
    if b.get("image", "").startswith("http") and src in {"formulaire", "calendrier"}:
        out["image"] = b["image"]  # photos seulement quand la salle les fournit elle-même
    elif b.get("image", "").startswith("https://"):
        out["_image_src"] = b["image"]  # image des données structurées (ex. photo de l'artiste) : dernier recours, vérifiée
    return out


TYPES_LISIBLES = {"ville_csv": "données ouvertes", "ics": "calendrier iCal", "jsonld": "données structurées",
                  "gancio": "agenda Gancio", "page_ia": "page lue par l'IA", "auto": "calendrier soumis",
                  "propositions": "formulaire"}


RE_IMPRO = re.compile(r"(?i)\bimpro\b|improvis(?:ation|ed|ée?s?)\b(?! libre)|\bLIMM?\b|\bLNI\b|ligue d.impro|match d.impro")


def ecrire_liste_sources(conf: dict, rapport: list) -> None:
    """docs/sources.json : la liste publique des sources consultées, pour la page « Nos sources »."""
    par_nom = {r["source"]: r for r in rapport}
    liste = []
    for s in conf.get("sources", []):
        if not s.get("actif", True):
            continue
        brute = s.get("url") or ""  # certaines sources n'ont pas d'adresse (ex. rendez-vous hebdomadaires vérifiés)
        url = re.sub(r"\{[^}]+\}", "", brute).replace("?page=", "").rstrip("/?&") or brute
        r = par_nom.get(s["nom"], {})
        liste.append({"nom": s["nom"], "url": url, "type": TYPES_LISIBLES.get(s["type"], s["type"]),
                      "evenements": r.get("evenements", 0) + r.get("series", 0), "erreur": bool(r.get("erreur"))})
    (SORTIE.parent / "sources.json").write_text(json.dumps(liste, ensure_ascii=False, indent=1), encoding="utf-8")


_MOTS_EN = re.compile(r"(?i)\b(the|and|with|of|for|show|by|from|this|will|featuring|tickets|join us|your)\b")
_MOTS_FR = re.compile(r"(?i)\b(le|la|les|et|avec|des|du|une|un|pour|par|dans|est|sur|au|aux)\b")


# Sites qui refusent que leurs images s'affichent ailleurs (vérifié dans un vrai navigateur, 3 nov. 2026 :
# outils/verifier_affiches.py). On respecte ce refus : on ne copie pas leurs images, on cherche l'affiche ailleurs.
HOTES_BLOQUES = decouverte.HOTES_BLOQUES


def affiches_bloquees(elements: list[dict]) -> None:
    """Une affiche hébergée sur un site qui bloque l'affichage est remplacée par celle du même spectacle venant
    d'une autre source, ou retirée (pour ne pas montrer une case vide qui clignote)."""
    from urllib.parse import urlparse
    def hote(a):
        return urlparse((a or {}).get("url", "")).hostname or ""
    bonnes = {}
    for e in elements:
        a = e.get("affiche")
        if a and a.get("url") and hote(a) not in HOTES_BLOQUES:
            bonnes.setdefault(plat(e.get("titre", "")), a)
    remplacees = retirees = 0
    for e in elements:
        if hote(e.get("affiche")) in HOTES_BLOQUES:
            autre = bonnes.get(plat(e.get("titre", "")))
            if autre:
                e["affiche"] = autre
                remplacees += 1
            else:
                e.pop("affiche")
                retirees += 1
    print(f"Affiches bloquées par leur site : {remplacees} remplacées par une autre source, {retirees} retirées.")


AGREGATEURS = ("sorstu.ca", "songkick.com", "facebook.com", "eventbrite", "lepointdevente", "thepointofsale", "ticketpro",
               "ticketmaster", "evenko", "universe.com", "festapp", "://montreal.ca", "spectaculos", "askapunk", "ra.co",
               "bandsintown", "mtl.org", "caligram", "tourisme", "instagram.com", "linktr.ee", "google.", "billet", "ticket",
               "mpourmontreal", "funnation", "admission", "dice.fm", "showpass", "zeffy", "lepointdevente", "uqam.ca",
               "venuepilot", "tixr", "seetickets", "yapla", "eventzilla", "allevents", "meetup")


def images_des_salles(events: list[dict], aujourd, permises=None) -> None:
    """Événement sans aucune affiche : l'image de partage du site de la salle (son logo ou sa photo), étiquetée
    comme image de la salle. Le site de la salle est déduit des adresses de ses propres événements."""
    from collections import Counter
    from urllib.parse import urlparse
    f = CACHE / "images_salles.json"
    memo = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    hotes: dict[str, Counter] = {}
    for e in events:
        h = (urlparse(e.get("url", "")).hostname or "").replace("www.", "")
        if h and not any(a in "://" + h for a in AGREGATEURS) and e.get("lieu") not in ("", "Lieu à confirmer"):
            hotes.setdefault(e["lieu"], Counter())[h] += 1
    site = {lieu: c.most_common(1)[0][0] for lieu, c in hotes.items()}
    # un même site pour 4 salles ou plus : un diffuseur ou une ville, pas le site de la salle
    par_site = Counter(site.values())
    site = {l: h for l, h in site.items() if par_site[h] < 4}
    besoin = {e["lieu"] for e in events if not e.get("affiche") and not e.get("image") and e.get("lieu") in site}
    vieux = (aujourd - timedelta(days=30)).isoformat()
    lus = 0
    for lieu in sorted(besoin):
        h = site[lieu]
        m = memo.get(h)
        if (not m or m["le"] < vieux) and lus < (0 if RAPIDE else 60):
            lus += 1
            accueil = f"https://{h}/"
            try:
                html = telecharger(accueil, "text/html").text
            except Exception as exc:
                html = None
                if "403" in str(exc):
                    # refusée aux serveurs de GitHub : lue par le Pi à Montréal (pages_a_lire.json), reprise ici ensuite
                    connecteurs.BLOQUEES.add(accueil)
                    html = connecteurs.page_mac(accueil)
                    if html is None:
                        continue  # pas mémorisé : on réessaie demain, quand le Pi l'aura lue
            a = decouverte.affiche_page(html, accueil) if html else None
            memo[h] = {"image": a["url"] if a else None, "le": aujourd.isoformat()}
    n = 0
    # 9 nov. 2026 : l'image de la page d'accueil d'une salle montre souvent UN AUTRE spectacle (ex. Espace Le Vrai
    # Monde?) : seulement pour les salles dont l'image est vérifiée (logo, façade, la salle elle-même),
    # liste « images_de_salle » de sources.yaml
    permises = set(permises or [])
    for e in events:
        if not e.get("affiche") and not e.get("image") and e.get("lieu") in site and e.get("lieu") in permises:
            im = (memo.get(site[e["lieu"]]) or {}).get("image")
            if im and not decouverte.bloquee(im):
                e["affiche"] = {"url": im, "credit": site[e["lieu"]], "lien": f"https://{site[e['lieu']]}/", "salle": True}
                n += 1
    f.write_text(json.dumps(memo, ensure_ascii=False), encoding="utf-8")
    # la liste des pages à lire depuis Montréal inclut maintenant les sites de salles refusés
    (SORTIE.parent / "pages_a_lire.json").write_text(json.dumps(liste_pi(connecteurs.BLOQUEES, PAGES_PI), ensure_ascii=False),
                                                     encoding="utf-8")
    print(f"Images de salle : {n} événements sans affiche reçoivent l'image de leur salle ({lus} sites lus).")


def lieu_jsonld(html: str) -> dict:
    """Salle et adresse d'un événement d'après ses données schema.org (location.name, location.address)."""
    for bloc in re.findall(r'(?s)<script[^>]*ld\+json[^>]*>(.*?)</script>', html or ""):
        try:
            d = json.loads(bloc)
        except Exception:
            continue
        for x in (d if isinstance(d, list) else d.get("@graph", [d]) if isinstance(d, dict) else []):
            loc = x.get("location") if isinstance(x, dict) else None
            loc = loc[0] if isinstance(loc, list) and loc else loc
            if isinstance(loc, dict) and loc.get("name"):
                a = loc.get("address") or {}
                adr = a if isinstance(a, str) else ", ".join(str(a.get(k)) for k in ("streetAddress", "postalCode") if a.get(k))
                return {"lieu": str(loc["name"]).strip(), "adresse": adr}
    return {}


def liens_billets(html: str, page: str) -> list[str]:
    """Liens d'une page de spectacle qui mènent à la billetterie (texte ou adresse « billet », « ticket », « réserv »)."""
    from bs4 import BeautifulSoup
    from urllib.parse import urljoin
    out = []
    for a in BeautifulSoup(html or "", "html.parser").find_all("a", href=True):
        texte = a.get_text(" ", strip=True).lower()
        href = urljoin(page, a["href"])
        if not href.startswith("http") or "facebook.com" in href or "mailto:" in href \
                or re.search(r"(?i)mon-compte|my-account|/compte|account|login|connexion|panier|cart|abonn|subscri|carte-cadeau|gift", href):
            continue
        if re.search(r"billet|ticket|r[ée]serv|achet|acheter|buy", texte + " " + href.lower()) and href not in out:
            out.append(href)
    return out[:5]


def nettoyer_resumes(elements: list[dict]) -> None:
    """Résumés propres pour la section française : balises et entités HTML retirées, adresses web retirées,
    phrases automatiques de Songkick (« X at Y at 2026-… ») supprimées, résumés anglais traduits en français
    (l'original anglais devient resume_en)."""
    import html as _html
    for e in elements:
        r = e.get("resume")
        if not r:
            continue
        for _ in range(3):
            r = _html.unescape(r)
        r = re.sub(r"<[^>]*>", " ", r)
        r = re.sub(r"https?://\S+|\S*[?&]lang=\w+\S*", " ", r)
        r = re.sub(r"\s+", " ", r).strip(" -–|")
        # (10 déc. 2026) « Soirée … sans précision dans la page » : l'IA meublait au lieu de laisser vide
        if re.search(r"sans précision|la page ne (détaille|précise|donne|dit)|non précisée?s?\b|aucune (information|précision)|"
                     r"sans (autre )?(détail|information)", r, re.I):
            r = ""
        if re.match(r".+ at .+ at \d{4}-\d{2}-\d{2}", r) or len(r) < 8:
            e.pop("resume", None)
        else:
            e["resume"] = r
    f_fr = CACHE / "traductions_fr.json"
    memo = json.loads(f_fr.read_text(encoding="utf-8")) if f_fr.exists() else {}
    anglais = [e for e in elements if e.get("resume")
               and len(_MOTS_EN.findall(e["resume"])) >= 3 > len(_MOTS_FR.findall(e["resume"]))]
    a_faire = list(dict.fromkeys(e["resume"] for e in anglais if e["resume"] not in memo))[:(5 if ESSAI else 240)]  # le reste suit les jours suivants
    if a_faire and ia.disponible() and not RAPIDE:
        for i in range(0, len(a_faire), 60):
            part = a_faire[i:i + 60]
            try:
                for k, t in ia.traduire_lot(part, vers="fr").items():
                    memo[part[k]] = t
            except Exception as exc:
                print(f"Traduction vers le français en échec : {exc}")
    n = 0
    for e in anglais:
        t = memo.get(e["resume"])
        if t and t != e["resume"]:
            e["resume_en"], e["resume"] = e["resume"], t
            n += 1
    f_fr.write_text(json.dumps({e["resume_en"]: e["resume"] for e in anglais if e.get("resume_en")} |
                               {k: v for k, v in memo.items() if k in a_faire}, ensure_ascii=False), encoding="utf-8")
    print(f"Résumés : {n} résumés anglais traduits en français ; {len(anglais) - n} encore en anglais.")


def traduire_resumes(elements: list[dict]) -> None:
    """Version anglaise du site : chaque résumé reçoit sa traduction (resume_en), gardée en cache pour ne traduire
    que les nouveaux. Sans IA disponible, le site anglais affiche le résumé original."""
    f_tr = CACHE / "traductions_en.json"
    memo = json.loads(f_tr.read_text(encoding="utf-8")) if f_tr.exists() else {}
    a_faire = list(dict.fromkeys(e["resume"] for e in sorted(elements, key=lambda x: x.get("date") or x.get("debut") or "")
                                 if e.get("resume") and not e.get("resume_en") and e["resume"] not in memo))
    faits = 0
    if a_faire and ia.disponible() and not RAPIDE:
        from concurrent.futures import ThreadPoolExecutor
        # les plus proches d'abord (ordre du calendrier) ; au plus 1500 par jour, le reste suit le lendemain
        parts = [a_faire[i:i + 60] for i in range(0, min(len(a_faire), 5 if ESSAI else 600), 60)]  # 11 nov. 2026 : 1500 d'un coup dépassait le temps permis

        def un(part):
            try:
                return part, ia.traduire_lot(part)
            except Exception as exc:
                print(f"Traduction en échec : {exc}")
                return part, {}
        with ThreadPoolExecutor(4) as pool:
            for part, rep in pool.map(un, parts):
                for k, t in rep.items():
                    memo[part[k]] = t
                    faits += 1
    utiles = set()
    for e in elements:
        r = e.get("resume") or ""
        if r in memo:  # (7 déc. 2026) aussi quand l'élément a déjà son anglais : sinon le cache perdait la moitié de ses
            utiles.add(r)  # traductions à chaque collecte (1388 → 708) et l'IA les refaisait à l'enrichissement
        t = None if e.get("resume_en") else memo.get(r)
        if t and t != r:
            e["resume_en"] = t
    # le cache ne garde que les résumés encore au calendrier (plus les traductions du jour). (14 déc. 2026) Pas à la
    # publication rapide : ses résumés ne sont pas encore complétés, le tri vidait la moitié du cache (1187 → 576) et
    # l'enrichissement retraduisait ~400 résumés par l'IA chaque jour.
    garder = memo if RAPIDE else {k: v for k, v in memo.items() if k in utiles}
    f_tr.write_text(json.dumps(garder, ensure_ascii=False), encoding="utf-8")
    print(f"Traductions : {faits} nouveaux résumés traduits, {len(a_faire) - faits} restants ; "
          f"{sum(1 for e in elements if e.get('resume_en'))} éléments avec résumé anglais.")


class SourceTropLongue(Exception):
    pass


# Publication rapide (13 nov. 2026) : l'assemblage publie le site avec ce qui est déjà connu (lectures du jour, mémoires
# des heures, horaires, affiches, résumés), sans lire de nouvelles pages ni attendre d'enrichissement. L'enrichissement
# (COLLECTE_RAPIDE absent) passe ensuite, remplit les mémoires et republie : une étape lente ou en panne ne peut plus
# empêcher la mise en ligne.
RAPIDE = os.environ.get("COLLECTE_RAPIDE") == "1"
# Collecte d'essai (13 nov. 2026, .github/workflows/essai.yml) : chaque étape tourne, avec de tout petits budgets,
# pour attraper une erreur de code avant qu'elle touche la vraie collecte.
ESSAI = os.environ.get("COLLECTE_ESSAI") == "1"
BUDGETS_RESEAU = ("max_pages_ville", "max_pages_autre", "max_pages_heure", "max_pages_heure_nav", "max_pages_ia_champs",
                  "max_billetteries", "max_horaires_ia", "max_recherches_decouverte", "max_pages_fiche_propre")


def _trop_long(*_):
    raise SourceTropLongue("source abandonnée après 10 minutes sans fin de lecture")


# Événements en ligne (14 nov. 2026) : le champ « lieu » ou « ville » de la source le dit (« En ligne », « Zoom »,
# « Événement virtuel »), ou, faute de salle, la description parle d'une séance en ligne (pas d'une inscription en ligne).
_EN_LIGNE_LIEU = re.compile(r"^(en ligne|virtuel|virtuelle|evenement virtuel|evenement en ligne|virtual|virtual event|online|"
                            r"zoom|teams|microsoft teams|google meet|webinaire|webinar|visioconference|diffusion en ligne)\b")
_EN_LIGNE_TEXTE = re.compile(r"(?i)\b(sur zoom|via zoom|par zoom|zoom|microsoft teams|google meet|visioconf[ée]rence|webinaire|webinar|"
                             r"(conf[ée]rence|s[ée]rie|cycle|cours|atelier|s[ée]ance|rencontre|introduction|initiation|volet|[ée]pisode|"
                             r"discussion|causerie|lecture|formation|activit[ée]|[ée]v[ée]nement|panel|table ronde)s?\b[^.\n]{0,40}\b(en ligne|virtuel(le)?s?))\b")
_PAS_EN_LIGNE = re.compile(r"(?i)\b(inscri\w*|billet\w*|r[ée]serv\w*|achat|acheter|disponible\w*|formulaire|vente)\s+(est\s+|sont\s+)?(obligatoire\s+)?en ligne")


# Titres de remplacement écrits par l'IA quand la page ne donne pas le nom du spectacle (14 nov. 2026 : « Titre non
# indiqué sur la page » au Balcon, « Spectacle sans titre indiqué » au TNM) : une fiche sans titre n'informe pas.
TITRE_ABSENT = re.compile(r"(?i)^\s*[(«\[]?\s*((spectacle|[ée]v[ée]nement|concert|soir[ée]e|activit[ée]|film|pi[èe]ce)\s+)?"
                          r"(sans titre (indiqu[ée]|pr[ée]cis[ée]|connu)|titre (non |pas )?(indiqu[ée]|pr[ée]cis[ée]|connu|disponible|communiqu[ée])"
                          r"|titre inconnu|titre [àa] (venir|confirmer|d[ée]terminer)|title (not given|unknown|tba|tbd)"
                          r"|(sans titre|untitled)\s*$)")  # « Sans titre » seul (une œuvre peut s'appeler « Sans titre (…) »)


def en_ligne_selon_texte(texte: str) -> bool:
    return bool(_EN_LIGNE_TEXTE.search(_PAS_EN_LIGNE.sub(" ", texte or "")))


BLOQUEES_FICHE = ("zeffy.com", "ra.co", "facebook.com", "instagram.com", "ticketmaster", "eventbrite", "songkick.com",
                  "jambase.com", "bandsintown.com", "google.com", "apple.com", "mailto:", "tel:")


def _mots_titre(titre: str) -> list[str]:
    return [m for m in plat(titre).split() if len(m) >= 4 and m not in ("avec", "pour", "dans", "show", "live", "concert",
                                                                       "spectacle", "presente", "presents", "montreal")]


def liens_candidats(texte: str, liens: list[str], page: str, titre: str) -> list[str]:
    """Liens d'une page-liste qui mènent probablement à la fiche d'un événement : adresse qui reprend les mots du titre,
    puis les liens écrits juste après le titre dans le texte de la page (« Titre <https://…> »)."""
    mots = _mots_titre(titre)
    if not mots:
        return []
    out = []
    for u in liens:
        slug = plat(urlparse(u).path + " " + urlparse(u).query)
        if sum(1 for m in mots if m in slug) >= max(1, min(2, len(mots))):
            out.append(u)
    # Billetterie Tuxedo liée seulement par son accueil (ex. Espace GO → espacego.tuxedobillet.com/) : la page du
    # spectacle est …/main/<titre> (ex. …/main/ciseaux), où chaque représentation a son heure (19 nov. 2026)
    for u in liens:
        pu = urlparse(u)
        if pu.netloc.endswith("tuxedobillet.com") and pu.path.strip("/") in ("", "main"):
            out.append(f"{pu.scheme}://{pu.netloc}/main/{plat(titre).replace(' ', '-')}")
    t = texte
    mots_t = re.findall(r"\w+", titre)[:4]
    motif = r"\W{1,3}".join(re.escape(m) for m in mots_t) if mots_t else "$^"
    for m in re.finditer(motif, t, re.I):
        out += re.findall(r"<(https?://[^>\s]+)>", t[m.start():m.start() + 400])[:2]
    vus, res = set(), []
    for u in out:
        u = u.split("#")[0]
        if u and u not in vus and u.rstrip("/") != page.split("#")[0].rstrip("/") and not any(b in u for b in BLOQUEES_FICHE):
            vus.add(u)
            res.append(u)
    return res[:3]


def _page_trop_longue(*_):
    raise SourceTropLongue("page abandonnée après 150 s")


def _doublons_meme_salle(events: list[dict]) -> list[dict]:
    """22 nov. 2026 : 2e dédoublonnage, après les passages qui ajoutent des heures. Une fiche sans heure et la même avec son
    heure n'étaient pas reconnues (ex. « Class of 91… » au Turbo Haüs, du site de la salle et de la billetterie). Prudent :
    même jour, même salle exactement (jamais une salle vague comme « Bibliothèque »), et même spectacle selon
    meme_evenement. On garde la fiche qui a l'heure et on lui ajoute ce que l'autre savait de plus."""
    from normalisation import meme_evenement
    par = collections.defaultdict(list)
    for e in events:
        par[(e["date"], plat(e["lieu"]))].append(e)
    retires = set()
    for (_, lieu), L in par.items():
        if len(L) < 2 or lieu in ("lieu a confirmer", "en ligne") or len(lieu.split()) < 2:
            continue
        for i, a in enumerate(L):
            for b in L[i + 1:]:
                if id(a) in retires or id(b) in retires or not meme_evenement(a, b):
                    continue
                if a.get("heure") and b.get("heure") and a["heure"] != b["heure"]:
                    continue  # deux représentations
                g, r = (a, b) if (bool(a.get("heure")), bool(a.get("billets")), len(a.get("resume") or "")) >= \
                    (bool(b.get("heure")), bool(b.get("billets")), len(b.get("resume") or "")) else (b, a)
                for k in ("heure", "prix", "billets", "resume", "resume_en", "affiche", "image", "festival"):
                    if not g.get(k) and r.get(k):
                        g[k] = r[k]
                retires.add(id(r))
    if retires:
        print(f"Doublons de même salle retirés au 2e passage : {len(retires)}")
    return [e for e in events if id(e) not in retires]


def completer_par_fiche_propre(events: list[dict], reglages: dict) -> tuple[int, int]:
    f_fp = CACHE / "heures_fiches.json"
    memo = json.loads(f_fp.read_text(encoding="utf-8")) if f_fp.exists() else {}
    aujourd_ = date.today()
    limite = (aujourd_ + timedelta(days=int(reglages.get("jours_fiche_propre", 60)))).isoformat()
    par_url = collections.Counter(e["url"] for e in events)
    sans = sorted([e for e in events if not e.get("heure") and e["url"].startswith("http") and e["date"] <= limite
                   and not any(b in e["url"] for b in BLOQUEES_FICHE + ("://montreal.ca",))
                   and (par_url[e["url"]] >= 2 or e["date"] <= (aujourd_ + timedelta(days=7)).isoformat()
                        or urlparse(e["url"]).path.strip("/") in ("", "fr", "en", "evenements", "events",
                        "programmation", "calendrier", "spectacles", "agenda", "billetterie", "en/events", "fr/evenements"))],
                  key=lambda e: e["date"])
    listes: dict = {}
    trouvees, lues = 0, 0
    for e in sans:
        cle = e["url"].split("#")[0] + "|" + e["date"] + "|" + plat(e["titre"])[:40]
        r = memo.get(cle)
        recent = (aujourd_ - timedelta(days=2 if e["date"] <= (aujourd_ + timedelta(days=7)).isoformat() else 7)).isoformat()
        if isinstance(r, str):
            e["heure"] = r
            trouvees += 1
            continue
        if isinstance(r, dict) and r.get("le", "") >= recent:
            continue
        if lues >= int(reglages.get("max_pages_fiche_propre", 120)):
            continue
        h = None
        try:
            page = e["url"].split("#")[0]
            if page not in listes:
                lues += 1
                try:
                    html = telecharger(page, "text/html").text
                except Exception:
                    html = ""
                if len(texte_page(html, page)) < 400 if html else True:
                    html = connecteurs.page_rendue(page)
                soup = BeautifulSoup(html or "", "html.parser")
                liens = [urljoin(page, a["href"]) for a in soup.find_all("a", href=True)]
                listes[page] = (texte_page(html, page) if html else "", liens)
            texte, liens = listes[page]
            pt = plat(e["titre"])
            for u in liens_candidats(texte, liens, page, e["titre"]):
                if lues >= int(reglages.get("max_pages_fiche_propre", 120)):
                    break
                lues += 1
                try:
                    html2 = telecharger(u, "text/html").text
                except Exception:
                    html2 = ""
                if not html2 or plat(e["titre"])[:20] not in plat(BeautifulSoup(html2, "html.parser").get_text(" ")):
                    html2 = connecteurs.page_rendue(u)
                t2 = plat(BeautifulSoup(html2 or "", "html.parser").get_text(" "))
                mots = _mots_titre(e["titre"])
                if not (pt[:20] in t2 or (mots and sum(1 for m in mots if m in t2) >= max(1, (len(mots) + 1) // 2 + (len(mots) > 2)))):
                    continue  # page d'un autre spectacle
                h = heure_page(html2, e["date"])
                if not h and ia.disponible():
                    h = (ia.champs_page(e["titre"], e["date"], texte_page(html2, u)) or {}).get("heure")
                if h and h < "08:00":
                    h = None  # (20 nov. 2026) « 01:00 » pour un spectacle de Caf'Conc' : heure de fin ou erreur de lecture
                if h:
                    e["heure"] = h
                    trouvees += 1
                    if not e.get("billets"):
                        e["billets"] = u
                    break
        except Exception as exc:
            print(f"  fiche propre de « {e['titre'][:40]} » : {exc}")
            continue  # (19 nov. 2026) échec technique (navigateur, IA) : pas mémorisé, réessayé au prochain passage
        memo[cle] = h or {"le": aujourd_.isoformat()}
    f_fp.write_text(json.dumps(memo, ensure_ascii=False), encoding="utf-8")
    return trouvees, lues


def archiver_publication_precedente(sortie: Path, aujourd) -> int | None:
    """Les événements passés de la publication précédente (docs/data.json, encore intact à ce moment) rejoignent les
    archives du mois. Fonction à part (1er déc. 2026) : du 6 au 30 nov., une variable du même nom réutilisée plus
    haut dans main() l'avait vidée sans erreur visible. Renvoie le nombre d'ajouts (None : échec)."""
    try:
        precedente = json.loads(sortie.read_text(encoding="utf-8")) if sortie.exists() else None
        if not precedente:
            return 0
        n = archives.ajouter(precedente.get("events", []), aujourd.isoformat(), sortie.parent / "archives",
                             precedente.get("lieux"))
        print(f"Archives : {n} événements passés ajoutés.")
        return n
    except Exception as exc:
        print(f"Archives en échec : {exc}")
        return None


PAGES_PI: set = set()  # rempli dans main : pages des sources « par_le_pi », toujours en tête de liste
HOTES_INTERDITS = connecteurs.HOTES_INTERDITS  # jamais lus, même par le Pi (consigne)


def liste_pi(bloquees, prioritaires) -> list:
    """Liste envoyée au Pi : sans sites interdits, pages « par_le_pi » d'abord (le Pi lit au plus 150 pages)."""
    def ok(u):
        h = u.split("/")[2].lower() if u.count("/") >= 2 else ""
        return not any(h == d or h.endswith("." + d) for d in HOTES_INTERDITS)
    tout = {u for u in set(bloquees) | set(prioritaires) if ok(u)}
    return sorted(tout & set(prioritaires)) + sorted(tout - set(prioritaires))


def cumuler(nouveaux: list, anciens: list, auj: str, cle_date: str = "date", jours_max: int = 14) -> tuple:
    """Ajoute à la lecture les sorties à venir de la lecture précédente qui manquent (même titre + même date = déjà
    relue, la nouvelle lecture l'emporte). Une sortie absente des lectures depuis plus de « jours_max » jours est
    abandonnée (annulée pour de vrai). Pour les séries : cle_date="debut", et « à venir » = pas encore finie.
    Testé : test_cumul.py."""
    cles = {(plat(x.get("titre", ""))[:40], x.get(cle_date)) for x in nouveaux}

    def mots(t):
        return {m for m in plat(t).split() if len(m) > 2}
    par_date = {}
    for x in nouveaux:
        par_date.setdefault(x.get(cle_date), []).append(mots(x.get("titre", "")))

    def reformule(x):  # même sortie, titre reformulé par l'IA (« CELEBRATION - Le meilleur party » → « CELEBRATION »)
        m = mots(x.get("titre", ""))
        return bool(m) and any(len(m & k) >= max(1, min(len(m), len(k)) / 2) for k in par_date.get(x.get(cle_date), []))
    limite = (date.fromisoformat(auj) - timedelta(days=jours_max)).isoformat()
    gardees = []
    for x in anciens:
        fin = str(x.get("fin") or x.get(cle_date) or "")
        if fin < auj or (plat(x.get("titre", ""))[:40], x.get(cle_date)) in cles or reformule(x):
            continue
        absent = x.get("absent_depuis") or auj
        if absent < limite:
            continue
        gardees.append(dict(x, absent_depuis=absent))
    return nouveaux + gardees, len(gardees)


REJET_LOT_DEC_2026 = "2027-10-01"  # (11 déc. 2026, Alexandre) lot mis de côté en déc. 2026 : écarté en octobre 2027


def suivre_de_cote(etat: dict, nom: str, n: int, lue: bool, auj: date) -> str | None:
    """Sources lues mais vides (11 déc. 2026, demande d'Alexandre) : après 3 lectures vides sur au moins 14 jours, la
    source est mise de côté et relue toutes les 2 semaines ; un résultat la remet en lecture normale ; rien pendant un
    an : écartée pour toujours. Une page illisible (panne, refus) ne compte pas : elle n'a pas été lue. Testé :
    test_de_cote.py. Renvoie « de_cote », « revenue », « ecartee » ou None."""
    a = auj.isoformat()
    v = etat.get(nom)
    if n > 0:
        if v:
            etat.pop(nom)
            return "revenue" if v.get("de_cote") else None
        return None
    if not lue:
        return None
    v = etat.setdefault(nom, {"premier_vide": a, "vides": 0})
    v["vides"] = v.get("vides", 0) + 1
    v["derniere"] = a
    if not v.get("de_cote"):
        if v["vides"] >= 3 and (auj - date.fromisoformat(v["premier_vide"])).days >= 14:
            v["de_cote"] = a
            v["rejet_le"] = REJET_LOT_DEC_2026 if a <= "2026-12-31" else (auj + timedelta(days=365)).isoformat()
            return "de_cote"
    elif a >= v.get("rejet_le", "9999"):
        v["ecartee"] = a
        return "ecartee"
    return None


def de_cote_pas_due(v: dict | None, auj: date) -> bool:
    """Source mise de côté et relue il y a moins de 14 jours : pas relue aujourd'hui."""
    return bool(v and v.get("de_cote")) and (v.get("derniere") or "") > (auj - timedelta(days=14)).isoformat()


# (14 déc. 2026, triangulation du 13) salles hors de l'île souvent annoncées « Montréal » par les agrégateurs
SALLES_HORS_ILE = re.compile(r"\b(fonderie 1901|salle albert rousseau|"
                             r"salle louis frechette|salle octave cremazie|theatre manuvie|club dix30|maurice o bready|"
                             r"theatre le patriote|studio azrieli|zenith de saint eustache|le zenith)\b")


FESTIVALS_HORS_ILE = re.compile(r"\b(kaleidoscopes|quebec cite|sortirauquebec)\b")


def sans_heures_sorstu(events: list, rejeter=lambda *a: None) -> list:
    autres = {(plat(e["titre"])[:25], e["lieu"], e["date"]) for e in events if e.get("source") != "sorstu"}
    heures = {(plat(e["titre"])[:25], e["lieu"], e["date"], e.get("heure")) for e in events if e.get("source") != "sorstu"}
    out = []
    for e in events:
        k = (plat(e["titre"])[:25], e["lieu"], e["date"])
        if e.get("source") == "sorstu" and k in autres and k + (e.get("heure"),) not in heures:
            rejeter("séance sorstu à une heure que la salle ne donne pas", e)
            continue
        out.append(e)
    return out


def cle_resume(e: dict) -> str:
    return f"{plat(e.get('titre') or '')[:40]}|{e.get('date') or e.get('debut') or ''}|{plat(e.get('lieu') or '')}"


def completer_resumes_memoire(elements: list, memo: dict) -> int:
    n = 0
    for e in elements:
        if len((e.get("resume") or "").strip()) < 25 and memo.get(cle_resume(e)):
            e["resume"] = memo[cle_resume(e)]
            n += 1
    return n


def memoriser_resumes(elements: list, memo: dict, auj: str) -> None:
    for e in elements:
        if len((e.get("resume") or "").strip()) >= 25:
            memo[cle_resume(e)] = e["resume"]
    for k in [k for k in memo if "" < k.split("|")[1] < auj]:  # date passée : plus utile
        memo.pop(k, None)


def pages_du_pi(sources: list) -> set:
    """Pages que le Pi doit lire chaque nuit : toutes celles des sources « par_le_pi » (testé : test_pi.py)."""
    return {s["url"] for s in sources if s.get("par_le_pi") and "{" not in s.get("url", "")}



MOIS_FR = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
MOIS_EN = ["Jan.", "Feb.", "Mar.", "Apr.", "May", "Jun.", "Jul.", "Aug.", "Sep.", "Oct.", "Nov.", "Dec."]


def marquer_fermetures(events: list, expos: list, auj) -> int:
    """(25 déc. 2026) Fermetures vérifiées (collecteur/fermetures.yaml) : champ « ferme » {txt, en, dates, depuis,
    jusqua} sur les expositions et sorties du lieu. Rien n'est retiré. Testé : tests/test_fermetures.py."""
    f = Path(__file__).parent / "fermetures.yaml"
    if not f.exists():
        return 0
    regles = yaml.safe_load(f.read_text(encoding="utf-8")) or []
    n = 0
    def jour(d, en=False):
        d = date.fromisoformat(str(d))
        if en:
            return f"{MOIS_EN[d.month - 1]} {d.day}"
        return f"{'1er' if d.day == 1 else d.day} {MOIS_FR[d.month - 1]}"
    for r in regles:
        motif = re.compile(r["lieu"], re.I)
        dates = sorted(str(d) for d in r.get("dates") or [] if str(d) >= auj.isoformat())
        depuis, jusqua = r.get("depuis"), r.get("jusqua")
        if not dates and not depuis:
            continue
        if jusqua and str(jusqua) < auj.isoformat():
            continue
        for x in events + expos:
            if not motif.search(plat(x.get("lieu", ""))):
                continue
            debut, fin = x.get("debut", x.get("date")), x.get("fin", x.get("date"))
            if dates:
                touche = [d for d in dates if debut <= d <= fin]
                if not touche:
                    continue
                txt = "Fermé le " + " et le ".join(jour(d) for d in touche) + f" ({r['motif']})"
                en = "Closed " + " and ".join(jour(d, True) for d in touche)
                x["ferme"] = {"txt": txt, "en": en, "dates": touche}
            else:
                if fin < str(depuis):
                    continue
                txt = f"Fermé depuis le {jour(depuis)}" + (f" jusqu'au {jour(jusqua)}" if jusqua else "") + f" ({r['motif']})"
                en = f"Closed since {jour(depuis, True)}" + (f" until {jour(jusqua, True)}" if jusqua else "") + (
                    f" ({r['motif_en']})" if r.get("motif_en") else "")
                x["ferme"] = {"txt": txt, "en": en, "depuis": str(depuis), "jusqua": str(jusqua or "")}
            n += 1
    if n:
        connecteurs.DIAG.append(f"fermetures : {n} expositions ou sorties marquées « Fermé »")
    return n


def apres_minuit(events: list) -> int:
    """(26 déc. 2026, règle d'Alexandre) Une sortie qui commence entre minuit et 6 h appartient à la soirée de la
    veille : elle est rangée à la date de la veille, avec « nuit » (le site l'affiche « (dans la nuit) », en fin de
    soirée ; les liens d'agenda gardent la vraie date). Testé : tests/test_apres_minuit.py."""
    n = 0
    for e in events:
        h = e.get("heure") or ""
        if h and "00:00" <= h < "06:00" and not e.get("nuit"):
            e["date"] = (date.fromisoformat(e["date"]) - timedelta(days=1)).isoformat()
            e["nuit"] = True
            n += 1
    events.sort(key=lambda e: (e["date"], ("2" + e["heure"]) if e.get("nuit") else ("1" + (e.get("heure") or "99"))))
    return n


# (26 déc. 2026, demande d'Alexandre) La section Expositions garde l'art visuel, les performances et ce qu'on trouve
# dans les musées. Un spectacle à l'affiche plusieurs semaines (pièce, humour, danse, cirque) qui arrive classé
# « expo » retourne dans sa discipline ; le site en fait alors une entrée par jour. Testé : tests/test_expos_scene.py.
def _plat_expo(s):
    return unicodedata.normalize("NFD", s or "").encode("ascii","ignore").decode().lower()
XP_EXPO = re.compile(r"\bexposition|\bexpo\b|oeuvres?\b|artistes? (visuel|contemporain)|art contemporain|galerie|musee|installation|"
                  r"photograph|peinture|sculpture|video|image contemporaine|artefact|vestiges|collection|patrimoine|parcours|sentier|"
                  r"lumineu|interacti|immersi|projection architecturale")
XP_LIEU_EXPO = re.compile(r"musee|museum|galerie|gallery|centre d'art|vox|fonderie darling|phi\b|arsenal|bibliotheque|maison de la culture|"
                       r"centre d'histoire|chateau ramezay|pointe-a-calliere|biodome|planetarium|jardin botanique|insectarium|parc\b|plage")
XP_SCENE = [("humour", re.compile(r"spectacle d'humour|stand-up|humoriste|en rodage")),
         ("cirque", re.compile(r"\bcirque\b|acrobat")),
         ("danse", re.compile(r"\bdanse\b|choregraph|ballet|riverdance|danza")),
         ("jeune", re.compile(r"jeune public|pour les \d+ (a|à) \d+ ans|pour enfants|marionnette")),
         ("theatre", re.compile(r"\bpiece\b|mise en scene|comedie musicale|creation theatrale|dramaturg|recit conte|"
                                r"interpretee? par|spectacle"))]
XP_LIEU_SCENE = re.compile(r"theatre|salle |scene|espace go|licorne|maison theatre|centaur|tohu|place des arts|lion d'or|monument-national|"
                        r"usine c|duceppe|la chapelle|aux ecuries|denise-pelletier|centre pierre-peladeau|maisonneuve|wilfrid-pelletier")
XP_GENERIQUE = re.compile(r"^(.*\b(programmation|spectacles)\s*)$")

def reclasser_expo(x):
    """None = reste expo ; 'retirer' = entrée générique ; sinon la discipline de scène."""
    if x.get("festival") or (x.get("discipline") or "expo") != "expo":
        return None
    t = _plat_expo(x["titre"]); r = _plat_expo(x.get("resume") or ""); l = _plat_expo(x["lieu"])
    if XP_GENERIQUE.match(t) or re.search(r"- spectacles$", t):
        return "retirer"
    if XP_EXPO.search(t + " " + r) or XP_LIEU_EXPO.search(l):
        return None
    for disc, m in XP_SCENE:
        if m.search(t + " " + r) if disc != "theatre" else m.search(r):
            return disc
    if XP_LIEU_SCENE.search(l):
        return "theatre"
    return None


def reclasser_expos(expos: list) -> list:
    garde = []
    n = 0
    for x in expos:
        r = reclasser_expo(x)
        if r == "retirer":
            n += 1
            continue
        if r:
            x["discipline"] = r
            n += 1
        garde.append(x)
    if n:
        connecteurs.DIAG.append(f"expositions : {n} spectacles ramenés dans leur discipline (ou retirés si génériques)")
    return garde


RE_GRATUIT_DIT = re.compile(r"(?i)gratuit|\bfree\b|entr[ée]e libre|contribution volontaire|pay what|sans frais|libre d.acc[eè]s")
SOURCES_PRIX_SURS = {"ville", "formulaire", "galeries"}


def gratuit_douteux(events: list) -> int:
    """(26 déc. 2026, Alexandre) « Gratuit » faux (Hommage à Vienne, 100 $ et plus) : hors des sources sûres (Ville,
    formulaire), « Gratuit » n'est gardé que si la fiche le dit (titre ou résumé). Sinon le prix est effacé : mieux
    vaut pas de prix qu'un faux prix. Testé : tests/test_gratuit.py."""
    n = 0
    for e in events:
        if str(e.get("prix") or "").lower().startswith("gratuit") and e.get("source") not in SOURCES_PRIX_SURS \
                and not RE_GRATUIT_DIT.search(f"{e.get('titre', '')} {e.get('resume', '')} {e.get('resume_en', '')}"):
            e.pop("prix", None)
            n += 1
    if n:
        connecteurs.DIAG.append(f"prix : {n} « Gratuit » non confirmés par la fiche, effacés")
    return n

def main() -> int:
    conf = yaml.safe_load(SOURCES.read_text(encoding="utf-8"))
    reglages = conf.get("reglages", {})
    if ESSAI and not RAPIDE:
        reglages.update({k: 2 for k in BUDGETS_RESEAU + ("max_styles_ia", "max_artistes_ia")})
    if not RAPIDE:
        # Deux garde-fous (13 nov. 2026, enrichissement figé 1 h 50) : 1) toutes les 20 min, la pile d'appels est
        # écrite dans le journal (on voit où le programme travaille ou attend) ; 2) après 90 min, plus aucune nouvelle
        # page n'est lue (budgets mis à 0) : le site s'écrit avec ce qui est trouvé, avant la limite de 2 h de GitHub.
        import threading
        # (24 nov. 2026) l'écriture de la pile par faulthandler a fait planter l'enrichissement (« Segmentation
        # fault » au moment même de l'écriture, 20 min après le début) : remplacée par une version en Python, sans risque
        # (26 nov. 2026) attente par Event().wait et non time.sleep : les tests remplacent time.sleep par « rien »,
        # ce qui faisait tourner ce fil en boucle et planter la fin des tests (« Fatal Python error », code 134)
        def _pile():
            import traceback
            attente = threading.Event()
            while not attente.wait(20 * 60):
                pile = sys._current_frames().get(threading.main_thread().ident)
                if pile is not None:
                    print("Pile (programme principal, toutes les 20 min) :\n" + "".join(traceback.format_stack(pile)[-6:]), flush=True)
        threading.Thread(target=_pile, daemon=True).start()

        def _assez():
            reglages.update({k: 0 for k in BUDGETS_RESEAU})
            print("Temps : 90 min écoulées, plus de nouvelles pages ; le reste attendra la prochaine collecte.", flush=True)
        minuterie = threading.Timer(90 * 60, _assez)
        minuterie.daemon = True
        minuterie.start()
    if RAPIDE:
        reglages.update({k: 0 for k in BUDGETS_RESEAU})
        print("Publication rapide : seulement ce qui est déjà connu (l'enrichissement suit et republie).")
    aujourd = datetime.now(MTL).date()
    fin = aujourd + timedelta(days=int(reglages.get("horizon_jours", 60)))
    ua = f'CalendrierCulturelMTL/1.0 ({os.environ.get("CONTACT") or "contact non configuré"})'
    lieux = Lieux(json.loads(LIEUX.read_text(encoding="utf-8")) if LIEUX.exists() else {})
    ancien = json.loads(SORTIE.read_text(encoding="utf-8")) if SORTIE.exists() else None

    sources = [dict(s, cle_source=s.get("cle", "ia")) for s in conf.get("sources", []) if s.get("actif", True)]
    if os.environ.get("PROPOSITIONS_CSV_URL"):
        sources.append({"nom": "Formulaire : événements proposés", "type": "propositions",
                        "url": os.environ["PROPOSITIONS_CSV_URL"], "cle_source": "formulaire"})
    if os.environ.get("CALENDRIERS_CSV_URL"):
        try:
            sources += calendriers_soumis({"url": os.environ["CALENDRIERS_CSV_URL"]})
        except Exception as exc:
            print(f"Formulaire des calendriers illisible : {exc}")

    # Festivals : leurs programmations sont lues autour de leurs dates
    festivals = fest.charger(aujourd)
    try:
        n = fest.chercher_dates(festivals, aujourd, telecharger, texte_page)
        if n:
            print(f"Festivals : dates de {n} prochaine(s) édition(s) trouvées.")
    except Exception as exc:
        print(f"Recherche des dates de festivals en échec : {exc}")
    sources += fest.sources(festivals, aujourd)
    # Adresses réparées et sources découvertes automatiquement (collecteur/autoentretien.py)
    sources = autoentretien.appliquer(sources)

    bruts, series, rapport = [], [], []
    CACHE.mkdir(exist_ok=True)
    force = os.environ.get("TOUT_RELIRE") == "1"
    # Relire certaines sources aujourd'hui, hors de leurs jours habituels (14 nov. 2026) : outils/diag/relire.txt,
    # une ligne « AAAA-MM-JJ expression » (ex. « 2026-11-14 RIDM »). Seules les lignes datées d'aujourd'hui comptent.
    a_relire = []
    f_relire = Path(__file__).resolve().parent.parent / "outils" / "diag" / "relire.txt"
    if f_relire.exists():
        for ligne in f_relire.read_text(encoding="utf-8").splitlines():
            if ligne.startswith(aujourd.isoformat() + " "):
                a_relire.append(ligne.split(" ", 1)[1].strip())
    # Collecte en deux temps (11 nov. 2026) : ETAPE_COLLECTE=lecture lit les sources et garde chaque lecture en cache,
    # puis ETAPE_COLLECTE=assemblage bâtit le site à partir de ces lectures, sans relire. Chaque temps a sa propre limite
    # de durée : une lecture trop longue n'empêche plus la mise en ligne.
    etape = os.environ.get("ETAPE_COLLECTE", "")
    f_bloq = CACHE / "bloquees_lecture.json"
    if etape == "assemblage" and f_bloq.exists():
        connecteurs.BLOQUEES.update(json.loads(f_bloq.read_text(encoding="utf-8")))
    # (11 déc. 2026) les pages « par_le_pi » sont sur la liste du Pi à CHAQUE collecte, pas seulement les jours où
    # leur source est lue : sinon une collecte de relecture écrasait la liste et la Cinémathèque n'était plus lue
    # (1 film au calendrier, copie du Pi périmée)
    PAGES_PI.update(pages_du_pi(sources))
    connecteurs.BLOQUEES.update(pages_du_pi(sources))
    if os.environ.get("ESSAI_SOURCES"):  # collecte d'essai : quelques sources seulement (expression sur le nom)
        sources = [s for s in sources if re.search(os.environ["ESSAI_SOURCES"], s["nom"])]
    f_cote = CACHE / "sources_de_cote.json"
    try:
        de_cote = json.loads(f_cote.read_text(encoding="utf-8")) if f_cote.exists() else {}
    except ValueError:
        de_cote = {}
    changements_cote = []
    for i_src, s in enumerate(sources):
        print(f"→ {s['nom']} ({s['type']})")
        fichier_cache = CACHE / (re.sub(r"[^a-z0-9]+", "-", plat(s["nom"]))[:60] + ".json")
        if etape == "lecture" and i_src % 20 == 19:
            sauver_memoire(aujourd)  # une lecture interrompue garde ce que l'IA a déjà lu
        jours = s.get("jours_semaine")  # ex. [0, 3] = lundi et jeudi seulement (économise l'IA)
        deja_lue = False
        force_s = force or any(re.search(r, s["nom"]) for r in a_relire)
        if fichier_cache.exists() and not force_s:  # déjà lue aujourd'hui (collecte relancée) : pas relue
            try:
                deja_lue = json.loads(fichier_cache.read_text(encoding="utf-8")).get("date") == aujourd.isoformat()
            except ValueError:
                pass
        etat_cote = de_cote.get(s["nom"])
        if etat_cote and etat_cote.get("ecartee") and not force_s:
            rapport.append({"source": s["nom"], "evenements": 0, "series": 0, "erreur": None,
                            "note": f"écartée le {etat_cote['ecartee']} : rien trouvé pendant un an"})
            print(f"  écartée le {etat_cote['ecartee']} (rien pendant un an) : plus lue")
            continue
        pas_due = de_cote_pas_due(etat_cote, aujourd) and not force_s
        # (11 déc. 2026) l'assemblage ne lit jamais une source : sans lecture en cache, elle est passée. Avant, elle était
        # lue ici, le navigateur plantait (« Playwright Sync API inside the asyncio loop ») et ce plantage écrasait la
        # lecture (Bain Mathieu, Qu'en dit Raton?, La Mèche courte, Café Campus, Théâtre St-James… à 0)
        if etape == "assemblage" and not fichier_cache.exists():
            rapport.append({"source": s["nom"], "evenements": 0, "series": 0, "erreur": None, "note": "pas encore lue"})
            print("  pas de lecture en cache : passée (l'assemblage ne lit pas les sources)")
            continue
        if (etape == "assemblage" or deja_lue or pas_due or jours and aujourd.weekday() not in jours and not force_s) \
                and fichier_cache.exists():
            c = json.loads(fichier_cache.read_text(encoding="utf-8"))
            if c.get("date", "") < (aujourd - timedelta(days=14)).isoformat():  # lecture trop vieille : écartée
                c["evenements"], c["series"] = [], []
            bruts += c["evenements"]
            series += c["series"]
            rapport.append({"source": s["nom"], "evenements": len(c["evenements"]), "series": len(c["series"]),
                            "erreur": None, "note": f"repris du {c['date']}",
                            **({"diagnostic": c["diagnostic"]} if c.get("diagnostic") else {})})
            print(f"  repris du cache ({c['date']})")
            continue
        try:
            connecteurs.DIAG.clear()
            # garde-fou : une source qui ne répond plus (page ou navigateur bloqué) est abandonnée après 10 minutes,
            # et sa dernière lecture réussie est reprise, au lieu de bloquer toute la collecte
            signal.signal(signal.SIGALRM, _trop_long)
            signal.alarm(600)
            try:
                e, sr = CONNECTEURS[s["type"]](s, aujourd, fin)
            finally:
                signal.alarm(0)
            # Page momentanément illisible (ex. « 504 Gateway Time-out » de la billetterie) : on garde la dernière
            # lecture réussie de moins de 7 jours plutôt que de faire disparaître tous ses spectacles
            if not e and not sr and any("illisible" in d for d in connecteurs.DIAG) and fichier_cache.exists():
                c = json.loads(fichier_cache.read_text(encoding="utf-8"))
                if c.get("date", "") >= (aujourd - timedelta(days=7)).isoformat():
                    e, sr = c["evenements"], c["series"]
                    connecteurs.DIAG.append(f"page illisible : données du {c['date']} conservées")
                    print(f"  page illisible : données du {c['date']} conservées")
            # Chute brutale (20 nov. 2026, RIDM : 157 séances lues un jour, 31 le surlendemain, à cause d'une page devenue
            # trop longue) : quand une lecture donne moins de la moitié des sorties À VENIR de la lecture précédente,
            # on garde les sorties à venir de la lecture précédente qui manquent, au plus 7 jours, et on le signale.
            if fichier_cache.exists() and etape != "assemblage":
                try:
                    c = json.loads(fichier_cache.read_text(encoding="utf-8"))
                    auj_s = aujourd.isoformat()
                    a_venir = lambda L: [x for x in L if str(x.get("date") or x.get("fin") or "") >= auj_s]  # noqa: E731
                    av_e, av_s = a_venir(c.get("evenements", [])), a_venir(c.get("series", []))
                    n_av, n_nv = len(av_e) + len(av_s), len(a_venir(e)) + len(a_venir(sr))
                    garde_du = c.get("garde_du") or c.get("date", "")
                    # (6 déc. 2026) Sors-tu? : 2 pages-jours sur 14 illisibles par l'IA, 36 sorties disparues sans
                    # alerte (perte < 50 %). Une page en échec suffit maintenant pour garder la lecture précédente.
                    page_ko = any(d.startswith("IA en échec") for d in connecteurs.DIAG)
                    if n_av >= 4 and (n_nv < 0.5 * n_av or page_ko) \
                            and garde_du >= (aujourd - timedelta(days=7)).isoformat():
                        cles = {(plat(x.get("titre", ""))[:40], x.get("date") or x.get("debut")) for x in e + sr}
                        e = e + [x for x in av_e if (plat(x.get("titre", ""))[:40], x.get("date")) not in cles]
                        sr = sr + [x for x in av_s if (plat(x.get("titre", ""))[:40], x.get("debut")) not in cles]
                        connecteurs.DIAG.append(f"{'page en échec' if page_ko else 'chute brutale'} ({n_nv} au lieu de {n_av}) : sorties de la lecture du "
                                                f"{garde_du} conservées")
                        print(f"  CHUTE BRUTALE : {n_nv} sorties à venir au lieu de {n_av} ; lecture du {garde_du} conservée")
                        s["_garde_du"] = garde_du
                except (ValueError, KeyError):
                    pass
            # (11 déc. 2026) sources « cumuler » (cinémas lus par l'IA) : chaque lecture remplaçait la précédente, et
            # une séance à venir que l'IA ne relevait pas la 2e fois disparaissait (Cinémathèque, 3 déc. : 7 séances des
            # 4-5 déc. perdues). Les séances à venir de la lecture précédente restent, sauf si le même film est relu
            # le même jour (changement d'heure : la nouvelle lecture l'emporte).
            # (17 déc. 2026) étendu à toutes les pages lues par l'IA (Rideau Vert : « Glenn Gould » oublié à une
            # lecture et disparu), séries comprises ; une sortie absente de toutes les lectures 14 jours est abandonnée.
            cumul = s.get("cumuler", s.get("type") == "page_ia")
            if cumul and fichier_cache.exists() and etape != "assemblage" and (e or sr):
                try:
                    c = json.loads(fichier_cache.read_text(encoding="utf-8"))
                    if c.get("date", "") >= (aujourd - timedelta(days=21)).isoformat():
                        # (24 déc. 2026) Instagram : une soirée que la salle n'annonce plus disparaît vite (règle du
                        # 19 déc. : renouvelée à chaque lecture) ; et jamais de lien vers la doc de Meta (ancienne adresse)
                        jm = int(s.get("cumuler_jours", 14))
                        anciens = [dict(x, url="") if "developers.facebook.com" in (x.get("url") or "") else x
                                   for x in c.get("evenements", [])]
                        e, n_e = cumuler(e, anciens, aujourd.isoformat(), jours_max=jm)
                        sr, n_s = cumuler(sr, c.get("series", []), aujourd.isoformat(), cle_date="debut", jours_max=jm)
                        if n_e or n_s:
                            connecteurs.DIAG.append(f"cumul : {n_e} sorties et {n_s} séries à venir de la lecture du "
                                                    f"{c['date']} gardées")
                            print(f"  cumul : {n_e} sorties et {n_s} séries de la lecture du {c['date']} gardées")
                except (ValueError, KeyError):
                    pass
            # (10 déc. 2026) l'IA donne parfois la même adresse à plusieurs sorties différentes (ma.to : Lopez,
            # L'Euguélionne et Martine Delvaux renvoyaient au « salon du zine ») : l'adresse ne reste qu'à celle
            # dont le titre ressemble à l'adresse ; les autres renvoient à la page de la source.
            par_url = {}
            for x in e:
                if x.get("url") and x["url"] != s.get("url"):
                    par_url.setdefault(x["url"], set()).add(plat(x.get("titre", "")))
            for x in e:
                u = x.get("url")
                if u and len(par_url.get(u, ())) > 1:
                    slug = plat(urlparse(u).path.replace("-", " ").replace("/", " "))
                    mots = [m for m in plat(x.get("titre", "")).split() if len(m) >= 4]
                    if not mots or sum(m in slug for m in mots) < max(1, len(mots) // 2):
                        x["url"] = s.get("url") or u
            if s.get("festival"):
                # seulement ce qui tombe pendant le festival : le site d'un festival est parfois celui de la salle qui
                # l'organise (ex. les Sommets du cinéma d'animation sur cinematheque.qc.ca), qui annonce aussi le reste
                d1, d2 = s.get("fest_debut") or "", s.get("fest_fin") or ""
                for x in e + sr:
                    a = str(x.get("date") or x.get("debut") or "")[:10]
                    b = str(x.get("date") or x.get("fin") or a)[:10]
                    if not (d1 and d2 and a) or (a <= d2 and b >= d1):
                        x["festival"] = s["festival"]
            bruts += e
            series += sr
            rapport.append({"source": s["nom"], "evenements": len(e), "series": len(sr), "erreur": None,
                            **({"diagnostic": connecteurs.DIAG[:3]} if connecteurs.DIAG else {})})
            print(f"  {len(e)} événements, {len(sr)} séries")
            # (10 déc. 2026) une lecture vide est aussi enregistrée : sinon l'assemblage reprenait indéfiniment une
            # vieille lecture (LIM du 11 nov., Danse Danse du 10 nov.) comme si elle était fraîche
            if etape != "assemblage":
                lue = not any("illisible" in str(d) or str(d).startswith("IA en échec") for d in connecteurs.DIAG)
                ch = suivre_de_cote(de_cote, s["nom"], len(e) + len(sr), lue, aujourd)
                if ch:
                    changements_cote.append(f"{s['nom']} : {ch}")
                    print(f"  mise de côté : {ch}")
            if True:
                fichier_cache.write_text(json.dumps({"date": aujourd.isoformat(), "evenements": e, "series": sr,
                                                     "diagnostic": connecteurs.DIAG[:12],
                                                     **({"garde_du": s["_garde_du"]} if s.get("_garde_du") else {})},
                                                    ensure_ascii=False), encoding="utf-8")
        except Exception as exc:
            traceback.print_exc(limit=1)
            note = None
            if fichier_cache.exists():  # source en panne : on garde sa dernière lecture réussie, au plus 14 jours
                c = json.loads(fichier_cache.read_text(encoding="utf-8"))
                if c.get("date", "") >= (aujourd - timedelta(days=14)).isoformat():
                    bruts += c["evenements"]
                    series += c["series"]
                    note = f"en panne, données du {c['date']} conservées"
                else:  # (10 déc. 2026) la LIM « sans heure » venait d'une lecture du 11 nov. reprise chaque jour
                    note = f"en panne depuis le {c['date']} : données trop vieilles, écartées"
            rapport.append({"source": s["nom"], "evenements": 0, "series": 0, "erreur": str(exc)[:300], "note": note})

    if etape != "assemblage" and not os.environ.get("ESSAI_SOURCES"):
        f_cote.write_text(json.dumps(de_cote, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
        if changements_cote:
            print("Sources mises de côté / revenues / écartées : " + " ; ".join(changements_cote))
    if etape == "lecture":
        sauver_memoire(aujourd)
        if connecteurs.FORMULAIRE_RESUME or connecteurs.MODERATION:  # repris par l'assemblage (avis à juger)
            (CACHE / "formulaire_du_jour.json").write_text(json.dumps(
                {"date": aujourd.isoformat(), "resume": connecteurs.FORMULAIRE_RESUME, "tri": connecteurs.MODERATION},
                ensure_ascii=False), encoding="utf-8")
        f_bloq.write_text(json.dumps(sorted(connecteurs.BLOQUEES), ensure_ascii=False), encoding="utf-8")
        print(f"Lecture terminée : {len(bruts)} événements et {len(series)} séries en cache ; l'assemblage suit.")
        return 0

    # ---- Réparation automatique des sources devenues muettes (nouvelle adresse cherchée sur leur propre site)
    journal_rep = []
    try:
        etat_sante = json.loads((CACHE / "sante.json").read_text(encoding="utf-8")) if (CACHE / "sante.json").exists() else {}
        e_rep, s_rep, journal_rep = ([], [], []) if RAPIDE or ESSAI else autoentretien.reparer(
            sources, rapport, CONNECTEURS["page_ia"], connecteurs.page_rendue, telecharger, aujourd, fin,
            etat_sante.get("sources_ok", {}))
        bruts += e_rep
        series += s_rep
        for ligne in journal_rep:
            print(f"Réparation : {ligne}")
    except Exception as exc:
        print(f"Réparation automatique en échec : {exc}")

    # ---- Nettoyage
    nouveaux_lieux, geo_restants = [], int(reglages.get("max_geolocalisations", 40))
    geo_reessais, deja_reessayes = [int(reglages.get("max_relocalisations", 40))], set()  # salles connues sans position

    def lieu_canon(nom: str, adresse: str, ville: str) -> str | None:
        """Nom canonique de la salle, ou None si elle est hors de l'île."""
        nonlocal geo_restants
        nom = (nom or "").strip() or (adresse or "").split(",")[0].strip()
        if SALLES_HORS_ILE.search(plat(nom)):
            return None  # (14 déc. 2026, triangulation) salles hors de l'île que sorstu dit « Montréal »
        if _EN_LIGNE_LIEU.search(plat(nom)) or _EN_LIGNE_LIEU.search(plat(ville or "")):
            return "En ligne"  # 14 nov. 2026 : conférences en visio affichées « En ligne », plus « Lieu à confirmer »
        if not nom or plat(nom) in PAS_DES_SALLES:
            return ""
        m = re.fullmatch(r"@(-?[\d.]+),(-?[\d.]+)", nom)
        if m:  # seulement des coordonnées : la salle connue au même endroit (moins de 30 m), sinon « à confirmer »
            # (18 nov. 2026 : à 150 m, l'heure du conte de la Caserne 26 était placée au Cinéma au Cinoche, son voisin ;
            # « à confirmer », la fiche de la Ville lue par le Pi donne ensuite la vraie salle)
            return lieux.plus_proche(float(m.group(1)), float(m.group(2)), 0.03) or ""
        if hors_ile(nom, adresse, ville):
            return None
        c = lieux.trouver(nom)
        if c:
            # Salle connue mais jamais localisée (première recherche ratée) : on réessaie, avec l'adresse si on l'a
            ancien = lieux.data.get(c)
            if not (ancien or {}).get("lat") and geo_reessais[0] > 0 and c not in deja_reessayes \
                    and plat(c) not in PAS_DES_SALLES and c != "Lieu à confirmer":
                deja_reessayes.add(c)
                geo_reessais[0] -= 1
                connue = (ancien or {}).get("adresse", "") if isinstance(ancien, dict) else ""  # adresse notée dans lieux.json
                essais = ([f"{connue}, Montréal"] if connue else []) \
                    + ([f"{adresse}, Montréal"] if adresse and re.search(r"\d", adresse) else []) + [f"{c}, Montréal"]
                for requete in essais:
                    info = geo.localiser(requete, ua)
                    if info and not info.get("hors_ile") and dans_ile(info.get("lat"), info.get("lon")):
                        info["alias"] = (ancien or {}).get("alias", []) if isinstance(ancien, dict) else []
                        if connue:
                            info["adresse"] = connue
                        lieux.data[c] = info
                        print(f"  salle localisée au 2e essai : {c}")
                        break
            return c
        info = None
        if geo_restants > 0:
            geo_restants -= 1
            requete = f"{adresse}, Montréal" if adresse and re.search(r"\d", adresse) else f"{nom}, Montréal"
            info = geo.localiser(requete, ua)
            if info and info.get("hors_ile"):
                return None
            if info and not dans_ile(info.get("lat"), info.get("lon")):
                return None
        nom_propre = re.sub(r"\s*\(.*?\)\s*$", "", nom).strip() or nom
        nouveaux_lieux.append(nom_propre)
        return lieux.ajouter(nom_propre, info, alias=nom)

    # Fiches écartées (17 nov. 2026) : chaque règle note ce qu'elle retire, avec la raison, dans docs/rejets.json,
    # pour voir si une règle est trop sévère (petits lieux, activités bénévoles) ou trop permissive.
    rejets = collections.defaultdict(list)

    def rejeter(regle, x, detail=""):
        rejets[regle].append({"titre": x.get("titre", ""), "date": x.get("date") or f'{x.get("debut", "")} → {x.get("fin", "")}',
                              "lieu": x.get("lieu", ""), "url": x.get("url", ""), "source": x.get("source", ""),
                              **({"detail": detail} if detail else {})})

    events = []
    for b in bruts:
        try:
            d = date.fromisoformat(b["date"])
        except ValueError:
            continue
        if b["annule"] or d < aujourd or d > fin or not b["titre"]:
            if b["annule"] and aujourd <= d <= fin:
                rejeter("annulé selon la source", b)
            continue
        if est_non_culturel(b["titre"], b["categorie"]):
            rejeter("pas une sortie culturelle", b, raison_non_culturel(b["titre"], b["categorie"]))
            continue
        if TITRE_ABSENT.search(b["titre"]):
            rejeter("titre absent", b)
            continue
        # (21 déc. 2026, triangulation du 20) sorstu place à Montréal le festival Kaléidoscopes du Vieux-Québec
        if FESTIVALS_HORS_ILE.search(plat(b["titre"] + " " + (b.get("description") or "")[:500] + " " + (b.get("url") or ""))):
            rejeter("hors de l'île", b, "festival d'une autre ville : " + b["lieu"])
            continue
        # adresse de fiche non remplie par la source (« …/{mois_fr}-{annee}/{jour} ») : pas de lien
        if "{" in (b.get("url") or ""):
            b["url"] = ""
        lieu = lieu_canon(b["lieu"], b["adresse"], b["ville"])
        if lieu is None and b["source"] == "formulaire" and b["lieu"]:
            # Proposition déjà jugée (vous ou le tri automatique) : une adresse imprécise ne la fait pas disparaître
            print(f"  formulaire : lieu « {b['lieu']} » non confirmé sur l'île par la carte ; gardé quand même")
            lieu = b["lieu"].strip()
        if lieu is None:
            rejeter("hors de l'île", b, " · ".join(x for x in (b["lieu"], b["adresse"], b["ville"]) if x))
            continue
        if not lieu and en_ligne_selon_texte(b["titre"] + " \n " + (b.get("description") or "")):
            lieu = "En ligne"
        if not lieu and b["source"] == "sorstu":
            rejeter("Sors-tu sans salle (peut-être hors de Montréal)", b)
            continue  # Sors-tu? couvre tout le Québec et le Canada : sans salle, impossible de savoir si c'est à Montréal
        if b["discipline"] == "jeune":
            b["jeune_public"], b["discipline"] = True, ""
        disc = b["discipline"] if b["discipline"] in {"theatre", "musique", "danse", "cirque", "humour", "cinema", "lettres", "poesie", "conference", "atelier", "fete", "quiz", "social", "expo"} \
            else classer(b["titre"], b["categorie"], description=b.get("description", ""), defaut=b["discipline"])
        disc = ajuster_discipline(disc, b["titre"], b.get("description", ""), lieu or "")
        heure = b["heure"] if b["heure"] and re.fullmatch(r"\d{2}:\d{2}", b["heure"]) else None
        if "festapp.io" in (b["url"] or ""):
            heure = corriger_heure_festapp(b["date"], heure)
        e = {"date": b["date"], "heure": heure, "discipline": disc, "titre": b["titre"],
             "lieu": lieu or "Lieu à confirmer", "url": b["url"], "complet": bool(b["complet"]),
             "jeunePublic": bool(b["jeune_public"] or JEUNE.search(b["titre"])), "source": b["source"]}
        e.update(details(b))
        if b.get("aussi"):  # disciplines cochées en plus dans le formulaire
            e["aussi"] = [d for d in b["aussi"] if d != disc]
        if b.get("festival"):
            e["festival"] = b["festival"]
        e["_cat"] = b.get("categorie") or ""
        events.append(e)

    # Ville de Montréal : la salle, l'heure et la billetterie manquent souvent dans le fichier ouvert ; on lit la fiche
    # montreal.ca (une seule fois par page, mémoire cache/ville_pages.json), dates les plus proches d'abord.
    f_vp = CACHE / "ville_pages.json"
    memo_v = json.loads(f_vp.read_text(encoding="utf-8")) if f_vp.exists() else {}
    a_lire = sorted((e for e in events if e["source"] == "ville" and e["url"].startswith("http")
                     and (e["lieu"] == "Lieu à confirmer" or not e["heure"])), key=lambda e: e["date"])
    # Fiches lues depuis un ordinateur à Montréal (docs/mac/ville_mac.py) : montreal.ca refuse les serveurs de GitHub
    f_mac = CACHE / "ville_mac.json"
    mac = json.loads(f_mac.read_text(encoding="utf-8")) if f_mac.exists() else {}
    lues_v, fin_v, erreurs_v, par_mac, ville_refuse = 0, time.time() + 10 * 60, [], 0, False
    for e in a_lire:
        if e["url"] in mac:
            m = mac[e["url"]]
            faux = "".join(f'<script type="application/ld+json">{j}</script>' for j in m.get("jsonld", [])) \
                + (f'<a href="{m["billets"]}">Billetterie</a>' if m.get("billets") else "")
            det_mac = connecteurs.details_ville(faux, e["date"])
            if det_mac:
                par_mac += 1
                if e["lieu"] == "Lieu à confirmer" and det_mac.get("lieu"):
                    e["lieu"] = lieu_canon(det_mac["lieu"], det_mac.get("adresse", ""), "Montréal") or "Lieu à confirmer"
                if not e["heure"] and det_mac.get("heure"):
                    e["heure"] = det_mac["heure"]
                if not e.get("billets") and det_mac.get("billets"):
                    e["billets"] = det_mac["billets"]
                if not e.get("prix") and det_mac.get("prix"):
                    e["prix"] = det_mac["prix"]
                if not e.get("affiche") and not e.get("image") and det_mac.get("image"):
                    # image de la fiche de la Ville (format carré ou 16:9 de leur banque d'images), avec le crédit
                    im = det_mac["image"]
                    e["affiche"] = {"url": im.replace("w_1920,", "w_1000,"), "petit": im.replace("w_1920,", "w_240,"),
                                    "credit": "Ville de Montréal", "lien": e["url"]}
                if det_mac.get("statut"):
                    e["statut"] = det_mac["statut"]  # « annule » (retiré plus bas) ou « reporte » (affiché)
                continue
        det = memo_v.get(e["url"])
        if det and det.get("_err") and det.get("le") != aujourd.isoformat():
            det = None  # échec un autre jour : on réessaie
        if det is None and not ville_refuse and lues_v < int(reglages.get("max_pages_ville", 500)) and time.time() < fin_v:
            lues_v += 1
            try:
                det = memo_v[e["url"]] = connecteurs.details_ville(telecharger(e["url"], "text/html").text, e["date"])
                time.sleep(0.3)
            except Exception as exc:
                det = memo_v[e["url"]] = {"_err": str(exc)[:120], "le": aujourd.isoformat()}
                erreurs_v.append(str(exc)[:120])
                if len(erreurs_v) >= 15 and not any("_err" not in v for v in memo_v.values()):
                    # le site refuse tout : on cesse de lire ses pages aujourd'hui, MAIS on continue d'appliquer les fiches
                    # lues par l'ordinateur à Montréal (18 nov. 2026 : un « break » ici sautait 580 fiches du Pi,
                    # d'où 800 sorties sans heure après l'enrichissement)
                    ville_refuse = True
        if not det or det.get("_err"):
            continue
        if e["lieu"] == "Lieu à confirmer" and det.get("lieu"):
            e["lieu"] = lieu_canon(det["lieu"], det.get("adresse", ""), "Montréal") or "Lieu à confirmer"
        if not e["heure"] and det.get("heure"):
            e["heure"] = det["heure"]
        if not e.get("billets") and det.get("billets"):
            e["billets"] = det["billets"]
        if det.get("statut"):
            e["statut"] = det["statut"]
    f_vp.write_text(json.dumps(memo_v, ensure_ascii=False), encoding="utf-8")
    # Événements annoncés « annulé » par la Ville : retirés du calendrier
    annules = [e for e in events if e.get("statut") == "annule"]
    if annules:
        events[:] = [e for e in events if e.get("statut") != "annule"]
        print(f"Fiches de la Ville : {len(annules)} événements annulés retirés.")
    # Pages des sources refusées aux serveurs de GitHub (403), pour l'ordinateur à Montréal
    (SORTIE.parent / "pages_a_lire.json").write_text(json.dumps(liste_pi(connecteurs.BLOQUEES, PAGES_PI), ensure_ascii=False),
                                                     encoding="utf-8")
    # Liste des fiches encore incomplètes, pour l'ordinateur à Montréal (dates les plus proches d'abord)
    # (24 nov. 2026) aussi les expositions de la Ville sans salle : le Pi lit leur fiche, la salle revient seule
    _a_lire_v = [e["url"] for e in a_lire if (e["lieu"] == "Lieu à confirmer" or not e["heure"])
                 and e["url"] not in mac and "montreal.ca/evenements/" in e["url"]]
    _a_lire_v += [x["url"] for x in series
                  # (11 déc. 2026) aussi les salles données seulement par leurs coordonnées (« @45.5,-73.6 ») : ces
                  # expositions n'étaient jamais envoyées au Pi et ~40 étaient mises de côté chaque jour (salle inconnue)
                  if (not (x.get("lieu") or "").strip() or plat(x.get("lieu") or "") == "lieu a confirmer"
                      or (x.get("lieu") or "").strip().startswith("@"))
                  and "montreal.ca/evenements/" in (x.get("url") or "") and x["url"] not in mac]
    (SORTIE.parent / "ville_a_lire.json").write_text(json.dumps(list(dict.fromkeys(_a_lire_v)), ensure_ascii=False),
                                                     encoding="utf-8")
    notes = {"fiches_ville": {"lues": lues_v, "erreurs": len(erreurs_v), "exemples_erreurs": sorted(set(erreurs_v))[:3],
                              "completees_par_mac": par_mac,
                              "heures_trouvees": sum(1 for e in a_lire if e["heure"]),
                              "salles_trouvees": sum(1 for e in a_lire if e["lieu"] != "Lieu à confirmer")}}
    print(f"Fiches de la Ville : {notes['fiches_ville']}")
    # (15 déc. 2026) le formulaire est lu à l'étape « lecture » ; l'assemblage (autre machine) n'avait plus le tri et
    # l'avis « Proposition à juger » n'était jamais envoyé. La lecture le garde ici, l'assemblage le reprend.
    f_form = CACHE / "formulaire_du_jour.json"
    if not (connecteurs.FORMULAIRE_RESUME or connecteurs.MODERATION) and f_form.exists():
        try:
            fj = json.loads(f_form.read_text(encoding="utf-8"))
            if fj.get("date") == aujourd.isoformat():
                connecteurs.FORMULAIRE_RESUME.update(fj.get("resume") or {})
                connecteurs.MODERATION.extend(fj.get("tri") or [])
                # l'avis est envoyé une seule fois : la lecture suivante du jour réécrit le fichier (nouveau = False)
                fj["tri"] = [dict(x, nouveau=False) for x in fj.get("tri") or []]
                f_form.write_text(json.dumps(fj, ensure_ascii=False), encoding="utf-8")
        except ValueError:
            pass
    if connecteurs.FORMULAIRE_RESUME:
        notes["formulaire"] = connecteurs.FORMULAIRE_RESUME
    if connecteurs.MODERATION:
        notes["formulaire_tri"] = connecteurs.MODERATION
        print(f"Formulaire, tri automatique : {connecteurs.MODERATION}")

    # Salles dont on connaît la vocation : un spectacle « autre » y prend la discipline de la salle
    for e in events:
        if e["discipline"] == "autre":
            l = plat(e["lieu"])
            for k, v in VOCATION_SALLES.items():
                if k in l:
                    e["discipline"] = v
                    break

    # Les « autre » : on lit la page de l'événement (le titre seul ne suffit pas, ex. « Marcia », « Feu Toute! »),
    # on reclasse avec sa description, puis l'IA tranche les cas qui restent, si elle est disponible.
    # (20 nov. 2026) mémoire des classements par l'IA : la publication rapide les applique tout de suite (avant,
    # une trentaine de sorties restaient « Autre » sur le site jusqu'à l'enrichissement)
    f_cl = CACHE / "classes_ia.json"
    memo_cl = json.loads(f_cl.read_text(encoding="utf-8")) if f_cl.exists() else {}
    cle_cl = lambda e: plat(e["titre"])[:60] + "|" + plat(e["lieu"])  # noqa: E731
    for e in events:
        if e["discipline"] == "autre" and memo_cl.get(cle_cl(e)) not in (None, "autre"):
            e["discipline"] = memo_cl[cle_cl(e)]
    autres = [e for e in events if e["discipline"] == "autre"]
    lus = 0
    for e in autres[:int(reglages.get("max_pages_autre", 80))]:
        if not e["url"].startswith("http"):
            continue
        try:
            resume = resume_page(telecharger(e["url"], "text/html").text)
            lus += 1
        except Exception:
            continue
        e["_extrait"] = resume
        d2 = classer(e["titre"], "", description=resume)
        if d2 != "autre":
            e["discipline"] = d2
    restants = [e for e in autres if e["discipline"] == "autre"]
    if restants and ia.disponible():
        try:
            lot = [{"titre": e["titre"], "lieu": e["lieu"],
                    "extrait": (f"(festival : {e['festival']}) " if e.get("festival") else "") + e.get("_extrait", "")}
                   for e in restants]
            for i, disc in ia.classer_lot(lot).items():
                if 0 <= i < len(restants):
                    restants[i]["discipline"] = disc
                    memo_cl[cle_cl(restants[i])] = disc
            f_cl.write_text(json.dumps(memo_cl, ensure_ascii=False), encoding="utf-8")
        except Exception as exc:
            print(f"Classement IA en échec : {exc}")
    # Encore « autre » mais rattaché à un festival : la discipline principale du festival (Casteliers → théâtre)
    disc_fest = {f["id"]: (f.get("disciplines") or [""])[0] for f in festivals}
    for e in events:
        if e["discipline"] == "autre" and disc_fest.get(e.get("festival") or ""):
            e["discipline"] = disc_fest[e["festival"]]
    for e in events:
        e.pop("_extrait", None)
    print(f"« Autre » : {len(autres)} à préciser, {lus} pages lues, {sum(e['discipline'] == 'autre' for e in events)} restent.")

    # Heures manquantes : on lit la page de l'événement (gratuit, sans IA). Songkick n'affiche pas d'heure,
    # mais le même concert trouvé sur le site de la salle (avec l'heure) remplace celui de Songkick au dédoublonnage.
    def completer_heures(events):
        """Heures manquantes lues sur la page de chaque événement (sans IA). Renvoie (sans heure, pages lues, rendues)."""
        f_heures = CACHE / "heures.json"
        memo = json.loads(f_heures.read_text(encoding="utf-8")) if f_heures.exists() else {}
        sans = [e for e in events if not e["heure"] and e["url"].startswith("http")
                and not any(d in e["url"] for d in reglages.get("sites_sans_heure", []))]
        # Mémoire par page ET par date (une page peut lister plusieurs représentations). Une page sans heure trouvée est
        # relue dans le navigateur (heure souvent affichée par JavaScript), puis réessayée après 7 jours.
        lues, rendues, vieux_h = 0, 0, (aujourd - timedelta(days=7)).isoformat()
        # (19 nov. 2026) les plus proches d'abord ; Songkick lu aussi (sa fiche donne souvent l'heure ou l'ouverture des portes)
        for e in sorted(sans, key=lambda x: x["date"]):
            cle = e["url"] + "|" + e["date"]
            v = memo.get(cle)
            if isinstance(v, str):
                e["heure"] = v
                continue
            proche = e["date"] <= (aujourd + timedelta(days=7)).isoformat()
            if isinstance(v, dict) and v.get("le", "") >= ((aujourd - timedelta(days=2)).isoformat() if proche else vieux_h):
                continue  # cherchée récemment, sans succès (cette semaine : relue aux 2 jours)
            if lues >= int(reglages.get("max_pages_heure", 300)):
                continue
            try:
                try:
                    h = heure_page(telecharger(e["url"], "text/html").text, e["date"])
                except Exception:
                    h = None  # page refusée (403) ou en panne : le navigateur peut quand même l'afficher
                lues += 1
                if not h and rendues < int(reglages.get("max_pages_heure_nav", 60)):
                    rendues += 1
                    h = heure_page(connecteurs.page_rendue(e["url"]), e["date"])
                memo[cle] = h or {"le": aujourd.isoformat()}
                if h:
                    e["heure"] = h
                time.sleep(0.5)
            except Exception:
                memo[cle] = {"le": aujourd.isoformat()}
                continue
        # anciennes entrées (clé = page seule) : retirées
        memo = {k: v for k, v in memo.items() if "|" in k}
        f_heures.write_text(json.dumps(memo, ensure_ascii=False), encoding="utf-8")
        return sans, lues, rendues

    sans, lues, rendues = completer_heures(events)

    # Dernier recours, automatique : Claude lit la page des fiches encore sans heure ou sans salle (au plus 80 par nuit,
    # chaque page une seule fois par date ; Ville et Songkick exclues, leurs pages ne le disent pas ou sont bloquées)
    f_ia = CACHE / "champs_ia.json"
    memo_ia = json.loads(f_ia.read_text(encoding="utf-8")) if f_ia.exists() else {}
    corriges_ia, lus_ia = 0, 0
    if ia.disponible():
        # (19 nov. 2026) les plus proches d'abord : la limite de pages par nuit ne doit pas laisser de côté cette semaine
        semaine = (aujourd + timedelta(days=7)).isoformat()
        il_y_a_2j = (aujourd - timedelta(days=2)).isoformat()
        for e in sorted(events, key=lambda x: x["date"]):
            if (e["heure"] and e["lieu"] != "Lieu à confirmer") or not e["url"].startswith("http") \
                    or any(d in e["url"] for d in ("://montreal.ca", "songkick.com", "facebook.com", "instagram.com")):
                # (15 nov. 2026 : « ://montreal.ca » et non « montreal.ca », qui écartait aussi calendrier.umontreal.ca)
                continue
            cle = e["url"] + "|" + e["date"]
            r = memo_ia.get(cle)
            if r is not None and (r.get("_err") or (not r.get("heure") and not r.get("v"))):
                r = None  # échec technique, ou lu avant la 2e version (navigateur, heures d'ouverture) : on réessaie
            if r is not None and e["lieu"] == "Lieu à confirmer" and not r.get("lieu") and r.get("v", 0) < 4:
                r = None  # salle introuvable : relu dans le navigateur (3e version), puis données schema.org (4e)
            if r is not None and not e["heure"] and not r.get("heure") and e["date"] <= semaine and r.get("le", "") < il_y_a_2j:
                r = None  # (19 nov. 2026) cette semaine : l'heure est souvent ajoutée tard par la salle, on relit aux 2 jours
            if r is None and lus_ia < int(reglages.get("max_pages_ia_champs", 80)):
                lus_ia += 1
                print(f"  IA fiche {lus_ia} : {e['url'][:110]}", flush=True)  # (24 nov. 2026) pour repérer une page qui bloque
                try:
                    _ancien = signal.signal(signal.SIGALRM, _page_trop_longue)  # (24 nov. 2026) une page ne bloque plus la nuit
                    signal.alarm(150)
                    try:
                        html = telecharger(e["url"], "text/html").text
                    except Exception:
                        html = ""
                    texte = texte_page(html, e["url"]) if html else ""
                    if len(texte) < 400 or e["lieu"] == "Lieu à confirmer":  # page en JavaScript, refusée, ou salle à trouver
                        html = connecteurs.page_rendue(e["url"])
                        texte = texte_page(html, e["url"])
                    # page-liste : seulement le passage autour du titre (sinon réponse tronquée « sans JSON lisible »,
                    # ou l'heure d'un autre spectacle de la liste)
                    mots_t = re.findall(r"\w+", e["titre"])[:4]
                    m_t = re.search(r"\W{1,3}".join(re.escape(m) for m in mots_t), texte, re.I) if mots_t else None
                    if m_t and len(texte) > 6000:
                        texte = texte[max(0, m_t.start() - 1500):m_t.start() + 2500]
                    r = dict(ia.champs_page(e["titre"], e["date"], texte) or {}, v=4, le=aujourd.isoformat())
                    if not r.get("lieu"):  # la salle est souvent dans les données schema.org de la page (ex. UdeM)
                        r.update({k: v for k, v in lieu_jsonld(html).items() if v})
                    memo_ia[cle] = r
                except Exception as exc:
                    r = memo_ia[cle] = {"_err": str(exc)[:80], "le": aujourd.isoformat()}
                finally:
                    signal.alarm(0)
                    signal.signal(signal.SIGALRM, _ancien)
            if not r or r.get("_err"):
                continue
            if not e["heure"] and r.get("heure"):
                e["heure"] = r["heure"]
                corriges_ia += 1
            if e["lieu"] == "Lieu à confirmer" and r.get("lieu"):
                e["lieu"] = lieu_canon(r["lieu"], r.get("adresse", ""), "Montréal") or "Lieu à confirmer"
                corriges_ia += 1
        f_ia.write_text(json.dumps(memo_ia, ensure_ascii=False), encoding="utf-8")
    print(f"Fiches complétées par l'IA : {corriges_ia} champs ({lus_ia} pages lues).")

    # Fiche propre de l'événement (19 nov. 2026) : quand l'adresse est la page-liste de la salle (« leredroom.com/evenements/ »,
    # « cldv.ca/fr/ »…), l'heure n'y est souvent pas, mais la liste mène à la page de l'événement (ou à sa billetterie) où elle
    # est. On cherche ce lien (adresse qui reprend le titre, ou lien qui suit le titre dans la liste), on vérifie que la page
    # trouvée parle bien du même spectacle (titre présent), puis on y lit l'heure. Priorité aux 7 prochains jours.
    try:
        n_fp, lues_fp = completer_par_fiche_propre(events, reglages)
        print(f"Heures par la fiche propre de l'événement : {n_fp} trouvées ({lues_fp} pages lues).")
    except Exception as exc:
        print(f"Heures par la fiche propre en échec : {exc}")

    # Heures par la billetterie (11 nov. 2026) : une billetterie affiche forcément l'heure de la représentation.
    # 1) dans l'adresse elle-même (Tuxedo : …/voyage-voyage/20261111200000 = le 11 nov. à 20 h) ;
    # 2) sinon la page de billetterie lue (navigateur si besoin), puis par Claude. Au plus 80 pages par nuit.
    f_bil = CACHE / "heures_billetterie.json"
    memo_b = json.loads(f_bil.read_text(encoding="utf-8")) if f_bil.exists() else {}
    # (20 nov. 2026, équipe : « la billetterie corrige ces erreurs pratiquement au complet ») : la billetterie sert aussi
    # à trouver la SALLE ; les 7 prochains jours d'abord ; échec technique réessayé le lendemain, « rien trouvé » relu aux
    # 2 jours pour cette semaine (la salle ajoute souvent l'heure tard).
    trouvees_b, lues_b, salles_b = 0, 0, 0
    BLOQUEES_BIL = ("zeffy.com", "ra.co", "facebook.com", "instagram.com", "ticketmaster", "eventbrite")
    semaine_b = (aujourd + timedelta(days=7)).isoformat()
    for e in sorted(events, key=lambda x: x["date"]):
        manque_h, manque_l = not e["heure"], e["lieu"] == "Lieu à confirmer"
        if not (manque_h or manque_l):
            continue
        # (20 nov. 2026) la page de l'événement peut ELLE-MÊME être la billetterie (lepointdevente, Tuxedo…) : lue aussi
        liens = list(dict.fromkeys(u for u in [e.get("billets") or "", *(e.get("_autres_urls") or []), e["url"]]
                                   if u.startswith("http") and not any(b in u for b in BLOQUEES_BIL + ("://montreal.ca",))))
        for u in liens:
            m = re.search(r"/(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})\d{2}/?(?:\?|$)", u)
            if manque_h and m and f"{m[1]}-{m[2]}-{m[3]}" == e["date"] and 8 <= int(m[4]) <= 23:
                e["heure"] = f"{m[4]}:{m[5]}"
                trouvees_b += 1
                manque_h = False
                if not manque_l:
                    break
            cle = u + "|" + e["date"]
            r = memo_b.get(cle)
            if r is not None and (
                    (r.get("_err") and r.get("le", "") < aujourd.isoformat())
                    or (manque_l and "lieu" not in r)
                    or (not r.get("heure") and not r.get("_err") and e["date"] <= semaine_b
                        and r.get("le", "") < (aujourd - timedelta(days=2)).isoformat())):
                r = None
            if r is None and lues_b < int(reglages.get("max_billetteries", 150)):
                lues_b += 1
                try:
                    try:
                        html = telecharger(u, "text/html").text
                    except Exception:
                        html = ""
                    h = heure_page(html, e["date"]) if html else None
                    if not h or len(texte_page(html, u)) < 400:
                        html = connecteurs.page_rendue(u)
                        h = h or heure_page(html, e["date"])
                    lj = lieu_jsonld(html)
                    champs = {}
                    if (not h or not lj.get("lieu")) and ia.disponible():
                        champs = ia.champs_page(e["titre"], e["date"], texte_page(html, u)) or {}
                    h = h or champs.get("heure") or None
                    if h and h < "08:00":
                        h = None
                    r = {"heure": h, "lieu": lj.get("lieu") or champs.get("lieu") or "",
                         "adresse": lj.get("adresse") or champs.get("adresse") or "", "le": aujourd.isoformat()}
                except Exception as exc:
                    r = {"_err": str(exc)[:80], "le": aujourd.isoformat()}
                memo_b[cle] = r
            if not r or r.get("_err"):
                continue
            if manque_h and r.get("heure"):
                e["heure"] = r["heure"]
                trouvees_b += 1
                manque_h = False
            if manque_l and r.get("lieu"):
                nouveau = lieu_canon(r["lieu"], r.get("adresse", ""), "Montréal")
                if nouveau:
                    e["lieu"] = nouveau
                    salles_b += 1
                    manque_l = False
            if not (manque_h or manque_l):
                break
    f_bil.write_text(json.dumps(memo_b, ensure_ascii=False), encoding="utf-8")
    print(f"Billetterie : {trouvees_b} heures et {salles_b} salles trouvées ({lues_b} pages lues).")
    print(f"Heures : {len(sans)} événements sans heure, {lues} pages lues ({rendues} dans le navigateur), "
          f"{sum(1 for e in sans if e['heure'])} heures trouvées.")

    # Plusieurs disciplines possibles (ex. une performance : théâtre ET danse)
    for e in events:
        if e["discipline"] in ("expo", "cinema", "lettres", "poesie", "conference", "atelier", "fete", "quiz", "humour") or e.get("aussi"):
            continue
        e["discipline"], aussi = disciplines_aussi(e["titre"], e.get("resume", ""), e["discipline"], e["lieu"])
        if aussi:
            e["aussi"] = aussi

    # Affiches fournies à la main (collecteur/affiches.yaml → docs/affiches/)
    f_aff = Path(__file__).parent / "affiches.yaml"
    for a in (yaml.safe_load(f_aff.read_text(encoding="utf-8")) or []) if f_aff.exists() else []:
        for e in events:
            if e["date"] == str(a["date"]) and plat(a["titre_contient"]) in plat(e["titre"]):
                if a.get("image"):
                    e["image"] = "https://ccmtl.ca/" + a["image"]
                if a.get("aussi"):
                    e["aussi"] = list(dict.fromkeys([*(e.get("aussi") or []), *[d for d in a["aussi"] if d != e["discipline"]]]))[:2]

    # Improvisation (LNI, LIM, ligues de bar) : Humour et cabaret, et aussi Théâtre.
    # (6 déc. 2026, Alexandre) la LIMM : des musiciens qui improvisent ; Musique et Théâtre, jamais Humour
    for e in events:
        if re.search(r"(?i)\bLIMM\b|impro\w* musical", e["titre"]):
            e["discipline"], e["aussi"] = "musique", ["theatre"]
            continue
        if e["discipline"] in ("theatre", "humour", "autre") and RE_IMPRO.search(e["titre"]):
            aussi = [d for d in (e.get("aussi") or []) if d not in ("humour", "theatre")]
            e["discipline"], e["aussi"] = "humour", (["theatre"] + aussi)[:2]

    # Ciné-concert, ciné-piano, projection avec musique en direct : Musique ET Cinéma
    for e in events:
        if re.search(r"(?i)ciné[- ]?(piano|concert|musique)|cine[- ]?concert|film[- ]concert", e["titre"]):
            autre = "cinema" if e["discipline"] == "musique" else "musique" if e["discipline"] == "cinema" else None
            if autre and autre not in (e.get("aussi") or []):
                e["aussi"] = ([autre] + (e.get("aussi") or []))[:2]

    # Jeune public : catégorie à part entière (la discipline d'origine est gardée dans « sous »)
    for e in events:
        # (18 déc. 2026, Alexandre) TOHU : le cirque reste du cirque, même pour toute la famille (« Jeune public » en plus)
        if e["jeunePublic"] and plat(e.get("lieu") or "") in ("tohu", "la tohu"):
            e["discipline"] = "cirque"
            e["aussi"] = (["jeune"] + [a for a in (e.get("aussi") or []) if a != "jeune"])[:2]
            continue
        if e["jeunePublic"] and e["discipline"] != "jeune":
            e["sous"], e["discipline"] = e["discipline"], "jeune"

    # Programmes saisis à la main (collecteur/manuels.json) : ajoutés à chaque collecte, dates passées exclues.
    manuels = json.loads(MANUELS.read_text(encoding="utf-8")) if MANUELS.exists() else {}
    for e in manuels.get("events", []):
        if aujourd.isoformat() <= e["date"] <= fin.isoformat():
            events.append(dict(e))
    print(f"Saisies à la main : {sum(1 for e in manuels.get('events', []) if aujourd.isoformat() <= e['date'] <= fin.isoformat())} événements.")

    events = dedoublonner(events)
    # 2e passage des heures après le dédoublonnage (fiches arrivées ou changées d'adresse en cours de route)
    try:
        sans2, lues2, _ = completer_heures(events)
        print(f"Heures, 2e passage : {len(sans2)} sans heure, {lues2} pages lues, {sum(1 for e in sans2 if e['heure'])} trouvées.")
    except Exception as exc:
        print(f"Heures, 2e passage en échec : {exc}")
    # Heure du même soir (12 nov. 2026) : un spectacle venu d'un agrégateur (Songkick, JamBase, ma.to…) sans heure, dans une
    # salle dont le site ou la billetterie n'annonce qu'UN spectacle ce soir-là, avec son heure : c'est presque sûrement
    # le même (ex. Club Soda le 18 nov. : « Koriass, Mara Tremblay… » chez Songkick = le concert-bénéfice de CIBL à 20 h).
    try:
        agreg = ("songkick.com", "jambase.com", "ma.to", "bandsintown.com", "allevents", "mtl.org", "montrealsecret")
        par_soir: dict = {}
        for e in events:
            if e.get("heure") and not any(a in e.get("url", "") for a in agreg):
                par_soir.setdefault((e["date"], plat(e["lieu"])), set()).add(e["heure"])
        n_soir = 0
        for e in events:
            if not e.get("heure") and any(a in e.get("url", "") for a in agreg):
                h = par_soir.get((e["date"], plat(e["lieu"])))
                if h and len(h) == 1:
                    e["heure"] = next(iter(h))
                    n_soir += 1
        print(f"Heures du même soir (seul spectacle annoncé par la salle) : {n_soir}.")
    except Exception as exc:
        print(f"Heures du même soir en échec : {exc}")
    # Trop peu d'information (25 nov. 2026, « Jordan Bell at Bar de Courcelle », « VdVVS Burlesque »…) : un événement
    # sans heure dont le seul lien est la page-liste d'un agrégateur (ma.to/events/…, pas sa propre fiche) n'est pas
    # publié ; il revient dès qu'une autre source donne son heure ou sa fiche.
    a_cote = [e for e in events if not e.get("heure") and "ma.to/events/" in e.get("url", "")]
    for e in a_cote:
        rejeter("mis de côté : trop peu d'information (agrégateur sans heure ni fiche)", e, e.get("url", ""))
    if a_cote:
        ids_cote = {id(e) for e in a_cote}
        events = [e for e in events if id(e) not in ids_cote]
    print(f"Mis de côté (agrégateur sans heure ni fiche) : {len(a_cote)}.")
    # Dernier contrôle : un même spectacle vivant (pas un film ni une expo) ne doit pas apparaître deux fois le même jour
    import normalisation as _norm
    for f in festivals:
        _norm.SERIES_CONNUES.update({plat(f["nom"]), plat(f.get("court", ""))} - {""})
    # Répétition suspecte (20 nov. 2026, « After circus » du RIDM) : un même titre de festival, à la même heure, sans
    # salle, sur 5 jours ou plus = lecture erronée d'une page répétée (bandeau, menu), pas une vraie projection
    rep = collections.Counter((plat(e["titre"]), e.get("heure")) for e in events
                              if e.get("festival") and e["lieu"] == "Lieu à confirmer")
    suspects = {k for k, n in rep.items() if n >= 5}
    for e in events:
        if e.get("festival") and e["lieu"] == "Lieu à confirmer" and (plat(e["titre"]), e.get("heure")) in suspects:
            rejeter("répétition suspecte d'un festival (même titre, même heure, sans salle, 5 jours ou plus)", e)
    events = [e for e in events if not (e.get("festival") and e["lieu"] == "Lieu à confirmer"
                                        and (plat(e["titre"]), e.get("heure")) in suspects)]
    # Décalage UTC (20 nov. 2026, Casteliers) : une page donne la même représentation une 2e fois avec l'heure de Greenwich
    # (« 26 nov. 19 h 30 » ET « 27 nov. 0 h 30 ») ; la copie de nuit, 4 ou 5 h plus tard, est retirée
    # (titres comparés par leur début : « Le Songe d'une nuit d'été » = « Le Songe d'une nuit d'été d'après Shakespeare »)
    vus_h = collections.defaultdict(list)
    for e in events:
        if e.get("heure"):
            vus_h[(plat(e["lieu"]), e["date"], e["heure"])].append(plat(e["titre"]))
    decales = []
    for e in events:
        h = e.get("heure") or ""
        if h and h < "06:00":
            t0, te = datetime.fromisoformat(f"{e['date']}T{h}"), plat(e["titre"])
            for ecart in (4, 5):
                t1 = t0 - timedelta(hours=ecart)
                autres_t = vus_h.get((plat(e["lieu"]), t1.date().isoformat(), t1.strftime("%H:%M")), [])
                if any(len(min(te, a, key=len)) >= 10 and (a.startswith(te) or te.startswith(a)) for a in autres_t):
                    decales.append(e)
                    break
    for e in decales:
        rejeter("copie décalée à l'heure de Greenwich (même spectacle, 4 ou 5 h plus tôt)", e)
    events = [e for e in events if not any(e is x for x in decales)]
    # 22 nov. 2026 : 2e dédoublonnage, après les passages qui ajoutent des heures (une fiche sans heure et la même avec
    # son heure n'étaient pas reconnues ; ex. « Class of 91… » au Turbo Haüs, du site de la salle et de la billetterie)
    events = _doublons_meme_salle(events)
    # (5 déc. 2026) titres qui ne disent pas ce qui est présenté : « 5 DÉCEMBRE 2026 — Théâtre Fairmount » (une
    # date et la salle), « Danse », « Spectacle de danse (titre non indiqué) » (Sorstu). Le vrai spectacle de la
    # soirée est presque toujours annoncé à côté, sous son titre.
    for e in events:  # « De cape et d'épée, Représentation en français » : la langue n'est pas le titre
        t2 = re.sub(r"(?i)\s*[,:–-]\s*repr[ée]sentation en (fran[çc]ais|anglais)\s*$", "", e.get("titre", ""))
        if t2 and t2 != e["titre"]:
            e["titre"] = t2
    MOIS_RE = r"janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|septembre|octobre|novembre|d[ée]cembre"
    vides = [e for e in events
             if re.match(rf"(?i)^\s*\d{{1,2}}\s+({MOIS_RE})\s+20\d\d\s*[—–-]", e.get("titre", ""))
             or re.search(r"(?i)titre non indiqu", e.get("titre", ""))
             or plat(e.get("titre", "")) in {"danse", "musique", "theatre", "humour", "cirque", "concert", "spectacle"}
             # (10 déc. 2026) Centaur via Sorstu : « Représentation en français » sans le titre de la pièce
             or re.fullmatch(r"(representation|performance|seance|projection)s? (en )?(francais|anglais|english|french)"
                             r"( \w+)?", plat(e.get("titre", "")))]
    for e in vides:
        rejeter("titre sans le nom du spectacle (date, discipline ou « titre non indiqué »)", e, e.get("titre", ""))
    if vides:
        ids_v = {id(e) for e in vides}
        events = [e for e in events if id(e) not in ids_v]
    print(f"Titres vides écartés : {len(vides)}")
    # (5 déc. 2026) le même titre à la même heure, tous les jours pendant 14 jours d'affilée (Noël compris) : une
    # résidence d'artiste ou un cours (Studio 303 : « Buzur » chaque jour à 9 h), pas un spectacle
    from datetime import date as _d
    suites: dict = {}
    for e in events:
        suites.setdefault((plat(e.get("titre", "")), e.get("lieu"), e.get("heure")), set()).add(e["date"])
    quotidiens = set()
    for cle_q, jours in suites.items():
        js = sorted(_d.fromisoformat(j) for j in jours)
        serie = meilleure = 1
        for a_, b_ in zip(js, js[1:]):
            serie = serie + 1 if (b_ - a_).days == 1 else 1
            meilleure = max(meilleure, serie)
        if meilleure >= 14:
            quotidiens.add(cle_q)
    q_ev = [e for e in events if (plat(e.get("titre", "")), e.get("lieu"), e.get("heure")) in quotidiens]
    for e in q_ev:
        rejeter("même activité chaque jour pendant 14 jours (résidence ou cours, pas un spectacle)", e, e.get("lieu", ""))
    if q_ev:
        ids_q = {id(e) for e in q_ev}
        events = [e for e in events if id(e) not in ids_q]
    print(f"Activités quotidiennes écartées : {len(q_ev)} ({len(quotidiens)} titres)")
    events, redites = doublons_du_jour(events)
    notes["redites_retirees"] = redites[:200]
    print(f"Redites du même jour retirées : {len(redites)}")

    expos = []
    vus = set()
    periodes_vues = []  # (salle, début, fin, mots du titre) : une exposition sous deux titres
    for s in series:
        try:
            d1, d2 = date.fromisoformat(s["debut"]), date.fromisoformat(s["fin"])
        except ValueError:
            continue
        if d2 < aujourd or d1 > fin:
            continue
        if est_non_culturel(s["titre"]) or TITRE_ABSENT.search(s["titre"]):
            rejeter("série : pas culturelle ou sans titre", s, raison_non_culturel(s["titre"]) if est_non_culturel(s["titre"]) else "titre absent")
            continue
        lieu = lieu_canon(s["lieu"], s.get("adresse", ""), s.get("ville", ""))
        if lieu is None:
            rejeter("série : hors de l'île", s, " · ".join(x for x in (s["lieu"], s.get("adresse", ""), s.get("ville", "")) if x))
            continue
        if not lieu or lieu == "Lieu à confirmer":
            # (24 nov. 2026) salle donnée par la fiche de la Ville que le Pi a lue
            m_v = mac.get(s.get("url") or "")
            if m_v:
                faux = "".join(f'<script type="application/ld+json">{j}</script>' for j in m_v.get("jsonld", []))
                d_v = connecteurs.details_ville(faux, s["debut"]) or {}
                if d_v.get("lieu"):
                    lieu = lieu_canon(d_v["lieu"], d_v.get("adresse", ""), "Montréal") or lieu
            if lieu is None:
                rejeter("série : hors de l'île", s, s.get("url", ""))
                continue
        # (11 déc. 2026) Place des Arts : « Salle d'exposition » (ex. Devenir mousse, oct. à fév.) n'est pas une salle
        # connue ; l'exposition était mise de côté. C'est l'Espace culturel de la Place des Arts.
        if (not lieu or lieu == "Lieu à confirmer") and "placedesarts.com" in (s.get("url") or "") and re.search(r"(?i)exposition", s.get("lieu") or ""):
            lieu = "Place des Arts"
        # (24 nov. 2026, demande de l'équipe) trop peu d'information pour être publié : pas de salle, ou titre vide
        # (« festival triste 2026 @ festival triste 2026 ») : mis de côté jusqu'à ce qu'une source le complète
        if not lieu or lieu == "Lieu à confirmer" or re.fullmatch(r"(?i)\s*(.+?)\s*@\s*\1\s*", s["titre"]):
            rejeter("série mise de côté : trop peu d'information (salle inconnue)", s, s.get("url", ""))
            continue
        k = plat(s["titre"])[:40] + "|" + plat(lieu or "")[:20]
        if k in vus:
            continue
        # 21 nov. 2026 : même salle, mêmes dates et un mot du titre en commun (6 lettres et plus) = même exposition
        # sous deux titres (« Plateformes de Karl Lemieux » par le RIDM, « Plateformes » par OBORO)
        mots_s = {m for m in plat(s["titre"]).split() if len(m) >= 6}
        if any(l2 == lieu and a == s["debut"] and b == s["fin"] and mots_s & m2 for l2, a, b, m2 in periodes_vues):
            continue
        periodes_vues.append((lieu, s["debut"], s["fin"], mots_s))
        vus.add(k)
        disc_s = s.get("discipline") or "expo"
        if disc_s == "autre":  # période sans discipline : on la devine ; une longue période inconnue est une exposition
            disc_s = classer(s["titre"], "", defaut="autre")  # titre seul : la description cite souvent le lieu (« Atelier de l'Île »)
            if disc_s == "autre":
                disc_s = "expo" if (d2 - d1).days >= 7 else classer(s["titre"], "", description=s.get("resume", ""), defaut="autre")
        x = {"titre": s["titre"], "lieu": lieu or "Lieu à confirmer", "debut": s["debut"], "fin": s["fin"],
             "discipline": disc_s, "url": s["url"]}
        x.update(details(s))
        if s.get("festival"):
            x["festival"] = s["festival"]
        if x["discipline"] not in ("expo", "jeune"):
            x["discipline"], aussi = disciplines_aussi(x["titre"], x.get("resume", ""), x["discipline"], x["lieu"])
            if aussi:
                x["aussi"] = aussi
        expos.append(x)
    for x in manuels.get("expos", []):
        k = plat(x["titre"])[:40] + "|" + plat(x["lieu"])[:20]
        if x["fin"] >= aujourd.isoformat() and x["debut"] <= fin.isoformat() and k not in vus:
            vus.add(k)
            expos.append(dict(x))
    # Pièces, films, concerts « à l'affiche du … au … » : le site les montre chaque jour de la période.
    # On les retire quand les dates précises sont déjà connues (même titre parmi les événements), quand la période
    # est celle d'un festival (ex. un film de CINEMANIA « du 2 au 15 nov. »), ou quand la même page est déjà là.
    # 14 nov. 2026 : une seule date connue ne suffit pas (une fiche Sors-tu du 22 nov. faisait disparaître les
    # 19 représentations de « Confessions » au TNM). Il faut au moins 3 dates ; sinon on garde la série et on retire
    # ces 1 ou 2 fiches, qui feraient doublon avec elle ces jours-là.
    titres = collections.Counter(plat(e["titre"])[:25] for e in events)
    # 15 nov. 2026 : même spectacle sous un titre plus long dans les fiches datées de la même salle (« Zamân or on a… »
    # en série, « Mani Soleymanlou, Valaire - Zamân or on a… » en fiches) : compté aussi
    par_salle = collections.defaultdict(list)
    for e in events:
        par_salle[e["lieu"]].append(plat(e["titre"]))
    # 22 nov. 2026 : titres traduits ou réordonnés d'une source à l'autre (« Ballets Jazz Montréal | Dance Me – Music by
    # Leonard Cohen » en série, « Dance Me - Musique de Leonard Cohen » en fiches) : même salle, pendant la période, et au
    # moins 2 mots distinctifs (5 lettres et plus) en commun
    _COMMUNS = {"musique", "music", "spectacle", "concert", "theatre", "montreal", "presente", "presents", "danse", "dance",
                "soiree", "festival", "production", "productions", "edition", "tournee", "show", "live", "salle"}
    def _mots(t):
        return {m for m in plat(t).split() if len(m) >= 5} - _COMMUNS
    def _dates_connues(x):
        t = plat(x["titre"])[:25]
        mx = _mots(x["titre"])
        n_mots = sum(1 for e in events if e["lieu"] == x["lieu"] and x["debut"] <= e["date"] <= x["fin"]
                     and len(_mots(e["titre"]) & mx) >= 2)
        if len(t) < 12:
            return max(titres[t], n_mots)
        return max(titres[t], n_mots, sum(1 for te in par_salle.get(x["lieu"], []) if t in te or (len(te) >= 12 and te[:25].strip() in plat(x["titre"]))))
    # (13 déc. 2026) cinéma : un film « à l'affiche du 11 au 16 » a ses séances datées et à l'heure ; la série vague ne
    # les remplace jamais (Minotaure et Nuisance Bear avaient disparu de la Cinémathèque). Testé : test_series_cinema.py.
    seances_cine = {(plat(e["titre"])[:25], e["lieu"]) for e in events if e.get("discipline") == "cinema"}
    # (18 déc. 2026) toutes disciplines : des représentations datées ET à l'heure, à la même salle, ne sont jamais
    # remplacées par une série vague (Tangente : Pierre-Marc Ouellette 18 et 19 déc. 19 h avaient disparu)
    a_lheure = {(plat(e["titre"])[:25], e["lieu"]) for e in events if e.get("heure")}
    pages, gardees, absorbees = set(), [], set()
    for x in expos:
        if x["discipline"] != "expo":
            t = plat(x["titre"])[:25]
            if (t, x["lieu"]) in seances_cine:
                rejeter("série de film : les séances datées suffisent", x)
                continue
            if x.get("festival") or _dates_connues(x) >= 3:
                rejeter("série remplacée par ses dates précises" if not x.get("festival") else "série de festival (les séances datées suffisent)", x)
                continue
            if (t, x["lieu"]) in a_lheure:
                rejeter("série : les représentations datées à l'heure suffisent", x)
                continue
            if titres[t]:
                absorbees.add((t, x["debut"], x["fin"], x["lieu"]))
            # même page à une ponctuation près (16 nov. 2026 : « …quon-avait- » et « …quon-avait-> », reste de « <lien> »)
            u = re.sub(r"[>\-/\s]+$", "", x.get("url") or "")
            if u and u in pages:
                continue
            pages.add(u)
        gardees.append(x)
    expos = gardees
    if absorbees:
        avant_n = len(events)
        for e in events:
            if any(plat(e["titre"])[:25] == t and d1 <= e["date"] <= d2 and e["lieu"] == li for t, d1, d2, li in absorbees):
                rejeter("fiche isolée remplacée par la série du spectacle", e)
        # (13 déc. 2026) même salle seulement : un titre identique ailleurs n'est pas le même spectacle
        events = [e for e in events
                  if not any(plat(e["titre"])[:25] == t and d1 <= e["date"] <= d2 and e["lieu"] == li for t, d1, d2, li in absorbees)]
        print(f"Fiches isolées remplacées par la série complète du spectacle : {avant_n - len(events)}")
    # (14 déc. 2026, triangulation du 13) sorstu ajoute des heures improbables (Charles Brunet 19 déc. 10 h, Trio Java
    # 4 fois le 13) : sa séance est écartée quand la salle ou la billetterie donne le même spectacle le même jour à une
    # autre heure. Testé : test_sorstu_heures.py.
    events = sans_heures_sorstu(events, rejeter)
    # La même exposition annoncée deux fois (« Exposition : X » à « Lieu à confirmer » et « X » à la bibliothèque) :
    # même titre (sans « Exposition : »), même date de fin -> on garde la version qui a une vraie salle.
    def _cle_expo(x):
        return plat(re.sub(r"(?i)^\s*exposition\s*[:\-–]\s*", "", x["titre"]))[:40] + "|" + x["fin"]
    meilleures: dict[str, dict] = {}
    for x in expos:
        k = _cle_expo(x)
        if k not in meilleures or (meilleures[k]["lieu"] == "Lieu à confirmer" and x["lieu"] != "Lieu à confirmer"):
            meilleures[k] = x
    expos = [x for x in expos if meilleures[_cle_expo(x)] is x]
    expos = doublons_expos(expos)  # même exposition sous plusieurs titres dans le même lieu
    expos.sort(key=lambda x: x["fin"])
    fest.etiqueter(events, festivals)
    # Un événement « autre » d'un festival d'une seule discipline prend celle du festival (ex. Casteliers → théâtre)
    disc_fest = {f["id"]: f["disciplines"][0] for f in festivals if len(f.get("disciplines", [])) == 1}
    for e in events:
        if e["discipline"] == "autre" and e.get("festival") in disc_fest:
            e["discipline"] = disc_fest[e["festival"]]

    # Style de musique (large) : indices sûrs d'abord (catégorie, titre, festival, salle), puis l'IA pour le reste.
    f_styles = CACHE / "styles.json"
    memo_s = json.loads(f_styles.read_text(encoding="utf-8")) if f_styles.exists() else {}
    a_demander = []
    for e in events:
        cat = e.pop("_cat", "")
        if "musique" not in (e["discipline"], *(e.get("aussi") or []), e.get("sous")):
            continue
        st = style_musique(e["titre"], cat, e["lieu"], e.get("resume", ""), e.get("festival"))
        cle = plat(e["titre"])[:40] + "|" + plat(e["lieu"])[:20]
        if not st and cle in memo_s:
            st = memo_s[cle] or None
        if st:
            e["style"] = st
        elif cle not in memo_s:
            a_demander.append((cle, e))
    if a_demander and ia.disponible():
        lot = a_demander[:int(reglages.get("max_styles_ia", 200))]
        try:
            for i in range(0, len(lot), 50):
                part = lot[i:i + 50]
                rep = ia.styles_lot([{"titre": e["titre"], "lieu": e["lieu"], "resume": e.get("resume", "")} for _, e in part])
                for j, (cle, e) in enumerate(part):
                    memo_s[cle] = rep.get(j, "")
                    if rep.get(j):
                        e["style"] = rep[j]
        except Exception as exc:
            print(f"Styles IA en échec : {exc}")
    f_styles.write_text(json.dumps(memo_s, ensure_ascii=False), encoding="utf-8")
    print(f"Styles : {sum(1 for e in events if e.get('style'))} concerts avec un style.")
    fest.etiqueter(expos, festivals)
    fest.publier(festivals, SORTIE.parent / "festivals.json")
    # Noms d'artistes extraits des titres par l'IA (« X présente : Kiwi Jr. » → Kiwi Jr.), gardés en mémoire
    f_art = Path(__file__).parent / "cache" / "artistes.json"
    memo_a = json.loads(f_art.read_text(encoding="utf-8")) if f_art.exists() else {}
    concerts = [e for e in events if "musique" in (e["discipline"], *(e.get("aussi") or []), e.get("sous"))]
    a_lire = list(dict.fromkeys(e["titre"] for e in concerts if plat(e["titre"]) not in memo_a))
    if a_lire and ia.disponible():
        try:
            for i in range(0, min(len(a_lire), int(reglages.get("max_artistes_ia", 1200))), 80):
                part = a_lire[i:i + 80]
                rep = ia.artistes_lot(part)
                for j, t in enumerate(part):
                    if j in rep:
                        memo_a[plat(t)] = rep[j]
        except Exception as exc:
            print(f"Artistes IA en échec : {exc}")
        f_art.write_text(json.dumps(memo_a, ensure_ascii=False), encoding="utf-8")
    for e in concerts:
        if plat(e["titre"]) in memo_a:
            e["_artistes"] = memo_a[plat(e["titre"])]
    print(f"Artistes : {sum(1 for e in concerts if e.get('_artistes'))} concerts avec des noms d'artistes extraits.")
    affiches_bloquees(events)  # avant la découverte : elle cherchera l'affiche sur la billetterie
    print(f"[{datetime.now():%H:%M:%S}] découverte (affiches, billets, liens d'écoute)…", flush=True)
    # Dans un processus séparé, arrêté de l'extérieur après 35 minutes quoi qu'il arrive (12 nov. 2026 : un arrêt
    # programmé à l'intérieur ne suffisait pas, l'assemblage a été annulé deux fois). Voir decouverte_seule.py.
    import subprocess
    cache = Path(__file__).parent / "cache"
    (cache / "_decouverte_resultat.json").unlink(missing_ok=True)
    (cache / "_decouverte_evenements.json").write_text(json.dumps(events, ensure_ascii=False, default=lambda o: list(o) if isinstance(o, (set, frozenset)) else str(o)), encoding="utf-8")
    delai = 3 if ESSAI else 35
    proc = None if RAPIDE else subprocess.Popen([sys.executable, "-u", str(Path(__file__).parent / "decouverte_seule.py"),
                             str(int(reglages.get("max_recherches_decouverte", 500))), str(delai), aujourd.isoformat()])
    try:
        if proc:
            proc.wait(timeout=delai * 60)
    except subprocess.TimeoutExpired:
        print(f"Découverte arrêtée après {delai} minutes ; la suite reprendra à la prochaine collecte.", flush=True)
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    try:
        notes["catalogues"] = json.loads((cache / "_decouverte_resultat.json").read_text(encoding="utf-8"))["catalogues"]
    except Exception:
        pass
    # Ce qui a été trouvé (la mémoire, enregistrée en cours de route) est appliqué aux événements, sans réseau.
    try:
        n = decouverte.enrichir(events, aujourd, telecharger, 0, max_affiches=0, page_rendue=None)
        print(f"Découverte appliquée : {n} concerts ou films avec des liens vérifiés.")
    except Exception as exc:
        print(f"Découverte : application de la mémoire en échec : {exc}")
    (cache / "_decouverte_evenements.json").unlink(missing_ok=True)
    (cache / "_decouverte_resultat.json").unlink(missing_ok=True)
    print(f"[{datetime.now():%H:%M:%S}] découverte terminée", flush=True)
    try:
        images_des_salles(events, aujourd, reglages.get("images_de_salle"))
    except Exception as exc:
        print(f"Images de salle en échec : {exc}")
    # Liens ajoutés à la main (collecteur/liens_manuels.json) : passent avant les liens trouvés.
    fichier_liens = Path(__file__).parent / "liens_manuels.json"
    if fichier_liens.exists():
        for regle in json.loads(fichier_liens.read_text(encoding="utf-8")).get("liens", []):
            for e in events:
                if plat(regle["titre"]) in plat(e["titre"]):
                    ajout = [dict(l, source="manuel") for l in regle["liens"]]
                    e["liens"] = (ajout + [l for l in e.get("liens", []) if l["url"] not in {a["url"] for a in ajout}])[:8]
    # Lien vers la salle (28 nov. 2026) : un clic mène au site de la salle ; l'agrégateur seulement si la salle est introuvable
    st_liens = None
    try:
        import lien_officiel
        st_liens = lien_officiel.officialiser(events, sources, telecharger, aujourd, lectures=0 if RAPIDE else 600,
                                        ia_ok=ia.disponible() and not RAPIDE)
        print(f"Liens vers la salle : {st_liens}")
    except Exception as exc:
        print(f"Liens vers la salle en échec : {exc}")
    for e in events:
        e.pop("_artistes", None)
        e.pop("_autres_urls", None)
        e.pop("_image_src", None)
    sauver_memoire(aujourd)

    # ---- Garde-fou : une collecte anormalement maigre ne remplace pas la précédente
    minimum = int(reglages.get("minimum_evenements", 30))
    if ancien and len(events) < max(minimum, 0.4 * len([e for e in ancien.get("events", []) if e["date"] >= aujourd.isoformat()])):
        print(f"ARRÊT : seulement {len(events)} événements; les données précédentes sont conservées.")
        RAPPORT.write_text(json.dumps({"date": aujourd.isoformat(), "statut": "conservé", "alerte": ia.ALERTE, "sources": rapport},
                                      ensure_ascii=False, indent=1), encoding="utf-8")
        return 1

    # Corrections vérifiées à la main (collecteur/corrections.json) : heure, date ou retrait d'une sortie précise, et
    # horaire d'un spectacle à l'affiche (clé : son adresse). Elles passent avant ce que la collecte a lu.
    f_corr = Path(__file__).parent / "corrections.json"
    corr = json.loads(f_corr.read_text(encoding="utf-8")) if f_corr.exists() else {}
    n_corr, retires = 0, set()
    for c in corr.get("evenements", []):
        for e in events:
            # (28 nov. 2026) « heure_exacte » : seulement la séance à cette heure (ex. un doublon à 17 h, pas celle de 19 h 30)
            if e["date"] == c["date"] and e["lieu"] == c["lieu"] and c["titre"].lower() in e["titre"].lower() \
                    and (not c.get("heure_exacte") or e.get("heure") == c["heure_exacte"]):
                n_corr += 1
                if c.get("retirer"):
                    retires.add(id(e))
                if "heure" in c:  # "" : heure lue par erreur (ex. heure de fin), retirée
                    e["heure"] = c["heure"] or None
                if c.get("discipline"):  # (20 nov. 2026) discipline vérifiée à la main
                    e["discipline"] = c["discipline"]
                # (22 nov. 2026) détails compilés à la triangulation (plusieurs sources) : résumé écrit par nous, prix et
                # billetterie tels que publiés. Un nouveau résumé efface l'ancienne traduction (refaite à l'enrichissement).
                if c.get("resume"):
                    e["resume"] = c["resume"]
                    e.pop("resume_en", None)
                    if c.get("resume_en"):
                        e["resume_en"] = c["resume_en"]
                for k in ("prix", "billets", "url"):  # (21 déc. 2026) url : page officielle à la place d'un article sans rapport
                    if c.get(k):
                        e[k] = c[k]
                if c.get("affiche"):  # (21 déc. 2026) image officielle choisie à la main : {"url": …, "credit": …}
                    e["affiche"] = c["affiche"]
                if c.get("nouveau_lieu"):  # (20 nov. 2026) salle confirmée à la main (fiche de la salle, billetterie)
                    e["lieu"] = lieu_canon(c["nouveau_lieu"], c.get("adresse", ""), "Montréal") or c["nouveau_lieu"]
                if c.get("nouvelle_date"):
                    # (19 nov. 2026) la salle a pu corriger sa page entre-temps : si le spectacle est déjà lu au bon jour,
                    # la copie au mauvais jour est retirée au lieu d'être déplacée (sinon il apparaît deux fois)
                    deja = [x for x in events if x is not e and x["date"] == c["nouvelle_date"] and x["lieu"] == c["lieu"]
                            and c["titre"].lower() in x["titre"].lower()]
                    if deja:
                        retires.add(id(e))
                        for k in ("heure", "billets", "prix", "resume", "affiche"):
                            if not deja[0].get(k) and e.get(k):
                                deja[0][k] = e[k]
                    else:
                        e["date"] = c["nouvelle_date"]
    for e in events:
        if id(e) in retires:
            rejeter("retirée à la main (corrections.json)", e)
    events = [e for e in events if id(e) not in retires]
    series_manuelles = corr.get("series", {})
    expos = [x for x in expos if x.get("url") not in corr.get("series_retirees", [])]  # doublons repérés à la main
    print(f"Corrections à la main : {n_corr} sorties corrigées ou retirées.")
    # (24 nov. 2026) prix invraisemblable (« 6500 $ » lu pour « 65.00 $ ») : retiré plutôt qu'affiché faux
    for e in events:
        if e.get("prix") and any(int(n) >= 1000 for n in re.findall(r"\d+", e["prix"].replace(" ", "")) if len(n) <= 7):
            e.pop("prix", None)
    events = _doublons_meme_salle(events)  # (22 nov. 2026) encore une fois, avec les salles et heures finales

    # Pièces, danse, cirque « à l'affiche du X au Y » : l'horaire de la semaine (relâches comprises), lu une fois par
    # Claude sur la page du spectacle. Le site s'en sert pour placer chaque représentation à la bonne heure.
    f_hor = CACHE / "horaires.json"
    memo_h = json.loads(f_hor.read_text(encoding="utf-8")) if f_hor.exists() else {}
    lus_h = 0
    for x in expos:
        if x.get("discipline") in (None, "", "expo") or not str(x.get("url", "")).startswith("http") \
                or "://montreal.ca" in x["url"] or x.get("fin", "") < aujourd.isoformat():
            continue
        cle = f'{x["url"]}|{x["debut"]}|{x["fin"]}'
        # 2e méthode (v2) pour les pages où l'horaire n'a pas été trouvé : la page affichée dans le navigateur (calendrier
        # de représentations en JavaScript ou dans un cadre de billetterie), puis la page de la billetterie elle-même.
        # Horaire déjà lu mais périmé (la page ne montrait que la première représentation, ex. Centaur) alors que le
        # spectacle est encore à l'affiche : relu une fois, en passant par la billetterie
        # (1er déc. 2026) « ancien_h » et non « ancien » : ce nom écrasait la publication précédente, et les archives
        # ne recevaient plus rien depuis le 6 novembre
        ancien_h = {} if RAPIDE else (memo_h.get(cle) or {})
        # (relu tous les 3 jours tant que le spectacle est à l'affiche, pas une seule fois)
        if ancien_h and not ancien_h.get("jours") and ancien_h.get("dates") and max(ancien_h["dates"]) < aujourd.isoformat() \
                and (memo_h.get(cle + "|v5") or "") < (aujourd - timedelta(days=3)).isoformat():
            memo_h[cle] = {}
            memo_h[cle + "|v5"] = aujourd.isoformat()
            memo_h.pop(cle + "|v4", None)
        if RAPIDE:
            essai_v2 = False  # publication rapide : seulement l'horaire déjà connu ; les essais suivent à l'enrichissement
        elif memo_h.get(cle) == {} and not memo_h.get(cle + "|v2"):
            del memo_h[cle]
            memo_h[cle + "|v2"] = True
            essai_v2 = True
        elif memo_h.get(cle) == {} and not memo_h.get(cle + "|v3"):  # 3e essai : dates hors période acceptées
            del memo_h[cle]
            memo_h[cle + "|v3"] = True
            essai_v2 = True
        elif memo_h.get(cle) == {} and not memo_h.get(cle + "|v4"):  # 4e essai : les liens « Billets » de la page
            del memo_h[cle]
            memo_h[cle + "|v4"] = True
            essai_v2 = True
        elif memo_h.get(cle) == {} and (memo_h.get(cle + "|v6") or "") < (aujourd - timedelta(days=7)).isoformat():
            # 5e essai, puis chaque semaine tant que rien n'est trouvé (une billetterie peut ouvrir ses dates plus tard)
            del memo_h[cle]
            memo_h[cle + "|v6"] = aujourd.isoformat()
            essai_v2 = True
        else:
            essai_v2 = bool(memo_h.get(cle + "|v2"))
        if cle not in memo_h and ia.disponible() and lus_h < int(reglages.get("max_horaires_ia", 60)):
            lus_h += 1
            try:
                html = telecharger(x["url"], "text/html").text
                texte = texte_page(html, x["url"])
                if len(texte) < 800 or essai_v2:  # page affichée par JavaScript (et, au 5e essai, en cliquant)
                    texte = texte_page(connecteurs.page_rendue(x["url"]), x["url"])
                h = ia.horaire_serie(x["titre"], x["debut"], x["fin"], texte)
                if not h and essai_v2:
                    # La billetterie : le lien connu, sinon les liens « Billets / Réserver » de la page du spectacle
                    # (ex. Théâtre d'Aujourd'hui : les dates et heures ne sont que dans la section billets)
                    cibles = [x["billets"]] if str(x.get("billets", "")).startswith("http") and x["billets"] != x["url"] else []
                    cibles += [u for u in liens_billets(html, x["url"]) if u not in cibles and u != x["url"]]
                    for u in cibles[:3]:
                        try:
                            # 12 s d'attente : les calendriers de billetterie (ex. TNM) se remplissent lentement ; à 2,5 s,
                            # la page était encore vide (12 nov. 2026 : vérifié, tout l'horaire apparaît à 15 s)
                            tb = texte_page(connecteurs.page_rendue(u, 12000), u)
                        except Exception as exc:
                            tb = ""
                            if "403" in str(exc):
                                connecteurs.BLOQUEES.add(u)  # lue demain par le Pi à Montréal
                                tb = texte_page(connecteurs.page_mac(u) or "", u)
                        if len(tb) > 200:
                            h = ia.horaire_serie(x["titre"], x["debut"], x["fin"], tb)
                            if h:
                                print(f"  horaire « {x['titre'][:30]} » trouvé sur la billetterie : {u[:70]}")
                                break
                memo_h[cle] = h
            except Exception as exc:
                print(f"  horaire « {x['titre'][:30]} » : {exc}")
        hm = series_manuelles.get(x["url"])
        if hm and hm.get("_titre") and plat(hm["_titre"]) not in plat(x["titre"]):
            hm = None  # même adresse pour plusieurs spectacles (page d'accueil d'une salle) : le titre doit correspondre
        h = ({k: v for k, v in hm.items() if not k.startswith("_")} if hm else None) or memo_h.get(cle)
        # Une liste de dates qui ne contient plus aucune représentation à venir (page qui ne montre que la première,
        # par exemple) ne sert pas : on n'en tient pas compte plutôt que de faire disparaître le spectacle.
        # Dates de la page toutes hors de la période annoncée (ex. agenda de la salle erroné) : la page du spectacle
        # fait foi, la période est corrigée.
        dts = sorted((h or {}).get("dates", {}))
        if h and not h.get("jours") and dts and (dts[-1] < x["debut"] or dts[0] > x["fin"]):
            x["debut"], x["fin"] = dts[0], dts[-1]
        elif h and dts:
            h = dict(h, dates={k: v for k, v in h["dates"].items() if x["debut"] <= k <= x["fin"]})
        if h and not h.get("jours") and not any(d >= aujourd.isoformat() for d in h.get("dates", {})):
            h = None
        if h:
            x["horaire"] = h
    f_hor.write_text(json.dumps(memo_h, ensure_ascii=False), encoding="utf-8")
    print(f"Horaires : {sum(1 for x in expos if x.get('horaire'))} spectacles à l'affiche avec leur horaire ({lus_h} pages lues).")

    # Séries qui encombrent sans informer : une « saison » sans salle de plus d'une semaine (ex. page Facebook d'un
    # festival), ou la page d'accueil d'un organisme dont les soirées sont déjà au calendrier avec leur date et leur heure.
    hotes_dates = {urlparse(e["url"]).netloc for e in events if e.get("heure") and e["url"].startswith("http")}
    avant_n = len(expos)
    gardees_ids = {id(x) for x in expos if x.get("discipline") in (None, "", "expo") or not (
        (x["lieu"] in ("", "Lieu à confirmer") and x["debut"] < (date.fromisoformat(x["fin"]) - timedelta(days=7)).isoformat())
        or (urlparse(x.get("url", "")).path in ("", "/") and urlparse(x.get("url", "")).netloc in hotes_dates)
        or (re.search(r"(?i)d[ée]voil|communiqu|/actualit|/news/|/blogu?e?/|/presse/", x.get("url", "")) and not x.get("horaire")))}
    for x in expos:
        if id(x) not in gardees_ids:
            rejeter("série : sans salle, saison déjà détaillée ou annonce de saison", x)
    expos = [x for x in expos if x.get("discipline") in (None, "", "expo") or not (
        (x["lieu"] in ("", "Lieu à confirmer") and x["debut"] < (date.fromisoformat(x["fin"]) - timedelta(days=7)).isoformat())
        or (urlparse(x.get("url", "")).path in ("", "/") and urlparse(x.get("url", "")).netloc in hotes_dates)
        # annonce de saison ou communiqué (« Espace Libre dévoile la série Mythologie ») : chaque spectacle a sa fiche
        or (re.search(r"(?i)d[ée]voil|communiqu|/actualit|/news/|/blogu?e?/|/presse/", x.get("url", "")) and not x.get("horaire")))]
    print(f"Séries retirées (sans salle, saison déjà détaillée ou annonce de saison) : {avant_n - len(expos)}")

    # (5 déc. 2026, Alexandre : doublons anglais-français) la Place des Arts publie chaque spectacle en français et en
    # anglais (« The Nutcracker » = « Casse-Noisette », « Handel's Messiah ») : la page française suffit
    # (6 déc. 2026) seulement quand la version française est là, même salle, même jour, même heure : la Place des Arts
    # donne parfois SEULEMENT la page anglaise (O Christmas Tea, Broue…) ; 40 spectacles avaient disparu le 6 déc.
    def _en_pda(x):
        u = urlparse(x.get("url") or "")
        return u.netloc.endswith("placedesarts.com") and u.path.startswith("/en/")
    _fr_pda = {(x.get("lieu"), x.get("date") or x.get("debut"), x.get("heure")) for x in events + expos
               if not _en_pda(x) and "placedesarts.com" in (x.get("url") or "")}

    def _anglais_pda(x):
        return _en_pda(x) and (x.get("lieu"), x.get("date") or x.get("debut"), x.get("heure")) in _fr_pda
    n_en = sum(1 for x in events + expos if _anglais_pda(x))
    for x in [x for x in events + expos if _anglais_pda(x)]:
        rejeter("page anglaise de la Place des Arts (la page française est lue)", x, x.get("url", ""))
    events = [e for e in events if not _anglais_pda(e)]
    expos = [x for x in expos if not _anglais_pda(x)]
    # (9 déc. 2026, Alexandre) « Janette repas-spectacle sur la scène » 30 min avant « Janette », même salle, même jour :
    # une formule de billet (repas, VIP, forfait), pas un autre spectacle. Gardée seulement si la version simple manque.
    RE_FORMULE = re.compile(r"\b(repas|souper|diner|brunch)[- ]spectacle\b|\bforfait\b|\bvip\b|\bavec (repas|souper)\b")

    def _minutes(h):
        return int(h[:2]) * 60 + int(h[3:5]) if h and re.match(r"\d\d:\d\d", h) else None

    simples = {}
    for e in events:
        if not RE_FORMULE.search(plat(e["titre"])):
            simples.setdefault((e["date"], e["lieu"]), []).append(e)

    def _formule(e):
        t = plat(e["titre"])
        if not RE_FORMULE.search(t):
            return False
        m = _minutes(e.get("heure"))
        for s in simples.get((e["date"], e["lieu"]), []):
            base, ms = plat(s["titre"]), _minutes(s.get("heure"))
            if len(base) >= 3 and t.startswith(base) and (m is None or ms is None or abs(m - ms) <= 90):
                return True
        return False
    for e in [e for e in events if _formule(e)]:
        rejeter("formule repas/VIP d'un spectacle déjà au calendrier (même salle, même soir)", e, e.get("url", ""))
    events = [e for e in events if not _formule(e)]
    # Une série « à l'affiche » d'un spectacle dont les représentations sont déjà au calendrier, même salle, mot du
    # titre en commun (« Heredis – Échos du passé (Les 7 Doigts) » de mtl.org = « HEREDIS, un spectacle Assassin's
    # Creed ») : la série est une redite
    def _mots_titre(t):
        return {m for m in plat(t).split() if len(m) >= 5} - {"spectacle", "theatre", "montreal", "presente", "concert",
                                                                 "danse", "musique", "cirque", "festival", "edition"}
    par_salle = {}
    for e in events:
        par_salle.setdefault(e.get("lieu"), []).append(e)
    redites_s = []
    for x in expos:
        if x.get("discipline") in ("expo", None) or not x.get("lieu"):
            continue
        if re.search(r"(?i)festival", x["titre"]):
            continue
        mx = _mots_titre(x["titre"])
        jours = {e["date"] for e in par_salle.get(x["lieu"], [])
                 if mx and mx & _mots_titre(e["titre"]) and x.get("debut", "") <= e["date"] <= x.get("fin", "9999")}
        prevus = set(((x.get("horaire") or {}).get("dates") or {}).keys())
        # les représentations couvrent l'essentiel de la série (pas une seule soirée-bénéfice d'un spectacle en salle)
        if len(jours) >= 2 and len(jours) >= 0.5 * (len(prevus) or 4):
            redites_s.append(x)
    for x in redites_s:
        rejeter("série déjà au calendrier par ses représentations", x, x.get("url", ""))
    ids_s = {id(x) for x in redites_s}
    expos = [x for x in expos if id(x) not in ids_s]
    print(f"Pages anglaises de la Place des Arts : {n_en} ; séries redites de représentations : {len(redites_s)}")

    # (5 déc. 2026) salle sans adresse connue : une date de tournée à l'étranger (« Surveillée et punie en tournée »
    # à Kampnagel, Hambourg, choisie pour les publications) ou une salle hors du Québec lue par un agrégateur
    # (Rogers Place, UBC) n'a rien à faire au calendrier. Gardé : la salle d'une source de salle elle-même.
    salles_des_sources = {s_.get("lieu") for s_ in sources if s_.get("lieu")}
    hors = [e for e in events if e.get("lieu") not in ("Lieu à confirmer", None) and lieux.coord(e["lieu"]) is None
            and e["lieu"] not in salles_des_sources
            and (re.search(r"(?i)\btourn[ée]e\b|\btour\b", e.get("titre", "")) or e.get("source") == "sorstu")]  # (Songkick : déjà limité à Montréal)
    for e in hors:
        rejeter("salle inconnue (tournée ou agrégateur) : peut-être hors de l'île", e, e.get("lieu", ""))
    if hors:
        ids_h = {id(e) for e in hors}
        events = [e for e in events if id(e) not in ids_h]
    print(f"Salle inconnue (tournée ou agrégateur) écartée : {len(hors)}")

    affiches_bloquees(events + expos)
    print(f"[{datetime.now():%H:%M:%S}] résumés…", flush=True)
    # (10 déc. 2026, Alexandre : KiT! sans description alors que sa page la donne) : les sorties des 14 prochains jours
    # sans résumé ont un résumé écrit par l'IA à partir de leur page ; mémoire par page, au plus 60 pages par nuit
    f_rp = CACHE / "resumes_pages.json"
    try:
        memo_rp = json.loads(f_rp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        memo_rp = {}
    if not RAPIDE and ia.disponible():
        horizon = (aujourd + timedelta(days=14)).isoformat()
        faits_rp = 0
        st_rp = {"écrits": 0, "vides": 0, "illisibles": 0, "erreurs IA": 0}
        # (11 déc.) première version : 212 pages lues, 4 résumés (réponse IA coupée) : on refait les vides
        memo_rp = {k: v for k, v in memo_rp.items() if v.get("resume") or v.get("v") == 2}
        for e in sorted(events + expos, key=lambda x: x.get("date") or x.get("debut") or ""):
            u = e.get("url") or ""
            d0 = e.get("date") or e.get("debut") or ""
            if len((e.get("resume") or "").strip()) >= 25 or not u.startswith("http") or d0 > horizon \
                    or len(urlparse(u).path.strip("/")) < 3 or u in memo_rp \
                    or any(x in u for x in ("://montreal.ca", "songkick.com", "facebook.com", "instagram.com", "ra.co/")):
                continue
            if faits_rp >= int(reglages.get("max_resumes_pages", 60)):
                break
            faits_rp += 1
            try:
                html_rp = telecharger(u, "text/html").text
            except Exception as exc:  # (18 déc. 2026) page illisible : pas réessayée avant 7 jours (31 pages relues en
                st_rp["illisibles"] += 1  # vain à chaque passage, au détriment des autres)
                memo_rp[u] = {"resume": "", "le": aujourd.isoformat(), "illisible": True}
                if st_rp["illisibles"] <= 3:
                    print(f"  résumé : page illisible {u} : {exc}")
                continue
            try:
                r_rp = ia.resume_depuis_page(e["titre"], e.get("lieu", ""), texte_page(html_rp, u)[:8000])
            except Exception as exc:
                st_rp["erreurs IA"] += 1
                if st_rp["erreurs IA"] <= 3:
                    print(f"  résumé : erreur IA {u} : {exc}")
                continue
            st_rp["écrits" if r_rp else "vides"] += 1
            memo_rp[u] = {"resume": r_rp, "le": aujourd.isoformat(), "v": 2}
        limite_rp = (aujourd - timedelta(days=60)).isoformat()
        limite_ill = (aujourd - timedelta(days=7)).isoformat()
        memo_rp = {k: v for k, v in memo_rp.items()
                   if v.get("le", "") >= (limite_ill if v.get("illisible") else limite_rp)}
        f_rp.write_text(json.dumps(memo_rp, ensure_ascii=False), encoding="utf-8")
        print(f"Résumés écrits depuis la page : {faits_rp} pages lues, {st_rp}")
    for e in events + expos:
        r = (memo_rp.get(e.get("url") or "") or {}).get("resume")
        if r and len((e.get("resume") or "").strip()) < 25:
            e["resume"] = r
    # (18 déc. 2026) mémoire des résumés : une sortie qui avait un résumé le garde si une lecture suivante n'en donne
    # plus (227 résumés perdus les 11 et 14 déc. ; couverture tombée de 92 % à 66 %). Testé : test_resumes_memoire.py.
    f_rm = CACHE / "resumes_memoire.json"
    try:
        memo_rm = json.loads(f_rm.read_text(encoding="utf-8")) if f_rm.exists() else {}
    except ValueError:
        memo_rm = {}
    n_rm = completer_resumes_memoire(events + expos, memo_rm)
    nettoyer_resumes(events + expos)
    memoriser_resumes(events + expos, memo_rm, aujourd.isoformat())
    f_rm.write_text(json.dumps(memo_rm, ensure_ascii=False), encoding="utf-8")
    print(f"Résumés repris de la mémoire : {n_rm} ; mémoire : {len(memo_rm)}")
    print(f"[{datetime.now():%H:%M:%S}] exactitude…", flush=True)

    # ---- Exactitude (collecteur/qualite.py) : règles, contre-vérification des 3 prochains jours, contrôle du lundi
    try:
        events, expos, journal_q = qualite.regles(events, expos, lieux.coord)
        events, j2, stats_cv = qualite.contre_verifier(events, aujourd, telecharger, texte_page,
                                                       max_pages=0 if RAPIDE else 2 if ESSAI else 220)
        journal_q += j2
        import normalisation as _norm
        journal_q += _norm.CONFLITS  # désaccords entre sources (heures différentes, heure par défaut écartée)
        controle = qualite.controle_aleatoire(events, aujourd, telecharger, texte_page, ia) if aujourd.weekday() == 0 and not RAPIDE else None
        a_surveiller = qualite.fiabilite(events, journal_q, controle, aujourd)
        qualite.ecrire(aujourd, journal_q, stats_cv, controle, a_surveiller)
        try:  # sorties annoncées par 2 sites ou plus (recoupées), pour le rapport du lundi
            fq = SORTIE.parent / "qualite.json"
            q = json.loads(fq.read_text(encoding="utf-8"))
            q["recoupees"] = {"total": len(events), "deux_sources_ou_plus": sum(1 for e in events if e.get("confirmations", 1) >= 2)}
            fq.write_text(json.dumps(q, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception as exc:
            print(f"Recoupement : {exc}")
        notes["qualite"] = {"regles": len(journal_q), "contreverif": stats_cv,
                            "controle": controle and f"{controle['exactes']}/{controle['verifiees']} exactes"}
        print(f"Exactitude : {len(journal_q)} corrections ou alertes ; contre-vérification {stats_cv}"
              + (f" ; contrôle aléatoire {controle['exactes']}/{controle['verifiees']}" if controle else ""))
    except Exception as exc:
        traceback.print_exc(limit=2)
        print(f"Exactitude : contrôles en échec ({exc}) ; publication quand même")
    print(f"[{datetime.now():%H:%M:%S}] traductions…", flush=True)
    traduire_resumes(events + expos)
    print(f"[{datetime.now():%H:%M:%S}] écriture du site…", flush=True)

    expos[:] = reclasser_expos(expos)
    marquer_fermetures(events, expos, aujourd)
    apres_minuit(events)
    gratuit_douteux(events)
    utilises = {e["lieu"] for e in events} | {x["lieu"] for x in expos}
    noms_sources = conf.get("noms_sources", {})
    data = {
        "version": 3,
        "licence": "CC BY-NC 4.0 (https://creativecommons.org/licenses/by-nc/4.0/) : réutilisation non commerciale en citant ccmtl.ca",
        "miseAJour": aujourd.isoformat(),
        "debut": aujourd.isoformat(),
        "fin": fin.isoformat(),
        "completJusqua": (aujourd + timedelta(days=int(reglages.get("horizon_complet_jours", 14)) - 1)).isoformat(),
        "sources": {k: v for k, v in noms_sources.items() if any(e["source"] == k for e in events)},
        "events": events,
        "expos": expos,
        "lieux": {n: lieux.coord(n) for n in sorted(utilises)},
    }
    n_arch = archiver_publication_precedente(SORTIE, aujourd)
    agenda.publier(events, SORTIE.parent / "ics")  # un fichier .ics par événement (ajout direct au calendrier)
    try:  # disparitions depuis la publication précédente (sorties à venir qui ne sont plus au calendrier)
        # référence : la publication de la veille, gardée à la première écriture du jour (les écritures suivantes du
        # même jour, assemblage rapide puis enrichissement, se comparent à elle aussi)
        f_veille = CACHE / "publication_veille.json"
        ref = json.loads(f_veille.read_text(encoding="utf-8")) if f_veille.exists() else {}
        if ref.get("_jour") != aujourd.isoformat() and SORTIE.exists():
            ref = json.loads(SORTIE.read_text(encoding="utf-8"))
            ref = {"_jour": aujourd.isoformat(), "events": ref.get("events", []), "expos": ref.get("expos", [])}
            if not ESSAI:
                f_veille.write_text(json.dumps(ref, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        avant = ref
        cle_ = lambda x: (plat(x.get("titre", ""))[:30], x.get("date") or x.get("debut", ""))  # noqa: E731  (salle précisée : pas une disparition)
        maintenant = {cle_(x) for x in data["events"] + data["expos"]}
        motifs = {}
        for regle, xs in rejets.items():
            for x in xs:
                motifs.setdefault((plat(x["titre"])[:30], x["date"].split(" → ")[0]), regle)
        disparues = []
        for x in (avant.get("events") or []) + (avant.get("expos") or []):
            fin_x = x.get("date") or x.get("fin", "")
            if fin_x >= aujourd.isoformat() and cle_(x) not in maintenant:
                disparues.append({"titre": x.get("titre"), "date": x.get("date") or f'{x.get("debut")} → {x.get("fin")}',
                                  "lieu": x.get("lieu"), "url": x.get("url"),
                                  "raison": motifs.get(cle_(x), "plus annoncée par sa source (ou titre, date ou salle changés)")})
        (SORTIE.parent / "rejets.json").write_text(json.dumps({
            "date": aujourd.isoformat(),
            "regles": {r: len(xs) for r, xs in sorted(rejets.items(), key=lambda kv: -len(kv[1]))},
            "par_motif": {r: dict(collections.Counter(x.get("detail", "") for x in xs).most_common(60))
                          for r, xs in rejets.items() if any(x.get("detail") for x in xs)},
            "exemples": {r: xs[:40] for r, xs in rejets.items()},
            "disparues": {"total": len(disparues), "liste": disparues[:300]},
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"Fiches écartées : {sum(len(x) for x in rejets.values())} ; disparues depuis hier : {len(disparues)}.")
    except Exception as exc:
        print(f"Rapport des fiches écartées en échec : {exc}")
    SORTIE.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    try:  # page « Nos sources » : une erreur ici ne doit pas empêcher le rapport et la mémoire des salles
        ecrire_liste_sources(conf, rapport)
    except Exception as exc:
        print(f"Liste des sources en échec : {exc}")
    LIEUX.write_text(json.dumps(lieux.data, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    if journal_rep:
        notes["reparations"] = journal_rep
    # ---- Découverte de nouvelles sources : une fois par semaine (dimanche), ou sur demande (DECOUVERTE=1)
    if (aujourd.weekday() == 6 or os.environ.get("DECOUVERTE") == "1") and not RAPIDE:
        try:
            notes["decouverte"] = autoentretien.decouvrir(events, sources, rapport, CONNECTEURS["page_ia"], telecharger,
                                                          aujourd, fin)
            for ligne in notes["decouverte"]:
                print(f"Découverte : {ligne}")
        except Exception as exc:
            print(f"Découverte en échec : {exc}")
    if connecteurs.ROBOTS_REFUS:  # pages que leur site demande aux robots de ne pas lire (mode observer)
        notes["robots_refus"] = dict(sorted(connecteurs.ROBOTS_REFUS.items(), key=lambda x: -x[1])[:60])
    # (1er déc. 2026) compteurs des étapes, comparés d'une collecte à l'autre par outils/sante.py (garde-fous) : une
    # étape qui ne fait plus rien sans erreur (archives vides, fiches perdues) est repérée le lendemain
    notes["etapes"] = {"archives_ajouts": n_arch, "evenements": len(events),
                       "sans_heure": sum(1 for e in events if not e.get("heure")),
                       "lieu_a_confirmer": sum(1 for e in events if e.get("lieu") == "Lieu à confirmer"),
                       "fiches_ville_pi": len(mac), "liens_salle": st_liens}
    RAPPORT.write_text(json.dumps({"date": aujourd.isoformat(), "statut": "publié", "evenements": len(events),
                                   "expositions": len(expos), "nouvelles_salles": sorted(set(nouveaux_lieux)),
                                   "notes": notes, "alerte": ia.ALERTE, "sources": rapport}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"OK : {len(events)} événements, {len(expos)} expositions/pièces à l'affiche, "
          f"{len(set(nouveaux_lieux))} nouvelles salles.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
