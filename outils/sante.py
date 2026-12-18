"""Bilan de santé après chaque collecte : repère ce qui cloche, et ouvre un avis (issue GitHub, donc un courriel)
seulement quand un problème DURE et que le programme n'a pas su le régler seul. L'avis se ferme tout seul quand le
problème disparaît.

Problèmes suivis :
- une source qui donnait des événements et n'en donne plus (ou est en erreur) depuis 3 collectes ;
- un site dont la moitié des fiches (au moins 10) restent sans heure ou sans salle depuis 3 collectes ;
- une chute de plus de 25 % du nombre total d'événements ;
- des sites qui demandent aux robots de ne pas lire certaines pages (robots.txt) : signalé une fois ;
- des salles qui n'annoncent que 3 sorties ou moins, même après la recherche élargie aux pages de programmation de leur
  site (2 collectes de suite) : un seul avis, tenu à jour, avec la liste des salles à chercher à la main.

Garde-fous (1er déc. 2026), signalés dès la 1re collecte : une étape qui cesse de travailler sans erreur visible
(archives vides du 6 au 30 nov., fiches de la Ville effacées par le Pi le 1er déc.) :
- aucune activité archivée depuis 2 jours ;
- une forte hausse des fiches sans heure ou « Lieu à confirmer » d'un jour à l'autre ;
- une mémoire (collecteur/cache/*.json) qui perd plus de 30 % de ses entrées d'un coup.

Mémoire : collecteur/cache/sante.json. Lancé par la collecte (GH_TOKEN fourni), avant l'enregistrement.
"""
import json
import re
import subprocess
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlparse

RACINE = Path(__file__).resolve().parent.parent
F_ETAT = RACINE / "collecteur" / "cache" / "sante.json"
JOURS_AVANT_AVIS = 3
# Une salle n'est signalée comme « mince » qu'après 3 semaines de suite (12 nov. 2026, demande de l'équipe :
# une programmation ne bouge pas en quelques jours, surtout pour les lieux d'expositions ou de festivals).
JOURS_MINCE = 21


def gh(*args):
    r = subprocess.run(["gh", *args], capture_output=True, text=True)
    return r.returncode, (r.stdout or r.stderr).strip()


