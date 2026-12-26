"""Connecteurs : chacun lit une source et renvoie des événements « bruts » (dicts) et des séries.

Format brut d'un événement :
  titre, date (AAAA-MM-JJ), heure (HH:MM ou None), lieu, adresse, ville, url, categorie,
  discipline (optionnelle), complet, annule, jeune_public, source
Format d'une série (exposition ou pièce « à l'affiche ») :
  titre, lieu, adresse, ville, debut, fin, discipline, url, source
"""
from __future__ import annotations

import hashlib
import os
import signal
import atexit
import csv
import io
import json
import re
from pathlib import Path
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urljoin, urlparse
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

import ia
from ics import parse_ics
from normalisation import PAS_DES_SALLES, plat

MTL = ZoneInfo("America/Toronto")
# Format habituel des robots (« Mozilla/5.0 (compatible; Nom/version; +site) ») : certains sites refusent les autres.
UA = "Mozilla/5.0 (compatible; CalendrierCulturelMTL/1.0; +https://ccmtl.ca; projet benevole sans but lucratif)"  # ASCII seulement : le pare-feu du MAC rejetait le « é » (10 déc. 2026)
MOIS_FR = ["janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout", "septembre", "octobre",
           "novembre", "decembre"]
MOIS_EN = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december"]


# robots.txt de chaque site. Mode « observer » (par défaut) : on note les pages que le site demande aux robots de ne pas
# lire (rapport : notes.robots_refus) ; mode « respecter » (ROBOTS_MODE=respecter) : on ne les lit pas.
_ROBOTS: dict = {}
ROBOTS_REFUS: dict[str, int] = {}


# Interfaces de programmation publiques, faites pour être appelées par des programmes, avec leurs propres règles
# d'usage (identification, une requête par seconde) : le robots.txt, qui vise les robots d'indexation, ne s'y applique pas.
API_PUBLIQUES = ("musicbrainz.org/ws/", "query.wikidata.org/sparql", "api.themoviedb.org", "api.github.com",
                 "donnees.montreal.ca")


# Pages lues avec l'accord écrit de l'organisme concerné : le robots.txt de la plateforme qui les héberge ne s'applique pas.
PERMISSIONS = ("calendar.google.com/calendar/ical/drsjurh83cbqpbdiapam7rou6c",  # LESPACEMAKER, accord le 10 nov. 2026
               "calendar.google.com/calendar/ical/lmcb381tv4apq9pcfqtphb2n3o",  # LESPACEMAKER (formations), idem
               "omniwebticketing.com/cinematheque")  # Cinémathèque québécoise, accord obtenu le 17 nov. 2026


def robots_permet(url: str) -> bool:
    from urllib.robotparser import RobotFileParser
    if any(a in url for a in API_PUBLIQUES + PERMISSIONS):
        return True
    u = urlparse(url)
    hote = f"{u.scheme}://{u.netloc}"
    if hote not in _ROBOTS:
        rp = None
        try:
            r = requests.get(hote + "/robots.txt", timeout=10, headers={"User-Agent": UA})
            if r.status_code == 200 and "text" in r.headers.get("Content-Type", "text"):
                rp = RobotFileParser()
                rp.parse(r.text.splitlines())
        except Exception:
            rp = None
        _ROBOTS[hote] = rp
    rp = _ROBOTS[hote]
    return rp is None or rp.can_fetch("CalendrierCulturelMTL", url)


def _autre_ville(demande: str, final: str) -> bool:
    """Vrai si une page demandée pour Montréal a été redirigée ailleurs (ex. ma.to qui envoie les serveurs de GitHub,
    situés aux États-Unis, vers les événements de Washington)."""
    a, b = (demande or "").lower(), (final or "").lower()
    return any(v in a for v in ("montreal", "mtl")) and b and not any(v in b for v in ("montreal", "mtl"))


# (11 déc. 2026, consigne d'Alexandre) sites jamais lus, par aucun chemin (sources, festivals, fiches, navigateur, Pi)
HOTES_INTERDITS = ("ra.co", "zeffy.com", "facebook.com", "instagram.com")


def interdit(url: str) -> bool:
    h = urlparse(url or "").netloc.lower().split(":")[0]
    return any(h == d or h.endswith("." + d) for d in HOTES_INTERDITS)


def telecharger(url: str, accept: str = "*/*") -> requests.Response:
    import os
    if interdit(url):
        raise PermissionError(f"site exclu par consigne : jamais lu ({url})")
    if not robots_permet(url):
        cle = urlparse(url).netloc + urlparse(url).path[:40]
        ROBOTS_REFUS[cle] = ROBOTS_REFUS.get(cle, 0) + 1
        if os.environ.get("ROBOTS_MODE") == "respecter":
            raise PermissionError(f"robots.txt du site : lecture non souhaitée ({url})")
    r = requests.get(url, timeout=40, headers={"User-Agent": UA, "Accept": accept, "Accept-Language": "fr-CA,fr;q=0.9,en;q=0.5"})
    r.raise_for_status()
    if _autre_ville(url, r.url):
        raise ValueError(f"page redirigée vers une autre ville ({r.url[:80]}) : ignorée")
    if not r.encoding or r.encoding.lower() == "iso-8859-1":
        r.encoding = r.apparent_encoding or "utf-8"
    return r


def brut(**kw) -> dict:
    base = dict(titre="", date="", heure=None, lieu="", adresse="", ville="", url="", categorie="",
                discipline="", complet=False, annule=False, jeune_public=False, source="",
                description="", prix="", billets="", image="", aussi=[])
    base.update({k: v for k, v in kw.items() if v is not None})
    base["titre"] = re.sub(r"\s+", " ", str(base["titre"])).strip()
    return base


def _heure(dt) -> str | None:
    if isinstance(dt, datetime):
        h = dt.astimezone(MTL) if dt.tzinfo else dt
        return None if (h.hour, h.minute) == (0, 0) else f"{h.hour:02d}:{h.minute:02d}"
    return None


def _jour(dt) -> date:
    if isinstance(dt, datetime):
        return (dt.astimezone(MTL) if dt.tzinfo else dt).date()
    return dt


def _iso(s: str):
    """Date/heure ISO tolérante : '2026-10-28', '2026-10-28 19:30:00', '2026-10-28T19:30:00-04:00'."""
    s = (s or "").strip().replace("Z", "+00:00")
    if not s:
        return None
    try:
        if len(s) == 10:
            return date.fromisoformat(s)
        dt = datetime.fromisoformat(s.replace(" ", "T", 1))
        return dt.astimezone(MTL) if dt.tzinfo else dt.replace(tzinfo=MTL)
    except ValueError:
        return None


# ---------------------------------------------------------------- Ville de Montréal (CSV ouvert)
DIAG: list[str] = []  # remarques pour le rapport de collecte (raisons d'un résultat vide, colonnes lues…)


def _col(row: dict, *noms: str) -> str:
    cles = {plat(k): k for k in row}
    for n in noms:
        k = cles.get(plat(n))
        if k is not None and row[k] and str(row[k]).strip().lower() not in ("nan", "none", "null", "n/a", "-"):
            return str(row[k]).strip()
    return ""


def ville_csv(cfg: dict, debut: date, fin: date, **_) -> tuple[list, list]:
    r = telecharger(cfg["url"], "text/csv")
    texte = r.content.decode("utf-8-sig", errors="replace")
    lecteur = csv.DictReader(io.StringIO(texte))
    print(f"  colonnes : {lecteur.fieldnames}")
    DIAG.append(f"colonnes du fichier : {', '.join(lecteur.fieldnames or [])}"[:600])
    evs, series = [], []
    for row in lecteur:
        titre = _col(row, "titre", "title", "nom")
        d1 = _iso(_col(row, "date_debut", "debut", "date_de_debut", "start_date", "date"))
        d2 = _iso(_col(row, "date_fin", "fin", "date_de_fin", "end_date")) or d1
        if not titre or d1 is None:
            continue
        # « emplacement » = En salle / À l'extérieur / En ligne (pas un nom de salle) ; le nom est dans « titre_adresse »
        emplacement = plat(_col(row, "emplacement"))
        if emplacement == "en ligne":
            continue  # activité en ligne : pas une sortie
        lieu = _col(row, "titre_adresse", "lieu", "nom_lieu", "nom_emplacement", "lieu_nom", "titre_lieu",
                    "nom_du_lieu", "installation", "nom_installation")
        if plat(lieu) == "en ligne":
            continue
        if plat(lieu) in PAS_DES_SALLES:  # « En salle », « À l'extérieur » : pas un nom de salle (vu le 28 oct. 2026)
            lieu = ""
        lat, lon = _col(row, "lat", "latitude", "y"), _col(row, "long", "lon", "longitude", "x")
        if not lieu and re.fullmatch(r"-?\d+\.\d+", lat or "") and re.fullmatch(r"-?\d+\.\d+", lon or ""):
            lieu = f"@{lat},{lon}"  # pas de nom : la collecte cherche la salle connue la plus proche
        adresse = _col(row, "adresse_principale", "adresse", "address")
        typ = _col(row, "type_evenement", "type", "categorie")
        url = _col(row, "url_fiche", "url", "lien")
        statut = plat(_col(row, "statut", "etat", "status"))
        annule = any(m in statut for m in ["annule", "reporte"]) or bool(re.search(r"\((annul|report)", titre, re.I))
        complet = "complet" in statut or "(complet)" in titre.lower()
        titre = re.sub(r"\s*\((complet|annul[ée]+|report[ée]+)\)\s*", " ", titre, flags=re.I).strip()
        j1, j2 = _jour(d1), _jour(d2)
        if j2 < debut or j1 > fin:
            continue
        duree = (j2 - j1).days
        if duree >= 2:
            if "expos" in plat(typ + " " + titre) or "art public" in plat(typ):
                series.append(dict(titre=titre, lieu=lieu, adresse=adresse, ville="Montréal", debut=j1.isoformat(),
                                   fin=j2.isoformat(), discipline="expo", url=url, source="ville"))
            continue  # longues séries de cours, etc. : ignorées
        evs.append(brut(titre=titre, date=j1.isoformat(), heure=_heure(d1), lieu=lieu, adresse=adresse,
                        ville="Montréal", url=url, categorie=typ, complet=complet, annule=annule,
                        jeune_public=bool(re.search(r"\b\d+\s*(à|-)\s*\d+\s*ans\b|enfant|famille|0-5|tout-petits",
                                                    titre + " " + _col(row, "public_cible"), re.I)),
                        description=_col(row, "description", "resume", "description_courte"),
                        prix=_col(row, "cout", "coût", "prix", "tarif"), source="ville"))
    return evs, series


