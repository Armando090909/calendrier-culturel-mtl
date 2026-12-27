"""Nettoyage commun : classement par discipline, tri des activités non culturelles,
filtre « île de Montréal », noms de salles et doublons."""
from __future__ import annotations

import difflib
import re
from collections import Counter
from urllib.parse import urlparse
import unicodedata

DISCIPLINES = ["theatre", "musique", "danse", "cirque", "humour", "cinema", "lettres", "poesie", "conference", "atelier", "fete", "quiz", "social", "jeune", "expo", "autre"]


# Lettres que la décomposition Unicode ne ramène pas à l'ASCII (Eivør → eivor, Œuvre → oeuvre…)
_TRANSLIT = str.maketrans({"ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "ß": "ss", "ł": "l", "Ł": "L",
                           "đ": "d", "Đ": "D", "þ": "th", "ð": "d", "ı": "i", "’": "'", "‘": "'"})


def plat(s: str) -> str:
    """Minuscules sans accents ni ponctuation, pour comparer des textes."""
    s = (s or "").translate(_TRANSLIT)
    s = unicodedata.normalize("NFD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _has(text: str, mots: list[str]) -> bool:
    t = f" {plat(text)} "
    return any(f" {m} " in t for m in mots)


# Mots qui signalent une activité à écarter (cours, services, vie municipale…)
NON_CULTUREL = [
    # 17 nov. 2026 (décision de l'équipe) : tout ce qui sert à aller vers l'autre, parler, créer, penser ou s'émerveiller
    # reste au calendrier : contes, clubs de lecture, jeux, cuisine, tricot et couture, conversation, éveil musical,
    # échecs, science… ont été retirés de cette liste. Restent écartés : sport, cours et services, vie municipale, affaires.
    "yoga", "pilates", "zumba", "tai chi", "callisthenie", "cardio", "gym", "gym douce", "aide aux devoirs",
    "entraide aux devoirs", "informatique", "ipad", "iphone", "ping", "techno express", "soutien technique",
    "depannage", "francisation", "parlons francais", "cours de", "atelier de francais",
    "seance du", "conseil d arrondissement", "comite", "consultation", "audition des opinions", "seance d information",
    "marche fermier", "collecte de sang", "groupes scolaires", "reserve aux groupes",  # pas ouvert au public
    "ludotheque", "lego", "bingo", "cerveaux actifs", "aines",
    "sac ados",
    "club de code", "impression 3d", "robotique", "hydroponie", "investissement",
    "inauguration", "desensibilisation", "linkedin", "photoshop", "illustrator", "word", "logiciel",
    # événements d'affaires / corporatifs (pas de la culture)
    "c2 montreal", "mtl connecte", "reseautage", "networking", "salon de l emploi", "foire de l emploi",
    "conference d affaires", "sommet d affaires", "webinaire", "formation professionnelle", "gala corporatif",
    "congress",  # congrès médicaux ou professionnels (14 nov. 2026 : « Perioperative Care Congress »)
    "ensemble pendant les fetes",  # 18 nov. 2026 (équipe) : période d'inscription de l'UQAM, affichée chaque jour, pas une activité
    # 20 nov. 2026 (équipe) : événements marchands, hors de notre mission (marchés, salons de vente, concours d'entreprise)
    "marche de noel", "marche des fetes", "marche hivernal", "marche d hiver", "marche artisanal", "marche d artisans",
    "marche des createurs", "marche de createurs", "marche aux puces", "marche public", "marche du temps des fetes",
    "passeport decouvertes",
    "canadiens de montreal c", "maple leafs", "match des canadiens",  # 21 déc. 2026 : match de hockey classé « musique »  # 21 déc. 2026 : forfait de 3 spectacles (Lion d'Or), pas une représentation
    "flea market", "holiday market", "christmas market", "winter market", "pop up market", "puces",  # 14 déc. 2026 (montrealsecret)
    "salon des artisans", "salon d artisans", "salon des metiers d art", "expo vente", "exposition vente", "vente de garage",
    "vente de livres usages", "bazar", "braderie", "foire commerciale", "black friday", "concours mon entreprise",
    "concours d entrepreneuriat", "concours en entrepreneuriat", "entrepreneuriat", "startup", "pitch",
    # 20 nov. 2026 : école d'été scientifique (Concordia) et essai gratuit d'un cours (Côte-Saint-Luc)
    "seressa", "international school on", "essai gratuit",
]

REGLES = [
    ("quiz", ["quiz", "trivia", "jeu questionnaire", "pub quiz", "soiree quiz", "quizz"]),
    ("social", ["speed friending", "speed dating", "soiree rencontre", "rencontres amicales", "se faire des amis",
                "make new friends", "echange linguistique", "tandem linguistique", "language exchange", "social club",
                "together club", "soiree celibataires", "singles night", "meetup social",
                # 17 nov. 2026 : activités gardées par décision de l'équipe (aller vers l'autre, parler, jouer)
                "conversation", "cafe conversation", "jeux de societe", "soiree jeux", "soiree de jeux", "echecs",
                "scrabble", "jeux video", "jeu video", "club de jeux"]),
    ("jeune", ["heure du conte", "bebes contes", "bebe conte", "contes pour les poupons", "matinee des tout petits",
               "eveil musical", "eveil a la lecture", "conte pour enfants", "contes pour enfants"]),
    ("expo", ["vernissage", "finissage", "visite commentee", "visite guidee de l exposition"]),
    ("atelier", ["atelier", "ateliers", "initiation", "fabrication", "creation textile", "tricot", "couture", "broderie",
                 "perlage", "linogravure", "coloriage", "collage", "club d art", "club de laine", "machine a coudre",
                 "art therapie", "bricolage", "bricolo", "medialab", "creer avec", "fabrique", "zine", "zines"]),
    # (15 nov. 2026 : « création de » retiré : « Création d'Orange Noyée » est une pièce nouvelle, pas un atelier)
    ("conference", ["conference", "colloque", "causerie", "table ronde", "panel", "seminaire", "cafe philo",
                    "philosophique", "talk", "entretien public", "mini conference", "midi conference", "debat",
                    "rencontre avec", "rencontre informelle", "recits", "temoignages", "discussion", "echange avec",
                    "symposium", "forum", "lecon publique", "grande conference", "conference publique", "cours public",
                    "universite populaire", "upop", "lecture publique d idees", "webinaire", "keynote", "lecture series"]),
    ("cirque", ["cirque", "acrobat", "trapeze", "jonglerie", "circassien", "magie", "magicien", "magicienne", "illusionniste"]),
    # (6 déc. 2026, Alexandre) la LIMM : des musiciens qui improvisent (principe des matchs d'impro), donc de la musique
    ("musique", ["improvisation musicale", "impro musicale", "limm", "musical improv"]),
    ("humour", ["humour", "humoriste", "stand up", "standup", "comedy", "comedie club", "impro", "improvisation"]),
    ("humour", ["drag", "drag queen", "burlesque", "cabaret drag", "mado", "cabaret", "variete"]),
    ("danse", ["danse", "dance", "ballet", "choregraph", "flamenco", "tangente"]),
    ("theatre", ["theatre", "piece", "marionnette", "comedie musicale", "lecture publique", "mise en scene",
                 "conte pour", "spectacle jeunesse", "opera"]),
    ("cinema", ["cine", "cinema", "film", "projection", "documentaire", "bibliocinema", "court metrage"]),
    ("poesie", ["poesie", "poete", "poetes", "poetique", "slam", "slameur", "slameuse", "spoken word", "rap battle",
                "battle de rap", "battle rap", "joute verbale", "clash de rap", "rap contender", "ligue de rap", "scene ouverte poesie", "micro ouvert poesie"]),
    ("lettres", ["club de lecture", "lecture", "auteur", "autrice", "litterature", "litteraire", "roman", "rencontre d auteur",
                 "lancement de livre", "lancement du livre", "lancement litteraire", "conte pour adultes",
                 "soiree de contes", "club de lecture", "salon du livre", "bd", "bande dessinee"]),
    ("musique", ["concert", "musique", "jazz", "orchestre", "quatuor", "chorale", "chanson", "rap", "hip hop",
                 "dj", "techno", "rave", "punk", "metal", "rock", "folk", "piano", "symphon", "recital", "album",
                 "spectacle musical", "show", "electro", "house", "r b", "art sonore", "sonore", "sound art", "performance sonore",
                 "musique actuelle", "improvisation libre", "oratorio", "cantate", "messe", "choeur", "choral", "band",
                 "cover", "trio", "quartet", "ensemble"]),
    ("fete", ["halloween", "noel", "fete", "fetes", "festivites", "celebration", "marche de noel", "marche des fetes",
              "carnaval", "parade", "defile", "commemorati", "jour du souvenir", "village d halloween", "maison hantee",
              "party de quartier", "bal de", "reveillon", "saint jean", "fete nationale", "fete du canada"]),
]

# Catégories données par les sources (Sors-tu?, la Ville, etc.)
CATEGORIES = {
    "theatre": "theatre", "famille": "theatre", "comedie musicale": "theatre", "marionnettes": "theatre",
    "danse": "danse", "ballet": "danse", "humour": "humour", "cirque": "cirque", "cinema": "cinema",
    "conference": "conference", "litterature": "lettres", "entrevues": "conference", "poesie": "poesie", "slam": "poesie",
    "exposition": "expo", "arts visuels": "expo",
    "societe et histoire": "conference", "art de la parole": "poesie", "art et artisanat": "atelier",
    "fete et marche": "fete", "club de lecture": "lettres",
    "science et techno": "conference", "jeux": "social", "cuisine": "atelier",  # catégories gardées (17 nov. 2026)
}


# Lieux pluridisciplinaires : un spectacle qu'on ne sait pas classer y est souvent théâtre ET danse (performance).
LIEUX_PLURI = ["la chapelle", "usine c", "espace libre", "agora de la danse", "theatre aux ecuries", "monument national",
               "edifice wilder", "studio 303", "centre phi", "fonderie darling"]


def disciplines_aussi(titre: str, description: str, disc: str, lieu: str = "") -> tuple[str, list[str]]:
    """Discipline principale + disciplines secondaires (« aussi »). Un événement peut être dans deux catégories."""
    aussi = []
    texte = f"{titre} {description[:800]}"
    for d, mots in REGLES:
        # titre seulement : une description mentionne souvent le nom de la salle (« au Théâtre Fairmount »)
        if d in ("theatre", "danse", "cirque") and d != disc and disc != "musique" and _has(titre, mots):
            aussi.append(d)
    if _has(texte, ["performance", "pluridisciplinaire", "interdisciplinaire", "theatre physique", "danse theatre"]):
        if disc == "autre":
            disc = "theatre"
        aussi += [d for d in ("theatre", "danse") if d != disc]
    if disc == "autre" and any(l in plat(lieu) for l in LIEUX_PLURI):
        disc, aussi = "theatre", aussi + ["danse"]
    aussi = [d for d in dict.fromkeys(aussi) if d != disc and d in DISCIPLINES]
    return disc, aussi[:2]


# Catégories de la Ville qui ne sont pas des sorties culturelles (services, ateliers pratiques, vie municipale)
CATEGORIES_EXCLUES = ["sport", "loisir sportif", "vie democratique", "consultation", "soutien et echange", "bien etre",
                      "informatique", "rencontre avec personne elue",  # « jeux », « science et techno », « cuisine » : gardés (17 nov. 2026)
                      "conseil et comite", "langues", "jardinage", "assemblee publique"]


# « marché » et « marche » s'écrivent pareil sans accents : une marche (défilé, procession) n'est pas un marché
_MARCHE_A_PIED = re.compile(r"\b(defile|grande marche|marche aux flambeaux|marche nocturne|procession)\b")


# (18 déc. 2026, Alexandre) avis de fermeture publiés comme des sorties (« Closed - Happy Holidays! » au Upstairs)
_FERMETURE = re.compile(r"^(closed|ferme|fermee|fermeture|fermes|relache|we are closed|nous sommes fermes|no show|"
                        r"pas de spectacle|holiday closure|conge)\b")


def est_non_culturel(titre: str, categorie: str = "") -> bool:
    if _FERMETURE.search(plat(titre)):
        return True
    if _MARCHE_A_PIED.search(plat(titre)) and not _has(titre, [m for m in NON_CULTUREL if not m.startswith("marche ")]):
        return _has(categorie, CATEGORIES_EXCLUES)
    return _has(titre, NON_CULTUREL) or _has(categorie, CATEGORIES_EXCLUES)


def raison_non_culturel(titre: str, categorie: str = "") -> str:
    """Le mot (ou la catégorie) qui écarte la fiche, pour le rapport des fiches écartées."""
    t, c = f" {plat(titre)} ", f" {plat(categorie)} "
    if _FERMETURE.search(plat(titre)):
        return "avis de fermeture de la salle"
    m = next((m for m in NON_CULTUREL if f" {m} " in t), None)
    return f"mot « {m} » dans le titre" if m else f"catégorie « {next((m for m in CATEGORIES_EXCLUES if f' {m} ' in c), '?')} »"


# Fêtes du calendrier et congés (18 nov. 2026, règle de l'équipe) : seule raison de classer une sortie en « Fête ».
FERIES = re.compile(r"\b(halloween|noel|christmas|xmas|holiday|holidays|des fetes|les fetes|temps des fetes|fin d annee|marche de noel|marche des fetes|"
                    r"pere noel|santa|reveillon|jour de l an|nouvel an|new year|new years|saint sylvestre|thanksgiving|"
                    r"action de grace|saint jean|st jean|fete nationale|fete du canada|canada day|1er juillet|saint patrick|"
                    r"st patrick|paques|easter|hanoukka|hanukkah|chanukah|diwali|aid|eid|ramadan|iftar|nouvel an lunaire|"
                    r"nouvel an chinois|lunar new year|saint valentin|st valentin|valentine|carnaval|mardi gras|jour du souvenir|"
                    r"remembrance|kwanzaa|fete des meres|fete des peres|solstice|dia de los muertos|jour des morts|illumination)\b")
SOIREE_MUSIQUE = re.compile(r"\b(dj|djs|dj set|b2b|party|club night|rave|soiree dansante|soiree de danse|piste de danse|danse party|"
                            r"dance party|disco|karaoke|nonstop|clubbing|techno|house|afrobeat|reggaeton|dancehall|motown|"
                            r"annees 80|annees 90|annees 2000|retro|hits|x larges|jeudis 2000|(les )?(lundis|mardis|mercredis|jeudis|vendredis|samedis|dimanches) (du|au|de|x|retro|2000))\b")
SPECTACLE_DANSE = re.compile(r"\b(spectacle|choregraph|compagnie|cie|ballet|danseurs|danseuses|creation|interprete|"
                             r"cours|atelier|initiation|milonga|practica|tango|swing|salsa|bachata|flamenco|contact improvisation)\b")


CONCERT = re.compile(r" (concert|concerts|orchestre|orchestra|choeur|chorale|choir|symphoni\w*|maison symphonique|salle bourgie|"
                     r"pierre mercure|cantiques|recital|quatuor|philharmoni\w*|musique de chambre) ")


def ajuster_discipline(disc: str, titre: str, resume: str = "", lieu: str = "") -> str:
    """Règles de l'équipe (18 nov. 2026) : « Fête » seulement pour une fête du calendrier ou un congé (une soirée DJ de
    Noël y va) ; une soirée dansante ou un DJ sans fête va en « Musique », pas en « Danse » ni en « Fête »."""
    t = f" {plat(titre)} {plat((resume or '')[:300])} {plat(lieu or '')} "
    # (6 déc. 2026, Alexandre) LIMM : des musiciens qui improvisent ; la billetterie la classe en humour
    if re.search(r" (limm|improvisation musicale|impro musicale|musical improv) ", t):
        return "musique"
    # (18 déc. 2026, Alexandre) la TOHU est la cité des arts du cirque : ses spectacles vont en « Cirque » même quand une
    # billetterie les dit « Théâtre » ou « Jeune public » (Le Magicien d'Oz) ; le drapeau jeune public reste à part
    if plat(lieu or "") in ("tohu", "la tohu") and disc in ("theatre", "jeune", "autre", "danse"):
        return "cirque"
    # (21 déc. 2026, triangulation du 20) concerts des Fêtes classés « social » ou « fête » (Décembre, Parapapam)
    if disc in ("fete", "social") and CONCERT.search(t):
        return "musique"
    # exposition classée « conférence » (Curiosa, UdeM) ; film du dôme de la SAT classé « danse »
    if disc == "conference" and re.search(r" (exposition|expo|vernissage) ", t):
        return "expo"
    if disc in ("danse", "autre", "theatre") and re.search(r" (satosphere|film immersif|experience immersive) ", t):
        return "cinema"
    if disc == "fete" and not FERIES.search(t):
        return "musique" if SOIREE_MUSIQUE.search(t) else "social"
    if disc == "danse" and SOIREE_MUSIQUE.search(t) and not SPECTACLE_DANSE.search(t):
        return "fete" if FERIES.search(t) else "musique"
    if disc in ("musique", "social", "autre") and SOIREE_MUSIQUE.search(t) and FERIES.search(t):
        return "fete"  # soirée DJ de Noël, party du Jour de l'An
    return disc


def classer(titre: str, categorie: str = "", description: str = "", defaut: str = "") -> str:
    """Discipline d'après la catégorie de la source, puis les mots du titre, puis la description."""
    c = plat(categorie)
    for k, v in CATEGORIES.items():
        if k in c and v != "expo":
            return v
    if c and any(m in c for m in ["pop", "rock", "metal", "jazz", "indie", "punk", "folk", "musique", "rap",
                                   "hip hop", "electro", "house", "reggae", "gospel", "progressif", "francophone",
                                   "alternatif", "lo fi", "noise", "monde"]):
        return "musique"
    for disc, mots in REGLES:
        if _has(titre, mots):
            return disc
    for disc, mots in REGLES:
        if description and _has(description[:1500], mots):
            return disc
    return defaut if defaut in DISCIPLINES else "autre"


# Municipalités de l'île de Montréal (agglomération) ; tout le reste est écarté.
VILLES_ILE = [
    "montreal", "westmount", "mont royal", "cote saint luc", "hampstead", "montreal ouest", "dorval",
    "pointe claire", "kirkland", "beaconsfield", "baie d urfe", "sainte anne de bellevue", "senneville",
    "dollard des ormeaux", "montreal est", "l ile dorval", "lasalle", "lachine", "verdun", "anjou",
    "saint laurent", "saint leonard", "montreal nord", "pierrefonds", "pointe aux trembles", "outremont",
]
HORS_ILE = [
    "laval", "longueuil", "brossard", "boucherville", "saint lambert", "repentigny", "terrebonne",
    "sainte therese", "saint eustache", "chambly", "valleyfield", "salaberry", "saint jerome", "blainville",
    "bois des filion", "mascouche", "chateauguay", "vaudreuil", "la prairie", "candiac", "quebec", "ottawa",
    "niagara", "fallsview", "toronto", "gatineau", "sherbrooke", "trois rivieres", "kingston", "granby", "drummondville",
    "saint hyacinthe", "joliette", "rimouski", "saguenay", "mont tremblant", "magog", "st sauveur", "saint sauveur",
    "gatineau", "sherbrooke", "trois rivieres", "dix30", "place bell", "studio azrieli",
    "vancouver", "calgary", "edmonton", "winnipeg", "halifax", "pickering", "abbotsford", "mississauga", "saskatoon",
    "lavaltrie", "berthierville", "saint jean sur richelieu", "saint jean de matha", "rawdon", "sorel", "beloeil",
    "saddledome", "peterborough", "sudbury", "oshawa", "barrie", "kitchener", "guelph", "belleville", "cornwall ontario",
    # (19 nov. 2026 : « Glob – Surrey (BC) » et un spectacle à Sainte-Agathe-des-Monts affichés sans heure à Montréal)
    "surrey", "burnaby", "kelowna", "nanaimo", "sainte agathe", "sainte adele", "val david", "mont laurier", "lachute",
    "mirabel", "levis", "bromont", "sutton", "baie saint paul",
]

# Salles hors de l'île souvent listées sans ville par les agendas pancanadiens (Sors-tu?, Songkick) : nom exact
LIEUX_HORS_ILE = {
    # Brossard, Quartier DIX30 (24 nov. 2026 : annoncé par Sors-tu? sans adresse, 11 soirs affichés à Montréal)
    "theatre manuvie", "le club square dix30", "club square dix30",
    # (24 nov. 2026, grand tour : salles sans coordonnées, toutes hors de l'île de Montréal)
    "le saint jean comedie club", "saint jean comedie club", "centre des arts juliette lassonde", "theatre du palais municipal",
    "salle albert rousseau", "salle mechatigan", "salle michel cote", "london music hall", "theatre de la bordee",
    "theatre belcourt", "pacific coliseum", "southern alberta jubilee auditorium", "meridian hall", "la petite boite noire",
    "centre marcel dulude", "theatre du casino du lac leamy", "casino du lac leamy",
    "molson canadian centre at casino new nouveau brunswick", "pavillon de l ile", "ras l bock", "grey eagle event centre",
    "maison de la culture de waterloo", "theatre des deux rives", "theatre du rift", "century casino", "ville de plessisville",
    "theatre des grands bois", "theatre du cuivre", "l anti bar spectacles", "caa centre", "thunder bay community auditorium",
    "sid williams theatre", "revelstoke performing arts centre", "under the big top langley riders society",
    "firstontario centre", "theatre alphonse desjardins", "esplanade arts heritage centre", "salle philippe filion",
    "jeanne peter lougheed performing arts centre", "ea rawlinson centre for the arts",
    "salle vincent spain complexe culturel felix leclerc", "complexe culturel felix leclerc", "magasin general lebrun",
    "ville de l ile perrot",
    # (25 nov. 2026, adresses confirmées par l'équipe) hors de l'île
    "salle theatre la scene", "au vieux brasserie festive", "l opale", "l espace mandeville", "espace mandeville",
    "centre bang", "centre sagamie", "langage plus", "l ecart", "vaste et vague", "voart centre d exposition de val d or",
    "panache art actuel", "centre d art jacques et michel auger", "galerie d art du parc", "hanifl performing arts center",
    "theatre c", "le moulinet", "grizzly fuzz", "centre culturel doris lussier", "centrecultureldoris lussier",
    # Gatineau (vu le 2 nov. 2026 : « Le Minotaure », 3 rue Kent, annoncé par Sors-tu?)
    "le minotaure", "minotaure",
    # Toronto, Vancouver, Ottawa, Prairies
    "history", "the opera house", "commodore ballroom", "the danforth music hall", "danforth music hall", "the axis club",
    "algonquin commons theatre", "vogue theatre", "scotiabank arena", "rio theatre", "the fox cabaret", "fox cabaret",
    "meadowvale theatre", "burton cummings theatre", "the great hall", "massey hall", "roy thomson hall", "rebel",
    "phoenix concert theatre", "lee s palace", "horseshoe tavern", "el mocambo", "budweiser stage", "rogers centre",
    "the rickshaw theatre", "rickshaw theatre", "orpheum theatre", "queen elizabeth theatre", "bronson centre", "td place",
    # Région de Québec et ailleurs au Québec
    "imperial bell", "salle louis frechette", "salle octave cremazie", "theatre capitole", "palais montcalm",
    "le zenith promutuel assurances", "maurice o bready", "salle maurice o bready", "salle desjardins telus",
    "theatre telebec", "la boite a bleuets", "salle jean cossette", "centre caztel", "theatre hector charland",
    "theatre gilles vigneault", "salle andre mathieu", "theatre lionel groulx", "salle odyssee",
    "premier acte", "le cercle", "le grand theatre de quebec", "grand theatre de quebec", "theatre petit champlain",
    # vus le 6 nov. 2026 : Moncton, Rivière-du-Loup, Québec, Sainte-Agathe, Otterburn Park, Saint-Hyacinthe
    "molson canadian centre at casino new brunswick", "casino new brunswick", "musee du bas saint laurent",
    "salle edwin belanger", "theatre le patriote", "les diffusions pointe valaine", "le zaricot",
}


_PROVINCE_ENTRE_PARENTHESES = re.compile(r"\((?:BC|B\.C\.|C\.?-B\.?|AB|Alb\.?|SK|MB|Man\.?|ON|Ont\.?|NB|N\.-B\.|NS|N\.-É\.|PE|NL|YT|NT|NU)\)")


def hors_ile(*textes: str) -> bool:
    if any(plat(x) in LIEUX_HORS_ILE for x in textes if x):
        return True
    # (19 nov. 2026) « Glob – Courtenay (BC) » : une ville suivie d'une autre province, en fin de titre après un tiret
    # (pas « Wired Mother (ON) » : un groupe venu d'ailleurs qui joue à Montréal)
    if any(re.search(r"[–—-]\s*[\w'’. -]{2,40}\s" + _PROVINCE_ENTRE_PARENTHESES.pattern + r"\s*$", x) for x in textes if x):
        return True
    t = " ".join(plat(x) for x in textes if x)
    # (20 nov. 2026) « Québec » la province dans une adresse (« Montréal, Québec, Canada », « Québec H2J 2L2 ») n'est pas
    # la ville de Québec : Barfly et Quai des Brumes étaient écartés « hors de l'île » depuis Ask a Punk
    t = re.sub(r"\bquebec(?= canada\b| [a-z]\d[a-z]\b)", " ", t)
    if re.search(r"\bmontreal\b", t):
        t = re.sub(r"\bquebec\b", " ", t)
    # (20 nov. 2026) noms de villes qui sont aussi des rues ou des salles de Montréal : « 6473, rue Sherbrooke Est »,
    # « Bibliothèque de Salaberry », « Bibliothèque Jacqueline-De Repentigny », « avenue Laval »… ne sont pas hors de l'île
    t = re.sub(r"\b(?:rue|boulevard|boul|bd|blvd|avenue|av|ave|chemin|ch|place|pl|ruelle|montee|cote|parc|pont|"
               r"autoroute|station|metro|street|st|road|rd)(?: (?:de|du|des|d|de la|le|la))? \w+", " ", t)
    t = re.sub(r"\b(?:bibliotheque de salaberry|jacqueline de repentigny|pavillon sherbrooke|sherbrooke (?:est|ouest|east|west|e|o|w))\b", " ", t)
    # (19 déc. 2026) « UQAM - Pavillon Sherbrooke (SH) » : pavillon de l'UQAM rue Sherbrooke, pas la ville
    return any(f" {m} " in f" {t} " for m in HORS_ILE)


def dans_ile(lat: float | None, lon: float | None) -> bool:
    """Boîte grossière autour de l'île (exclut Laval au nord de la rivière des Prairies, approximativement)."""
    if lat is None or lon is None:
        return True
    if not (45.40 <= lat <= 45.71 and -73.98 <= lon <= -73.47):
        return False
    return True


# ---------- Salles ----------
# Valeurs qui ne sont pas des noms de salle (colonne « emplacement » de la Ville, cases vides…)
PAS_DES_SALLES = {"en salle", "a l exterieur", "en ligne", "nan", "none", "plusieurs salles", "montreal", "divers lieux",
                  "lieu a confirmer", "a confirmer", "virtuel", "online",
                  # titres de pages d'erreur pris pour des noms de salle (vu le 2 nov. 2026 : « Error 403 »)
                  "error 403", "error 404", "erreur 403", "erreur 404", "403 forbidden", "404 not found", "forbidden",
                  "access denied", "page not found", "page introuvable", "just a moment", "attention required",
                  # mentions vagues lues dans les agendas (vu le 6 nov. 2026)
                  "multiple venues", "non precise", "non indique", "tba", "tbd", "to be determined", "to be confirmed", "a confirmer", "a determiner", "to be announced", "m for montreal 2026",
                  "festival triste 2026", "bibliotheques cafes musees et autres lieux du grand montreal", "salle d exposition",
                  "elektra", "pictura triennale de peinture de montreal"}


# Clés de salles trop générales ou qui sont aussi des noms de lieux (quartier, rue) : « La Librairie » ne doit pas
# avaler « Librairie Zone Libre », ni « Théâtre Maisonneuve » le « Collège de Maisonneuve » (audit du 5 nov. 2026).
# Pour elles, le nom complet de la salle (ou un alias) doit figurer dans le nom lu.
CLES_AMBIGUES = {"librairie", "maison", "national", "scene", "maisonneuve", "st denis", "saint denis", "outremont",
                 "chapelle", "d exposition", "exposition", "comedie", "galerie", "eglise", "centre", "espace", "studio",
                 "cafe", "club", "cinema", "bibliotheque", "pavillon", "auditorium", "verdun", "lachine", "rosemont",
                 "plaza", "quai", "esplanade", "agora", "cabaret", "musee"}


class Lieux:
    """Table des salles : nom canonique -> {lat, lon, quartier, alias[]}. Enregistrée dans lieux.json."""

    def __init__(self, data: dict):
        self.data = data
        self._index: dict[str, str] = {}
        for nom, info in data.items():
            self._indexer(nom, nom)
            for a in (info or {}).get("alias", []) if isinstance(info, dict) else []:
                self._indexer(a, nom)

    def _indexer(self, alias: str, nom: str) -> None:
        self._index[self._cle(alias)] = nom

    @staticmethod
    def _cle(nom: str) -> str:
        k = plat(nom)
        k = re.sub(r"\b(bar spectacle|bar|salle|the|le|la|les|l|de|du|des|montreal|mtl|theatre|qc)\b", " ", k)
        return re.sub(r"\s+", " ", k).strip() or plat(nom)

    def trouver(self, nom: str) -> str | None:
        if not nom:
            return None
        k = self._cle(nom)
        if k in self._index:
            return self._index[k]
        # Un nom connu contenu dans le nom lu (ex. « L'Escogriffe Bar Spectacle (L'Esco) ») : le plus précis gagne.
        dedans = sorted(((len(cle), canon) for cle, canon in self._index.items()
                         if len(cle) >= 5 and re.search(r"(^| )" + re.escape(cle) + r"( |$)", k)
                         and (cle not in CLES_AMBIGUES or self._nom_complet_dedans(canon, nom))), reverse=True)
        if dedans:
            return dedans[0][1]
        # Nom lu plus court qu'un nom connu (ex. « Chapelle ») : seulement s'il ne désigne qu'une seule salle.
        if len(k) >= 5:
            cands = {canon for cle, canon in self._index.items() if re.search(r"(^| )" + re.escape(k) + r"( |$)", cle)}
            if len(cands) == 1:
                return cands.pop()
        return None

    def _nom_complet_dedans(self, canon: str, nom: str) -> bool:
        """Le nom complet de la salle connue (ou un de ses alias) figure tel quel dans le nom lu."""
        p = " " + plat(nom) + " "
        info = self.data.get(canon)
        noms = [canon] + ((info or {}).get("alias", []) if isinstance(info, dict) else [])
        def precis(n):  # au moins deux mots hors articles (« La Chapelle », « La Librairie » ne suffisent pas)
            return len([w for w in plat(n).split() if w not in ("le", "la", "les", "l", "the", "de", "du", "des")]) >= 2
        return any(" " + plat(n) + " " in p for n in noms if len(plat(n)) >= 8 and precis(n))

    def ajouter(self, nom: str, info: dict | None, alias: str | None = None) -> str:
        if plat(nom) in PAS_DES_SALLES:
            return "Lieu à confirmer"
        if nom not in self.data:
            self.data[nom] = info
            self._indexer(nom, nom)
        if alias and plat(alias) != plat(nom):
            if isinstance(self.data.get(nom), dict):
                self.data[nom].setdefault("alias", [])
                if alias not in self.data[nom]["alias"]:
                    self.data[nom]["alias"].append(alias)
            self._indexer(alias, nom)
        return nom

    def plus_proche(self, lat: float, lon: float, max_km: float) -> str | None:
        import math
        best, nom_best = max_km, None
        for nom, info in self.data.items():
            if plat(nom) in PAS_DES_SALLES:
                continue
            if isinstance(info, dict) and info.get("lat") is not None:
                dx = (info["lon"] - lon) * 111.32 * math.cos(math.radians(lat))
                dy = (info["lat"] - lat) * 110.57
                dk = math.hypot(dx, dy)
                if dk < best:
                    best, nom_best = dk, nom
        return nom_best

    def coord(self, nom: str) -> dict | None:
        info = self.data.get(nom)
        if isinstance(info, dict) and info.get("lat") is not None:
            return {"lat": info["lat"], "lon": info["lon"], "quartier": info.get("quartier", "")}
        return None


# ---------- Doublons ----------
PRIORITE = {"formulaire": 0, "calendrier": 1, "festival": 2, "theatre": 2, "salles": 2, "ville": 3, "sorstu": 4, "askapunk": 5, "songkick": 6, "ia": 7}


GENERIQUES = {"soiree", "concert", "spectacle", "show", "festival", "les", "the", "une", "des", "atelier", "lancement",
              "exposition", "projection", "party", "nuit", "grand", "grande", "special", "halloween", "fest", "jour"}


MOTS_COURANTS = {"montreal", "lancement", "album", "spectacle", "concert", "soiree", "festival", "edition", "special",
                 "speciale", "invites", "presente", "tournee", "world", "music", "musique", "hommage", "tribute", "night",
                 "party", "anniversaire", "release", "show", "gratuit", "atelier", "theatre", "danse", "cinema", "conference"}


def _mots(titre: str) -> list[str]:
    t = re.sub(r"\b(avec|with|and|et|presente|presents|feat|ft|w)\b", " ", plat(titre))
    return [m for m in t.split() if len(m) > 2]


# Salles d'un même complexe : « Cinquième Salle » et « Place des Arts » désignent le même endroit pour comparer.
COMPLEXES = {
    "place des arts": ["cinquieme salle", "wilfrid pelletier", "theatre maisonneuve", "maison symphonique",
                       "claude leveillee", "studio theatre", "espace danse", "esplanade tranquille"],
    "monument national": ["ludger duvernay", "studio hydro quebec"],
    "gesu": ["amphitheatre du gesu"],
    "usine c": [], "la chapelle": ["chapelle scenes contemporaines"],
    "salle bourgie": ["musee des beaux arts", "bourgie"],
    "sat": ["societe des arts technologiques", "society for arts technology", "society for arts and technology"],
    # salles à l'intérieur d'un même bâtiment, annoncées tantôt par le bâtiment, tantôt par la salle (11 nov. 2026)
    "cinematheque quebecoise": ["fernand seguin", "claude jutra", "cinematheque"],
    "maison culturelle et communautaire de montreal nord": ["julio jean pierre"],
}
_MOTS_LIEU = {"et", "and", "st", "ste", "saint", "sainte", "the", "le", "la", "les", "l", "de", "du", "des", "d", "salle",
              "theatre", "eglise", "church", "montreal", "mtl", "bar", "club", "a", "au"}


_ALIAS_LIEUX: dict[str, str] | None = None


def _alias_lieux() -> dict[str, str]:
    """Graphies connues d'une même salle (collecteur/lieux.json : « L'Esco » → « L'Escogriffe »)."""
    global _ALIAS_LIEUX
    if _ALIAS_LIEUX is None:
        _ALIAS_LIEUX = {}
        try:
            import json as _json
            from pathlib import Path as _Path
            table = _json.loads((_Path(__file__).parent / "lieux.json").read_text(encoding="utf-8"))
            for nom, info in table.items():
                for a in ((info or {}).get("alias") or []) if isinstance(info, dict) else []:
                    if plat(a) and plat(a) != plat(nom):
                        _ALIAS_LIEUX[plat(a)] = plat(nom)
        except Exception:
            pass
    return _ALIAS_LIEUX


def lieu_racine(nom: str) -> str:
    p = plat(nom)
    p = _alias_lieux().get(p, p)
    for racine, membres in COMPLEXES.items():
        if f" {racine} " in f" {p} " or any(m in p for m in membres):
            return racine
    return p


def lieux_proches(a: str, b: str) -> bool:
    """Même salle sous deux graphies (« Église St. Andrew & St. Paul » / « Église St-Andrew et St-Paul »)."""
    ra, rb = lieu_racine(a), lieu_racine(b)
    if ra == rb:
        return True
    ta, tb = set(ra.split()) - _MOTS_LIEU, set(rb.split()) - _MOTS_LIEU
    return bool(ta and tb) and (ta <= tb or tb <= ta)


def _titre_net(t: str) -> str:
    return plat(re.sub(r"\(.*?\)", " ", t)).strip()


def meme_evenement(a: dict, b: dict) -> bool:
    """Même date, même salle (ou salle inconnue d'un côté), et des titres qui désignent le même spectacle."""
    if a["date"] != b["date"]:
        return False
    inconnu = "lieu a confirmer" in (plat(a["lieu"]), plat(b["lieu"]))
    if not inconnu and not lieux_proches(a["lieu"], b["lieu"]):
        return False
    domaine = lambda e: urlparse(e.get("url") or "").netloc.replace("www.", "")  # noqa: E731
    autre_source = a.get("source") != b.get("source") or domaine(a) != domaine(b)
    ta, tb = _titre_net(a["titre"]), _titre_net(b["titre"])
    meme_fest = bool(a.get("festival")) and a.get("festival") == b.get("festival")
    ha = hb = None
    if a.get("heure") and b.get("heure"):
        ha, hb = (int(x[:2]) * 60 + int(x[3:]) for x in (a["heure"], b["heure"]))
        ecart = abs(ha - hb)
        # Deux heures différentes : deux représentations, sauf si deux sites décrivent le même spectacle
        # (ouverture des portes / début : 18 h 30 et 20 h), ou le même titre à moins de 75 min d'écart.
        if ecart and not ((autre_source and ecart <= 120) or (ta == tb and ecart <= 75)):
            return False
    meme_heure = a.get("heure") and a.get("heure") == b.get("heure")
    une_sans_heure = bool(a.get("heure")) != bool(b.get("heure"))  # exactement une des deux sans heure
    contient = min(len(ta), len(tb)) >= 5 and (ta in tb or tb in ta)
    proche = difflib.SequenceMatcher(None, ta, tb).ratio() >= 0.85
    if inconnu:  # salle inconnue d'un côté : prudence (ex. deux ateliers de bibliothèques différentes)
        if plat(a["lieu"]) == plat(b["lieu"]) and not autre_source:  # deux salles inconnues, même site : même page seulement
            return ta == tb and a.get("heure") == b.get("heure") and bool(a.get("url")) and a.get("url") == b.get("url")
        return (ta == tb and (meme_heure or une_sans_heure or not (a.get("heure") or b.get("heure")))) or (meme_fest and (contient or proche) and (meme_heure or une_sans_heure))
    if ta == tb or contient or proche:
        return True
    # Même festival, même jour, même heure, même salle : le même spectacle sous deux titres
    if meme_fest and meme_heure:
        return True
    ta_, tb_ = a["titre"], b["titre"]
    # Même préfixe de série ou de festival (« CINEMANIA : film A » / « CINEMANIA : film B ») : on compare la suite
    pa, pb = re.split(r"\s[:|–—-]\s|:\s", ta_, maxsplit=1), re.split(r"\s[:|–—-]\s|:\s", tb_, maxsplit=1)
    if len(pa) == 2 and len(pb) == 2 and plat(pa[0]) == plat(pb[0]) and pa[1].strip() and pb[1].strip():
        ta_, tb_ = pa[1], pb[1]
    ma, mb = _mots(ta_), _mots(tb_)
    if not ma or not mb:
        return False
    if ma[0] == mb[0] and ma[0] not in GENERIQUES and ma[0] not in MOTS_COURANTS:
        return True
    if " ".join(ma[:3]) == " ".join(mb[:3]):
        return True
    # Deux sites, deux titres (« Claudio Simonetti's Goblin : Tenebre » / « Goblin Tenebre »),
    # ou le même festival dont une version n'a pas d'heure : un mot rare en commun suffit.
    rares = lambda m: {w for w in m if len(w) >= 5 and w not in GENERIQUES and w not in MOTS_COURANTS}  # noqa: E731
    if autre_source or (meme_fest and une_sans_heure):
        return bool(rares(ma) & rares(mb))
    # Même site, même salle, même heure, deux titres (version française et anglaise d'une même page, ex. « Les mille et
    # une notes de Shéhérazade » / « The Thousand and One Notes of Sheherazade ») : au moins 2 mots rares en commun,
    # soit la moitié de ceux du titre le plus court
    ra_, rb_ = rares(ma), rares(mb)
    if meme_heure and ra_ and rb_:
        commun = len(ra_ & rb_)
        return commun >= 2 and commun >= len(min(ra_, rb_, key=len)) / 2
    return False


def _meme_titre_strict(a: dict, b: dict) -> bool:
    """Pour rattacher un événement sans salle à un autre du même jour : même début de titre et heures compatibles."""
    if a.get("heure") and b.get("heure"):
        ha, hb = (int(x[:2]) * 60 + int(x[3:]) for x in (a["heure"], b["heure"]))
        if abs(ha - hb) > 120:
            return False
    if a.get("festival") and a.get("festival") == b.get("festival") and a.get("heure") and a.get("heure") == b.get("heure"):
        return True
    ma, mb = _mots(a["titre"]), _mots(b["titre"])
    if not ma or not mb:
        return False
    return (ma[0] == mb[0] and ma[0] not in GENERIQUES and ma[0] not in MOTS_COURANTS and len(ma[0]) >= 4) \
        or " ".join(ma[:3]) == " ".join(mb[:3])


def corriger_heure_festapp(jour: str, heure: str | None) -> str | None:
    """FestApp, lu depuis GitHub Actions, affiche les heures décalées de l'écart avec UTC (19 h → 14 h en novembre) :
    constaté le 27 oct. 2026 sur 212 séances de CINEMANIA et Coup de cœur comparées au site. On remet l'heure de Montréal."""
    if not heure or not re.fullmatch(r"\d{2}:\d{2}", heure):
        return heure
    from datetime import datetime
    from zoneinfo import ZoneInfo
    d = datetime.fromisoformat(f"{jour}T{heure}")
    ecart = -ZoneInfo("America/Montreal").utcoffset(d)
    return (d + ecart).strftime("%H:%M") if (d + ecart).date() == d.date() else heure


def _titres_lies(a: str, b: str) -> bool:
    """Deux titres qui parlent de la même chose : l'un contient l'autre, ils se ressemblent, ou ils partagent un mot rare."""
    ta, tb = _titre_net(a), _titre_net(b)
    if ta == tb or (min(len(ta), len(tb)) >= 5 and (ta in tb or tb in ta)):
        return True
    if difflib.SequenceMatcher(None, ta, tb).ratio() >= 0.6:
        return True
    rares = lambda t: {w for w in _mots(t) if len(w) >= 5 and w not in GENERIQUES and w not in MOTS_COURANTS}  # noqa: E731
    return bool(rares(a) & rares(b))


def _fusion_meme_page(events: list[dict]) -> list[dict]:
    """Deux fiches du même jour qui pointent vers la même page précise (pas une page de programmation commune) :
    le même événement, décrit deux fois. On garde une fiche, complétée par l'autre."""
    par_url = Counter(e.get("url") for e in events if e.get("url"))
    groupes: dict[tuple, list[dict]] = {}
    for e in events:
        u = e.get("url") or ""
        precise = u.startswith("http") and urlparse(u).path.strip("/") != "" and par_url[u] <= 12
        groupes.setdefault((e["date"], u) if precise else (id(e),), []).append(e)
    out = []
    for g in groupes.values():
        if len(g) == 1 or len(g) > 3:
            out += g
            continue
        g.sort(key=lambda e: (plat(e["lieu"]) == "lieu a confirmer", not e.get("heure"), PRIORITE.get(e.get("source", ""), 9)))
        gardes: list[dict] = []
        for e in g:
            # Deux heures différentes sur la même page : deux représentations (matinée et soirée) ; on garde les deux.
            cible = next((x for x in gardes if (not x.get("heure") or not e.get("heure") or x["heure"] == e["heure"])
                          and _titres_lies(x["titre"], e["titre"])), None)
            if cible is None:
                gardes.append(e)
                continue
            for k in ("festival", "heure", "prix", "billets", "resume", "image", "_image_src", "aussi"):
                if not cible.get(k) and e.get(k):
                    cible[k] = e[k]
        out += gardes
    return out


CONFLITS: list[dict] = []  # désaccords entre sources sur une même sortie (rapport « Exactitude »)
HEURES_BIDON = ("12:00", "00:00")  # heure par défaut de certains agrégateurs quand la vraie n'est pas connue


def _dom(e: dict) -> str:
    return urlparse(e.get("url") or "").netloc.replace("www.", "")


def dedoublonner(events: list[dict]) -> list[dict]:
    # 22 nov. 2026 : 23 h 55 / 23 h 59 = « fin de journée » de certains sites (Club Soda, Le Ministère), pas l'heure du
    # spectacle : retirée, la vraie heure vient d'une autre source (billetterie) ou reste « à confirmer »
    for e in events:
        if e.get("heure") in ("23:55", "23:59"):
            e["heure"] = None
    events = _fusion_meme_page(events)
    for e in events:
        e.setdefault("_sources", {_dom(e) or e.get("source", "")})
    seaux: dict[tuple, list[dict]] = {}
    for e in events:
        garde = seaux.setdefault(e["date"], [])
        for i, old in enumerate(garde):
            if meme_evenement(e, old):
                # (23 nov. 2026) programme d'un festival (court métrage avant un long, ou plusieurs courts) : la séance
                # garde le long métrage (« Partout et nulle part » était remplacé par le court qui le précède)
                _long = lambda x: (bool(re.search(r"(?i)longs?[ -]m[ée]trages?|feature", (x.get("_cat") or "") + " " + (x.get("categorie") or "")))  # noqa: E731
                                   - bool(re.search(r"(?i)courts?[ -]m[ée]trages?|short film", (x.get("_cat") or "") + " " + (x.get("resume") or "")[:60])))
                # (18 déc. 2026, Alexandre) le site de la salle passe avant un agrégateur (Sors-tu, Songkick…), même
                # sans heure : l'agrégateur complète seulement ce qui manque (heure, prix…) plus bas
                agr = lambda x: PRIORITE.get(x.get("source", ""), 9) >= 4  # noqa: E731
                if agr(e) != agr(old):
                    mieux = agr(old)
                else:
                    mieux = (bool(e.get("heure")), _long(e), -PRIORITE.get(e.get("source", ""), 9)) > \
                            (bool(old.get("heure")), _long(old), -PRIORITE.get(old.get("source", ""), 9))
                if mieux:
                    garde[i], e = e, old
                garde[i]["_sources"] = garde[i]["_sources"] | e.get("_sources", set())
                if e.get("heure") and garde[i].get("heure") and e["heure"] != garde[i]["heure"]:
                    CONFLITS.append({"regle": "heures différentes selon les sources", "action":
                                     f"{garde[i]['heure']} gardée ({_dom(garde[i]) or garde[i].get('source')}), "
                                     f"{e['heure']} écartée ({_dom(e) or e.get('source')})",
                                     "titre": garde[i]["titre"][:90], "date": garde[i]["date"],
                                     "lieu": garde[i].get("lieu", ""), "source": garde[i].get("source", ""),
                                     "url": garde[i].get("url", "")})
                # On garde ce que l'autre version savait de plus (festival, heure, salle, prix, billets…)
                for k in ("festival", "heure", "prix", "billets", "resume", "image", "_image_src", "aussi", "style"):
                    if not garde[i].get(k) and e.get(k):
                        garde[i][k] = e[k]
                if plat(garde[i].get("lieu", "")) == "lieu a confirmer" and plat(e.get("lieu", "")) != "lieu a confirmer":
                    garde[i]["lieu"] = e["lieu"]
                # Sa page aussi : l'affiche ou le prix peuvent n'être que sur l'une des deux (lue à la découverte)
                if e.get("url") and e["url"] != garde[i].get("url"):
                    garde[i].setdefault("_autres_urls", [])
                    if e["url"] not in garde[i]["_autres_urls"]:
                        garde[i]["_autres_urls"].append(e["url"])
                break
        else:
            garde.append(e)
    tous = [e for g in seaux.values() for e in g]
    # Un événement sans salle connue, déjà présent le même jour avec sa salle : on le retire.
    par_jour: dict[str, list[dict]] = {}
    for e in tous:
        if plat(e["lieu"]) != "lieu a confirmer":
            par_jour.setdefault(e["date"], []).append(e)
    garde = []
    for e in tous:
        if plat(e["lieu"]) == "lieu a confirmer" and e.get("source") != "ville":
            autre = next((x for x in par_jour.get(e["date"], []) if _meme_titre_strict(e, x)), None)
            if autre:
                for k in ("prix", "billets", "resume", "image", "_image_src", "aussi"):
                    if not autre.get(k) and e.get(k):
                        autre[k] = e[k]
                continue
        garde.append(e)
    tous = garde
    # Même spectacle, même salle, même jour, mais une heure par défaut (12 h, minuit) chez un agrégateur et une vraie
    # heure ailleurs (ex. Coco Belliveau au Gesù : 12 h sur Spectaculos, 20 h sur Sors-tu?) : une seule fiche, la vraie heure
    retires = set()
    par_jour2: dict[str, list[dict]] = {}
    for e in tous:
        par_jour2.setdefault(e["date"], []).append(e)
    for L in par_jour2.values():
        for a in L:
            if id(a) in retires or a.get("heure") not in HEURES_BIDON:
                continue
            for b in L:
                if b is a or id(b) in retires or not b.get("heure") or b["heure"] in HEURES_BIDON or _dom(a) == _dom(b) \
                        or not lieux_proches(a.get("lieu", ""), b.get("lieu", "")):
                    continue
                ta, tb = _titre_net(a["titre"]), _titre_net(b["titre"])
                if ta == tb or (min(len(ta), len(tb)) >= 5 and (ta in tb or tb in ta)):
                    retires.add(id(a))
                    b["_sources"] = b["_sources"] | a.get("_sources", set())
                    for k in ("prix", "billets", "resume", "image", "_image_src"):
                        if not b.get(k) and a.get(k):
                            b[k] = a[k]
                    CONFLITS.append({"regle": "heure par défaut d'un agrégateur", "action": f"{a['heure']} écartée, {b['heure']} gardée",
                                     "titre": b["titre"][:90], "date": b["date"], "lieu": b.get("lieu", ""),
                                     "source": a.get("source", ""), "url": a.get("url", "")})
                    break
    tous = [e for e in tous if id(e) not in retires]
    for e in tous:  # nombre de sites qui annoncent la sortie : 2 ou plus = confirmée par recoupement
        e["confirmations"] = len({s for s in e.pop("_sources", set()) if s})
    return sorted(tous, key=lambda e: (e["date"], e.get("heure") or "99", e["titre"]))


# ---- Styles de musique (larges) -------------------------------------------------------------------------------
STYLES = {
    "rock": "Rock et indie", "pop": "Pop et chanson", "hiphop": "Hip-hop et R&B", "electro": "Électro",
    "jazz": "Jazz et blues", "classique": "Classique et opéra", "monde": "Musiques du monde",
    "folk": "Folk, trad et country", "metal": "Métal et punk", "experimental": "Expérimental",
}
# Mots (catégorie de la source, puis titre et résumé) → style. L'ordre compte : le plus précis d'abord.
REGLES_STYLE = [
    ("metal", ["metal", "metalcore", "deathcore", "black metal", "doom", "hardcore", "punk", "grindcore", "thrash", "screamo", "oi"]),
    ("hiphop", ["hip hop", "hiphop", "rap", "r b", "rnb", "soul", "trap", "drill", "funk"]),
    ("electro", ["electro", "electronique", "techno", "house", "dj", "dj set", "drum and bass", "dnb", "rave", "ambient", "edm", "dubstep", "trance", "disco"]),
    ("classique", ["classique", "opera", "orchestre", "symphonique", "symphonie", "quatuor", "quintette", "baroque", "cantate",
                   "concerto", "sonate", "recital", "choeur", "choral", "orgue", "musique de chambre", "philharmonique", "osm", "bach", "mozart", "beethoven"]),
    ("jazz", ["jazz", "blues", "swing", "bebop", "big band", "trio jazz", "manouche", "bossa"]),
    ("monde", ["musiques du monde", "musique du monde", "world", "afro", "afrobeat", "latin", "latino", "salsa", "cumbia", "flamenco", "reggae",
               "klezmer", "arabe", "orientale", "balkan", "tango", "kompa", "zouk", "bollywood", "celtique", "fado", "maloya", "mandingue"]),
    ("folk", ["folk", "trad", "traditionnel", "country", "bluegrass", "americana", "irlandais", "irish", "veillee", "violoneux", "western"]),
    ("experimental", ["experimental", "experimentale", "noise", "improvisation", "improvisee", "musique actuelle", "electroacoustique", "acousmatique", "drone", "avant garde"]),
    ("rock", ["rock", "indie", "alternatif", "alternative", "garage", "shoegaze", "grunge", "post rock", "psych", "psychedelique", "emo", "power pop", "lo fi"]),
    ("pop", ["pop", "chanson", "chansonnier", "auteur compositeur", "variete", "francophone", "hommage", "tribute", "cabaret", "karaoke", "comedie musicale"]),
]
STYLE_LIEU = {  # salles dont la programmation est presque toute d'un même style
    "upstairs": "jazz", "diese onze": "jazz", "entracte": "jazz", "bistro a jojo": "jazz", "maison du jazz": "jazz",
    "balattou": "monde", "hurley": "folk", "maison symphonique": "classique", "salle bourgie": "classique",
    "pollack": "classique", "salle claude champagne": "classique", "turbo haus": "metal", "foufounes": "metal",
    "piranha": "metal", "datcha": "electro", "stereo": "electro", "new city gas": "electro", "sat": "electro",
    "le belmont": "electro", "ausgang": "electro",
}
STYLE_FESTIVAL = {"bach": "classique", "coupdecoeur": "pop", "mpourmontreal": "rock", "akousma": "experimental",
                  "nuitsdafrique": "monde", "jazz": "jazz", "suoni": "experimental", "mutek": "electro",
                  "igloofest": "electro", "piknic": "electro", "francos": "pop", "wiblues": "jazz", "trad": "folk",
                  "fma": "classique", "chambre": "classique", "elektra": "experimental"}


def style_musique(titre: str, categorie: str = "", lieu: str = "", resume: str = "", festival: str | None = None) -> str | None:
    """Style large d'un concert, d'après des indices sûrs. None si rien ne permet de trancher."""
    for texte in (categorie, titre):
        for style, mots in REGLES_STYLE:
            if texte and _has(texte, mots):
                return style
    if festival and festival in STYLE_FESTIVAL:
        return STYLE_FESTIVAL[festival]
    l = plat(lieu)
    for k, v in STYLE_LIEU.items():
        if f" {k} " in f" {l} ":
            return v
    for style, mots in REGLES_STYLE:
        if resume and _has(resume, mots):
            return style
    return None


# ---- Dernier contrôle : pas de redite dans une même journée -------------------------------------------------
# Les spectacles vivants (musique, théâtre, danse, humour…) ne se jouent pas deux fois le même jour dans deux salles.
# Les films et les expositions, eux, peuvent légitimement apparaître plusieurs fois (plusieurs cinémas, plusieurs lieux).
REPRODUCTIBLES = {"cinema", "expo", "quiz"}  # un quiz « Soirée quiz » a lieu dans plusieurs bars le même soir


# Instruments, rôles et mots de programme : ce ne sont pas des noms d'artistes (« Dane Ko, piano »).
ROLES = {"piano", "pianiste", "violon", "violoncelle", "alto", "contrebasse", "orgue", "organiste", "clavecin", "guitare",
         "voix", "chant", "soprano", "mezzo", "tenor", "baryton", "basse", "batterie", "percussions", "flute", "hautbois",
         "clarinette", "saxophone", "trompette", "harpe", "mandoline", "marimba", "accordeon", "trio", "quatuor", "quintette",
         "ensemble", "orchestre", "choeur", "chorale", "direction", "dj set", "live", "band", "duo", "solo", "recital",
         "conference", "mini conference", "lecture", "atelier", "spectacle", "concert", "lancement", "premiere",
         "gratuit", "complet", "off bach", "montreal", "invites", "invitees", "et invites", "and friends", "friends"}


# Noms de festivals et de séries (« M pour Montréal : … ») : ce ne sont pas des artistes. Complété par la collecte.
SERIES_CONNUES: set[str] = {"m pour montreal", "off bach", "coup de coeur francophone", "cinemania"}


def _artistes(titre: str) -> set[str]:
    """Noms d'artistes ou de spectacles dans un titre (« Jonquille + Chloé Jara-Buto @ X » → {jonquille, chloe jara buto})."""
    t = re.sub(r"\(.*?\)", " ", titre)
    t = re.split(r"\s[–—|:@]\s|\s-\s|:\s|\s@\s|\s·\s", t)[0]
    noms = set()
    for m in re.split(r"\s\+\s|\s/\s|,|\savec\s|\swith\s|\sw/\s|\set\s(?=[A-ZÉ])|\s&\s|\sx\s", t):
        p = plat(m)
        if len(p) >= 4 and p not in GENERIQUES and p not in MOTS_COURANTS and p not in ROLES and p not in SERIES_CONNUES \
                and not p.startswith(("invit", "guest")):
            noms.add(p)
    return noms


def meme_spectacle(a: dict, b: dict, strict: bool = False) -> bool:
    """Même titre, titre qui contient l'autre, titres très proches, ou un même artiste.
    strict (deux salles connues et différentes) : un titre court ne suffit plus (« Aujourd'hui » n'est pas
    « Résistance aujourd'hui en Palestine » ; « Célébration! » n'est pas « Célébration : party Motown »)."""
    ta, tb = _titre_net(a["titre"]), _titre_net(b["titre"])
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    court, long_ = sorted((ta, tb), key=len)
    if strict:
        if len(court.split()) >= 2 and long_.startswith(court + " ") or (len(court) >= 14 and f" {court} " in f" {long_} "):
            return True
    elif min(len(ta), len(tb)) >= 6 and (ta in tb or tb in ta):
        return True
    if difflib.SequenceMatcher(None, ta, tb).ratio() >= 0.88:
        return True
    # Mêmes mots dans un autre ordre (« HYMNES de Stephanie Comilang » / « Stephanie Comilang : HYMNES »)
    mots = lambda t: {w for w in t.split() if len(w) >= 4 and w not in GENERIQUES and w not in MOTS_COURANTS and w not in ROLES}  # noqa: E731
    wa, wb = mots(ta), mots(tb)
    if len(wa) >= 2 and len(wb) >= 2 and (wa <= wb or wb <= wa) and max(len(wa), len(wb)) <= 2 * min(len(wa), len(wb)):
        return True
    communs = _artistes(a["titre"]) & _artistes(b["titre"])
    if strict:  # un nom d'artiste d'un seul mot court (« Célébration », « MICO ») ne suffit pas d'une salle à l'autre
        communs = {n for n in communs if len(n.split()) >= 2 or len(n) >= 7}
    return bool(communs)


SALLES_MULTIPLES = {"place des arts", "complexe desjardins", "tohu", "centre phi", "maison de la culture"}


def doublons_du_jour(events: list[dict]) -> tuple[list[dict], list[str]]:
    """Retire les redites d'une même journée que le dédoublonnage par salle n'a pas vues (salle différente d'une
    source à l'autre, ou inconnue). Renvoie (événements gardés, description des retraits pour le rapport)."""
    par_jour: dict[str, list[dict]] = {}
    for e in events:
        par_jour.setdefault(e["date"], []).append(e)
    retires, journal = set(), []
    inconnu = lambda e: plat(e["lieu"]) == "lieu a confirmer"  # noqa: E731
    for jour, L in par_jour.items():
        vivants = [e for e in L if e.get("discipline") not in REPRODUCTIBLES]
        for i, a in enumerate(vivants):
            if id(a) in retires:
                continue
            for b in vivants[i + 1:]:
                if id(b) in retires:
                    continue
                connues = not inconnu(a) and not inconnu(b)
                meme_salle = connues and lieux_proches(a["lieu"], b["lieu"])
                # (5 déc. 2026) Songkick titre « Artiste @ Salle » : même salle, même jour, même heure qu'une fiche d'une
                # autre source = le même concert, même sous un autre titre (« Voisinages – Le Vent du Nord »,
                # « 29e édition de La Veillée de l'avant-Veille »)
                # Sorstu aussi (« Feel the B.O.O.M. Tour » = TALK au MTELUS, « Danse » = Casse-Noisette), sauf dans un
                # complexe à plusieurs salles où deux spectacles peuvent commencer à la même heure
                agr = ("songkick", "sorstu")
                sk = (a.get("source") in agr) != (b.get("source") in agr)
                meme_lieu = connues and plat(a["lieu"]) == plat(b["lieu"])  # la même salle exactement, pas le complexe
                meme_soir_sk = (sk and meme_lieu and a.get("heure") and a.get("heure") == b.get("heure")
                                and plat(a["lieu"]) not in SALLES_MULTIPLES)
                # la même page en anglais et en français (placedesarts.com/en/… et /evenement/…) : « Handel's Messiah »
                # = « Le Messie de Haendel »
                ua, ub = urlparse(a.get("url") or ""), urlparse(b.get("url") or "")
                langues = (meme_lieu and a.get("heure") and a.get("heure") == b.get("heure") and ua.netloc and ua.netloc == ub.netloc
                           and (ua.path.startswith("/en/") != ub.path.startswith("/en/")))
                if not meme_soir_sk and not langues and not meme_spectacle(a, b, strict=connues and not meme_salle):
                    continue
                if connues and not meme_salle and a.get("heure") and b.get("heure"):
                    ha, hb = (int(x[:2]) * 60 + int(x[3:5]) for x in (a["heure"], b["heure"]))
                    if abs(ha - hb) > 90:
                        continue  # deux salles, deux heures éloignées : deux spectacles (ex. un rodage puis un show)
                if meme_salle and a.get("heure") and b.get("heure") and a["heure"] != b["heure"]:
                    continue  # matinée et soirée dans la même salle : deux représentations
                if a.get("source") == "ville" and b.get("source") == "ville" and a.get("url") != b.get("url"):
                    continue  # deux fiches distinctes de la Ville (ex. le même atelier dans deux bibliothèques)
                # On garde la meilleure fiche : salle connue, heure connue, source la plus fiable
                rang = lambda e: (inconnu(e), not e.get("heure"), PRIORITE.get(e.get("source", ""), 9),  # noqa: E731
                                  urlparse(e.get("url") or "").path.startswith("/en/"))
                garde, enleve = (a, b) if rang(a) <= rang(b) else (b, a)
                for k in ("festival", "heure", "prix", "billets", "resume", "image", "_image_src", "aussi", "affiche", "liens"):
                    if not garde.get(k) and enleve.get(k):
                        garde[k] = enleve[k]
                retires.add(id(enleve))
                journal.append(f"{jour} : « {enleve['titre'][:50]} » ({enleve['lieu']}) = « {garde['titre'][:50]} » ({garde['lieu']})")
                if garde is b:
                    break
    return [e for e in events if id(e) not in retires], journal


_TITRES_EXPO_VAGUES = {"exposition", "expo", "expositions", "exposition permanente", "collection permanente",
                       "exposition temporaire", "vernissage", "oeuvres", "nouvelle exposition"}


def doublons_expos(expos: list[dict]) -> list[dict]:
    """Une même exposition annoncée sous plusieurs titres dans le même lieu (« HYMNES », « Stephanie Comilang : HYMNES »,
    « HYMNES – Stephanie Comilang ») : on garde une seule fiche, la plus complète (titre le plus long), avec la date de
    fin la plus souvent annoncée."""
    gardees: list[list[dict]] = []
    for x in expos:
        tx = _titre_net(re.sub(r"(?i)^\s*exposition\s*[:\-–]\s*", "", x["titre"]))
        groupe = None
        if tx and tx not in _TITRES_EXPO_VAGUES:
            for g in gardees:
                y = g[0]
                if (x.get("discipline") or "expo") == (y.get("discipline") or "expo") and lieux_proches(x["lieu"], y["lieu"]) \
                        and meme_spectacle(dict(x, titre=re.sub(r"(?i)^\s*exposition\s*[:\-–]\s*", "", x["titre"])),
                                           dict(y, titre=re.sub(r"(?i)^\s*exposition\s*[:\-–]\s*", "", y["titre"]))):
                    groupe = g
                    break
        if groupe is None:
            gardees.append([x])
        else:
            groupe.append(x)
    out = []
    for g in gardees:
        if len(g) == 1:
            out.append(g[0])
            continue
        fins = Counter(x["fin"] for x in g)
        fin = sorted(fins.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        meilleure = dict(max(g, key=lambda x: len(x["titre"])))
        meilleure["fin"] = fin
        meilleure["debut"] = min(x["debut"] for x in g)
        for x in g:
            for k in ("festival", "resume", "url", "prix", "billets", "affiche"):
                if not meilleure.get(k) and x.get(k):
                    meilleure[k] = x[k]
        out.append(meilleure)
    return out
