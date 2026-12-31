"""Lecture des publications Instagram des salles (API officielle « Business Discovery », lecture seule) → événements.

ESSAI (19 déc. 2026) : rien n'est publié sur le site. Pour chaque salle de outils/instagram/essai_lecture.txt
(nom tel que dans outils/instagram/comptes.json), lit ses dernières publications, et l'IA en extrait les événements
à venir : d'abord le texte, puis l'affiche (image) quand le texte ne donne pas de date.
Résultat : outils/instagram/essai_lecture.json et outils/instagram/essai_lecture.md (à relire avant de brancher).
Jetons : IG_LECTURE_JETON (Meta, lecture seule) et ANTHROPIC_API_KEY.
"""
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "collecteur"))
import ia  # noqa: E402

BASE = "https://graph.facebook.com/v26.0"
DOSSIER = RACINE / "outils/instagram"
JOURS_PUBS = 45          # publications des 45 derniers jours
MAX_IMAGES = 6           # affiches envoyées à l'IA par salle (coût)
FENETRE = 60             # événements des 60 prochains jours (règle du site)

CONSIGNE = """Tu lis les dernières publications Instagram d'un lieu culturel de Montréal, « {nom} » (@{compte}),
pour un calendrier culturel de l'île de Montréal. Aujourd'hui : {auj}.

Donne seulement les ÉVÉNEMENTS PUBLICS À VENIR (du {auj} au {fin}) qui sont créatifs, culturels ou artisanaux,
annoncés dans ces publications : concerts, jams, open mics, spectacles, DJ, humour, théâtre, danse, cinéma,
vernissages, expositions, lectures, ateliers créatifs ou artisanaux, marchés d'artisans, soirées thématiques.
Pas de : happy hour, brunch, menu, match sportif, fermeture, offre d'emploi, événement déjà passé, événement privé.

Règles :
- La date doit être écrite (texte ou affiche). « Ce soir », « demain », « samedi » : compte à partir de la DATE DE
  PUBLICATION de la publication, pas d'aujourd'hui. Si l'année manque, prends la prochaine occurrence.
- Une soirée récurrente (« tous les mardis ») : seulement les dates explicitement annoncées, sinon les 4 prochaines.
- N'invente rien : heure, prix, artistes seulement s'ils sont écrits. Sinon null.
- Lieu : « {nom} » sauf si la publication annonce un autre lieu (alors donne ce lieu).
- « ville » : la ville de l'événement. Seulement les événements sur l'île de Montréal (Montréal, Verdun, Lachine,
  LaSalle, Westmount, Pointe-Claire, etc.) ; ignore ceux ailleurs (Laval, Longueuil, Québec, Toronto, tournée…).
- Activités engagées (manifestations, rassemblements, grèves, sit-in, blocages, occupations) : garde-les. Une action
  de désobéissance civile pacifique commence son « resume » par « Action de désobéissance civile : ». Ignore tout appel
  à la violence contre des personnes, à la haine, ou à briser ou saboter du matériel.
- « publication » : le numéro de la publication d'où vient l'information.
- « certitude » : « haute » si date, lieu et titre sont écrits tels quels ; « moyenne » si une déduction a été nécessaire.
- « deduction » : « aucune » ; « date_relative » (ce soir, demain, samedi, calculé depuis la date de publication) ;
  « recurrence » (date tirée d'une soirée récurrente, ex. « tous les mardis ») ; « devine » (mois ou année supposés).

Réponds uniquement en JSON :
{{"evenements": [{{"titre": "...", "date": "AAAA-MM-JJ", "heure": "HH:MM" ou null, "lieu": "...", "ville": "...",
"artistes": ["..."], "prix": "..." ou null,
"discipline": "musique|humour|theatre|danse|cinema|expo|lettres|poesie|cirque|atelier|jeune|fete|autre",
"resume": "une phrase factuelle", "publication": 0, "certitude": "haute|moyenne",
"deduction": "aucune|date_relative|recurrence|devine"}}]}}

Publications (la plus récente d'abord) :
"""


def appel_ia(contenu: list) -> str:
    entetes = {"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
               "content-type": "application/json"}
    if os.environ.get("ANTHROPIC_WORKSPACE_ID"):
        entetes["anthropic-workspace-id"] = os.environ["ANTHROPIC_WORKSPACE_ID"]
    r = requests.post(ia.API, timeout=240, headers=entetes, json={
        "model": ia.MODELE, "max_tokens": 6000, "messages": [{"role": "user", "content": contenu}]})
    if r.status_code >= 400:
        raise RuntimeError(f"API {r.status_code} : {r.text[:300]}")
    return "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")