# ---------------------------------------------------------------- Calendriers iCal
def url_calendrier(url: str) -> str:
    """Accepte webcal://, un lien Google Agenda « intégrer » ou « partager », ou un lien .ics direct."""
    url = url.strip()
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    p = urlparse(url)
    if "calendar.google.com" in p.netloc and "/ical/" not in p.path:
        q = parse_qs(p.query)
        cid = (q.get("src") or q.get("cid") or [""])[0]
        if cid:
            return f"https://calendar.google.com/calendar/ical/{requests.utils.quote(cid, safe='')}/public/basic.ics"
    return url


def ics(cfg: dict, debut: date, fin: date, **_) -> tuple[list, list]:
    texte = telecharger(url_calendrier(cfg["url"]), "text/calendar").text
    return _depuis_ics(texte, cfg, debut, fin), []


def _depuis_ics(texte: str, cfg: dict, debut: date, fin: date) -> list:
    out = []
    for e in parse_ics(texte, debut, fin):
        jour = _jour(e["debut"])
        if jour < debut or jour > fin:
            continue
        lieu = cfg.get("lieu") or (e["lieu"].split(",")[0] if e["lieu"] else "")
        out.append(brut(titre=e["titre"], date=jour.isoformat(), heure=None if e["journee"] else _heure(e["debut"]),
                        lieu=lieu, adresse=cfg.get("adresse") or e["lieu"], ville="",
                        url=e["url"] or cfg.get("page", "") or "", categorie=cfg.get("categorie", ""),
                        discipline=cfg.get("discipline", ""), annule=e["annule"], description=e["description"],
                        source=cfg.get("cle_source", "calendrier")))
    return out


# ---------------------------------------------------------------- Données structurées schema.org (JSON-LD)
TYPES_EVENT = {"event", "musicevent", "theaterevent", "danceevent", "comedyevent", "screeningevent",
               "exhibitionevent", "festival", "socialevent", "visualartsevent", "literaryevent", "childrensevent"}


def _objets_jsonld(html: str):
    soupe = BeautifulSoup(html, "html.parser")
    for s in soupe.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(s.string or s.get_text() or "")
        except (json.JSONDecodeError, TypeError):
            continue
        # Index des objets nommés par « @id » : un lieu peut être décrit une fois et seulement référencé ailleurs
        ids, pile = {}, [data]
        while pile:
            o = pile.pop()
            if isinstance(o, list):
                pile.extend(o)
            elif isinstance(o, dict):
                if o.get("@id") and len(o) > 1:
                    ids.setdefault(o["@id"], o)
                pile.extend(v for v in o.values() if isinstance(v, (dict, list)))

        def resoudre(x):
            if isinstance(x, dict) and set(x) <= {"@id", "@type"} and x.get("@id") in ids:
                return ids[x["@id"]]
            if isinstance(x, str) and x in ids:
                return ids[x]
            return x

        pile = [data]
        while pile:
            o = pile.pop()
            if isinstance(o, list):
                pile.extend(o)
            elif isinstance(o, dict):
                t = o.get("@type")
                types = {plat(x).replace(" ", "") for x in (t if isinstance(t, list) else [t]) if x}
                if types & TYPES_EVENT:
                    if "location" in o:
                        loc = o["location"]
                        o["location"] = [resoudre(x) for x in loc] if isinstance(loc, list) else resoudre(loc)
                    yield o
                for k in ("@graph", "itemListElement", "item", "subEvent", "event", "events"):
                    if k in o:
                        enfants = o[k]
                        # séances d'un festival : elles héritent du lieu de l'événement parent s'il n'en ont pas
                        if k in ("subEvent", "event", "events") and o.get("location"):
                            for c in (enfants if isinstance(enfants, list) else [enfants]):
                                if isinstance(c, dict) and not c.get("location"):
                                    c["location"] = o["location"]
                        pile.append(enfants)


def evenements_jsonld(html: str, page_url: str, cfg: dict, debut: date, fin: date) -> tuple[list, list]:
    evs, series = [], []
    for o in _objets_jsonld(html):
        d1, d2 = _iso(str(o.get("startDate", ""))), _iso(str(o.get("endDate", "")))
        if d1 is None:
            continue
        loc = o.get("location") or {}
        if isinstance(loc, list):
            loc = loc[0] if loc else {}
        lieu = loc.get("name", "") if isinstance(loc, dict) else str(loc)
        adr = loc.get("address", "") if isinstance(loc, dict) else ""
        if isinstance(adr, dict):
            ville = adr.get("addressLocality", "")
            adr = " ".join(str(adr.get(k, "")) for k in ("streetAddress", "addressLocality")).strip()
        else:
            ville = ""
        statut = plat(str(o.get("eventStatus", "")))
        url = urljoin(page_url, o.get("url") or "") or page_url
        j1 = _jour(d1)
        j2 = _jour(d2) if d2 else j1
        titre = o.get("name", "")
        if (j2 - j1).days >= 2 and _heure(d1) is None:
            if j2 >= debut and j1 <= fin:
                series.append(dict(titre=titre, lieu=cfg.get("lieu") or lieu, adresse=adr, ville=ville,
                                   debut=j1.isoformat(), fin=j2.isoformat(), discipline=cfg.get("discipline") or "autre",
                                   url=url, source=cfg.get("cle_source", "calendrier")))
            continue
        if j1 < debut or j1 > fin:
            continue
        offres = o.get("offers") or {}
        if isinstance(offres, list):
            offres = offres[0] if offres else {}
        if not isinstance(offres, dict):
            offres = {}
        dispo = plat(str(offres.get("availability", "")))
        prix = ""
        if offres.get("price") not in (None, ""):
            p = str(offres.get("price"))
            # (26 déc. 2026) prix 0 = souvent « non renseigné » (Hommage à Vienne « Gratuit » à 100 $) : pas de prix
            prix = "" if p in ("0", "0.0", "0.00") else f'{p} $'
        img = o.get("image") or ""
        if isinstance(img, list):
            img = img[0] if img else ""
        if isinstance(img, dict):
            img = img.get("url", "")
        evs.append(brut(titre=titre, date=j1.isoformat(), heure=_heure(d1), lieu=cfg.get("lieu") or lieu,
                        adresse=adr, ville=ville, url=url, categorie=str(o.get("@type", "")),
                        discipline=cfg.get("discipline", ""), annule="cancel" in statut or "postpon" in statut,
                        complet="soldout" in dispo.replace(" ", ""), description=str(o.get("description") or ""),
                        prix=prix, billets=urljoin(page_url, offres.get("url") or "") if offres.get("url") else "",
                        image=urljoin(page_url, str(img)) if img else "", source=cfg.get("cle_source", "calendrier")))
    return evs, series


def jsonld(cfg: dict, debut: date, fin: date, **_) -> tuple[list, list]:
    html = telecharger(cfg["url"], "text/html").text
    return evenements_jsonld(html, cfg["url"], cfg, debut, fin)


# ---------------------------------------------------------------- Gancio (ex. Ask A Punk)
def gancio(cfg: dict, debut: date, fin: date, **_) -> tuple[list, list]:
    base = cfg["url"].rstrip("/")
    t1 = int(datetime.combine(debut, datetime.min.time(), MTL).timestamp())
    t2 = int(datetime.combine(fin + timedelta(days=1), datetime.min.time(), MTL).timestamp())
    data = telecharger(f"{base}/api/events?start={t1}&end={t2}&show_recurrent=true", "application/json").json()
    return evenements_gancio(data, base, cfg), []


def evenements_gancio(data: list, base: str, cfg: dict) -> list:
    out = []
    for e in data if isinstance(data, list) else []:
        ts = e.get("start_datetime")
        if not ts:
            continue
        dt = datetime.fromtimestamp(int(ts), MTL)
        place = e.get("place") or {}
        out.append(brut(titre=e.get("title", ""), date=dt.date().isoformat(), heure=f"{dt.hour:02d}:{dt.minute:02d}",
                        lieu=place.get("name", ""), adresse=place.get("address", ""), ville="",
                        url=f'{base}/event/{e.get("slug") or e.get("id")}',
                        categorie=" ".join(str(t) for t in e.get("tags", []) if isinstance(t, str)),
                        discipline=cfg.get("discipline", "musique"),
                        description=BeautifulSoup(e.get("description") or "", "html.parser").get_text(" ", strip=True),
                        source=cfg.get("cle_source", "askapunk")))
    return out


