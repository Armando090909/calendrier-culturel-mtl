"""Essai (lecture seule) de l'API officielle « Business Discovery » d'Instagram (Meta).

But : savoir si notre jeton Facebook (secret FACEBOOK_JETON, déjà utilisé pour publier) peut lire les
publications publiques de comptes Instagram professionnels de salles, par l'API officielle — sans jamais
ouvrir instagram.com. N'écrit rien sur Instagram. Ne montre jamais le jeton.
Comptes à essayer : lignes de outils/diag/ig-essai.txt (un nom d'utilisateur par ligne, sans @).
Résultat : outils/diag/ig-essai.json
"""
import json
import os
from pathlib import Path

import requests

RACINE = Path(__file__).resolve().parent.parent
BASE = "https://graph.facebook.com/v26.0"


def erreur(r):
    try:
        e = r.json().get("error", {})
        return {"code": e.get("code"), "sous_code": e.get("error_subcode"), "message": e.get("message")}
    except Exception:
        return {"http": r.status_code}


def main():
    sortie = {"etapes": []}
    jeton = os.environ.get("IG_LECTURE_JETON") or os.environ.get("FACEBOOK_JETON")  # app « lecture » séparée d'abord
    page = os.environ.get("FACEBOOK_PAGE_ID")
    sortie["jeton"] = "IG_LECTURE_JETON" if os.environ.get("IG_LECTURE_JETON") else "FACEBOOK_JETON"
    if not jeton or not page:
        sortie["etapes"].append({"etape": "secrets", "ok": False, "detail": "FACEBOOK_JETON ou FACEBOOK_PAGE_ID absent"})
    else:
        # nature du jeton (page ou utilisateur) et date d'expiration, sans jamais l'afficher
        moi = requests.get(f"{BASE}/me", params={"fields": "id,name", "access_token": jeton}, timeout=30)
        sortie["jeton_type"] = ("page" if moi.ok and moi.json().get("id") == page else "utilisateur") if moi.ok else erreur(moi)
        dbg = requests.get(f"{BASE}/debug_token", params={"input_token": jeton, "access_token": jeton}, timeout=30)
        if dbg.ok:
            d = dbg.json().get("data", {})
            sortie["jeton_expire"] = d.get("expires_at")  # 0 = n'expire pas
            sortie["jeton_permissions"] = d.get("scopes")
        else:
            sortie["jeton_expire"] = erreur(dbg)
        r = requests.get(f"{BASE}/{page}", params={"fields": "instagram_business_account{id,username}", "access_token": jeton}, timeout=30)
        compte = r.json().get("instagram_business_account") if r.ok else None
        sortie["etapes"].append({"etape": "compte relié à la page", "ok": bool(compte),
                                 "detail": compte.get("username") if compte else erreur(r)})
        if compte:
            noms = [l.strip().lstrip("@") for l in (RACINE / "outils/diag/ig-essai.txt").read_text().splitlines()
                    if l.strip() and not l.startswith("#")]
            champs = "business_discovery.username({u}){{username,name,biography,website,followers_count,media_count,media.limit(8){{caption,timestamp,permalink,media_type,media_url,thumbnail_url,children{{media_url,media_type}}}}}}"
            for u in noms:
                r = requests.get(f"{BASE}/{compte['id']}", params={"fields": champs.format(u=u), "access_token": jeton}, timeout=30)
                if not r.ok:
                    sortie["etapes"].append({"etape": f"lecture @{u}", "ok": False, "detail": erreur(r)})
                    continue
                bd = r.json().get("business_discovery", {})
                pubs = [{"date": m.get("timestamp"), "type": m.get("media_type"), "lien": m.get("permalink"),
                         "texte": (m.get("caption") or "")[:1500],
                         # (26 déc. 2026) image de la publication (affiche des sorties), lue par l'API officielle
                         "image": m.get("media_url") if m.get("media_type") != "VIDEO" else m.get("thumbnail_url"),
                         "images": [c.get("media_url") for c in (m.get("children") or {}).get("data", [])
                                    if c.get("media_type") == "IMAGE"][:4]} for m in bd.get("media", {}).get("data", [])]
                sortie["etapes"].append({"etape": f"lecture @{u}", "ok": True, "nom": bd.get("name"),
                                         "bio": bd.get("biography"), "site": bd.get("website"), "abonnes": bd.get("followers_count"),
                                         "publications": bd.get("media_count"), "dernieres": pubs})
            sortie["quota"] = r.headers.get("x-business-use-case-usage") or r.headers.get("x-app-usage")
    (RACINE / "outils/diag/ig-essai.json").write_text(json.dumps(sortie, ensure_ascii=False, indent=1))
    print(json.dumps(sortie, ensure_ascii=False, indent=1)[:3000])


if __name__ == "__main__":
    main()
