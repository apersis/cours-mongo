#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
Population d'un cluster MongoDB Atlas (tier gratuit M0) a partir du jeu Spotify
"Spotify Dataset 1921-2020, 600k+ Tracks" (Kaggle / yamaerenay).

Strategie de decoupage
----------------------
1. On identifie les artistes PRINCIPAUX (premier element de la liste d'artistes)
   ayant au moins une sortie a partir de ANNEE_PIVOT.
2. On importe TOUS les titres dont l'artiste principal fait partie de cet
   ensemble, y compris les titres anterieurs a ANNEE_PIVOT.
   -> les discographies restent completes, donc les agregations par artiste
      sont exactes.
3. Les artistes secondaires (featurings) restent presents dans le tableau
   `artistes` du titre. Leur presence dans la collection artistes depend de
   RATTRAPER_FEATURINGS (voir constantes).

Garde-fou de stockage
---------------------
Le M0 plafonne a 512 Mo sur disque, index compris, et BLOQUE les ecritures
une fois le quota atteint. Le script :
  - mesure le stockage reel apres un lot-sonde et extrapole le total,
  - verifie le stockage toutes les VERIF_TOUS_LES_N_LOTS insertions,
  - en cas de depassement du budget : arrete, vide les collections creees
    (remise a zero), et sort en code 2.

Le script NE CREE PAS d'index : le barreme exige un explain avant/apres pour
chaque index, donc leur creation appartient a l'etape de mesure, pas a l'import.
RESERVE_INDEX_MO garde la place necessaire.

Prerequis
---------
    pip install pandas pymongo python-dotenv

Fichier .env a cote du script (NE JAMAIS VERSIONNER, verifier .gitignore) :
    MONGO_URI=mongodb+srv://user:motdepasse@cluster.xxxxx.mongodb.net/?retryWrites=true&w=majority

Usage (PowerShell)
------------------
    python .\populate_atlas.py                 # import reel
    python .\populate_atlas.py --dry-run       # comptages seuls, aucune ecriture
    python .\populate_atlas.py --forcer        # ecrase des collections existantes
r"""

from __future__ import annotations

import argparse
import ast
import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# =============================================================================
# CONSTANTES  --  tout ce qui se regle est ici
# =============================================================================

# --- Perimetre metier -------------------------------------------------------
ANNEE_PIVOT = 1900           # artiste retenu s'il a une sortie >= cette annee
PIVOTS_DE_REPLI = [2000, 2010]   # essayes dans l'ordre si le budget est depasse
REPLI_AUTOMATIQUE = True      # False = echec sec au premier depassement
MIN_SORTIES_APRES_PIVOT = 1   # exiger N sorties >= ANNEE_PIVOT (2 ou 3 pour resserrer)
MIN_FOLLOWERS_ARTISTE = 0     # seuil d'abonnes de l'artiste principal (0 = desactive)
GENRES_RETENUS: list[str] = []  # ex. ["french hip hop", "rap"] ; vide = tous
ARTISTE_PRINCIPAL_SEULEMENT = True   # True = le titre appartient a artist_ids[0]
RATTRAPER_FEATURINGS = True   # importer aussi les artistes en featuring (1 passe)

# --- Validite des dates -----------------------------------------------------
ANNEE_MIN_VALIDE = 1900
ANNEE_MAX_VALIDE = 2026
EXCLURE_DATES_INVALIDES = True   # False = garde le titre avec sortie.annee = None

# --- Budget de stockage (Mo) ------------------------------------------------
QUOTA_ATLAS_MO = 512          # limite dure du M0, pour information
BUDGET_TOTAL_MO = 400         # plafond qu'on s'impose (marge de securite)
RESERVE_INDEX_MO = 60         # place gardee pour les index crees APRES l'import
# => budget effectif pour les donnees : BUDGET_TOTAL_MO - RESERVE_INDEX_MO

# --- Import ----------------------------------------------------------------
TAILLE_LOT = 2000             # documents par insert_many
SONDE_DOCS = 5000             # taille du lot-sonde servant a extrapoler
VERIF_TOUS_LES_N_LOTS = 5     # frequence du controle de stockage
ROLLBACK_SI_DEPASSEMENT = True   # vider les collections en cas de depassement
MODELE_AUDIO_IMBRIQUE = False  # False = un champ par feature ; True = audio: {...}

# --- Chemins et noms -------------------------------------------------------
DOSSIER_DONNEES = Path("./data")
FICHIER_TITRES = DOSSIER_DONNEES / "tracks.csv"
FICHIER_ARTISTES = DOSSIER_DONNEES / "artists.csv"
FICHIER_RAPPORT = Path("./rapport_import.json")

NOM_BASE = "musique"
COLL_TITRES = "titres"
COLL_ARTISTES = "artistes"

# --- Colonnes attendues dans les CSV ---------------------------------------
# A AJUSTER si les en-tetes reels diffe rent : le script echoue vite et affiche
# la liste des colonnes trouvees.
COLS_TITRES = {
    "id": "id",
    "nom": "name",
    "popularite": "popularity",
    "duree_ms": "duration_ms",
    "explicit": "explicit",
    "noms_artistes": "artists",
    "ids_artistes": "id_artists",
    "date_sortie": "release_date",
}
COLS_AUDIO = {
    "danceability": "danceability",
    "energy": "energy",
    "key": "key",
    "loudness": "loudness",
    "mode": "mode",
    "speechiness": "speechiness",
    "acousticness": "acousticness",
    "instrumentalness": "instrumentalness",
    "liveness": "liveness",
    "valence": "valence",
    "tempo": "tempo",
    "time_signature": "time_signature",
}
COLS_ARTISTES = {
    "id": "id",
    "nom": "name",
    "genres": "genres",
    "followers": "followers",
    "popularite": "popularity",
}

# =============================================================================

BUDGET_DONNEES_MO = BUDGET_TOTAL_MO - RESERVE_INDEX_MO


class QuotaDepasse(RuntimeError):
    """Le budget de stockage a ete franchi pendant l'import."""


# --- Utilitaires d'affichage -----------------------------------------------

def log(msg: str = "") -> None:
    print(msg, flush=True)


def titre(msg: str) -> None:
    log()
    log(msg)
    log("-" * len(msg))


def fmt(n: float) -> str:
    return f"{n:,.0f}".replace(",", " ")


# --- Connexion --------------------------------------------------------------

def charger_uri() -> str:
    """Recupere MONGO_URI depuis .env ou l'environnement. Jamais en dur."""
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        log("[!] python-dotenv absent, lecture de l'environnement seul.")

    uri = os.environ.get("MONGO_URI", "").strip()
    if not uri:
        log("[X] MONGO_URI absente.")
        log("    Cree un fichier .env a cote du script :")
        log('    MONGO_URI=mongodb+srv://user:motdepasse@cluster.xxxxx.mongodb.net/')
        log("    Et verifie que .env figure bien dans .gitignore.")
        sys.exit(1)
    if not uri.startswith(("mongodb://", "mongodb+srv://")):
        log("[X] MONGO_URI ne ressemble pas a une chaine de connexion valide.")
        sys.exit(1)
    return uri


def stockage_mo(db) -> tuple[float, float, float]:
    """Retourne (donnees_mo, index_mo, total_mo) tels que vus sur disque."""
    s = db.command("dbStats")
    donnees = s.get("storageSize", 0) / 1048576
    index = s.get("indexSize", 0) / 1048576
    return donnees, index, donnees + index


# --- Parsing ----------------------------------------------------------------

def liste_depuis_chaine(v) -> list[str]:
    """'[\"a\", \"b\"]' -> ['a', 'b'] ; tolere les valeurs malformees."""
    if isinstance(v, list):
        return v
    if not isinstance(v, str) or not v.strip():
        return []
    try:
        r = ast.literal_eval(v)
        return [str(x) for x in r] if isinstance(r, (list, tuple)) else [str(r)]
    except (ValueError, SyntaxError):
        return []


def annee_precision_date(brut) -> tuple[int | None, str | None, datetime | None]:
    """
    release_date melange les granularites : '1998', '1998-05', '1998-05-12'.
    Retourne (annee, precision, datetime normalise).
    """
    s = str(brut).strip() if brut is not None else ""
    if len(s) < 4 or not s[:4].isdigit():
        return None, None, None

    annee = int(s[:4])
    if not (ANNEE_MIN_VALIDE <= annee <= ANNEE_MAX_VALIDE):
        return None, None, None

    mois, jour, precision = 1, 1, "annee"
    parties = s.split("-")
    try:
        if len(parties) >= 2 and parties[1].isdigit():
            m = int(parties[1])
            if 1 <= m <= 12:
                mois, precision = m, "mois"
        if len(parties) >= 3 and parties[2].isdigit() and precision == "mois":
            j = int(parties[2])
            if 1 <= j <= 31:
                jour, precision = j, "jour"
        dt = datetime(annee, mois, jour, tzinfo=timezone.utc)
    except ValueError:
        dt = datetime(annee, 1, 1, tzinfo=timezone.utc)
        precision = "annee"
    return annee, precision, dt


def valider_colonnes(df, mapping: dict, nom_fichier: str) -> None:
    manquantes = [c for c in mapping.values() if c not in df.columns]
    if manquantes:
        log(f"[X] Colonnes absentes de {nom_fichier} : {manquantes}")
        log(f"    Colonnes reellement presentes : {list(df.columns)}")
        log("    Ajuste les dictionnaires COLS_* en haut du script.")
        sys.exit(1)


# --- Selection du perimetre -------------------------------------------------

def selectionner(pd, pivot: int = ANNEE_PIVOT):
    """Lit les CSV, applique le perimetre, retourne (df_titres, df_artistes, stats)."""
    stats: dict = {}

    titre("Lecture des titres")
    if not FICHIER_TITRES.exists():
        log(f"[X] Fichier introuvable : {FICHIER_TITRES.resolve()}")
        sys.exit(1)

    df = pd.read_csv(FICHIER_TITRES, low_memory=False)
    valider_colonnes(df, {**COLS_TITRES, **COLS_AUDIO}, FICHIER_TITRES.name)
    stats["titres_bruts"] = len(df)
    log(f"    {fmt(len(df))} lignes lues")

    avant = len(df)
    df = df.drop_duplicates(subset=[COLS_TITRES["id"]], keep="first")
    stats["doublons_id_titre"] = avant - len(df)
    log(f"    {fmt(stats['doublons_id_titre'])} doublons d'identifiant ecartes")

    # Tableaux d'artistes
    df["_ids_art"] = df[COLS_TITRES["ids_artistes"]].map(liste_depuis_chaine)
    df["_noms_art"] = df[COLS_TITRES["noms_artistes"]].map(liste_depuis_chaine)

    avant = len(df)
    df = df[df["_ids_art"].str.len() > 0]
    stats["titres_sans_artiste"] = avant - len(df)

    # Anomalie a documenter : tableaux paralleles de longueurs differentes
    desalignes = int((df["_ids_art"].str.len() != df["_noms_art"].str.len()).sum())
    stats["tableaux_desalignes"] = desalignes
    log(f"    {fmt(desalignes)} titres ou noms et ids d'artistes ne s'alignent pas")

    # Dates
    parsed = df[COLS_TITRES["date_sortie"]].map(annee_precision_date)
    df["_annee"] = [p[0] for p in parsed]
    df["_precision"] = [p[1] for p in parsed]
    df["_date"] = [p[2] for p in parsed]

    invalides = int(df["_annee"].isna().sum())
    stats["dates_invalides"] = invalides
    log(f"    {fmt(invalides)} dates de sortie vides ou hors plage")
    if EXCLURE_DATES_INVALIDES:
        df = df[df["_annee"].notna()]

    # Artiste porteur du titre
    df["_art_principal"] = df["_ids_art"].str[0]
    cle = "_art_principal" if ARTISTE_PRINCIPAL_SEULEMENT else "_ids_art"

    titre(f"Selection des artistes actifs a partir de {pivot}")
    recents = df[df["_annee"] >= pivot]
    if ARTISTE_PRINCIPAL_SEULEMENT:
        compte = recents["_art_principal"].value_counts()
    else:
        compte = recents.explode("_ids_art")["_ids_art"].value_counts()

    actifs = set(compte[compte >= MIN_SORTIES_APRES_PIVOT].index)
    stats["artistes_actifs"] = len(actifs)
    log(f"    {fmt(len(actifs))} artistes avec >= {MIN_SORTIES_APRES_PIVOT} "
        f"sortie(s) depuis {pivot}")

    titre("Lecture des artistes")
    if not FICHIER_ARTISTES.exists():
        log(f"[X] Fichier introuvable : {FICHIER_ARTISTES.resolve()}")
        sys.exit(1)

    dfa = pd.read_csv(FICHIER_ARTISTES, low_memory=False)
    valider_colonnes(dfa, COLS_ARTISTES, FICHIER_ARTISTES.name)
    dfa = dfa.drop_duplicates(subset=[COLS_ARTISTES["id"]], keep="first")
    dfa["_genres"] = dfa[COLS_ARTISTES["genres"]].map(liste_depuis_chaine)
    log(f"    {fmt(len(dfa))} artistes lus")

    # Filtres au niveau artiste
    if MIN_FOLLOWERS_ARTISTE > 0:
        eligibles = set(
            dfa.loc[dfa[COLS_ARTISTES["followers"]].fillna(0) >= MIN_FOLLOWERS_ARTISTE,
                    COLS_ARTISTES["id"]]
        )
        avant = len(actifs)
        actifs &= eligibles
        log(f"    filtre followers >= {fmt(MIN_FOLLOWERS_ARTISTE)} : "
            f"{fmt(avant)} -> {fmt(len(actifs))} artistes")

    if GENRES_RETENUS:
        vises = {g.lower() for g in GENRES_RETENUS}
        eligibles = set(
            dfa.loc[dfa["_genres"].map(lambda gs: any(g.lower() in vises for g in gs)),
                    COLS_ARTISTES["id"]]
        )
        avant = len(actifs)
        actifs &= eligibles
        log(f"    filtre genres {GENRES_RETENUS} : {fmt(avant)} -> {fmt(len(actifs))}")

    titre("Titres retenus (discographies completes)")
    if ARTISTE_PRINCIPAL_SEULEMENT:
        masque = df["_art_principal"].isin(actifs)
    else:
        masque = df["_ids_art"].map(lambda a: not actifs.isdisjoint(a))
    df = df[masque]
    stats["titres_retenus"] = len(df)
    part = len(df) / max(stats["titres_bruts"], 1)
    log(f"    {fmt(len(df))} titres, soit {part:.1%} du jeu initial")
    log(f"    dont {fmt(int((df['_annee'] < pivot).sum()))} anterieurs "
        f"a {pivot}")

    # UNE seule passe de rattrapage, sans reexpansion des discographies
    references = set().union(*df["_ids_art"]) if len(df) else set()
    a_charger = set(actifs)
    if RATTRAPER_FEATURINGS:
        a_charger |= references
    stats["artistes_partiels"] = len(a_charger - actifs)
    log(f"    {fmt(stats['artistes_partiels'])} artistes en featuring charges "
        f"avec un catalogue partiel")

    dfa = dfa[dfa[COLS_ARTISTES["id"]].isin(a_charger)].copy()
    dfa["_complet"] = dfa[COLS_ARTISTES["id"]].isin(actifs)
    stats["artistes_retenus"] = len(dfa)

    orphelins = len(references - set(dfa[COLS_ARTISTES["id"]]))
    stats["artistes_orphelins"] = orphelins
    log(f"    {fmt(len(dfa))} artistes a charger, {fmt(orphelins)} references "
        f"restant sans document")

    return df, dfa, stats


# --- Construction des documents --------------------------------------------

def doc_titre(r) -> dict:
    ids, noms = r["_ids_art"], r["_noms_art"]
    artistes = [
        {"id": aid, "nom": noms[i] if i < len(noms) else None}
        for i, aid in enumerate(ids)
    ]

    audio = {}
    for cle, col in COLS_AUDIO.items():
        v = r[col]
        if v is None or (isinstance(v, float) and math.isnan(v)):
            continue
        audio[cle] = int(v) if cle in ("key", "mode", "time_signature") else float(v)

    d = {
        "_id": r[COLS_TITRES["id"]],           # identifiant Spotify comme cle
        "nom": r[COLS_TITRES["nom"]],
        "artiste_principal_id": ids[0],
        "artistes": artistes,
        "nb_artistes": len(ids),
        "sortie": {
            "date": r["_date"],
            "annee": int(r["_annee"]) if r["_annee"] is not None else None,
            "precision": r["_precision"],
        },
        "duree_ms": int(r[COLS_TITRES["duree_ms"]])
        if not (isinstance(r[COLS_TITRES["duree_ms"]], float)
                and math.isnan(r[COLS_TITRES["duree_ms"]])) else None,
        "explicit": bool(r[COLS_TITRES["explicit"]]),
        "popularite": int(r[COLS_TITRES["popularite"]])
        if not (isinstance(r[COLS_TITRES["popularite"]], float)
                and math.isnan(r[COLS_TITRES["popularite"]])) else None,
    }
    if MODELE_AUDIO_IMBRIQUE:
        d["audio"] = audio
    else:
        d.update(audio)
    return d


def doc_artiste(r) -> dict:
    f = r[COLS_ARTISTES["followers"]]
    p = r[COLS_ARTISTES["popularite"]]
    return {
        "_id": r[COLS_ARTISTES["id"]],
        "nom": r[COLS_ARTISTES["nom"]],
        "genres": r["_genres"],
        "nb_genres": len(r["_genres"]),
        "followers": int(f) if not (isinstance(f, float) and math.isnan(f)) else None,
        "popularite": int(p) if not (isinstance(p, float) and math.isnan(p)) else None,
        # Limite connue, documentee dans les donnees elles-memes :
        "jamais_artiste_principal": bool(r["_complet"]),
    }


# --- Insertion avec garde-fou ----------------------------------------------

def inserer(db, nom_coll: str, docs: list[dict], base_mo: float,
            total_prevu: int) -> int:
    """Insere par lots en surveillant le stockage. Leve QuotaDepasse si besoin."""
    from pymongo.errors import BulkWriteError

    coll = db[nom_coll]
    insere, dupes, sonde_faite = 0, 0, False

    for debut in range(0, len(docs), TAILLE_LOT):
        lot = docs[debut:debut + TAILLE_LOT]
        try:
            coll.insert_many(lot, ordered=False)
            insere += len(lot)
        except BulkWriteError as e:
            ecrits = e.details.get("nInserted", 0)
            insere += ecrits
            erreurs = e.details.get("writeErrors", [])
            dupes += sum(1 for w in erreurs if w.get("code") == 11000)
            autres = [w for w in erreurs if w.get("code") != 11000]
            if autres:
                log(f"    [!] {len(autres)} erreur(s) non liee(s) aux doublons, "
                    f"ex. : {autres[0].get('errmsg', '')[:120]}")

        n_lot = debut // TAILLE_LOT + 1

        # Sonde : extrapolation apres les premiers milliers de documents
        if not sonde_faite and insere >= SONDE_DOCS:
            sonde_faite = True
            _, _, courant = stockage_mo(db)
            par_doc = (courant - base_mo) / max(insere, 1)
            projection = base_mo + par_doc * total_prevu
            log(f"    sonde sur {fmt(insere)} docs : "
                f"{par_doc * 1024:.2f} Ko/doc, projection {projection:.0f} Mo "
                f"(budget donnees {BUDGET_DONNEES_MO} Mo)")
            if projection > BUDGET_DONNEES_MO:
                raise QuotaDepasse(
                    f"projection {projection:.0f} Mo > budget "
                    f"{BUDGET_DONNEES_MO} Mo. Resserre le perimetre "
                    f"(ANNEE_PIVOT, MIN_SORTIES_APRES_PIVOT, "
                    f"MIN_FOLLOWERS_ARTISTE, GENRES_RETENUS)."
                )

        # Controle periodique
        if n_lot % VERIF_TOUS_LES_N_LOTS == 0:
            _, _, courant = stockage_mo(db)
            if courant > BUDGET_DONNEES_MO:
                raise QuotaDepasse(
                    f"{courant:.0f} Mo occupes apres {fmt(insere)} documents, "
                    f"budget donnees {BUDGET_DONNEES_MO} Mo depasse."
                )
            log(f"    {fmt(insere)}/{fmt(len(docs))} documents, "
                f"{courant:.0f} Mo occupes")

    if dupes:
        log(f"    {fmt(dupes)} doublons refuses par la cle _id "
            f"(deduplication gratuite)")
    return insere


def remise_a_zero(db, collections: list[str]) -> None:
    log()
    log("[!] REMISE A ZERO : suppression des collections creees par ce script")
    for c in collections:
        try:
            db[c].drop()
            log(f"    {c} supprimee")
        except Exception as e:  # noqa: BLE001
            log(f"    [X] echec sur {c} : {e}")
    _, _, apres = stockage_mo(db)
    log(f"    stockage apres nettoyage : {apres:.0f} Mo")


# --- Programme principal ----------------------------------------------------

def tenter(db, pd, pivot: int, args) -> tuple[dict, int, int]:
    """Selectionne, construit et insere pour un pivot donne. Leve QuotaDepasse."""
    df, dfa, stats = selectionner(pd, pivot)

    titre("Construction des documents")
    docs_art = [doc_artiste(r) for r in dfa.to_dict("records")]
    docs_tit = [doc_titre(r) for r in df.to_dict("records")]
    log(f"    {fmt(len(docs_art))} artistes, {fmt(len(docs_tit))} titres")

    _, _, base_mo = stockage_mo(db)

    titre("Insertion des artistes")
    n_art = inserer(db, COLL_ARTISTES, docs_art, base_mo, len(docs_art))

    _, _, apres_art = stockage_mo(db)
    titre("Insertion des titres")
    n_tit = inserer(db, COLL_TITRES, docs_tit, apres_art, len(docs_tit))

    stats["annee_pivot_retenue"] = pivot
    stats["base_mo_avant_import"] = round(base_mo, 1)
    return stats, n_art, n_tit


def main() -> int:
    ap = argparse.ArgumentParser(description="Population Atlas M0 - jeu Spotify")
    ap.add_argument("--dry-run", action="store_true",
                    help="comptages et selection seuls, aucune ecriture")
    ap.add_argument("--forcer", action="store_true",
                    help="vider les collections existantes avant l'import")
    ap.add_argument("--pivot", type=int, default=None,
                    help=f"surcharge ANNEE_PIVOT (defaut {ANNEE_PIVOT})")
    args = ap.parse_args()

    try:
        import pandas as pd
    except ImportError:
        log("[X] pandas manquant : pip install pandas pymongo python-dotenv")
        return 1

    pivot_initial = args.pivot or ANNEE_PIVOT
    tentatives = [pivot_initial]
    if REPLI_AUTOMATIQUE:
        tentatives += [p for p in PIVOTS_DE_REPLI if p > pivot_initial]

    log("=" * 70)
    log("  Population MongoDB Atlas - jeu Spotify")
    log(f"  perimetre : artiste principal actif >= {pivot_initial}, "
        f"discographie complete")
    log(f"  budget    : {BUDGET_TOTAL_MO} Mo dont {RESERVE_INDEX_MO} Mo reserves "
        f"aux index (quota M0 : {QUOTA_ATLAS_MO} Mo)")
    if len(tentatives) > 1:
        log(f"  repli     : {tentatives[1:]} si le budget est depasse")
    log("=" * 70)

    if args.dry_run:
        _, _, stats = selectionner(pd, pivot_initial)
        titre("Mode dry-run : aucune ecriture")
        log(json.dumps(stats, indent=2, ensure_ascii=False))
        return 0

    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    client = MongoClient(charger_uri(), serverSelectionTimeoutMS=20000)
    db = client[NOM_BASE]

    titre("Connexion")
    try:
        client.admin.command("ping")
    except PyMongoError as e:
        log(f"[X] connexion impossible : {e}")
        log("    Verifie l'URI, le mot de passe, et l'acces reseau (IP Access List).")
        return 1

    donnees, index, total = stockage_mo(db)
    log(f"    base '{NOM_BASE}' : {donnees:.0f} Mo de donnees, "
        f"{index:.0f} Mo d'index, {total:.0f} Mo au total")

    peuplees = [c for c in (COLL_ARTISTES, COLL_TITRES)
                if c in db.list_collection_names()
                and db[c].estimated_document_count()]
    if peuplees and not args.forcer:
        log(f"[X] collections deja peuplees : {peuplees}")
        log("    Relance avec --forcer pour les vider, ou change NOM_BASE.")
        return 1
    if peuplees:
        for c in peuplees:
            db[c].drop()
            log(f"    {c} videe (--forcer)")

    collections = [COLL_ARTISTES, COLL_TITRES]
    resultat = None

    for i, pivot in enumerate(tentatives):
        if i:
            titre(f"REPLI : nouvelle tentative avec ANNEE_PIVOT = {pivot}")
        try:
            resultat = tenter(db, pd, pivot, args)
            break
        except QuotaDepasse as e:
            log()
            log(f"[X] BUDGET DEPASSE (pivot {pivot}) : {e}")
            if ROLLBACK_SI_DEPASSEMENT:
                remise_a_zero(db, collections)
            else:
                log("    ROLLBACK_SI_DEPASSEMENT = False : donnees partielles "
                    "conservees, arret.")
                return 2
            if i == len(tentatives) - 1:
                log()
                log("    Tous les pivots ont echoue. Pistes, par ordre "
                    "de preference :")
                log("      - MIN_SORTIES_APRES_PIVOT = 2 ou 3")
                log("      - MIN_FOLLOWERS_ARTISTE = 10000")
                log("      - GENRES_RETENUS = [...]")
                log("      - baisser BUDGET_TOTAL_MO n'aide pas, c'est "
                    "le perimetre qu'il faut reduire")
                return 2
        except KeyboardInterrupt:
            log()
            log("[!] interruption clavier")
            if ROLLBACK_SI_DEPASSEMENT:
                remise_a_zero(db, collections)
            return 130
        except PyMongoError as e:
            log()
            log(f"[X] erreur MongoDB : {e}")
            if ROLLBACK_SI_DEPASSEMENT:
                remise_a_zero(db, collections)
            return 1

    stats, n_art, n_tit = resultat

    titre("Bilan")
    donnees, index, total = stockage_mo(db)
    base_mo = stats.get("base_mo_avant_import", 0)
    stats.update({
        "artistes_inseres": n_art,
        "titres_inseres": n_tit,
        "stockage_donnees_mo": round(donnees, 1),
        "stockage_index_mo": round(index, 1),
        "stockage_total_mo": round(total, 1),
        "budget_total_mo": BUDGET_TOTAL_MO,
        "reserve_index_mo": RESERVE_INDEX_MO,
        "quota_atlas_mo": QUOTA_ATLAS_MO,
        "annee_pivot_demandee": pivot_initial,
        "min_sorties_apres_pivot": MIN_SORTIES_APRES_PIVOT,
        "artiste_principal_seulement": ARTISTE_PRINCIPAL_SEULEMENT,
        "rattraper_featurings": RATTRAPER_FEATURINGS,
        "modele_audio_imbrique": MODELE_AUDIO_IMBRIQUE,
        "genere_le": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })
    if n_tit:
        stats["ko_par_document"] = round((donnees - base_mo) * 1024
                                         / max(n_art + n_tit, 1), 2)

    log(f"    pivot retenu : {stats['annee_pivot_retenue']}")
    log(f"    {fmt(n_art)} artistes, {fmt(n_tit)} titres")
    log(f"    stockage : {donnees:.0f} Mo de donnees + {index:.0f} Mo d'index "
        f"= {total:.0f} Mo")
    log(f"    marge restante avant le quota M0 : {QUOTA_ATLAS_MO - total:.0f} Mo")
    log(f"    dont {RESERVE_INDEX_MO} Mo reserves pour les index a venir")

    FICHIER_RAPPORT.write_text(
        json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    log(f"    rapport ecrit dans {FICHIER_RAPPORT}")
    log()
    log("    Aucun index cree : mesure d'abord tes requetes avec explain,")
    log("    puis cree les index et remesure. C'est le livrable 4.")

    client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())