# ---------------------------------------------------------------- Wix Events (ex. Film Club du Montreal Art Center)
def wix_evenements(cfg: dict, debut: date, fin: date, **_) -> tuple[list, list]:
    """(7 déc. 2026) Les sites Wix glissent leurs événements en JSON dans la page : titre, début exact (UTC), image,
    adresse de la page. Lecture directe, sans IA. Option « retirer » : motif ôté du début des titres (« Projection: »)."""
    base = re.match(r"https?://[^/]+", cfg["url"]).group(0)
    html = telecharger(cfg["url"], "text/html").text
    out, vus = [], set()
    for m in re.finditer(r'"scheduling":\{"config":\{[^{}]*?"startDate":"([^"]+)"', html):
        bloc = html[m.end():m.end() + 6000]
        t, sl = re.search(r'"title":"((?:[^"\\]|\\.)*)"', bloc), re.search(r'"slug":"([^"]+)"', bloc)
        dt = _iso(m.group(1))
        if not (t and sl and isinstance(dt, datetime)) or sl.group(1) in vus:
            continue
        vus.add(sl.group(1))
        if not (debut <= dt.date() <= fin):
            continue
        titre = json.loads(f'"{t.group(1)}"')
        if cfg.get("retirer"):
            titre = re.sub(cfg["retirer"], "", titre, flags=re.I).strip()
        im = re.search(r'"mainImage":\{[^{}]*?"url":"([^"]+)"', bloc)
        de = re.search(r'"description":"((?:[^"\\]|\\.)*)"', bloc)
        out.append(brut(titre=titre, date=dt.date().isoformat(), heure=f"{dt.hour:02d}:{dt.minute:02d}",
                        lieu=cfg.get("lieu", ""), adresse=cfg.get("adresse", ""), url=f"{base}/event-details/{sl.group(1)}",
                        discipline=cfg.get("discipline", ""), source=cfg.get("cle_source", cfg.get("cle", "salles")),
                        image=json.loads(f'"{im.group(1)}"') if im else "",
                        description=json.loads(f'"{de.group(1)}"') if de else ""))
    # texte répété sur chaque fiche (« Le film sera présenté en version originale… ») : pas un résumé
    n = {}
    for e in out:
        n[e["description"]] = n.get(e["description"], 0) + 1
    for e in out:
        if n[e["description"]] >= 3:
            e["description"] = ""
    return out, []


# ---------------------------------------------------------------- Pages ordinaires (lecture par l'IA)
def texte_json(brut: str) -> str:
    """Réponse JSON d'une API publique (ex. WordPress /wp-json/…) mise en texte lisible pour l'IA : une fiche par objet,
    les champs en clair (HTML retiré, accents décodés) au lieu des « \\u00e9 » et balises échappées (20 nov. 2026)."""
    try:
        d = json.loads(brut)
    except ValueError:
        return brut

    def clair(v):
        if isinstance(v, dict):
            v = v.get("rendered", v)
        if isinstance(v, (dict, list)):
            return json.dumps(v, ensure_ascii=False)
        v = str(v)
        return re.sub(r"\s+", " ", BeautifulSoup(v, "html.parser").get_text(" ") if "<" in v else v).strip()
    objets = d if isinstance(d, list) else [d]
    return "\n\n".join("\n".join(f"{k} : {clair(v)}" for k, v in o.items()) if isinstance(o, dict) else str(o)
                       for o in objets)


def texte_page(html: str, base_url: str) -> str:
    soupe = BeautifulSoup(html, "html.parser")
    for tag in soupe(["script", "style", "noscript", "svg", "iframe", "header", "footer", "form"]):
        tag.decompose()
    for a in soupe.find_all("a", href=True):
        t = a.get_text(" ", strip=True)
        if t:
            a.replace_with(f"{t} <{urljoin(base_url, a['href'])}>")
    texte = soupe.get_text("\n")
    texte = re.sub(r"[ \t]+", " ", texte)
    return re.sub(r"\n\s*\n+", "\n", texte).strip()


def urls_modele(cfg: dict, debut: date, fin: date) -> list[str]:
    """Développe {jour} {mois_fr} {month_en} {annee} {page} {date} (AAAA-MM-JJ) selon cfg['repeter'] : jour | mois | (rien)."""
    modele = cfg["url"]
    rep = cfg.get("repeter")
    urls = []
    if rep == "jour":
        n = min(int(cfg.get("jours", 14)), (fin - debut).days + 1)
        for i in range(n):
            d = debut + timedelta(days=i)
            urls.append(modele.format(jour=d.day, mois_fr=MOIS_FR[d.month - 1], month_en=MOIS_EN[d.month - 1],
                                      annee=d.year, page=1, date=d.isoformat()))
    elif rep == "mois":
        d = debut.replace(day=1)
        for _ in range(int(cfg.get("mois", 2))):
            for p in range(1, int(cfg.get("pages", 1)) + 1):
                urls.append(modele.format(jour=1, mois_fr=MOIS_FR[d.month - 1], month_en=MOIS_EN[d.month - 1],
                                          annee=d.year, page=p, date=d.isoformat()))
            d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    else:
        urls.append(modele)
    return list(dict.fromkeys(urls))


# ---- Mémoire des pages déjà lues par l'IA : une page dont le texte n'a pas changé n'est pas relue (gratuit).
EMPREINTES = Path(__file__).parent / "cache" / "empreintes.json"
_memoire: dict | None = None


def _mem() -> dict:
    global _memoire
    if _memoire is None:
        try:
            _memoire = json.loads(EMPREINTES.read_text(encoding="utf-8"))
        except Exception:
            _memoire = {}
    return _memoire


def sauver_memoire(aujourd: date) -> None:
    """Garde les lectures des 45 derniers jours."""
    if _memoire is None:
        return
    limite = (aujourd - timedelta(days=45)).isoformat()
    garde = {k: v for k, v in _memoire.items() if v.get("vu", "") >= limite}
    EMPREINTES.parent.mkdir(exist_ok=True)
    EMPREINTES.write_text(json.dumps(garde, ensure_ascii=False), encoding="utf-8")


def extraire_avec_memoire(url: str, texte: str, debut: date, fin: date, mise_en_page: str = "") -> dict:
    cle = hashlib.sha1((url + "\n" + mise_en_page + "|v2|" + texte).encode()).hexdigest()  # v2 : avec « a_venir »
    m = _mem().get(cle)
    if m and m.get("debut", "") <= debut.isoformat() and m.get("fin", "") >= (fin - timedelta(days=14)).isoformat():
        m["vu"] = date.today().isoformat()
        return m["data"]
    data = ia.extraire_page(url, texte, debut.isoformat(), fin.isoformat(), mise_en_page)
    _mem()[cle] = {"data": data, "debut": debut.isoformat(), "fin": fin.isoformat(), "vu": date.today().isoformat()}
    return data


NAV_AUTO = ("zeffy.com",)  # plateformes toujours en JavaScript : navigateur d'office, même pour les festivals
_NAV = {}  # navigateur partagé par toutes les pages d'une collecte


def _demarrer_navigateur() -> None:
    from playwright.sync_api import sync_playwright  # importé seulement si une source en a besoin
    _NAV["pw"] = sync_playwright().start()
    # --disable-dev-shm-usage : dans les conteneurs (GitHub Actions), la mémoire partagée est petite et Chrome
    # « plante » au bout de quelques pages lourdes (5 nov. 2026 : 20 sources perdues d'un coup)
    _NAV["nav"] = _NAV["pw"].chromium.launch(args=["--disable-dev-shm-usage", "--disable-gpu"])
    ctx = _NAV["nav"].new_context(user_agent=UA, locale="fr-CA", viewport={"width": 1280, "height": 2000})
    ctx.set_default_timeout(30000)  # aucune attente sans limite (12 nov. 2026 : la découverte restait bloquée dans le navigateur)
    ctx.route("**/*", lambda r: r.abort() if r.request.resource_type in ("image", "media", "font") else r.continue_())
    _NAV["ctx"] = ctx
    atexit.register(fermer_navigateur)


# Navigateur dans un processus à part (13 nov. 2026) : Chrome peut rester bloqué sans jamais rendre la main, et
# aucune limite de temps interne (Playwright, signal) ne l'interrompt de façon fiable ; l'enrichissement du 13 nov.
# est resté figé 1 h 50 jusqu'à la limite de GitHub. Ici, chaque page a au plus LIMITE_PAGE secondes : passé ce délai,
# le processus du navigateur (et son Chrome) est tué de l'extérieur, la page compte comme illisible, et la page
# suivante relance un navigateur neuf.
LIMITE_PAGE = 120
_TRAVAILLEUR = {}


def _boucle_travailleur(conn) -> None:
    os.setpgrp()  # son propre groupe : on peut le tuer avec Chrome et le pilote Playwright d'un seul coup
    while True:
        try:
            demande = conn.recv()
        except EOFError:
            break
        if demande is None:
            break
        try:
            conn.send(("ok", _page_rendue_locale(*demande)))
        except Exception as exc:
            conn.send(("err", f"{type(exc).__name__}: {exc}"))
    fermer_navigateur()


def _arreter_travailleur() -> None:
    t = _TRAVAILLEUR.pop("p", None)
    if t is None:
        return
    try:
        os.killpg(t.pid, signal.SIGKILL)
    except Exception:
        pass
    t.join(5)


def page_rendue(url: str, attente_ms: int = 2500) -> str:
    """HTML d'une page après exécution de son JavaScript (voir _page_rendue_locale), avec une limite de temps sûre."""
    if interdit(url):
        raise PermissionError(f"site exclu par consigne : jamais lu ({url})")
    import multiprocessing
    if "p" not in _TRAVAILLEUR or not _TRAVAILLEUR["p"].is_alive():
        _arreter_travailleur()
        mp = multiprocessing.get_context("fork")
        a, b = mp.Pipe()
        p = mp.Process(target=_boucle_travailleur, args=(b,), daemon=True)
        p.start()
        _TRAVAILLEUR.update(p=p, conn=a)
        if not _TRAVAILLEUR.get("atexit"):
            atexit.register(_arreter_travailleur)
            _TRAVAILLEUR["atexit"] = True
    conn = _TRAVAILLEUR["conn"]
    conn.send((url, attente_ms))
    if not conn.poll(LIMITE_PAGE):
        _arreter_travailleur()
        raise RuntimeError(f"navigateur bloqué plus de {LIMITE_PAGE} s : abandonné (navigateur)")
    try:
        etat, val = conn.recv()
    except EOFError:
        _arreter_travailleur()
        raise RuntimeError("navigateur arrêté (navigateur)")
    if etat == "err":
        raise RuntimeError(val)
    return val


