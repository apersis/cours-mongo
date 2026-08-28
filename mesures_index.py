#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
Mesure des plans d'execution (explain) pour les index du livrable 4.

CE SCRIPT NE CREE AUCUN INDEX. Il ne fait que mesurer. Le protocole est :

    1. python .\mesures_index.py     -> etat AVANT (aucun index sur les champs vises)
    2. creation des index A LA MAIN dans mongosh ou Compass : le script affiche
       en fin de run la liste exacte des createIndex encore manquants
    3. python .\mesures_index.py     -> etat APRES, memes requetes, meme protocole

La phase (avant / apres) n'est pas un argument : elle est deduite cas par cas de
la presence reelle de l'index cible dans la collection. Les deux runs
s'accumulent dans FICHIER_MESURES : le run "apres" n'ecrase pas le "avant".

Ce qui est mesure, pour chacune des 5 cibles d'index
----------------------------------------------------
    etape gagnante, index reellement utilise, presence d'un SORT bloquant,
    totalDocsExamined, totalKeysExamined, nReturned, executionTimeMillis

totalDocsExamined et totalKeysExamined sont deterministes : memes donnees, meme
plan, meme valeur. C'est la preuve principale, reproductible devant le jury.
executionTimeMillis est bruite sur un M0 (CPU partage) : on jette RODAGE
execution(s), on en garde N_MESURES et on retient la MEDIANE, en affichant le
detail des runs pour rendre la dispersion visible.

explain execute la requete cote serveur mais ne renvoie pas les documents au
client : le temps mesure exclut le transfert reseau. C'est exactement ce qu'il
faut pour comparer deux plans ; ce n'est pas le temps ressenti par une
application.

Note sur le parcours de la sortie explain
-----------------------------------------
La section executionStats ne se trouve pas toujours a la racine : elle descend
d'un cran pour un aggregate (stages[].$cursor) ou pour une sortie par shard. On
la cherche donc par parcours ITERATIF, avec marquage des objets deja vus et
plafond de profondeur. Une recursion naive sur toutes les valeurs explose
(RecursionError en Python, "Maximum call stack size exceeded" en mongosh) des
que l'arbre contient un renvoi circulaire ou une branche tres profonde.

Prerequis
---------
    pip install pymongo python-dotenv

MONGO_URI est lue depuis .env par populate.charger_uri(). Jamais en dur.

Usage (PowerShell)
------------------
    python .\mesures_index.py
    python .\mesures_index.py --runs 9
    python .\mesures_index.py --cas index1 index4
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

from bson.son import SON

# Le nom de la base, celui des collections et le chargement de l'URI sont
# definis une seule fois, dans le script d'import.
from populate import COLL_TITRES, NOM_BASE, charger_uri, fmt, log, titre

# =============================================================================
# CONSTANTES  --  tout ce qui se regle est ici
# =============================================================================

FICHIER_MESURES = Path("./mesures_index.json")

# --- Protocole de mesure ----------------------------------------------------
N_MESURES = 5           # executions retenues (impair : la mediane tombe juste)
RODAGE = 1              # executions jetees d'abord (cache WiredTiger chaud)
PROFONDEUR_MAX = 60     # garde-fou du parcours de l'arbre explain

# --- Cibles des requetes mesurees -------------------------------------------
ARTISTE_TEST = "2d0hyoQ5ynDBnkvAbJKORj"   # Rage Against The Machine (exemple du README)
ANNEE_TEST = 2015
MOT_TEST = "amour"
LIMITE_TOP = 20

# Cles pouvant porter un sous-plan dans une sortie explain
CLES_ENFANTS = (
    "queryPlan", "inputStage", "inputStages", "child", "children",
    "thenStage", "elseStage", "outerStage", "innerStage", "shards",
)

# Etapes considerees comme "gagnantes" au sens du README (acces aux donnees)
ETAPES_ACCES = ("COLLSCAN", "IXSCAN", "TEXT_MATCH", "TEXT", "IDHACK",
                "DISTINCT_SCAN", "COUNT_SCAN")

# =============================================================================


def cmd_find(filtre, tri=None, limite=None) -> SON:
    """Construit la sous-commande find passee a explain."""
    c = SON([("find", COLL_TITRES), ("filter", filtre)])
    if tri:
        c["sort"] = SON(tri)
    if limite:
        c["limit"] = limite
    return c


