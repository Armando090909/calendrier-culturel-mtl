"""Entretien automatique des sources : le programme se répare et s'enrichit seul, et n'écrit à une personne qu'en
dernier recours (avis « [Santé] », voir outils/sante.py).

1. Réparation (chaque nuit) : une source qui ne donne plus rien (page introuvable, site refait, page vide) est
   cherchée de nouveau sur son propre site : redirection, liens « Programmation », « Calendrier », « Événements »…,
   adresses habituelles (/programmation, /evenements…). La meilleure page trouvée remplace l'ancienne adresse
   (collecteur/cache/reparations.json) et sert dès la collecte suivante.
2. Découverte (chaque semaine, le dimanche) : les salles qui reviennent souvent dans les agendas (Le Point de vente,
   ma.to, Sors-tu?, Songkick…) mais n'ont pas leur propre source sont cherchées ; leur page de programmation devient
   une nouvelle source si elle donne vraiment des événements (collecteur/cache/sources_auto.json). Une source
   découverte qui ne donne plus rien pendant 4 semaines est retirée.

Garde-fous : jamais pour les pages refusées (403, l'ordinateur à Montréal s'en charge), ni les festivals hors saison,
ni plus de 4 réparations par nuit et 8 essais de découverte par semaine ; le robots.txt de chaque site est vérifié
par telecharger().
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from normalisation import plat

CACHE = Path(__file__).parent / "cache"
F_REP = CACHE / "reparations.json"
F_AUTO = CACHE / "sources_auto.json"
F_VEILLE = CACHE / "en_veille.json"  # (25 déc. 2026) sources mises de côté faute d'événements

MOTS = re.compile(r"(?i)programm|calendri|agenda|[ée]v[ée]nement|events?\b|spectacles?|shows?\b|concerts?|billett|"
                  r"tickets?|saison|season|whats-on|a-l-affiche|à l.affiche|expositions?|activit|conf[ée]rences?|horaire|lineup")
CHEMINS = ("/programmation", "/calendrier", "/evenements", "/events", "/spectacles", "/agenda", "/shows", "/fr/programmation",
           "/fr/evenements", "/concerts")
AGREGATEURS = ("songkick.com", "sorstu.ca", "lepointdevente.com", "thepointofsale.com", "ma.to", "://montreal.ca",
               "festapp.io", "eventbrite.", "zeffy.com", "facebook.com", "instagram.com", "ra.co", "mtl.org",
               "sortirauquebec.com", "jambase.com", "exclaim.ca", "bandsintown.com", "myscena.org", "lavitrine.com",
               "google.com", "goo.gl", "linktr.ee", "youtube.com", "spotify.com", "bandcamp.com")


def _lire(f: Path) -> dict:
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except ValueError:
        return {}


def appliquer(sources: list[dict]) -> list[dict]:
    """Adresses réparées et sources découvertes, ajoutées à la liste de la collecte."""
    rep = _lire(F_REP)
    for s in sources:
        r = rep.get(s["nom"]) if not s["nom"].startswith("_") else None
        if r and r.get("url") and "{" not in s.get("url", ""):
            s["url_origine"], s["url"] = s["url"], r["url"]
            if r.get("navigateur"):
                s["navigateur"] = True
    noms = {s["nom"] for s in sources}
    for nom, cfg in _lire(F_AUTO).items():
        if nom.startswith("_") or not isinstance(cfg, dict):
            continue
        if nom not in noms and cfg.get("url"):
            sources.append(dict(cfg, nom=nom, cle_source=cfg.get("cle", "salles")))
    return sources


# (12 déc. 2026) pages à ne jamais prendre comme programmation : une autre ville (ma.to/events/philadelphia à la place
# de la page du Wiggle Room), les spectacles scolaires (Danse Danse), les seuls open mics (Le Bordel)…
PAGES_EXCLUES = re.compile(r"(?i)scolaire|education|school|open-?mic|pricing|tarifs-groupes|emploi|careers|benevol|"
                    r"philadelphia|washington|boston|new-york|baltimore|toronto|ottawa|quebec-city")
LANGUES = {"fr", "en", "fr-ca", "en-ca"}


def candidat_permis(origine: str, lien: str) -> bool:
    """Une page de remplacement doit rester dans la même partie du site quand l'adresse d'origine est profonde
    (« /venue/wiggleroommtl » ne peut pas devenir « /events/philadelphia »). Testé : test_autoentretien.py."""
    if PAGES_EXCLUES.search(urlparse(lien).path):
        return False
    seg = [x for x in urlparse(origine).path.split("/") if x and x.lower() not in LANGUES]
    if len(seg) >= 2:
        return seg[-1].lower() in urlparse(lien).path.lower()
    return True


def _candidats(url: str, telecharger, page_rendue) -> list[str]:
    """Pages du même site qui ressemblent à une programmation."""
    u = urlparse(url)
    racine = f"{u.scheme}://{u.netloc}/"
    hote = u.netloc.replace("www.", "")
    out: list[tuple[int, str]] = []
    html = ""
    try:
        r = telecharger(racine, "text/html")
        html = r.text
        if r.url and r.url.rstrip("/") != url.rstrip("/") and urlparse(r.url).netloc.replace("www.", "") != hote:
            out.append((5, r.url))  # le site a déménagé (redirection vers un autre domaine)
        if len(BeautifulSoup(html, "html.parser").get_text(" ", strip=True)) < 400:
            html = page_rendue(racine)
    except Exception:
        try:
            html = page_rendue(racine)
        except Exception:
            html = ""
    for a in BeautifulSoup(html, "html.parser").find_all("a", href=True):
        lien = urljoin(racine, a["href"]).split("#")[0]
        if urlparse(lien).netloc.replace("www.", "") != hote or lien.rstrip("/") == url.rstrip("/") \
                or not candidat_permis(url, lien):
            continue
        texte = a.get_text(" ", strip=True)
        score = (2 if MOTS.search(texte) else 0) + (1 if MOTS.search(urlparse(lien).path) else 0)
        if score:
            out.append((score, lien))
    for chemin in CHEMINS:
        if candidat_permis(url, racine.rstrip("/") + chemin):
            out.append((1, racine.rstrip("/") + chemin))
    vus, liste = set(), []
    for _, lien in sorted(out, key=lambda x: -x[0]):
        if lien not in vus:
            vus.add(lien)
            liste.append(lien)
    return liste[:8]


def _essayer(cfg: dict, urls: list[str], page_ia, debut: date, fin: date, telecharger) -> tuple[str, int, list, list]:
    meilleur = ("", 0, [], [])
    essais = 0
    for url in urls:
        if essais >= 5:
            break
        try:
            r = telecharger(url, "text/html")  # adresse habituelle inexistante : on passe sans dépenser d'IA
            if r.status_code >= 400:
                continue
        except Exception:
            continue
        essais += 1
        try:
            e, s = page_ia(dict(cfg, url=url, repeter=None, details=False), debut, fin)
        except Exception:
            continue
        n = len(e) + len(s)
        if n > meilleur[1]:
            meilleur = (url, n, e, s)
    return meilleur


def reparer(sources: list[dict], rapport: list[dict], page_ia, page_rendue, telecharger, aujourd: date, fin: date,
            sources_ok: dict) -> tuple[list, list, list[str]]:
    """Cherche une nouvelle adresse pour les sources devenues muettes. Renvoie (événements, séries, journal)."""
    rep = _lire(F_REP)
    par_nom = {r["source"]: r for r in rapport}
    evs, series, journal = [], [], []
    essais = 0
    for s in sorted(sources, key=lambda s: (rep.get(s["nom"]) or {}).get("essai", "")):  # les moins récemment essayées d'abord
        r = par_nom.get(s["nom"]) or {}
        diag = " ".join(r.get("diagnostic") or []) + " " + str(r.get("erreur") or "")
        n = (r.get("evenements") or 0) + (r.get("series") or 0)
        mort = re.search(r"\b(404|410)\b", diag)
        vides = rep.setdefault("_vides", {})
        if n:
            vides.pop(s["nom"], None)
        else:
            vides.setdefault(s["nom"], aujourd.isoformat())
        if n or s["nom"].startswith("Festival ·") or s.get("type") not in ("page_ia", "auto") or "{" in s.get("url", "") \
                or "403" in diag or "lue depuis Montréal" in diag or not s.get("url", "").startswith("http"):
            if n and s["nom"] in rep:
                rep[s["nom"]]["dernier_ok"] = aujourd.isoformat()
            continue
        longtemps = vides.get(s["nom"], "9") <= (aujourd - timedelta(days=14)).isoformat()
        if not (mort or sources_ok.get(s["nom"]) or s["nom"] in rep or longtemps):
            continue  # vide depuis peu et adresse vivante : on attend (programmation pas encore annoncée ?)
        dernier = (rep.get(s["nom"]) or {}).get("essai", "")
        if dernier >= (aujourd - timedelta(days=7)).isoformat() or essais >= 4:
            continue
        essais += 1
        # (17 déc. 2026) jamais la page d'une AUTRE source (MAC expositions → « quoi faire », déjà lue par MAC programme)
        deja = {(x.get("url_origine") or x["url"]).rstrip("/") for x in sources if x is not s}
        cands = [u for u in _candidats(s.get("url_origine") or s["url"], telecharger, page_rendue)
                 if u.rstrip("/") not in deja]
        url, nb, e, sr = _essayer(s, cands, page_ia, aujourd, fin, telecharger)
        info = rep.setdefault(s["nom"], {})
        info["essai"] = aujourd.isoformat()
        if url and nb >= 2:
            info.update(url=url, ancienne=s.get("url_origine") or s["url"], le=aujourd.isoformat(), n=nb, echecs=0)
            evs += e
            series += sr
            journal.append(f"réparée : {s['nom']} → {url} ({nb})")
        else:
            info["echecs"] = info.get("echecs", 0) + 1
            journal.append(f"non réparée : {s['nom']} ({len(cands)} pages essayées)")
    F_REP.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return evs, series, journal


def _agregateur(url: str) -> bool:
    h = urlparse(url).netloc.lower()
    return not h or any(a in "://" + h for a in AGREGATEURS)  # « ://montreal.ca » : la Ville, pas umontreal.ca


EXCLUS = re.compile(r"(?i)cineplex|cinema banque scotia|cinemas? guzzo|centre bell|stade|parc jean.drapeau|universit")


def _mots(t: str) -> set[str]:
    vides = {"de", "du", "la", "le", "les", "des", "l", "d", "et", "the", "of", "montreal", "mtl", "salle", "centre", "center",
             "centre", "theatre", "cafe", "bar", "club", "espace", "for", "a"}
    trad = {"canadian": "canadien", "centre": "", "arts": "art"}
    return {trad.get(m, m) for m in plat(t).split() if m not in vides and len(m) > 1} - {""}


def _couverte(lieu: str, couvertes: list[set[str]], sigles: set[str]) -> bool:
    # autre graphie connue de la salle (lieux.json : « L’esco » → « L'Escogriffe ») : on vérifie aussi celle-là
    from normalisation import _alias_lieux
    canon = _alias_lieux().get(plat(lieu))
    if canon and canon != plat(lieu) and _couverte(canon, couvertes, sigles):
        return True
    m = _mots(lieu)
    if not m:
        return True
    if plat(lieu).replace(" ", "") in sigles:
        return True
    if len(m) == 1:  # « L'esco » = « L'Escogriffe »
        (x,) = m
        if len(x) >= 4 and any(len(c) == 1 and next(iter(c)).startswith(x) for c in couvertes):
            return True
    return any(c and (m <= c or c <= m or len(m & c) / len(m | c) >= 0.5) for c in couvertes)



def veille(auto: dict, par_nom: dict, aujourd: date) -> list[str]:
    journal = []
    v = _lire(F_VEILLE)
    v.setdefault("sources", {})
    v.setdefault("elimines", [])
    auj, mois = aujourd.isoformat(), (aujourd - timedelta(days=28)).isoformat()
    for nom, cfg in list(auto.items()):
        if nom.startswith("_"):
            continue
        r = par_nom.get(nom) or {}
        if (r.get("evenements") or 0) + (r.get("series") or 0):
            cfg["dernier_ok"] = auj
        essai = cfg.get("essai_veille")
        if essai:  # relue à l'essai depuis la veille
            if cfg.get("dernier_ok", "") >= essai:
                cfg.pop("essai_veille")
                v["sources"].pop(nom, None)
                journal.append(f"revenue de la veille (de nouveau des événements) : {nom}")
            elif essai <= (aujourd - timedelta(days=6)).isoformat():
                del auto[nom]
                cfg.pop("essai_veille")
                v["sources"].setdefault(nom, {"depuis": cfg.get("dernier_ok", cfg.get("ajoute", "")),
                                              "raison": "aucun événement depuis 4 semaines"})
                v["sources"][nom].update(cfg=cfg, verifie=auj)
                journal.append(f"toujours muette, retour en veille : {nom}")
        elif cfg.get("dernier_ok", cfg.get("ajoute", "")) < mois:
            del auto[nom]
            v["sources"][nom] = {"cfg": cfg, "depuis": cfg.get("dernier_ok", cfg.get("ajoute", "")),
                                 "raison": "aucun événement depuis 4 semaines", "verifie": auj}
            journal.append(f"mise en veille (muette 4 semaines) : {nom}")
    for nom, w in list(v["sources"].items()):
        if nom in auto:
            continue
        if w.get("depuis", "") < (aujourd - timedelta(days=365)).isoformat():
            v["elimines"].append({"nom": nom, "url": w["cfg"].get("url"), "depuis": w.get("depuis"), "elimine": auj})
            del v["sources"][nom]
            journal.append(f"éliminée pour de bon (rien depuis un an) : {nom}")
        elif w.get("verifie", "") < mois:  # vérification mensuelle : une semaine de lecture à l'essai
            auto[nom] = dict(w["cfg"], essai_veille=auj)
            w["verifie"] = auj
            journal.append(f"vérification mensuelle (lue une semaine à l'essai) : {nom}")
    F_VEILLE.write_text(json.dumps(v, ensure_ascii=False, indent=1), encoding="utf-8")
    return journal

def decouvrir(events: list[dict], sources: list[dict], rapport: list[dict], page_ia, telecharger, aujourd: date,
              fin: date) -> list[str]:
    """Nouvelles sources : salles fréquentes dans les agendas, sans source propre. Une fois par semaine."""
    auto = _lire(F_AUTO)
    journal: list[str] = []
    par_nom = {r["source"]: r for r in rapport}
    # 1. Ménage (25 déc. 2026, règle d'Alexandre) : une source découverte muette depuis 4 semaines est mise EN VEILLE
    #    (cache/en_veille.json), pas effacée. Une fois par mois, elle est relue une semaine à l'essai : si elle donne
    #    des événements, elle revient ; sinon elle retourne en veille. Après un an sans rien : éliminée pour de bon
    #    (gardée dans la liste « elimines » pour mémoire). Testé : tests/test_veille.py.
    journal += veille(auto, par_nom, aujourd)
    # 2. Salles couvertes : une source les nomme, ou leurs événements viennent déjà de leur propre site
    noms = [s.get("lieu", "") for s in sources] + [re.sub(r"\(.*?\)|[–-].*", "", s["nom"]) for s in sources]
    noms += [e["lieu"] for e in events if not _agregateur(e.get("url", ""))] + [c.get("lieu", "") for c in auto.values()]
    couvertes = [_mots(n) for n in set(noms) if n]
    sigles = {m.lower() for n in noms for m in re.findall(r"\(([A-ZÉ]{2,6})\)", n or "")}  # « (SAT) », « (CCA) »
    compte: dict[str, list[dict]] = {}
    for e in events:
        if e["lieu"] in ("", "Lieu à confirmer") or e.get("source") in ("ville", "recurrents", "formulaire") \
                or EXCLUS.search(plat(e["lieu"])):
            continue
        compte.setdefault(e["lieu"], []).append(e)
    essayes = auto.setdefault("_essayes", {})  # lieu -> date du dernier essai (un nouvel essai au plus tous les 28 jours)
    limite = (aujourd - timedelta(days=28)).isoformat()
    candidats = sorted(((l, evs) for l, evs in compte.items() if len(evs) >= 3 and not _couverte(l, couvertes, sigles)
                        and essayes.get(l, "") < limite), key=lambda x: -len(x[1]))[:8]
    sites: dict[str, str] = {}
    try:
        import ia
        if ia.disponible():
            sites = ia.sites_officiels([l for l, _ in candidats])
    except Exception as exc:
        journal.append(f"recherche des sites officiels en échec : {exc}")
    for lieu, evs in candidats:
        essayes[lieu] = aujourd.isoformat()
        pages: list[str] = []
        for e in evs[:3]:
            url = e.get("url", "")
            try:
                html = telecharger(url, "text/html").text
            except Exception:
                continue
            pages += re.findall(r"https://(?:lepointdevente|thepointofsale)\.com/(?:lieux/[\w-]+|[\w-]+)(?=[\"'])", html)[:3]
            pages += [m for m in re.findall(r"https://ma\.to/venue/[\w-]+", html)][:2]
            for a in BeautifulSoup(html, "html.parser").find_all("a", href=True):  # lien vers le site de la salle
                if plat(a.get_text(" ", strip=True)) == plat(lieu) and a["href"].startswith("http") and not _agregateur(a["href"]):
                    pages.append(a["href"])
        if sites.get(lieu) and not _agregateur(sites[lieu]):
            try:
                pages += [sites[lieu]] + _candidats(sites[lieu], telecharger, lambda u: "")[:4]
            except Exception:
                pass
        pages = [p for p in dict.fromkeys(pages) if not re.search(r"/(billets|tickets|organisateurs|creer|login)\b", p)]
        if not pages:
            journal.append(f"sans piste : {lieu} ({len(evs)} événements dans les agendas)")
            continue
        cfg = {"nom": f"{lieu} (découverte)", "type": "page_ia", "cle": "salles", "cle_source": "salles", "lieu": lieu,
               "navigateur": True}
        url, n, _, _ = _essayer(cfg, pages[:5], page_ia, aujourd, fin, telecharger)
        if url and n >= 3:
            auto[cfg["nom"]] = {"type": "page_ia", "cle": "salles", "url": url, "lieu": lieu, "navigateur": True,
                                "jours_semaine": [0, 3], "ajoute": aujourd.isoformat(), "dernier_ok": aujourd.isoformat()}
            journal.append(f"ajoutée : {lieu} → {url} ({n})")
        else:
            journal.append(f"pistes sans résultat : {lieu}")
    F_AUTO.write_text(json.dumps(auto, ensure_ascii=False, indent=1), encoding="utf-8")
    return journal