def _page_rendue_locale(url: str, attente_ms: int = 2500, _essai: int = 0) -> str:
    """HTML d'une page après exécution de son JavaScript, dans Chrome sans fenêtre (Playwright).
    Le même nom de robot que pour les autres téléchargements. Les images, polices et vidéos ne sont pas chargées.
    Un onglet neuf par page ; si Chrome plante, il est relancé et la page réessayée une fois."""
    if "ctx" not in _NAV:
        _demarrer_navigateur()
    page = _NAV["ctx"].new_page()
    try:
        rep = page.goto(url, wait_until="domcontentloaded", timeout=45000)
        if rep is not None and rep.status >= 400:
            raise RuntimeError(f"{rep.status} {rep.status_text} (navigateur)")
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass  # certains sites ne se calment jamais (publicité, sondages) : on lit quand même
        for _ in range(3):  # listes chargées au défilement
            page.mouse.wheel(0, 4000)
            page.wait_for_timeout(500)
        page.wait_for_timeout(attente_ms)
        if _autre_ville(url, page.url):
            raise RuntimeError(f"page redirigée vers une autre ville ({page.url[:80]}) (navigateur)")
        html = page.content()
        # Beaucoup de sites (Wix, Squarespace, billetteries intégrées) affichent leur calendrier dans un cadre (iframe) :
        # on ajoute le contenu de chaque cadre à la page.
        for cadre in page.frames[1:]:
            try:
                html += "\n<section data-cadre>" + cadre.content() + "</section>"
            except Exception:
                pass
        return html
    except Exception as exc:
        if _essai == 0 and re.search(r"(?i)crash|closed|disconnected|Target", str(exc)):
            fermer_navigateur()  # Chrome a planté : on le relance, et on réessaie cette page une fois
            return _page_rendue_locale(url, attente_ms, _essai=1)
        raise
    finally:
        try:
            page.close()
        except Exception:
            pass


def fermer_navigateur() -> None:
    try:
        if "nav" in _NAV:
            _NAV["nav"].close()
            _NAV["pw"].stop()
    except Exception:
        pass
    _NAV.clear()


_ESSAIS_NAV = [0]  # essais automatiques dans le navigateur, par collecte
BLOQUEES: set[str] = set()  # pages refusées aux serveurs de GitHub (403) : publiées pour l'ordinateur à Montréal
_PAGES_MAC: dict = {}


def page_mac(url: str) -> str | None:
    """HTML d'une page lue par l'ordinateur à Montréal (collecteur/cache/pages_mac.json), s'il a moins de 3 jours."""
    import base64
    import gzip
    if not _PAGES_MAC:
        f = Path(__file__).parent / "cache" / "pages_mac.json"
        _PAGES_MAC.update(json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"_vide": {}})
    v = _PAGES_MAC.get(url)
    if not v or v.get("le", "") < (date.today() - timedelta(days=3)).isoformat():
        return None
    try:
        return "<!-- pagemac -->" + gzip.decompress(base64.b64decode(v["html"])).decode("utf-8", "replace")
    except Exception:
        return None


_MOTS_SALLE = re.compile(r"(?i)\||cin[ée]ma|cineplex|cin[ée]math[èe]que|salle|th[ée][âa]tre|mus[ée]e|centre|onf\b|auditorium|"
                         r"biblioth[èe]que|espace|studio|maison|place des arts|chapelle|église|eglise|cabaret|bar\b")


def lieux_par_texte(html: str, evs: list[dict]) -> int:
    """Salle de chaque séance lue dans le texte affiché : « Titre / 14:00 – 16:05 / Cineplex Quartier Latin | Salle 10 ».
    Les séances d'un même titre reçoivent leurs salles dans l'ordre de la page (seulement si le nombre concorde,
    ou si toutes les séances de ce titre ont la même salle)."""
    lignes = [l.strip() for l in BeautifulSoup(html, "html.parser").get_text("\n").splitlines() if l.strip()]
    vues: dict[str, list] = {}
    for i, l in enumerate(lignes):
        cle = plat(l)
        if len(cle) < 3:
            continue
        for j in range(i + 1, min(i + 8, len(lignes))):
            if re.match(r"^\d{1,2}[:h]\d{2}", lignes[j]):
                for k in range(j + 1, min(j + 4, len(lignes))):
                    if _MOTS_SALLE.search(lignes[k]) and len(lignes[k]) < 90 and not re.match(r"^\d{1,2}[:h]\d{2}", lignes[k]):
                        vues.setdefault(cle, []).append(re.sub(r"\s*-\s*Montr[ée]al$", "", lignes[k].split("|")[0]).strip())
                        break
                break
    n = 0
    par_titre: dict[str, list] = {}
    for e in sorted(evs, key=lambda x: (x["date"], x["heure"] or "")):
        par_titre.setdefault(plat(e["titre"]), []).append(e)
    for t, groupe in par_titre.items():
        salles = vues.get(t, [])
        if not salles:
            continue
        if len(set(salles)) == 1:
            choix = [salles[0]] * len(groupe)
        elif len(salles) == len(groupe):
            choix = salles
        else:
            continue
        for e, salle in zip(groupe, choix):
            if not e["lieu"]:
                e["lieu"] = salle
                n += 1
    return n


_PROG = re.compile(r"(?i)programm|saison|season|calendrier|calendar|agenda|spectacles|[àa][- ]l[’'-]?affiche|"
                   r"[ée]v[ée]nements|events?\b|shows?\b|what[’'s]* on|concerts|horaire|films?\b|s[ée]ances|cin[ée]ma|"
                   r"expositions?|exhibitions?|activit[ée]s|prochain|upcoming|line-?up|repr[ée]sentations")
_PAS_PROG = re.compile(r"(?i)abonn|subscri|archive|pass[ée]e?s|past|pr[ée]c[ée]dent|faq|contact|location|rental|don\b|"
                       r"donat|boutique|shop|emploi|job|carri|presse|press|m[ée]dia|scolaire|school|[ée]ducati|"
                       r"politique|privacy|confidential|connexion|login|compte|account|panier|cart|infolettre|newsletter|"
                       r"facebook|instagram|twitter|youtube|mailto:|tel:|\.pdf|\.jpg|\.png|#|appel|call-for|soumettre|submit|"
                       r"bilan|mot-d|[ée]dito|direction|camp|p[ée]dagog|ant[ée]rieur|priv[ée]|accessib|r[ée]servation|a-propos|about")


PROGRAMMATION_AUTO = True  # pages de programmation cherchées depuis la page d'accueil (10 nov. 2026)
SEUIL_MINCE = 3  # une salle qui n'annonce que 3 sorties ou moins : on élargit la recherche aux autres pages du site


def pages_programmation(html: str, url: str, debut: date, n: int = 3) -> list[str]:
    """Les pages de programmation d'un site, trouvées dans les liens de sa page d'accueil (menu « Programmation »,
    « Saison 2026-2027 », « Calendrier »…). La saison en cours est préférée ; les saisons passées sont écartées.
    (10 nov. 2026 : le TDP, Usine C, La Licorne… n'étaient lus que par leur page d'accueil, qui montre 2 ou 3 vedettes.)"""
    hote = urlparse(url).netloc.removeprefix("www.")
    a, b = debut.year, debut.year + 1
    saison = re.compile(rf"{a - 1 if debut.month < 7 else a}\W?(20)?{str(a if debut.month < 7 else b)[2:]}")
    vieilles = re.compile("|".join(rf"\b{y}\W?(20)?{str(y + 1)[2:]}\b" for y in range(a - 6, (a - 1 if debut.month >= 7 else a - 2) + 1)))
    notes = {}
    for x in BeautifulSoup(html, "html.parser").find_all("a", href=True):
        lien = urljoin(url, x["href"]).split("#")[0]
        texte = x.get_text(" ", strip=True)[:80]
        u = urlparse(lien)
        if u.netloc.removeprefix("www.") != hote or u.path in ("", "/") or lien.rstrip("/") == url.rstrip("/"):
            continue
        quoi = f"{texte} {u.path}"
        if not _PROG.search(quoi) or _PAS_PROG.search(quoi) or vieilles.search(quoi):
            continue
        # une rubrique (/programmation, /saison/2026-2027) plutôt que la fiche d'un seul spectacle
        note = 3 if saison.search(quoi) else 0
        note += 2 if re.search(r"(?i)programm|saison|season|calendrier|calendar|agenda", quoi) else 0
        note -= u.path.strip("/").count("/")
        notes[lien] = max(notes.get(lien, -99), note)
    return [l for l, _ in sorted(notes.items(), key=lambda kv: -kv[1])][:n]