def publications(jeton, ig, compte):
    champs = (f"business_discovery.username({compte}){{name,media.limit(15){{caption,timestamp,permalink,media_type,"
              f"media_url,thumbnail_url,children{{media_url,media_type}}}}}}")
    # (21 déc. 2026) 58 comptes sur 132 refusés (403) : limite d'appels de Meta atteinte. On respecte l'usage
    # annoncé par Meta (x-app-usage) et, en cas de refus pour limite, on attend puis on réessaie une fois.
    for essai in range(2):
        r = requests.get(f"{BASE}/{ig}", params={"fields": champs, "access_token": jeton}, timeout=30)
        try:
            pct = max(json.loads(r.headers.get("x-app-usage") or "{}").values() or [0])
        except Exception:
            pct = 0
        code = (r.json().get("error") or {}).get("code") if r.status_code >= 400 else None
        if r.status_code >= 400 and code in (4, 17, 32, 613) and essai == 0:
            print(f"Limite Meta atteinte ({code}) : pause de 20 min.")
            time.sleep(1200)
            continue
        if pct >= 70:
            print(f"Usage Meta à {pct} % : pause de 15 min.")
            time.sleep(900)
        r.raise_for_status()
        return r.json().get("business_discovery", {}).get("media", {}).get("data", [])
    r.raise_for_status()
    return []


def image_base64(url):
    """Télécharge l'image fournie par l'API officielle (l'IA ne peut pas la chercher elle-même : robots.txt du CDN)."""
    import base64
    try:
        r = requests.get(url, timeout=30)
        r.raise_for_status()
        typ = r.headers.get("content-type", "image/jpeg").split(";")[0]
        if typ not in ("image/jpeg", "image/png", "image/webp", "image/gif") or len(r.content) > 4_500_000:
            return None
        return typ, base64.b64encode(r.content).decode()
    except Exception:
        return None


def image_de(m):
    if m.get("media_type") == "VIDEO":
        return m.get("thumbnail_url")
    if m.get("media_type") == "CAROUSEL_ALBUM":
        for c in (m.get("children") or {}).get("data", []):
            if c.get("media_type") == "IMAGE":
                return c.get("media_url")
    return m.get("media_url")