def tailles_caches() -> dict:
    """Nombre d'entrées des mémoires de la collecte (dictionnaires ou listes JSON de plus de 100 entrées)."""
    out = {}
    for f in sorted((RACINE / "collecteur" / "cache").glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        n = len(d) if isinstance(d, (dict, list)) else 0
        if n >= 100:
            out[f.name] = n
    return out


def garde_fous(rapport, etat, jour) -> dict:
    out = {}
    et = (rapport.get("notes") or {}).get("etapes") or {}
    hier = etat.get("etapes") or {}
    # archives : au moins un ajout tous les 2 jours (plusieurs collectes par jour : seule la 1re du jour archive)
    if et.get("archives_ajouts"):
        etat["archives_dernier_ajout"] = jour
    dernier = etat.get("archives_dernier_ajout")
    if et and dernier and (date.fromisoformat(jour) - date.fromisoformat(dernier)).days >= 2:
        out["garde:archives"] = ("Les archives ne reçoivent plus rien",
                                 f"Aucune activité passée archivée depuis le {dernier} (étape « archives » : {et.get('archives_ajouts')}).",
                                 "Vérifier l'étape des archives dans collecte.py (archiver_publication_precedente).")
    for cle, nom in (("sans_heure", "sans heure"), ("lieu_a_confirmer", "« Lieu à confirmer »")):
        a, b = hier.get(cle), et.get(cle)
        if a is not None and b is not None and b > max(1.5 * a, a + 60):
            out[f"garde:{cle}"] = (f"Forte hausse des fiches {nom}",
                                   f"{b} fiches {nom} aujourd'hui, contre {a} à la collecte précédente.",
                                   "Chercher la source ou la mémoire qui a changé (souvent une mémoire effacée ou une page "
                                   "lue autrement).")
    avant, maintenant = etat.get("caches") or {}, tailles_caches()
    perdus = [f"{f} : {avant[f]} → {n}" for f, n in maintenant.items()
              if avant.get(f, 0) >= 100 and n < 0.7 * avant[f]]
    perdus += [f"{f} : {avant[f]} → fichier absent ou vide" for f in avant if f not in maintenant and avant[f] >= 100]
    if perdus:
        out["garde:caches"] = ("Une mémoire de la collecte a perdu beaucoup d'entrées",
                               "Mémoires réduites de plus de 30 % depuis la collecte précédente :\n" + "\n".join(f"- {p}" for p in perdus),
                               "Vérifier qui a écrit le fichier (git log) ; le rétablir depuis l'historique si c'est une erreur.")
    # (11 déc. 2026) erreurs de PROGRAMME dans les lectures (pas un site en panne : un bogue chez nous). Le plantage du
    # navigateur (« Sync API inside the asyncio loop ») a vidé 10 sources pendant des jours sans alerte.
    BOGUE = re.compile(r"Sync API|Traceback|NameError|TypeError|KeyError|AttributeError|IndexError|UnboundLocal|ImportError")
    touchees = [s.get("source", "?") for s in rapport.get("sources") or []
                if any(BOGUE.search(str(d)) for d in (s.get("diagnostic") or [])) or BOGUE.search(str(s.get("erreur") or ""))]
    if touchees:
        out["garde:bogue"] = ("Erreur de programme dans des lectures",
                              f"{len(touchees)} source(s) en échec à cause d'un bogue du collecteur (pas du site) :\n"
                              + "\n".join(f"- {t}" for t in touchees[:20]),
                              "Lire le diagnostic de ces sources dans docs/rapport.json et corriger le code.")
    # (11 déc. 2026) sources écartées pour toujours aujourd'hui (rien trouvé pendant un an de mise de côté)
    try:
        f_c = Path(__file__).resolve().parent.parent / "collecteur" / "cache" / "sources_de_cote.json"
        ecartees = [n for n, v in json.loads(f_c.read_text(encoding="utf-8")).items() if v.get("ecartee") == jour] \
            if f_c.exists() else []
        if ecartees:
            out["garde:ecartees"] = ("Sources écartées pour toujours",
                                     "Rien trouvé pendant un an de mise de côté ; elles ne sont plus lues :\n"
                                     + "\n".join(f"- {n}" for n in ecartees),
                                     "Les retirer de sources.yaml, ou les relancer avec outils/diag/relire.txt si "
                                     "leur site a changé.")
    except (OSError, ValueError):
        pass
    # (11 déc. 2026) pages lues par le Pi (sites qui refusent GitHub, ex. Cinémathèque) : copie absente ou de plus de
    # 2 jours = la source est figée sans erreur visible. Alerte tout de suite.
    try:
        import yaml
        racine = Path(__file__).resolve().parent.parent
        srcs = yaml.safe_load((racine / "collecteur" / "sources.yaml").read_text(encoding="utf-8"))["sources"]
        f_mac = racine / "collecteur" / "cache" / "pages_mac.json"
        mac = json.loads(f_mac.read_text(encoding="utf-8")) if f_mac.exists() else {}
        limite = (date.fromisoformat(jour) - timedelta(days=2)).isoformat()
        f_rep = racine / "collecteur" / "cache" / "reparations.json"
        rep = json.loads(f_rep.read_text(encoding="utf-8")) if f_rep.exists() else {}

        def page(s):  # l'adresse réellement lue (réparée automatiquement, ex. Rialto → /calendrier)
            return (rep.get(s["nom"]) or {}).get("url") or s["url"]
        vieilles = [f"{s['nom']} : {(mac.get(page(s)) or {}).get('le', 'jamais lue')}" for s in srcs
                    if s.get("par_le_pi") and "{" not in s.get("url", "") and (mac.get(page(s)) or {}).get("le", "") < limite]
        if vieilles:
            out["garde:pi"] = ("Pages lues par le Pi : copie absente ou périmée",
                               "Ces sources dépendent du Pi (leur site refuse GitHub) et n'ont pas de copie de moins de "
                               "2 jours :\n" + "\n".join(f"- {v}" for v in vieilles),
                               "Vérifier que docs/pages_a_lire.json les contient et que le Pi tourne (commit « Pages de "
                               "salles lues depuis Montréal » chaque nuit) ; lire son journal des pages refusées.")
    except Exception as exc:
        print(f"garde:pi : vérification impossible ({exc})")
    # (18 déc. 2026) taux de qualité des sorties à venir, gardés 30 jours : une baisse de plus de 5 points par rapport au
    # meilleur des 7 jours précédents = alerte (les descriptions étaient tombées de 92 % à 66 % sans que rien ne le dise)
    try:
        d_site = json.loads((Path(__file__).resolve().parent.parent / "docs" / "data.json").read_text(encoding="utf-8"))
        taux = taux_qualite(d_site, jour)
        hist = etat.setdefault("taux", {})
        hist[jour] = taux
        for k in sorted(hist)[:-30]:
            hist.pop(k)
        avant = [v for k, v in hist.items() if k < jour and k >= (date.fromisoformat(jour) - timedelta(days=7)).isoformat()]
        baisses = [f"- {NOMS_TAUX[m]} : {taux[m]} % aujourd'hui, {max(v.get(m, 0) for v in avant)} % au mieux cette semaine"
                   for m in NOMS_TAUX if avant and taux[m] < max(v.get(m, 0) for v in avant) - 5]
        if baisses:
            out["garde:taux"] = ("Baisse de qualité des sorties à venir",
                                 "Plus de 5 points de moins que le meilleur des 7 derniers jours :\n" + "\n".join(baisses),
                                 "Chercher la cause (changement récent du code ou des consignes de l'IA, source en panne) "
                                 "dans les publications des derniers jours.")
    except Exception as exc:
        print(f"garde:taux : vérification impossible ({exc})")
    etat["etapes"] = et or hier
    etat["caches"] = maintenant
    return out


NOMS_TAUX = {"resume": "Avec une description", "heure": "Avec une heure", "lien": "Avec un lien vers sa page",
             "recoupees": "Confirmées par 2 sources ou plus"}


def taux_qualite(data: dict, jour: str) -> dict:
    """Pourcentage des sorties à venir qui ont une description, une heure, un lien précis, 2 sources ou plus."""
    ev = [e for e in data.get("events", []) if e.get("date", "") >= jour]
    n = max(len(ev), 1)
    return {"sorties": len(ev),
            "resume": round(100 * sum(1 for e in ev if len((e.get("resume") or "").strip()) >= 25) / n),
            "heure": round(100 * sum(1 for e in ev if e.get("heure")) / n),
            "lien": round(100 * sum(1 for e in ev if (e.get("url") or "").rstrip("/").count("/") >= 3) / n),
            "recoupees": round(100 * sum(1 for e in ev if e.get("confirmations", 1) >= 2) / n)}


def problemes(rapport, data, etat):
    out = {}  # clé -> (titre, détail, action suggérée)
    for s in rapport.get("sources", []):
        nom = s["source"]
        vide = (s.get("evenements", 0) + s.get("series", 0)) == 0
        avant = etat.get("sources_ok", {}).get(nom, 0)
        if (s.get("erreur") or vide) and avant > 0:
            diag = s.get("erreur") or "; ".join(s.get("diagnostic", [])) or "aucun événement trouvé"
            out[f"source:{nom}"] = (f"Source muette : {nom}",
                                    f"Cette source donnait encore des événements récemment ; elle n'en donne plus.\n\nDiagnostic : {diag[:400]}",
                                    "Vérifier si le site a changé d'adresse ou de présentation, ou s'il bloque le robot.")
    par_site = defaultdict(lambda: [0, 0, 0])
    for e in data.get("events", []):
        h = urlparse(e.get("url", "")).netloc.replace("www.", "")
        if not h or e.get("serie"):
            continue
        par_site[h][0] += 1
        par_site[h][1] += not e.get("heure")
        par_site[h][2] += e.get("lieu") == "Lieu à confirmer"
    for h, (n, sh, sl) in par_site.items():
        if h in ("songkick.com",) or n < 10:
            continue
        for champ, k in (("heure", sh), ("salle", sl)):
            if k / n >= 0.5:
                out[f"champ:{h}:{champ}"] = (f"Fiches sans {champ} : {h}",
                                             f"{k} fiches sur {n} venant de {h} n'ont pas de {champ}, malgré la lecture de la page, "
                                             "le navigateur et l'IA.",
                                             "Regarder une page de ce site : l'information est-elle affichée ? Si oui, me l'envoyer "
                                             "(capture ou fichier .html) pour adapter la lecture.")
    total = len(data.get("events", []))
    maxi = max([total] + list(etat.get("totaux", {}).values())[-7:])
    if maxi and total < 0.75 * maxi:
        out["total"] = ("Baisse du nombre d'événements",
                        f"{total} événements aujourd'hui, contre {maxi} récemment (−{round(100 * (1 - total / maxi))} %).",
                        "Regarder les sources en erreur dans le rapport de collecte.")
    # Salles à la programmation mince : 3 sorties ou moins, même après la recherche élargie (connecteurs.page_ia)
    try:
        import yaml
        cfg = yaml.safe_load((RACINE / "collecteur" / "sources.yaml").read_text(encoding="utf-8"))
        cfg = cfg["sources"] if isinstance(cfg, dict) else cfg
        salles = {c["nom"]: c for c in cfg if c.get("type") == "page_ia" and c.get("lieu") and not c.get("festival")
                  and not c.get("garder") and not c.get("mince_ok")
                  and c.get("cle") != "galeries" and c.get("discipline") != "expo"}  # une galerie montre 1 ou 2 expos à la fois
    except Exception:
        salles = {}
    minces = []
    jour = date.fromisoformat(rapport.get("date") or date.today().isoformat())
    depuis = etat.setdefault("minces_depuis", {})  # source -> premier jour où elle a paru mince
    vues = set()
    for s in rapport.get("sources", []):
        c = salles.get(s["source"])
        n = s.get("evenements", 0) + s.get("series", 0)
        # Ce que les pages de la salle annoncent pour TOUTE la saison (pas seulement les 8 semaines du site) : une salle
        # dont les pages lues n'annoncent que 3 spectacles ou moins pour l'année, c'est presque sûrement la mauvaise page.
        saison = [int(m.group(1)) for d in s.get("diagnostic", []) for m in [re.match(r"annonces à venir dans la page : (\d+)", d)] if m]
        a_venir = max(saison) if saison else None
        if c and not s.get("erreur") and (a_venir is not None and a_venir <= 3 or a_venir is None and n == 0):
            vues.add(s["source"])
            premier = depuis.setdefault(s["source"], jour.isoformat())
            if (jour - date.fromisoformat(premier)).days < JOURS_MINCE:
                continue  # pas encore 3 semaines : on attend
            elargi = next((d for d in s.get("diagnostic", []) if "élargie" in d), "")
            minces.append(f"- **{c['lieu']}** ({s['source']}) : "
                          + (f"{a_venir} spectacle(s) annoncé(s) pour toute la saison" if a_venir is not None else "aucune sortie")
                          + f" — lue : {c['url']}"
                          + f" (depuis le {premier})"
                          + (f"\n  - pages essayées : {elargi.split(' à ', 1)[-1][:300]}" if elargi else ""))
    for src in list(depuis):
        if src not in vues:
            del depuis[src]  # la salle annonce de nouveau sa programmation : le compte repart à zéro
    if minces:
        out["mince"] = ("Salles dont la programmation semble incomplète : élargir la recherche",
                        f"{len(minces)} salles n'annoncent que 0 à 3 spectacles pour toute la saison depuis au moins 3 semaines, même après la lecture "
                        "des pages de programmation trouvées dans le menu de leur site :\n\n" + "\n".join(sorted(minces)),
                        "Pour chaque salle : trouver sa page de programmation ou de calendrier (saison en cours) et la "
                        "donner à Claude, qui l'inscrit dans sources.yaml. Une salle fermée pour la saison peut être "
                        "marquée « mince_ok: true ».")
    robots = (rapport.get("notes") or {}).get("robots_refus") or {}
    sites = sorted({k.split("/")[0] for k in robots})
    if sites:
        out["robots:" + ",".join(sites)] = ("Sites qui demandent aux robots de ne pas lire certaines pages",
                                            "robots.txt : " + ", ".join(sites[:20]),
                                            "Décider si on cesse de lire ces pages (ROBOTS_MODE=respecter), source par source.")
    return out


def main():
    rapport = json.loads((RACINE / "docs" / "rapport.json").read_text(encoding="utf-8"))
    data = json.loads((RACINE / "docs" / "data.json").read_text(encoding="utf-8"))
    etat = json.loads(F_ETAT.read_text(encoding="utf-8")) if F_ETAT.exists() else {}
    jour = rapport.get("date") or date.today().isoformat()
    if etat.get("dernier_jour") == jour:
        print("Bilan déjà fait pour cette collecte.")
        return
    ouverts = etat.get("ouverts", {})  # clé -> {"depuis", "jours", "issue"}
    actuels = problemes(rapport, data, etat)
    actuels.update(garde_fous(rapport, etat, jour))
    for cle, (titre, detail, action) in actuels.items():
        p = ouverts.setdefault(cle, {"depuis": jour, "jours": 0, "issue": None})
        p["jours"] += 1
        seuil = 1 if cle.startswith(("robots:", "total", "garde:")) else 1 if cle == "mince" else JOURS_AVANT_AVIS  # « mince » : les 3 semaines sont comptées salle par salle
        if cle == "mince" and p["issue"]:  # avis déjà ouvert : sa liste est tenue à jour
            gh("issue", "edit", str(p["issue"]), "--body", f"{detail}\n\n**Mis à jour** : {jour}.\n\n**À faire** : {action}")
        if p["jours"] >= seuil and not p["issue"]:
            corps = (f"{detail}\n\n**Depuis** : {p['depuis']} ({p['jours']} collecte(s)).\n\n**Ce que le programme a déjà essayé** : "
                     "relecture de la page, navigateur, lecture par l'IA, dernière lecture réussie conservée.\n\n"
                     f"**À faire** : {action}\n\nCet avis se fermera tout seul quand le problème aura disparu.")
            code, sortie = gh("issue", "create", "--title", f"[Santé] {titre}"[:120], "--body", corps)
            m = re.search(r"/issues/(\d+)", sortie)
            p["issue"] = int(m.group(1)) if m else None
            print(f"Avis ouvert : {titre} → {sortie}")
    for cle in list(ouverts):
        if cle not in actuels:
            n = ouverts[cle].get("issue")
            if n:
                gh("issue", "close", str(n), "--comment", f"Réglé : le problème n'apparaît plus dans la collecte du {jour}.")
                print(f"Avis fermé : {cle}")
            del ouverts[cle]
    etat["ouverts"] = ouverts
    etat["sources_ok"] = {s["source"]: s.get("evenements", 0) + s.get("series", 0)
                          for s in rapport.get("sources", []) if not s.get("erreur")
                          and s.get("evenements", 0) + s.get("series", 0) > 0} or etat.get("sources_ok", {})
    totaux = etat.get("totaux", {})
    totaux[jour] = len(data.get("events", []))
    etat["totaux"] = dict(sorted(totaux.items())[-14:])
    etat["dernier_jour"] = jour
    F_ETAT.parent.mkdir(exist_ok=True)
    F_ETAT.write_text(json.dumps(etat, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Bilan : {len(actuels)} problème(s) suivi(s), {sum(1 for p in ouverts.values() if p.get('issue'))} avis ouvert(s).")


if __name__ == "__main__":
    main()