def pages_du_plan(cfg: dict) -> list[str]:
    """(5 déc. 2026) « plan_du_site: motif » : les pages d'événements les plus récentes du plan du site (sitemap) dont
    l'adresse du plan contient le motif (ex. « mec-events » pour Modern Events Calendar). Pour les calendriers en
    JavaScript qui n'affichent que quelques soirées (Quai des Brumes : 7 sur une trentaine)."""
    motif, n = cfg["plan_du_site"], int(cfg.get("max_plan", 40))
    p = urlparse(cfg["url"])
    racine = f"{p.scheme}://{p.netloc}/"
    try:
        robots = telecharger(racine + "robots.txt", "text/plain").text
    except Exception:
        robots = ""
    index = re.findall(r"(?im)^sitemap:\s*(\S+)", robots) or [racine + "wp-sitemap.xml"]
    plans = []
    for x in index:
        try:
            plans += re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", telecharger(x, "application/xml").text)
        except Exception:
            continue
    urls = []
    for x in [x for x in plans if motif in x]:  # les plans d'un même type sont dans l'ordre : le dernier est le plus récent
        try:
            urls += re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", telecharger(x, "application/xml").text)
        except Exception:
            continue
    return urls[-n:][::-1]


def page_ia(cfg: dict, debut: date, fin: date, **_) -> tuple[list, list]:
    if not ia.disponible():
        print("  (sautée : pas de clé ANTHROPIC_API_KEY)")
        return [], []
    evs, series = [], []
    pages = list(urls_modele(cfg, debut, fin))
    if cfg.get("plan_du_site"):
        try:
            du_plan = [u for u in pages_du_plan(cfg) if u not in pages]
            pages += du_plan
            DIAG.append(f"plan du site : {len(du_plan)} pages d'événements ajoutées")
        except Exception as exc:
            DIAG.append(f"plan du site illisible : {str(exc)[:80]}")
    vues, suivis = set(pages), set()
    premiere = {}  # html de la première page lue : son menu sert à élargir la recherche si la récolte est mince
    for url in pages:
        try:
            # « navigateur: true » : site en JavaScript ; un vrai navigateur (Chrome invisible) affiche la page d'abord.
            # Les liens suivis (« details ») restent lus normalement, sauf s'ils sont du même site en JavaScript.
            avec_nav = cfg.get("navigateur") or any(d in url for d in NAV_AUTO)
            # « par_le_pi » : site qui refuse ou tronque les serveurs de GitHub ; la page lue par le Pi à Montréal passe
            # en premier (mise sur sa liste à chaque collecte), sinon on essaie quand même de la lire d'ici
            html = None
            if cfg.get("par_le_pi"):
                BLOQUEES.add(url)
                html = page_mac(url)
            if html is None:
                html = page_rendue(url) if avec_nav else telecharger(url, "text/html").text
        except Exception as exc:
            # Refus des serveurs de GitHub (403) : la page lue depuis l'ordinateur à Montréal, si elle est récente
            # Refus (403) ou connexion coupée depuis les serveurs de GitHub (certains sites filtrent les centres de
            # données) : la page lue par le Pi à Montréal, s'il l'a déjà lue ; sinon elle est mise sur sa liste
            refus = "403" in str(exc) or re.search(r"Connection(Error|Pool| aborted| reset)|timed out|Max retries", str(exc))
            html = page_mac(url) if refus else None
            if refus:
                BLOQUEES.add(url)
            if html is None:
                print(f"  page illisible {url} : {exc}")
                DIAG.append(f"page illisible ({str(exc)[:80]}) : {url}")
                continue
            DIAG.append(f"page lue depuis Montréal (ordinateur) : {url}")
        premiere.setdefault("html", html)
        premiere.setdefault("url", url)
        # Page d'accueil : on lit aussi les pages de programmation du site (menu « Programmation », « Saison… »)
        if url == cfg["url"] and re.fullmatch(r"/?((fr|en)/?)?((home|accueil|index\.html?)/?)?", urlparse(url).path) \
                and PROGRAMMATION_AUTO and not cfg.get("accueil_seulement"):
            try:
                autres = [p for p in pages_programmation(html, url, debut) if p not in vues]
            except Exception:
                autres = []
            if autres:
                vues.update(autres)
                pages += autres
                DIAG.append("pages de programmation lues aussi : " + ", ".join(autres))
        # Données structurées présentes ? On les préfère (gratuites et exactes).
        e2, s2 = evenements_jsonld(html, url, dict(cfg, cle_source=cfg["cle_source"]), debut, fin)
        if e2 and "festapp.io" in url and sum(1 for e in e2 if not e["lieu"]) > len(e2) / 3:
            try:  # FestApp : la salle de chaque séance n'est affichée que dans la page rendue
                n = lieux_par_texte(page_rendue(url) if not avec_nav else html, e2)
                DIAG.append(f"FestApp : salle retrouvée pour {n} séances sur {len(e2)}")
            except Exception as exc:
                DIAG.append(f"FestApp : salles illisibles ({str(exc)[:60]})")
        if e2 and not cfg.get("toujours_ia"):
            evs += e2
            series += s2
            continue
        texte = texte_json(html) if (html or "").lstrip()[:1] in ("[", "{") else texte_page(html, url)
        if len(texte) < 600 and not avec_nav and "pagemac" not in html[:200]:
            try:  # page presque vide : site en JavaScript ; on la relit automatiquement dans le navigateur
                html = page_rendue(url)
                texte = texte_page(html, url)
                avec_nav = True
                DIAG.append(f"lue dans le navigateur (automatique) : {url}")
            except Exception:
                pass
        try:
            # « mise_en_page » : disposition particulière de la page (ex. date écrite APRÈS le titre), vérifiée à la main
            if len(texte) > 12000:
                # 20 nov. 2026 : l'IA ne reçoit que les 12 000 premiers caractères ; au-delà, le reste de la page était
                # perdu sans erreur (grille du RIDM : 1 projection lue sur ~15 par jour). Lecture en morceaux d'emblée.
                raise ValueError("JSON : page plus longue que la fenêtre de l'IA")
            data = extraire_avec_memoire(url, texte, debut, fin, cfg.get("mise_en_page", ""))
        except Exception as exc:
            data = None
            # 18 nov. 2026 : une très longue liste (BAnQ, ~100 activités) donne une réponse trop longue, coupée, donc
            # illisible. On relit alors la page en morceaux (coupés entre deux lignes) et on réunit les réponses.
            if "JSON" in str(exc) and len(texte) > 12000:
                try:
                    lignes, morceaux, cour = texte.split("\n"), [], ""
                    for l_ in lignes:
                        if len(cour) + len(l_) > 9000 and cour:
                            morceaux.append(cour)
                            cour = ""
                        cour += l_ + "\n"
                    morceaux.append(cour)
                    data = {"evenements": [], "series": []}
                    for m_ in morceaux[:8]:
                        d_ = extraire_avec_memoire(url + "#morceau", m_, debut, fin, cfg.get("mise_en_page", ""))
                        data["evenements"] += d_.get("evenements", [])
                        data["series"] += d_.get("series", [])
                    DIAG.append(f"page longue lue en {min(len(morceaux), 8)} morceaux : {url}")
                except Exception as exc2:
                    data, exc = None, exc2
            if data is None:
                print(f"  IA en échec pour {url} : {exc}")
                DIAG.append(f"IA en échec ({str(exc)[:80]}) : {url}")
                continue
        if not data["evenements"] and not data["series"] and url not in suivis and not avec_nav \
                and _ESSAIS_NAV[0] < 25 and "pagemac" not in html[:200]:
            # rien trouvé : la programmation est peut-être chargée par JavaScript ; un essai dans le navigateur
            _ESSAIS_NAV[0] += 1
            try:
                html2 = page_rendue(url)
                texte2 = texte_page(html2, url)
                if len(texte2) > len(texte) * 1.2:
                    data2 = extraire_avec_memoire(url, texte2, debut, fin, cfg.get("mise_en_page", ""))
                    if data2["evenements"] or data2["series"]:
                        data, texte = data2, texte2
                        DIAG.append(f"trouvé dans le navigateur (automatique) : {url}")
            except Exception:
                pass
        if not data["evenements"] and not data["series"] and url not in suivis:
            DIAG.append(f"page presque vide ({len(texte)} caractères ; site en JavaScript ?) : {url}" if len(texte) < 600
                        else f"aucun événement trouvé dans {len(texte)} caractères de texte : {url}")
        if isinstance(data.get("a_venir"), int):  # toute la saison annoncée par la page, au-delà de la période du site
            DIAG.append(f"annonces à venir dans la page : {data['a_venir']} ({url})")
        # « details » : une page de programmation qui ne donne pas les heures → on lit la page de chaque spectacle
        if cfg.get("details") and url not in suivis:
            hote = urlparse(url).netloc
            liens = {e.get("url") for e in data["evenements"]} | {s.get("url") for s in data["series"]}
            nouveaux = [l for l in liens if l and l not in vues and urlparse(l).netloc == hote][:int(cfg.get("max_details", 40))]
            if nouveaux:
                vues.update(nouveaux)
                suivis.update(nouveaux)
                pages += nouveaux
                data["evenements"] = [e for e in data["evenements"] if e.get("url") not in nouveaux]
                data["series"] = [s for s in data["series"] if s.get("url") not in nouveaux]
        for e in data["evenements"]:
            if not e.get("titre") or not e.get("date"):
                continue
            if cfg.get("lieu_obligatoire") and not (e.get("lieu") or cfg.get("lieu")):
                continue  # 18 nov. 2026 (BAnQ) : sans sa fiche, on ne sait pas si l'activité est à Montréal ou à Sept-Îles
            evs.append(brut(titre=e.get("titre"), date=str(e.get("date"))[:10], heure=e.get("heure") or None,
                            lieu=e.get("lieu") or cfg.get("lieu", ""), ville=e.get("ville") or "",
                            url=e.get("url") or url, categorie=e.get("categorie") or "",
                            discipline=(e.get("discipline") if e.get("discipline") not in (None, "", "autre") else None)
                            or cfg.get("discipline", "") or e.get("discipline") or "",
                            complet=bool(e.get("complet")), annule=bool(e.get("annule")),
                            jeune_public=bool(e.get("jeune_public")), description=e.get("resume") or "",
                            prix=e.get("prix") or "", billets=e.get("billets") or "", source=cfg["cle_source"]))
        for s in data["series"]:
            if s.get("titre") and s.get("debut") and s.get("fin"):
                series.append(dict(titre=s["titre"], lieu=s.get("lieu") or cfg.get("lieu", ""), adresse="",
                                   ville=s.get("ville") or "", debut=str(s["debut"])[:10], fin=str(s["fin"])[:10],
                                   discipline=s.get("discipline") or "autre", url=s.get("url") or url,
                                   resume=s.get("resume") or "", prix=s.get("prix") or "", billets=s.get("billets") or "",
                                   source=cfg["cle_source"]))
    # Récolte mince (une salle qui n'annonce que 2 ou 3 spectacles, c'est presque toujours une page mal choisie) :
    # on élargit aux pages de programmation trouvées dans le menu du site, puis dans celui de sa page d'accueil.
    saison = [int(m.group(1)) for d in DIAG for m in [re.match(r"annonces à venir dans la page : (\d+)", d)] if m]
    if (max(saison) if saison else len(evs) + len(series)) <= SEUIL_MINCE and premiere and PROGRAMMATION_AUTO and not cfg.get("elargi") \
            and not cfg.get("accueil_seulement") and not cfg.get("festival") and not cfg.get("garder") \
            and cfg.get("cle") != "galeries" and cfg.get("discipline") != "expo":
        u0 = urlparse(premiere["url"])
        candidats = pages_programmation(premiere["html"], premiere["url"], debut, 4)
        if u0.path not in ("", "/"):
            try:
                accueil = f"{u0.scheme}://{u0.netloc}/"
                candidats += pages_programmation(telecharger(accueil, "text/html").text, accueil, debut, 3)
            except Exception:
                pass
        candidats = [c for c in dict.fromkeys(candidats) if c not in vues][:4]
        if candidats:
            DIAG.append(f"récolte mince ({len(evs) + len(series)}) : recherche élargie à " + ", ".join(candidats))
            for c in candidats:
                try:
                    e2, s2 = page_ia(dict(cfg, url=c, repeter=None, elargi=True, accueil_seulement=True), debut, fin)
                except Exception as exc:
                    DIAG.append(f"page élargie illisible ({str(exc)[:60]}) : {c}")
                    continue
                evs += e2
                series += s2
    if cfg.get("garder"):  # page générale : on ne garde que les titres qui correspondent (ex. « quiz|trivia »)
        evs = [e for e in evs if re.search(cfg["garder"], e["titre"] + " " + e.get("description", ""), re.I)]
        series = [x for x in series if re.search(cfg["garder"], x["titre"], re.I)]
    return evs, series


