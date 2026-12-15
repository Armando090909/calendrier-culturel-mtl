"""Courriel à Alexandre pour chaque proposition du formulaire refusée par le tri automatique (15 déc. 2026).

Plus d'approbation à faire : le tri publie ou refuse seul. Pour un refus, un « issue » GitHub est ouvert puis fermé
aussitôt : GitHub envoie un courriel au propriétaire du dépôt à l'ouverture. Ce courriel contient un message prêt à
transférer à la personne qui a proposé l'événement. Aucune adresse courriel n'y figure (le dépôt est public) : celle
de la personne est dans la feuille Google des propositions.
Lancé par la collecte, après l'enregistrement. Rien n'est envoyé pour les propositions publiées.
"""
import json
import subprocess
import sys
from pathlib import Path


def message_par_defaut(p: dict) -> str:
    """Si le tri n'a pas écrit de message : un message courtois construit avec sa raison."""
    return (f"Merci d'avoir proposé « {p['titre']} » au Calendrier culturel de Montréal. Nous ne pouvons pas le publier "
            f"pour la raison suivante : {p['raison'].rstrip('.')}. Le calendrier présente les sorties culturelles ouvertes "
            "au public qui ont lieu sur l'île de Montréal ; n'hésitez pas à nous proposer un autre événement.")


def corps(p: dict) -> str:
    msg = (p.get("message") or "").strip() or message_par_defaut(p)
    return (f"Le tri automatique a **refusé** cette proposition du formulaire. Rien à faire de votre côté, sauf transférer "
            f"le message ci-dessous si vous le souhaitez.\n\n"
            f"- **Titre** : {p['titre']}\n- **Date** : {p.get('date') or '?'}\n- **Lieu** : {p.get('lieu') or '?'}\n"
            f"- **Raison** : {p['raison']}\n\n"
            "**Message à transférer** (l'adresse de la personne est dans la feuille Google des propositions) :\n\n"
            f"---\n\nBonjour,\n\n{msg}\n\nL'équipe du Calendrier culturel de Montréal\nccmtl.ca\n\n---\n\n"
            "Si vous n'êtes pas d'accord avec ce refus : écrivez `oui` dans la colonne « Approuvé » de la feuille ; "
            "l'événement sera publié à la prochaine collecte.")


def main() -> int:
    rapport = json.loads(Path("docs/rapport.json").read_text(encoding="utf-8"))
    refusees = [p for p in (rapport.get("notes") or {}).get("formulaire_tri", [])
                if p.get("nouveau") and p["decision"] == "mis de côté"]
    for p in refusees:
        r = subprocess.run(["gh", "issue", "create", "--title", f"Proposition refusée : {p['titre'][:80]}",
                            "--body", corps(p)], capture_output=True, text=True)
        print(r.stdout or r.stderr)
        url = (r.stdout or "").strip()
        if url.startswith("http"):  # le courriel est parti à l'ouverture ; fermé pour ne pas encombrer
            subprocess.run(["gh", "issue", "close", url, "--reason", "completed"], capture_output=True, text=True)
    print(f"{len(refusees)} avis de refus envoyés.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