def construire_cas() -> list[dict]:
    """Les 5 cibles d'index du README, avec la requete que chacune sert.

    index_cible sert a deduire la phase : soit la liste de cles telle que
    pymongo la renvoie, soit "TEXTE:<champ>" pour un index texte, dont la cle
    reelle est _fts / _ftsx et non le nom du champ.
    """
    return [
        {
            "cle": "index1",
            "libelle": "Index 1 - discographie d'un artiste, tri chronologique",
            "index_cible": [("artiste_principal_id", 1), ("sortie.annee", -1)],
            "index_js": 'db.titres.createIndex({ artiste_principal_id: 1, "sortie.annee": -1 })',
            "commande": cmd_find(
                {"artiste_principal_id": ARTISTE_TEST},
                tri=[("sortie.annee", -1)],
            ),
        },
        {
            "cle": "index2",
            "libelle": "Index 2 - titres les plus populaires d'une annee",
            "index_cible": [("sortie.annee", 1), ("popularite", -1)],
            "index_js": 'db.titres.createIndex({ "sortie.annee": 1, popularite: -1 })',
            "commande": cmd_find(
                {"sortie.annee": ANNEE_TEST},
                tri=[("popularite", -1)],
                limite=LIMITE_TOP,
            ),
        },
        {
            "cle": "index3_simple",
            "libelle": "Index 3 - recherche par nom, $regex non ancre",
            "index_cible": [("nom", 1)],
            "index_js": "db.titres.createIndex({ nom: 1 })",
            "commande": cmd_find({"nom": {"$regex": MOT_TEST, "$options": "i"}}),
        },
        {
            "cle": "index3_texte",
            "libelle": "Index 3 - recherche par nom, $text",
            "index_cible": "TEXTE:nom",
            "index_js": 'db.titres.createIndex({ nom: "text" })',
            "commande": cmd_find({"$text": {"$search": MOT_TEST}}),
            # sans index texte la requete est refusee par le serveur : la
            # colonne "avant" de ce cas est la ligne $regex, pas un chiffre
            "exige_son_index": True,
        },
        {
            "cle": "index4",
            "libelle": "Index 4 - apparitions d'un artiste, featurings inclus",
            "index_cible": [("artistes.id", 1)],
            "index_js": 'db.titres.createIndex({ "artistes.id": 1 })',
            "commande": cmd_find({"artistes.id": ARTISTE_TEST}),
        },
    ]


# --- Lecture d'une sortie explain -------------------------------------------

def stats_de(sortie):
    """Retourne la section executionStats, ou None. Parcours iteratif.

    Cherche le premier objet portant a la fois executionTimeMillis et
    totalDocsExamined : ca couvre un find, un aggregate (stages[].$cursor) et
    une sortie par shard, sans coder chaque forme a la main.
    """
    if isinstance(sortie, dict) and isinstance(sortie.get("executionStats"), dict):
        return sortie["executionStats"]

    pile, vus = [(sortie, 0)], set()
    while pile:
        n, prof = pile.pop()
        if not isinstance(n, dict) or prof > PROFONDEUR_MAX or id(n) in vus:
            continue
        vus.add(id(n))
        if "executionTimeMillis" in n and "totalDocsExamined" in n:
            return n
        for v in n.values():
            if isinstance(v, dict):
                pile.append((v, prof + 1))
            elif isinstance(v, list):
                pile.extend((x, prof + 1) for x in v if isinstance(x, dict))
    return None


def etapes_de(noeud):
    """Liste les stages du plan, racine -> feuille, et l'index utilise.

    Parcours iteratif borne, pour la meme raison que stats_de.
    """
    etapes: list[str] = []
    index_utilise = None
    pile = [(noeud, 0)]
    while pile:
        n, prof = pile.pop()
        if not isinstance(n, dict) or prof > PROFONDEUR_MAX:
            continue
        if isinstance(n.get("stage"), str):
            etapes.append(n["stage"])
        if index_utilise is None and isinstance(n.get("indexName"), str):
            index_utilise = n["indexName"]
        enfants = []
        for cle in CLES_ENFANTS:
            v = n.get(cle)
            if isinstance(v, list):
                enfants.extend(x for x in v if isinstance(x, dict))
            elif isinstance(v, dict):
                enfants.append(v)
        pile.extend((e, prof + 1) for e in reversed(enfants))
    return etapes, index_utilise