def resume_page(html: str) -> str:
    """Description courte d'une page d'événement : balises meta, puis titre et premiers paragraphes."""
    soupe = BeautifulSoup(html, "html.parser")
    morceaux = []
    for attrs in ({"name": "description"}, {"property": "og:description"}, {"name": "twitter:description"}):
        m = soupe.find("meta", attrs=attrs)
        if m and m.get("content"):
            morceaux.append(m["content"])
    for tag in soupe.find_all(["h1", "h2", "p"])[:12]:
        t = tag.get_text(" ", strip=True)
        if len(t) > 20:
            morceaux.append(t)
    return " ".join(dict.fromkeys(morceaux))[:1500]


_H = r"(\d{1,2})\s*(?:h|:)\s*(\d{2})?\b|(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s?m\b"
_MOTS_SHOW = r"(?:show|spectacle|concert|d[ée]but|start(?:s|ing)?(?: at)?|showtime|heure|à)"
_MOTS_PORTES = r"(?:doors?|portes?|ouverture)"


def _hhmm(m) -> str | None:
    if m.group(1):
        h, mi = int(m.group(1)), int(m.group(2) or 0)
    else:
        h, mi = int(m.group(3)), int(m.group(4) or 0)
        if m.group(5).lower() == "p" and h < 12:
            h += 12
        if m.group(5).lower() == "a" and h == 12:
            h = 0
    if not (0 <= h <= 23 and 0 <= mi <= 59) or (h, mi) == (0, 0):
        return None
    return f"{h:02d}:{mi:02d}"


_MOIS_EN = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
            "november", "december"]


def _heure_du_jour(texte: str, jour: str) -> str | None:
    """Heure écrite juste après la date du spectacle : « mardi 3 novembre 2026 · 19 h 30 », « Nov 3, 2026 – 7:30 PM »,
    « 2026-11-03 19:30 ». Utile sur les pages qui listent plusieurs représentations."""
    a, m, j = (int(x) for x in jour.split("-"))
    t = plat(texte)
    motifs = [rf"\b0?{j}(?:er)? {_MOIS[m - 1]}(?: {a})?", rf"\b0?{j}(?:er)? {_MOIS[m - 1][:3]}\w*(?: {a})?", rf"\b{_MOIS_EN[m - 1]} {j}(?:st|nd|rd|th)?(?: {a})?",
              rf"\b{_MOIS_EN[m - 1][:3]} {j}\b(?: {a})?", rf"\b{j} {_MOIS_EN[m - 1][:3]}\w*(?: {a})?",
              rf"\b{a} {m:02d} {j:02d}\b", rf"\b{j:02d} {m:02d} {a}\b",
              # (19 nov. 2026) calendrier sans mois, jour de semaine + quantième (Tuxedo : « jeu. 19 19H00 ») : le bon jour
              # de la semaine pour ce quantième suffit à reconnaître la date
              rf"\b{('lun', 'mar', 'mer', 'jeu', 'ven', 'sam', 'dim')[date(a, m, j).weekday()]}\w* 0?{j}\b",
              rf"\b{('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')[date(a, m, j).weekday()]}\w* 0?{j}\b"]
    for motif in motifs:
        for d in re.finditer(motif, t):
            suite = t[d.end():d.end() + 70]
            # (19 nov. 2026) « 15 17 » seul (sans h ni am/pm) n'est une heure que collé à la date (« 2026 11 03 19 30 ») ;
            # plus loin, c'est une liste de jours (« 21 novembre 2026 supplémentaires les 15 17 18 » ≠ 15 h 17)
            h = next((x for x in re.finditer(r"\b(\d{1,2}) ?h ?(\d{2})?\b|\b(\d{1,2}) (\d{2}) ?([ap]) ?m\b|\b(\d{1,2}) ?([ap]) ?m\b|\b(\d{1,2}) (\d{2})\b", suite)
                      if not x.group(8) or x.start() <= 3), None)
            if not h:
                continue
            g = h.groups()
            if g[0]:
                hh, mm = int(g[0]), int(g[1] or 0)
            elif g[2]:
                hh, mm = int(g[2]) % 12 + (12 if g[4] == "p" else 0), int(g[3])
            elif g[5]:
                hh, mm = int(g[5]) % 12 + (12 if g[6] == "p" else 0), 0
            else:
                hh, mm = int(g[7]), int(g[8])
            if 9 <= hh <= 23 and mm < 60:
                return f"{hh:02d}:{mm:02d}"
    return None


def _date_heure_mtl(sd: str):
    """(24 nov. 2026) « 2026-12-11T03:00:00+00:00 » (heure universelle, Simpletix, Stageline, Lineup…) = 10 déc. 22 h à
    Montréal : la date et l'heure sont converties à l'heure de Montréal (Le Red Room affichait 3 h du matin). Une heure
    sans fuseau est prise telle quelle. Renvoie (date, « HH:MM ») ou None (pas d'heure, ou minuit pile)."""
    m = re.search(r"T(\d{2}):(\d{2})", sd)
    if not m or (m.group(1), m.group(2)) == ("00", "00"):
        return None
    if re.search(r"(Z|[+-]\d{2}:?\d{2})$", sd.strip()):
        dt = _iso(sd)
        if isinstance(dt, datetime):
            return dt.date().isoformat(), dt.strftime("%H:%M")
    return sd[:10], f"{m.group(1)}:{m.group(2)}"


def heure_page(html: str, jour: str | None = None) -> str | None:
    """Heure du spectacle lue sur la page d'un événement : données schema.org d'abord (la représentation du bon jour
    s'il y en a plusieurs), puis l'heure écrite après la date, puis le texte (« spectacle à 20 h 30 », « show 8pm » ;
    à défaut, l'ouverture des portes)."""
    heures = []
    for o in _objets_jsonld(html):
        dh = _date_heure_mtl(str(o.get("startDate") or ""))
        if dh:
            heures.append(dh)
    if jour and any(d == jour for d, _ in heures):
        return next(h for d, h in heures if d == jour)
    if heures and (not jour or len({d for d, _ in heures}) == 1):
        return heures[0][1]
    texte = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    if jour:
        h = _heure_du_jour(texte, jour)
        if h:
            return h
    for mots in (_MOTS_SHOW, _MOTS_PORTES):
        for m in re.finditer(mots + r"\W{0,4}(?:\w+\W+){0,3}?(?:" + _H + ")", texte, re.I):
            h = _hhmm(re.search(_H, m.group(0)[len(re.match(mots, m.group(0), re.I).group(0)):], re.I))
            if h and h >= "10:00":
                return h
    return None


# ---------------------------------------------------------------- Lien soumis par une salle : détection automatique
def auto(cfg: dict, debut: date, fin: date, **_) -> tuple[list, list]:
    url = url_calendrier(cfg["url"])
    r = telecharger(url)
    texte = r.text
    if "BEGIN:VCALENDAR" in texte[:2000]:
        print("  format détecté : iCal")
        return _depuis_ics(texte, cfg, debut, fin), []
    if "<" in texte[:500]:
        e, s = evenements_jsonld(texte, url, cfg, debut, fin)
        if e or s:
            print("  format détecté : données structurées (schema.org)")
            return e, s
        print("  format détecté : page ordinaire" + (" → lecture par l'IA" if ia.disponible() else " (ignorée sans clé IA)"))
        return page_ia(dict(cfg, url=url, repeter=None), debut, fin)
    print("  format non reconnu")
    return [], []