def main():
    # une lecture par jour au plus (le workflow démarre après chaque collecte) ; FORCER=1 pour relire
    sortie_c = RACINE / "collecteur/cache/instagram_lecture.json"
    # (31 déc. 2026) déjà lu aujourd'hui : seulement les comptes ajoutés depuis (ou « compte inconnu »), fusionnés au reste
    deja = {}
    f_essai = DOSSIER / "essai_lecture.json"
    if os.environ.get("FORCER") != "1" and sortie_c.exists() and f_essai.exists() and \
            json.loads(sortie_c.read_text()).get("date") == date.today().isoformat():
        prec = json.loads(f_essai.read_text())
        if prec.get("date") == date.today().isoformat():
            deja = {n: f for n, f in prec.get("salles", {}).items() if f.get("erreur") != "compte inconnu"}
    jeton, page = os.environ["IG_LECTURE_JETON"], os.environ["FACEBOOK_PAGE_ID"]
    ig = requests.get(f"{BASE}/{page}", params={"fields": "instagram_business_account{id}", "access_token": jeton},
                      timeout=30).json()["instagram_business_account"]["id"]
    comptes = {n.strip(): v for n, v in json.loads((DOSSIER / "comptes.json").read_text()).items()}  # (25 déc.) noms à espace final
    liste = DOSSIER / ("lecture.txt" if (DOSSIER / "lecture.txt").exists() else "essai_lecture.txt")
    noms = [l.strip() for l in liste.read_text().splitlines() if l.strip() and not l.startswith("#")]
    if deja:
        noms = [n for n in noms if n not in deja]
        if not noms:
            print("Déjà lu aujourd'hui.")
            return
        print(f"Déjà lu aujourd'hui ; comptes ajoutés depuis : {', '.join(noms)}")
    auj = date.today()
    fin = auj + timedelta(days=FENETRE)
    sortie = {"date": auj.isoformat(), "salles": dict(deja)}
    f_mentions = DOSSIER / "mentions.json"
    mentions = json.loads(f_mentions.read_text()) if f_mentions.exists() else {}
    for nom in noms:
        compte = (comptes.get(nom) or {}).get("instagram") or pseudo(nom)
        affiche_nom = (comptes.get(nom) or {}).get("nom_ig") or nom.lstrip("@") if nom.startswith("@") else nom
        fiche = {"compte": compte}
        if not compte:
            sortie["salles"][nom] = dict(fiche, erreur="compte inconnu")
            continue
        try:
            pubs = publications(jeton, ig, compte)
        except Exception as e:
            sortie["salles"][nom] = dict(fiche, erreur=f"lecture Instagram : {e}")
            continue
        limite = datetime.now().astimezone() - timedelta(days=JOURS_PUBS)
        pubs = [m for m in pubs if datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z") >= limite]
        contenu = [{"type": "text", "text": CONSIGNE.format(nom=affiche_nom, compte=compte, auj=auj, fin=fin)}]
        images = 0
        for i, m in enumerate(pubs):
            texte = (m.get("caption") or "").strip()
            contenu.append({"type": "text", "text": f"\n--- Publication {i} — publiée le {m['timestamp'][:10]} ---\n{texte[:2500] or '(sans texte)'}"})
            # l'affiche seulement si le texte ne donne pas de date (coût) : c'est souvent là qu'est la programmation
            # aussi quand le texte est court ou annonce une programmation (« La semaine du 14 au 20 décembre » + affiche)
            veut = not ia_date(texte) or len(texte) < 120 or re.search(r"semaine|programmation|line.?up|horaire|agenda|calendrier|this week", texte, re.I)
            if images < MAX_IMAGES and veut and image_de(m):
                donnees = image_base64(image_de(m))
                if donnees:
                    contenu.append({"type": "image", "source": {"type": "base64", "media_type": donnees[0], "data": donnees[1]}})
                    images += 1
        fiche.update(publications=len(pubs), affiches_lues=images)
        for m in pubs:
            # pas les courriels (info@salle.com) ni les noms coupés par un tiret (@circuit-est)
            for h in re.findall(r"(?<![\w.])@([A-Za-z0-9_.]{2,30})(?![\w-])", m.get("caption") or ""):
                h = h.rstrip(".").lower()
                if h != compte.lower() and not re.search(r"\.(com|ca|org|net|qc|io|fr)$", h):
                    mentions.setdefault(h, {"n": 0, "par": []})
                    mentions[h]["n"] += 1
                    if nom not in mentions[h]["par"]:
                        mentions[h]["par"] = (mentions[h]["par"] + [nom])[-5:]
        if not pubs:
            sortie["salles"][nom] = dict(fiche, evenements=[])
            continue
        try:
            rep = ia.lire_json(appel_ia(contenu))
            evs = rep.get("evenements", []) if isinstance(rep, dict) else []
        except Exception as e:
            # une image refusée (lien expiré) ne doit pas tout faire échouer : nouvel essai, texte seulement
            try:
                rep = ia.lire_json(appel_ia([c for c in contenu if c["type"] == "text"]))
                evs = rep.get("evenements", []) if isinstance(rep, dict) else []
                fiche["note"] = f"affiches ignorées ({str(e)[:120]})"
            except Exception as e2:
                sortie["salles"][nom] = dict(fiche, erreur=f"IA : {e2}")
                continue
        for ev in evs:
            i = ev.get("publication")
            if isinstance(i, str) and i.strip().isdigit():
                i = int(i.strip())  # (21 déc. 2026) « "3" » : sinon la fiche n'avait pas de lien
            if isinstance(i, int) and 0 <= i < len(pubs):
                ev["lien"] = pubs[i].get("permalink")
                ev["publie_le"] = pubs[i]["timestamp"][:10]
                ev["deduction"] = annee_seule(ev, pubs[i].get("caption") or "")
        evs = [e for e in evs if isinstance(e.get("date"), str) and auj.isoformat() <= e["date"] <= fin.isoformat()]
        sortie["salles"][nom] = dict(fiche, evenements=sorted(evs, key=lambda e: (e["date"], e.get("heure") or "")))
        print(f"{nom} (@{compte}) : {len(pubs)} publications, {images} affiches, {len(evs)} événements")
        time.sleep(15)  # limite Meta (~200 appels/heure)
    (DOSSIER / "essai_lecture.json").write_text(json.dumps(sortie, ensure_ascii=False, indent=1))
    f_mentions.write_text(json.dumps(mentions, ensure_ascii=False, indent=0, sort_keys=True))
    # Pour la collecte (source « Instagram des salles », collecteur/connecteurs.py:instagram) : événements publiables
    pour_collecte = []
    for nom, f in sortie["salles"].items():
        for e in f.get("evenements", []):
            if publiable(e, auj):
                nom_aff = (comptes.get(nom) or {}).get("nom_ig") or nom.lstrip("@") if nom.startswith("@") else nom
                lieu = e.get("lieu") or nom_aff
                if nom_aff.lower() in lieu.lower():  # « Le Billy – 4019, rue Wellington » → « Le Billy »
                    lieu = nom_aff
                pour_collecte.append(dict(e, lieu=lieu, compte=f.get("compte"), salle=nom))
    (RACINE / "collecteur/cache/instagram_lecture.json").write_text(json.dumps(
        {"date": auj.isoformat(), "evenements": pour_collecte}, ensure_ascii=False, indent=1))
    (DOSSIER / "essai_lecture.md").write_text(rapport(sortie))


def pseudo(nom: str) -> str | None:
    """(31 déc. 2026) Une ligne de lecture.txt qui est un pseudo Instagram (« @x » ou « x_y.z » tout en minuscules,
    comme « lastgenerationcanada ») est lue directement, sans passer par le recensement (comptes.json). Un nom de
    salle (« Barfly », « Bar Datcha ») n'est pas pris pour un pseudo."""
    n = nom.strip()
    if re.fullmatch(r"@[A-Za-z0-9_.]{2,30}", n):
        return n[1:]
    if re.fullmatch(r"[a-z0-9_.]{2,30}", n):
        return n
    return None


def annee_seule(ev: dict, legende: str) -> str | None:
    """(31 déc. 2026) « Le 9 janvier à 14 h », publié le 29 déc. : seule l'année est déduite, et elle ne fait aucun doute.
    Si la publication écrit le jour et le mois et que la date tombe dans les 120 jours qui suivent la publication,
    la date n'est plus « devinée » (sinon la manifestation du 9 janv. de Last Generation était écartée)."""
    d = ev.get("deduction")
    if d != "devine" or not ia_date(legende):
        return d
    try:
        ecart = (date.fromisoformat(ev["date"]) - date.fromisoformat(ev["publie_le"])).days
    except (KeyError, TypeError, ValueError):
        return d
    return "annee" if 0 <= ecart <= 120 else d


def publiable(e: dict, auj: date) -> bool:
    """Règles du 19 déc. 2026 (Alexandre) : haute → oui ; date relative → oui ; soirée récurrente → seulement les
    14 prochains jours (renouvelée à chaque lecture) ; mois ou année devinés → non."""
    d = e.get("deduction") or ("aucune" if e.get("certitude") == "haute" else "devine")
    if d == "devine":
        return False
    if d == "recurrence":
        return e.get("date", "") <= (auj + timedelta(days=14)).isoformat()
    return True


def ia_date(texte: str) -> bool:
    import re
    return bool(re.search(r"\b\d{1,2}\s*(janv|f[ée]v|mars|avr|mai|juin|juil|ao[uû]|sept|oct|nov|d[ée]c|jan|feb|apr|may|jun|jul|aug|sep)"
                          r"|\b(janv|f[ée]v|avr|juil|sept|oct|nov|d[ée]c|jan|feb|apr|jun|jul|aug|sep)[a-zé]*\.?\s+\d{1,2}\b"
                          r"|\b\d{1,2}/\d{1,2}\b|\b\d{1,2}\.\d{1,2}\b", texte, re.I))


def rapport(s):
    lignes = [f"# Essai de lecture Instagram — {s['date']}", ""]
    total = 0
    for nom, f in s["salles"].items():
        evs = f.get("evenements", [])
        total += len(evs)
        lignes.append(f"## {nom} (@{f.get('compte')}) — {len(evs)} événement(s)"
                      + (f" — ERREUR : {f['erreur']}" if f.get("erreur") else "")
                      + (f" — {f['note']}" if f.get("note") else ""))
        for e in evs:
            lignes.append(f"- {e['date']} {e.get('heure') or '--:--'} · {e.get('titre')} · {e.get('lieu')} · "
                          f"{e.get('discipline')} · certitude {e.get('certitude')} · [publication]({e.get('lien')})")
        lignes.append("")
    lignes.insert(1, f"Total : {total} événements, {len(s['salles'])} salles.")
    return "\n".join(lignes)


if __name__ == "__main__":
    main()