def etape_gagnante(etapes: list[str]):
    """L'etape d'acces aux donnees, celle que le README appelle etape gagnante."""
    for e in reversed(etapes):
        if e in ETAPES_ACCES:
            return e
    return etapes[-1] if etapes else None


# --- Etat des index ---------------------------------------------------------

def index_present(infos: dict, cible) -> bool:
    """L'index cible existe-t-il deja sur la collection ?"""
    if isinstance(cible, str) and cible.startswith("TEXTE:"):
        champ = cible.split(":", 1)[1]
        return any(champ in (i.get("weights") or {}) for i in infos.values())
    voulu = [tuple(c) for c in cible]
    return any([tuple(p) for p in i.get("key", [])] == voulu for i in infos.values())


def mediane(valeurs):
    propres = [v for v in valeurs if isinstance(v, (int, float))]
    return statistics.median(propres) if propres else None


def fmt_ms(v) -> str:
    """Le serveur ne rend que des millisecondes ENTIERES.

    Verifie sur MongoDB 8.0 : executionStats n'expose ni microsecondes ni
    nanosecondes, et executionTimeMillisEstimate a la meme resolution. Un 0
    n'est donc pas une mesure nulle mais un "sous la milliseconde", ce qui est
    le resultat attendu d'un acces par index sur quelques dizaines de
    documents. C'est totalDocsExamined qui porte la demonstration.
    """
    if v is None:
        return "n/a"
    return "< 1" if v == 0 else str(v)


def charger_mesures(chemin: Path) -> dict:
    """Relit les mesures deja enregistrees, pour comparer avant / apres."""
    if not chemin.exists():
        return {}
    try:
        return json.loads(chemin.read_text(encoding="utf-8")).get("mesures", {})
    except ValueError:
        return {}


# --- Mesure -----------------------------------------------------------------

def mesurer(db, cas: dict, runs: int) -> dict:
    """Execute l'explain RODAGE + runs fois et retourne la synthese."""
    from pymongo.errors import OperationFailure

    cmd = SON([("explain", cas["commande"]), ("verbosity", "executionStats")])
    temps, docs, cles, retournes = [], [], [], []
    etapes, index_utilise = [], None

    for i in range(RODAGE + runs):
        try:
            sortie = db.command(cmd)
        except OperationFailure as e:
            details = e.details or {}
            return {"erreur": f"{details.get('codeName', e.code)} : "
                              f"{details.get('errmsg', str(e))}"}

        st = stats_de(sortie)
        if st is None:
            racine = (", ".join(sorted(sortie)) if isinstance(sortie, dict)
                      else type(sortie).__name__)
            return {"erreur": f"aucune section executionStats "
                              f"(cles a la racine : {racine})"}

        if i < RODAGE:          # rodage : resultat jete
            continue

        temps.append(st.get("executionTimeMillis"))
        docs.append(st.get("totalDocsExamined"))
        cles.append(st.get("totalKeysExamined"))
        retournes.append(st.get("nReturned"))
        etapes, index_utilise = etapes_de(
            sortie.get("queryPlanner", {}).get("winningPlan", sortie)
        )

    return {
        "etapes": etapes,
        "etape_gagnante": etape_gagnante(etapes),
        "index_utilise": index_utilise,
        "sort_bloquant": "SORT" in etapes,
        "totalDocsExamined": mediane(docs),
        "totalKeysExamined": mediane(cles),
        "nReturned": mediane(retournes),
        "executionTimeMillis": mediane(temps),
        "runs_ms": temps,
        "docs_stables": len(set(docs)) == 1,
    }