# ---------------------------------------------------------------- Formulaires (Google Forms → feuille publiée en CSV)
def _lire_csv(url: str) -> list[dict]:
    texte = telecharger(url, "text/csv").content.decode("utf-8-sig", errors="replace")
    return list(csv.DictReader(io.StringIO(texte)))


def _champ(row: dict, *mots: str) -> str:
    """Valeur de la première colonne dont l'intitulé contient le premier mot trouvé (dans l'ordre des mots)."""
    cles = [k for k in row if k and not any(x in plat(k) for x in ("horodat", "timestamp", "courriel", "email"))]
    for m in mots:
        for k in cles:
            if m in plat(k):
                return (row[k] or "").strip()
    return ""


def _approuve(row: dict) -> bool:
    return plat(_champ(row, "approuve", "approved", "valide")) in {"oui", "o", "yes", "y", "x", "1", "ok", "vrai", "true"}


def _refuse(row: dict) -> bool:
    return plat(_champ(row, "approuve", "approved", "valide")) in {"non", "n", "no", "0", "faux", "false"}


# Tri automatique des propositions du public (colonne « Approuvé » vide) : décisions gardées d'une collecte à l'autre
F_MODERATION = Path(__file__).parent / "cache" / "moderation.json"
MODERATION: list[dict] = []  # pour le rapport de collecte
FORMULAIRE_RESUME: dict = {}


def _image_formulaire(url: str) -> str:
    """Lien « image » du formulaire → adresse d'une vraie image affichable, ou "" (on prendra alors l'image de la page
    de l'événement). Facebook et Instagram ne sont pas lisibles par un robot, et leurs liens d'images expirent."""
    url = (url or "").strip()
    if not url.startswith("http"):
        return ""
    hote = urlparse(url).netloc.lower()
    if any(h in hote for h in ("facebook.com", "fb.com", "fb.me", "fbcdn.net", "instagram.com", "cdninstagram.com")):
        return ""
    m = re.search(r"drive\.google\.com/(?:file/d/|open\?id=|uc\?(?:export=\w+&)?id=)([\w-]{20,})", url)
    if m:  # Google Drive (fichier partagé « tous les utilisateurs disposant du lien »)
        url = f"https://drive.google.com/thumbnail?id={m.group(1)}&sz=w1200"
    if "dropbox.com" in hote:
        url = re.sub(r"([?&])dl=0", r"\1raw=1", url) if "dl=0" in url else url + ("&" if "?" in url else "?") + "raw=1"
    try:
        r = telecharger(url, "image/*,text/html;q=0.8")
        typ = r.headers.get("Content-Type", "").lower()
        if typ.startswith("image/"):
            return url
        if "html" in typ:  # une page : on prend son image de partage
            from decouverte import affiche_page
            a = affiche_page(r.text, url)
            return (a or {}).get("url", "")
    except Exception:
        pass
    return ""


def _cle_proposition(row: dict) -> str:
    t = "|".join(_champ(row, k) for k in ("horodateur", "titre", "date", "lieu"))
    return hashlib.sha1(t.encode("utf-8")).hexdigest()[:16]