def afficher(cas: dict, m: dict) -> None:
    log(f"  {cas['libelle']}")
    log(f"    phase                 : {m['phase'].upper()}")
    if "erreur" in m:
        log(f"    NON MESURABLE         : {m['erreur']}")
        return
    log(f"    plan                  : {' <- '.join(m['etapes']) or '(vide)'}")
    log(f"    etape gagnante        : {m['etape_gagnante']}")
    log(f"    index utilise         : {m['index_utilise'] or 'aucun'}")
    log(f"    SORT bloquant         : {'OUI' if m['sort_bloquant'] else 'non'}")
    log(f"    totalDocsExamined     : {fmt(m['totalDocsExamined'] or 0)}")
    log(f"    totalKeysExamined     : {fmt(m['totalKeysExamined'] or 0)}")
    log(f"    nReturned             : {fmt(m['nReturned'] or 0)}")
    log(f"    executionTimeMillis   : {fmt_ms(m['executionTimeMillis'])} ms "
        f"(mediane de {len(m['runs_ms'])} runs : "
        f"{', '.join(str(t) for t in m['runs_ms'])})")
    if m["executionTimeMillis"] == 0:
        log("        0 = sous la milliseconde : le serveur ne mesure pas plus fin.")
        log("        Reporter '< 1 ms' et s'appuyer sur totalDocsExamined.")
    if not m["docs_stables"]:
        log("    [!] totalDocsExamined varie d'un run a l'autre : plan instable")
    if not m["nReturned"]:
        log("    [!] 0 document retourne : la cible de test ne correspond a rien,")
        log("        ajuste ARTISTE_TEST / ANNEE_TEST / MOT_TEST en tete de script")


def fusionner(chemin: Path, mesures: dict) -> None:
    """Ajoute les mesures du run au fichier, sans ecraser l'autre phase."""
    contenu = {}
    if chemin.exists():
        try:
            contenu = json.loads(chemin.read_text(encoding="utf-8"))
        except ValueError:
            log(f"[!] {chemin} illisible, il est remplace")
            contenu = {}
    contenu.setdefault("mesures", {})
    for cle, m in mesures.items():
        contenu["mesures"].setdefault(cle, {})[m["phase"]] = m
    contenu["derniere_execution"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    contenu["protocole"] = {
        "runs_retenus": N_MESURES,
        "rodage": RODAGE,
        "artiste_test": ARTISTE_TEST,
        "annee_test": ANNEE_TEST,
        "mot_test": MOT_TEST,
    }
    chemin.write_text(json.dumps(contenu, indent=2, ensure_ascii=False), encoding="utf-8")


def main() -> int:
    p = argparse.ArgumentParser(
        description="Mesure explain des index du livrable 4 (ne cree aucun index)")
    p.add_argument("--runs", type=int, default=N_MESURES,
                   help=f"executions retenues par cas (defaut {N_MESURES})")
    p.add_argument("--cas", nargs="*", default=None,
                   help="ne mesurer que ces cas (index1 index2 index3_simple "
                        "index3_texte index4)")
    p.add_argument("--out", type=Path, default=FICHIER_MESURES,
                   help=f"fichier de mesures (defaut {FICHIER_MESURES})")
    args = p.parse_args()

    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    cas_mesures = construire_cas()
    connus = [c["cle"] for c in cas_mesures]
    if args.cas:
        inconnus = [c for c in args.cas if c not in connus]
        if inconnus:
            log(f"[X] cas inconnu(s) : {inconnus}")
            log(f"    cas disponibles : {connus}")
            return 1
        cas_mesures = [c for c in cas_mesures if c["cle"] in args.cas]

    # relu avant d'ecrire, pour comparer ce run a la phase deja enregistree
    anciennes = charger_mesures(args.out)

    client = MongoClient(charger_uri(), serverSelectionTimeoutMS=20000)
    db = client[NOM_BASE]

    titre("Connexion")
    try:
        client.admin.command("ping")
    except PyMongoError as e:
        log(f"[X] connexion impossible : {e}")
        log("    Verifie l'URI, le mot de passe, et l'acces reseau (IP Access List).")
        return 1

    n_titres = db[COLL_TITRES].estimated_document_count()
    log(f"    base '{NOM_BASE}', collection '{COLL_TITRES}' : "
        f"{fmt(n_titres)} documents")
    if not n_titres:
        log("[X] collection vide : lance d'abord populate.py")
        return 1

    infos = db[COLL_TITRES].index_information()
    titre(f"Index en place sur '{COLL_TITRES}'")
    for nom, i in sorted(infos.items()):
        cle = f"texte sur {list(i['weights'])}" if i.get("weights") else i.get("key")
        log(f"    {nom:<42} {cle}")

    titre(f"Mesures  ({RODAGE} rodage + {args.runs} runs par cas)")
    mesures = {}
    for cas in cas_mesures:
        present = index_present(infos, cas["index_cible"])
        if cas.get("exige_son_index") and not present:
            m = {"erreur": "index texte absent, le serveur refuse la requete : "
                           "la colonne AVANT de ce cas est la ligne $regex"}
        else:
            m = mesurer(db, cas, args.runs)
        m["phase"] = "apres" if present else "avant"
        m["requete"] = json.loads(json.dumps(cas["commande"], default=str))
        mesures[cas["cle"]] = m
        log()
        afficher(cas, m)

    titre("Recapitulatif  (a reporter dans le README, section 5)")
    entete = (f"    {'cas':<16}{'phase':<8}{'etape':<12}{'SORT':<6}"
              f"{'docsExam':>12}{'keysExam':>12}{'ms':>8}")
    log(entete)
    log("    " + "-" * (len(entete) - 4))
    for cle, m in mesures.items():
        if "erreur" in m:
            log(f"    {cle:<16}{m['phase']:<8}non mesurable")
            continue
        log(f"    {cle:<16}{m['phase']:<8}{str(m['etape_gagnante']):<12}"
            f"{('OUI' if m['sort_bloquant'] else 'non'):<6}"
            f"{fmt(m['totalDocsExamined'] or 0):>12}"
            f"{fmt(m['totalKeysExamined'] or 0):>12}"
            f"{fmt_ms(m['executionTimeMillis']):>8}")

    # --- Gain avant -> apres, en combinant ce run et le fichier de mesures ---
    lignes = []
    for cas in cas_mesures:
        combine = dict(anciennes.get(cas["cle"], {}))
        combine[mesures[cas["cle"]]["phase"]] = mesures[cas["cle"]]
        av, ap = combine.get("avant"), combine.get("apres")
        if not av or not ap or "erreur" in av or "erreur" in ap:
            continue
        lignes.append((cas["cle"], av, ap))

    if lignes:
        titre("Gain avant -> apres")
        for cle, av, ap in lignes:
            d_av, d_ap = av["totalDocsExamined"] or 0, ap["totalDocsExamined"] or 0
            ratio = f"x {fmt(d_av / d_ap)}" if d_ap else "n/a"
            log(f"    {cle}")
            log(f"        docsExamined : {fmt(d_av)} -> {fmt(d_ap)}   ({ratio})")
            log(f"        keysExamined : {fmt(av['totalKeysExamined'] or 0)} -> "
                f"{fmt(ap['totalKeysExamined'] or 0)}")
            log(f"        temps        : {fmt_ms(av['executionTimeMillis'])} ms -> "
                f"{fmt_ms(ap['executionTimeMillis'])} ms")
            log(f"        SORT         : {'OUI' if av['sort_bloquant'] else 'non'} -> "
                f"{'OUI' if ap['sort_bloquant'] else 'non'}")
            log(f"        etape        : {av['etape_gagnante']} -> {ap['etape_gagnante']}"
                f"  ({ap['index_utilise'] or 'aucun index'})")
    else:
        titre("Gain avant -> apres : les deux phases ne sont pas encore reunies")
        log("    Relance ce script apres avoir cree les index pour obtenir la comparaison.")

    stats = db.command("collStats", COLL_TITRES)
    titre("Taille des index (section 5, cout de l'index texte)")
    for nom, octets in sorted(stats.get("indexSizes", {}).items(),
                              key=lambda kv: -kv[1]):
        log(f"    {nom:<42} {octets / 1048576:8.1f} Mo")
    log(f"    {'TOTAL':<42} {stats.get('totalIndexSize', 0) / 1048576:8.1f} Mo")

    manquants = [c for c in cas_mesures
                 if not index_present(infos, c["index_cible"])]
    if manquants:
        titre("Index a creer A LA MAIN, puis relancer ce script")
        for c in manquants:
            log(f"    {c['index_js']};")
    else:
        titre("Tous les index cibles sont en place : ce run est la colonne APRES")

    fusionner(args.out, mesures)
    log()
    log(f"    mesures ecrites dans {args.out} (les deux phases s'y accumulent)")

    client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