def _moderer(rows: list[dict]) -> dict[str, bool]:
    """Décision automatique pour les lignes non tranchées par la personne responsable. Sans IA : rien n'est publié."""
    memo = json.loads(F_MODERATION.read_text(encoding="utf-8")) if F_MODERATION.exists() else {}
    a_juger = [r for r in rows if _cle_proposition(r) not in memo]
    nouveaux: set[str] = set()
    if a_juger and ia.disponible():
        champs = ("titre", "date", "heure", "lieu", "adresse", "discipline", "lien", "description", "prix", "billetterie", "image")
        try:
            rep = ia.moderer_lot([{k: _champ(r, k)[:600] for k in champs} for r in a_juger])
            for i, r in enumerate(a_juger):
                if i in rep:
                    memo[_cle_proposition(r)] = {"publier": rep[i][0], "raison": rep[i][1], "message": rep[i][2] if len(rep[i]) > 2 else "",
                                                 "titre": _champ(r, "titre")[:120]}
                    nouveaux.add(_cle_proposition(r))
            F_MODERATION.parent.mkdir(exist_ok=True)
            F_MODERATION.write_text(json.dumps(memo, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception as exc:
            print(f"  tri automatique en échec : {exc}")
    out = {}
    for r in rows:
        d = memo.get(_cle_proposition(r))
        out[_cle_proposition(r)] = bool(d and d["publier"])
        MODERATION.append({"titre": _champ(r, "titre")[:120], "decision": ("publié" if d["publier"] else "mis de côté") if d else "en attente",
                           "raison": d["raison"] if d else "pas encore jugé",
                           "message": (d.get("message") or "") if d else "",
                           # jugé à cette collecte : sert à vous prévenir une seule fois (avis GitHub)
                           "nouveau": _cle_proposition(r) in nouveaux,
                           "date": _champ(r, "date")[:20], "lieu": _champ(r, "lieu", "salle")[:120]})
    return out


MOIS_FORMULAIRE = {"jan": 1, "fev": 2, "feb": 2, "mar": 3, "avr": 4, "apr": 4, "mai": 5, "may": 5, "juin": 6,
                   "jun": 6, "juil": 7, "jul": 7, "aou": 8, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}


def _date_formulaire(s: str, auj: date | None = None) -> date | None:
    """Date saisie dans le formulaire : formats numériques, ou « 18 décembre 2026 », « 18 déc. », « December 18 »
    (sans année : la prochaine). Testé : test_formulaire_dates.py."""
    s = s.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            pass
    t = plat(s)
    m = (re.search(r"\b(\d{1,2})(?:er)? ([a-z]{3,9})\b(?: (\d{4}))?", t)
         or re.search(r"\b([a-z]{3,9}) (\d{1,2})(?:st|nd|rd|th)?\b(?: (\d{4}))?", t))
    if not m:
        return None
    a, b, an = m.groups()
    jour, mot = (a, b) if a.isdigit() else (b, a)
    mois = next((v for k, v in MOIS_FORMULAIRE.items() if mot.startswith(k)), None)
    if not mois:
        return None
    auj = auj or date.today()
    try:
        d = date(int(an) if an else auj.year, mois, int(jour))
        if not an and d < auj - timedelta(days=31):
            d = date(auj.year + 1, mois, int(jour))
        return d
    except ValueError:
        return None


def _heure_formulaire(s: str) -> str | None:
    m = re.search(r"(\d{1,2})\s*[h:]\s*(\d{2})?", s or "") or re.search(r"(\d{1,2})()\s*[ap]\.?\s*m", (s or "").lower())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if "pm" in (s or "").lower() and h < 12:
        h += 12
    return f"{h:02d}:{mi:02d}" if h < 24 else None


MOTS_FORMULAIRE = (("theatre", "theatre"), ("musique", "musique"), ("danse", "danse"), ("cirque", "cirque"),
                   ("humour", "humour"), ("cinema", "cinema"), ("poesie", "poesie"), ("slam", "poesie"),
                   ("litterature", "lettres"), ("conference", "conference"), ("atelier", "atelier"), ("fete", "fete"),
                   ("quiz", "quiz"), ("exposition", "expo"), ("vernissage", "expo"), ("jeune", "jeune"))


def _disciplines_formulaire(choix: str) -> list[str]:
    """Cases cochées « Discipline » (« Musique, Danse ») → codes, dans l'ordre où ils apparaissent."""
    t = plat(choix)
    trouves = sorted((t.find(mot), code) for mot, code in MOTS_FORMULAIRE if mot in t)
    return list(dict.fromkeys(code for _, code in trouves))


def _discipline_formulaire(choix: str) -> str:
    """Première discipline cochée (vide si on laisse le classement décider)."""
    return next(iter(_disciplines_formulaire(choix)), "")


def propositions(cfg: dict, debut: date, fin: date, **_) -> tuple[list, list]:
    evs = []
    rows = list(_lire_csv(cfg["url"]))
    # « oui » : publié ; « non » : refusé ; vide : tri automatique
    auto = _moderer([r for r in rows if not _approuve(r) and not _refuse(r) and _champ(r, "titre", "nom de l evenement")])
    FORMULAIRE_RESUME.update(lignes=len(rows), oui=sum(map(_approuve, rows)), non=sum(map(_refuse, rows)),
                             acceptees_auto=sum(auto.values()), ia=ia.disponible(),
                             colonnes=[k for k in (rows[0].keys() if rows else []) if k and "courriel" not in plat(k)])
    print(f"  formulaire : {FORMULAIRE_RESUME}")
    for row in rows:
        if not (_approuve(row) or auto.get(_cle_proposition(row))):
            continue
        d = _date_formulaire(_champ(row, "date"))
        if not d or d < debut or d > fin:
            # (11 déc. 2026) une proposition approuvée n'est plus écartée en silence : raison dans le rapport
            FORMULAIRE_RESUME.setdefault("ecartees", []).append({
                "titre": _champ(row, "titre", "nom de l evenement")[:80], "date saisie": _champ(row, "date")[:40],
                "raison": "date illisible" if not d else ("date passée" if d < debut else f"après le {fin.isoformat()}")})
            print(f"  formulaire : écartée — {FORMULAIRE_RESUME['ecartees'][-1]}")
            continue
        discs = _disciplines_formulaire(_champ(row, "discipline", "categorie"))
        jeune = "jeune" in discs
        discs = [d for d in discs if d != "jeune"]
        evs.append(brut(titre=_champ(row, "titre", "nom de l evenement"), date=d.isoformat(),
                        heure=_heure_formulaire(_champ(row, "heure")), lieu=_champ(row, "lieu", "salle"),
                        adresse=_champ(row, "adresse"), url=_champ(row, "lien", "url", "billet"),
                        categorie=_champ(row, "discipline", "categorie"), source="formulaire",
                        discipline=(discs[0] if discs else ""), aussi=discs[1:3],
                        jeune_public=jeune or "oui" in plat(_champ(row, "jeune public", "enfants")),
                        description=_champ(row, "description"), prix=_champ(row, "prix", "tarif"),
                        billets=_champ(row, "billetterie", "billets"), image=_image_formulaire(_champ(row, "image", "photo"))))
    return evs, []


def calendriers_soumis(cfg: dict) -> list[dict]:
    """Lignes approuvées du formulaire « Ajouter mon calendrier » → configurations de source « auto »."""
    out = []
    for row in _lire_csv(cfg["url"]):
        lien = _champ(row, "calendrier", "lien", "url", "adresse web")
        if not lien or not _approuve(row):
            continue
        out.append({"nom": _champ(row, "organisme", "nom") or lien, "type": "auto", "url": lien,
                    "lieu": _champ(row, "nom de la salle", "salle", "lieu"), "adresse": _champ(row, "adresse de la salle", "adresse"),
                    "discipline": "", "categorie": _champ(row, "discipline"), "cle_source": "calendrier"})
    return out


def recurrents(cfg: dict, debut: date, fin: date, **_) -> tuple[list, list]:
    """Rendez-vous hebdomadaires vérifiés à la main (collecteur/recurrents.yaml) : une entrée par semaine."""
    import yaml
    from pathlib import Path
    jours_fr = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
    liste = (yaml.safe_load((Path(__file__).parent / cfg.get("fichier", "recurrents.yaml")).read_text(encoding="utf-8"))
             or {}).get(cfg.get("groupe", "quiz"), [])
    evs = []
    for r in liste:
        j = debut + timedelta(days=(int(r["jour"]) - debut.weekday()) % 7)
        while j <= fin:
            if r.get("mois") and j.month not in r["mois"]:  # saison (ex. septembre à mai)
                j += timedelta(days=7)
                continue
            evs.append(brut(titre=r["titre"], date=j.isoformat(), heure=r.get("heure"), lieu=r["lieu"],
                            adresse=r.get("adresse", ""), ville="Montréal", url=r.get("source", ""),
                            discipline=cfg.get("discipline", ""), source=cfg["cle_source"],
                            description=r.get("resume") or f"Chaque {jours_fr[int(r['jour'])]} (activité régulière : horaire à vérifier auprès du lieu)."))
            j += timedelta(days=7)
    return evs, []


def instagram(cfg: dict, debut: date, fin: date, **_) -> tuple[list, list]:
    """(19 déc. 2026) Événements lus dans les publications Instagram des salles par l'API officielle de Meta
    (outils/ig_lecture.py, workflow « Lecture Instagram »), déjà filtrés par les règles de publication.
    Lit le fichier écrit par ce workflow ; trop vieux (plus de 3 jours) → rien, pour ne pas garder d'annonces périmées."""
    import json as _json
    from pathlib import Path
    f = Path(__file__).parent / "cache" / "instagram_lecture.json"
    if not f.exists():
        return [], []
    d = _json.loads(f.read_text(encoding="utf-8"))
    if d.get("date", "") < (debut - timedelta(days=3)).isoformat():
        DIAG.append(f"lecture Instagram trop ancienne ({d.get('date')})")
        return [], []
    evs = []
    for e in d.get("evenements", []):
        jour = e.get("date") or ""
        if not (debut.isoformat() <= jour <= fin.isoformat()):
            continue
        heure = e.get("heure") if re.fullmatch(r"\d{2}:\d{2}", str(e.get("heure") or "")) else None
        evs.append(brut(titre=e.get("titre", ""), date=jour, heure=heure, lieu=e.get("lieu", ""),
                        ville=e.get("ville") or "Montréal",
                        url=e.get("lien") or (f"https://www.instagram.com/{e['compte']}/" if e.get("compte") else ""), discipline=e.get("discipline") or "", source=cfg["cle_source"],
                        description=e.get("resume") or "", prix=e.get("prix") or ""))
    return evs, []


CONNECTEURS = {"recurrents": recurrents, "ville_csv": ville_csv, "ics": ics, "jsonld": jsonld, "gancio": gancio, "page_ia": page_ia,
               "wix_evenements": wix_evenements, "instagram": instagram,
               "auto": auto, "propositions": propositions}


# ---------------------------------------------------------------- Page d'un événement de la Ville (montreal.ca)
_MOIS = ["janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout", "septembre", "octobre", "novembre", "decembre"]


def details_ville(html: str, jour: str) -> dict:
    """Salle, adresse, heure et billetterie lues sur la fiche montreal.ca d'un événement.
    Le fichier de données ouvertes ne donne plus toujours la salle ni l'heure (oct. 2026) ; la fiche, elle, les a.
    Données schema.org d'abord, puis le bloc « Renseignements » de la page."""
    out = {}
    for o in _objets_jsonld(html):
        loc = o.get("location") or {}
        if isinstance(loc, list):
            loc = loc[0] if loc else {}
        if isinstance(loc, dict) and loc.get("name"):
            out["lieu"] = str(loc["name"]).strip()
            adr = loc.get("address") or ""
            out["adresse"] = adr.get("streetAddress", "") if isinstance(adr, dict) else str(adr)
        st = str(o.get("eventStatus") or "")
        if st.endswith("EventCancelled"):
            out["statut"] = "annule"
        elif st.endswith("EventPostponed"):  # reporté, sans nouvelle date
            out["statut"] = "reporte"
        elif st.endswith("EventRescheduled"):
            # déplacé : la date affichée est la nouvelle ; on le signale seulement si elle diffère vraiment de l'ancienne
            avant, apres = str(o.get("previousStartDate") or "")[:16], str(o.get("startDate") or "")[:16]
            if avant and apres and avant != apres:
                out["statut"] = "nouvelle_date"
        dh = _date_heure_mtl(str(o.get("startDate") or ""))
        if dh and dh[0] == jour:
            out["heure"] = dh[1]
        off = o.get("offers") or {}
        if isinstance(off, list):
            off = off[0] if off else {}
        if isinstance(off, dict) and str(off.get("url", "")).startswith("http"):
            out["billets"] = off["url"]
        if isinstance(off, dict) and off.get("price") not in (None, ""):
            p = str(off["price"]).replace(",", ".")
            try:
                v = float(p)
                # (21 déc. 2026, triangulation) un prix 0 dans les données structurées veut souvent dire « non
                # renseigné » (Place des Arts : Parapapam « Gratuit » à 96,50 $) : pas de prix plutôt qu'un faux « Gratuit »
                if v > 0:
                    out["prix"] = (f"{v:.0f}" if v.is_integer() else f"{v:.2f}").replace(".", ",") + " $"
            except ValueError:
                pass
        img = o.get("image") or ""
        img = img[0] if isinstance(img, list) and img else img
        img = img.get("url", "") if isinstance(img, dict) else img
        if isinstance(img, str) and img.startswith("http"):
            out["image"] = img
    soupe = BeautifulSoup(html, "html.parser")
    if "statut" not in out:
        for t in soupe.find_all(["span", "div", "p", "strong"], limit=400):
            mot = t.get_text(" ", strip=True)
            if mot in ("Annulé", "Annulée", "Annulés"):
                out["statut"] = "annule"
                break
            if mot in ("Reporté", "Reportée", "Reportés"):
                out["statut"] = "reporte"
                break
    if "lieu" not in out:
        titre = soupe.find(lambda t: t.name in ("h2", "h3", "h4", "p", "div", "span") and t.get_text(strip=True) == "Renseignements")
        bloc = titre
        for _ in range(4):  # on remonte jusqu'au conteneur qui a les liens
            if bloc is None or bloc.find_next("a") is None:
                break
            if bloc.parent is not None and bloc.parent.find("a"):
                bloc = bloc.parent
                break
            bloc = bloc.parent
        if bloc is not None:
            for a in bloc.find_all("a"):
                t = a.get_text(" ", strip=True)
                if t and not re.search(r"(?i)voir la carte|billetterie|courriel|t[ée]l[ée]phone|site web|^\+|@", t):
                    out["lieu"] = t
                    suite = a.find_next(string=re.compile(r"\d+.*(rue|av|boul|chemin|place|ch\.|bd|avenue|boulevard)", re.I))
                    if suite:
                        out["adresse"] = suite.strip()
                    break
    if "billets" not in out:
        for a in soupe.find_all("a", href=True):
            if re.search(r"(?i)^\s*(billetterie|r[ée]server|acheter des billets|billets)\s*$", a.get_text(" ", strip=True)) \
                    and a["href"].startswith("http"):
                out["billets"] = a["href"]
                break
    if "heure" not in out:
        try:
            a_, m_, j_ = jour.split("-")
            texte = plat(soupe.get_text(" ", strip=True))
            m = re.search(rf"\b{int(j_)} {_MOIS[int(m_) - 1]}(?: {a_})?\D{{0,40}}?\b(\d{{1,2}}) ?h ?(\d{{2}})?\b", texte)
            if m and 8 <= int(m.group(1)) <= 23:
                out["heure"] = f"{int(m.group(1)):02d}:{m.group(2) or '00'}"
        except (ValueError, IndexError):
            pass
    return out
