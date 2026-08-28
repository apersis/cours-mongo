#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
Scripts d'administration : sauvegarde et restauration (livrable 6).

Utilisable de deux facons, avec exactement le meme code :
  - en ligne de commande    : python .\admin.py sauvegarder
  - depuis le front Flask   : boutons de l'onglet Administration

Ou va la restauration, et pourquoi
----------------------------------
La restauration N'ECRIT PAS sur le cluster du rendu. Elle va sur une instance
DISTINCTE (URI_RESTAURATION, par defaut le MongoDB local), dans la base
BASE_CONTROLE, puis compare les comptages et le nombre d'index avec la base
d'origine.

Ce n'est pas un contournement, c'est le scenario reel d'une reprise apres
sinistre : on ne restaure pas une sauvegarde par-dessus la base qu'on cherche a
sauver. Deux mesures ont impose ce choix :

  - Une restauration AVEC reconstruction des index dans une base de controle sur
    le meme cluster a porte celui-ci de 230 Mo a 513 Mo alors que 23 % des titres
    seulement etaient ecrits : quota M0 depasse, ecritures bloquees. mongorestore
    cree les index avant d'inserer, et une construction incrementale fragmente
    bien plus que l'index compact issu d'un chargement en masse.
  - Un second essai avec --noIndexRestore a echoue au meme endroit : dbStats
    n'annonce que 230 Mo, mais Atlas facture environ 280 Mo de plus, et l'espace
    des bases supprimees n'est pas rendu au volume (compact est interdit sur un
    tier partage). La place reellement disponible est donc tres inferieure a ce
    que le driver laisse voir.

Jamais d'identifiant affiche
---------------------------
L'URI de production contient le mot de passe. Toute sortie des outils externes
traverse masquer() avant d'etre journalisee ou renvoyee au front, et la commande
n'est jamais affichee telle quelle. C'est indispensable : la soutenance est un
enregistrement d'ecran continu.

Prerequis
---------
    MongoDB Database Tools (mongodump, mongorestore) sur le PATH
    une instance MongoDB accessible pour la restauration (locale par defaut)
    pip install pymongo python-dotenv

MONGO_URI est lue dans le .env situe A COTE de ce fichier, par chemin explicite :
le script doit tourner quel que soit le repertoire courant, y compris lance par
Flask depuis webapp/. MONGO_URI_RESTAURATION peut surcharger la cible.

Usage (PowerShell)
------------------
    python .\admin.py etat
    python .\admin.py outils
    python .\admin.py sauvegarder
    python .\admin.py lister
    python .\admin.py restaurer
    python .\admin.py restaurer --sauvegarde musique_20260828-112624
    python .\admin.py nettoyer
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

# Le nom de la base, celui des collections, le quota et les utilitaires
# d'affichage sont definis une seule fois, dans le script d'import.
from populate import (COLL_ARTISTES, COLL_TITRES, NOM_BASE, QUOTA_ATLAS_MO,
                      fmt, log, stockage_mo, titre)

# =============================================================================
# CONSTANTES  --  tout ce qui se regle est ici
# =============================================================================

DOSSIER_PROJET = Path(__file__).resolve().parent
DOSSIER_SAUVEGARDES = DOSSIER_PROJET / "backups"   # jamais versionne, voir .gitignore
FICHIER_ENV = DOSSIER_PROJET / ".env"
FICHIER_MANIFESTE = "sauvegarde.json"   # ecrit dans chaque dump

load_dotenv(FICHIER_ENV)   # chemin explicite : ne depend pas du repertoire courant

BASE_CONTROLE = f"{NOM_BASE}_restore"   # cible de la restauration, jamais NOM_BASE
COLLECTIONS = (COLL_ARTISTES, COLL_TITRES)

# Instance qui recoit la restauration. Une URI locale ne porte aucun secret,
# elle peut donc figurer en clair ; une cible distante se met dans le .env.
URI_RESTAURATION = os.environ.get(
    "MONGO_URI_RESTAURATION", "mongodb://localhost:27017")

COMPRESSER = True            # --gzip : environ 3x plus petit sur ce jeu
RESTAURER_LES_INDEX = True   # la cible n'a pas la contrainte de quota du M0
DELAI_SAUVEGARDE_S = 900     # 15 min
DELAI_RESTAURATION_S = 5400  # 90 min : la reconstruction des index prend du temps

# bases systeme : inaccessibles en dbStats sur un tier partage, et hors quota
BASES_SYSTEME = ("admin", "local", "config")

# --- Restauration EN PRODUCTION (destructive) -------------------------------
# Collections qu'on autorise a etre ecrasees sur le cluster du rendu.
# titres en est volontairement absente : 130 Mo a reecrire sur un cluster dont
# on ne sait pas mesurer la place reellement libre, c'est ainsi qu'on a bloque
# les ecritures deux fois. Ajouter COLL_TITRES ici est possible, en connaissance
# de cause.
COLLECTIONS_RESTAURABLES_EN_PRODUCTION = (COLL_ARTISTES,)

# Phrase que l'appelant doit fournir mot pour mot. Une case a cocher se clique
# par reflexe ; une phrase se tape.
PHRASE_CONFIRMATION = "ECRASER LA PRODUCTION"

# Dump de securite pris juste avant le --drop, hors de la liste des sauvegardes
# (prefixe par _ pour que lister_sauvegardes l'ignore).
DOSSIER_SECURITE = DOSSIER_SAUVEGARDES / "_avant_restauration"

# =============================================================================


class AdminError(RuntimeError):
    """Echec d'une operation d'administration.

    On leve une exception plutot que sys.exit : la meme fonction sert au front
    Flask, ou un sys.exit tuerait le serveur.
    """


# --- Utilitaires ------------------------------------------------------------

def charger_uri() -> str:
    """Recupere MONGO_URI. Jamais en dur dans le code."""
    uri = os.environ.get("MONGO_URI", "").strip()
    if not uri:
        raise AdminError(
            f"MONGO_URI absente. Cree {FICHIER_ENV.name} a cote de admin.py "
            "et verifie qu'il figure dans .gitignore."
        )
    if not uri.startswith(("mongodb://", "mongodb+srv://")):
        raise AdminError("MONGO_URI ne ressemble pas a une chaine de connexion valide.")
    return uri


def masquer(texte: str, uri: str = "") -> str:
    """Retire tout identifiant d'un texte avant journalisation ou affichage."""
    if not texte:
        return ""
    if uri:
        texte = texte.replace(uri, "<MONGO_URI>")
    # ceinture et bretelles : toute chaine de connexion portant un @
    return re.sub(r"(mongodb(?:\+srv)?://)[^@\s]*@", r"\1<credentials>@", texte)


def outil(nom: str) -> str:
    """Chemin de l'executable, ou echec explicite avec la marche a suivre."""
    chemin = shutil.which(nom)
    if not chemin:
        raise AdminError(
            f"{nom} introuvable sur le PATH. Installe les MongoDB Database Tools : "
            "https://www.mongodb.com/try/download/database-tools"
        )
    return chemin


def octets_lisibles(n: int) -> str:
    return f"{n / 1048576:.1f} Mo" if n >= 1048576 else f"{n / 1024:.0f} Ko"


def taille_dossier(dossier: Path) -> int:
    return sum(p.stat().st_size for p in dossier.rglob("*") if p.is_file())


def lancer(cmd: list[str], uri: str, delai: int) -> tuple[list[str], float]:
    """Execute un outil externe et retourne (lignes masquees, duree en s)."""
    debut = time.monotonic()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=delai)
    except subprocess.TimeoutExpired:
        raise AdminError(f"{Path(cmd[0]).stem} n'a pas fini en {delai} s.")
    duree = time.monotonic() - debut

    brut = (r.stderr or "") + (r.stdout or "")
    lignes = [masquer(l, uri) for l in brut.strip().splitlines() if l.strip()]

    if r.returncode != 0:
        fin = " | ".join(lignes[-3:]) or "aucune sortie"
        raise AdminError(f"{Path(cmd[0]).stem} a echoue (code {r.returncode}) : {fin}")
    return lignes, duree


def _client(uri: str):
    from pymongo import MongoClient
    return MongoClient(uri, serverSelectionTimeoutMS=20000)


# Clients reutilises par progression() uniquement. Le sondage tourne toutes les
# 1,5 s pendant une operation longue : ouvrir une connexion a chaque appel serait
# du gaspillage. Les autres operations gardent _client() et son close() explicite.
_CLIENTS: dict = {}


def _client_cache(uri: str):
    if uri not in _CLIENTS:
        _CLIENTS[uri] = _client(uri)
    return _CLIENTS[uri]


def _hote_lisible(uri: str) -> str:
    """Hote de la cible, sans identifiant, pour affichage."""
    sans_schema = re.sub(r"^mongodb(\+srv)?://", "", uri)
    return sans_schema.split("@")[-1].split("/")[0] or "inconnu"


# --- Lecture du contenu reel d'un dump --------------------------------------

def _comptes_depuis_journal(lignes: list[str], marqueur: str) -> dict:
    """Comptages annonces par mongodump / mongorestore, collection par collection.

    mongodump  : done dumping `musique.titres` (586672 documents)
    mongorestore : finished restoring `musique_restore.titres` (586672 documents, 0 failures)

    C'est la seule reference honnete pour juger une restauration. Comparer a la
    base de PRODUCTION est trompeur : elle a pu changer depuis la sauvegarde, et
    le verdict devient faux alors que le dump est intact.
    """
    comptes = {}
    for ligne in lignes:
        if marqueur not in ligne or "documents" not in ligne:
            continue
        try:
            espace = ligne.split("`")[1]              # musique.titres
            nombre = ligne.rsplit("(", 1)[1].split(" ")[0]
            comptes[espace.split(".", 1)[1]] = int(nombre.replace(",", ""))
        except (IndexError, ValueError):
            continue
    return comptes


def _echecs_depuis_journal(lignes: list[str]) -> int:
    """Nombre de documents que mongorestore n'a pas su ecrire.

    La ligne de bilan porte DEUX nombres :
        668448 document(s) restored successfully. 0 document(s) failed to restore.
    Prendre le premier chiffre de la ligne donne le total restaure, pas les
    echecs. On lit donc celui qui precede immediatement le marqueur.
    """
    marqueur = "document(s) failed to restore"
    total = 0
    for ligne in lignes:
        if marqueur not in ligne:
            continue
        mots = ligne.split(marqueur)[0].split()
        if not mots:
            continue
        candidat = mots[-1].replace(",", "")
        if candidat.isdigit():
            total += int(candidat)
    return total


def _index_du_dump(dossier: Path) -> dict:
    """Noms d'index enregistres dans les fichiers .metadata.json(.gz) du dump."""
    resultat = {}
    base = dossier / NOM_BASE
    for c in COLLECTIONS:
        for nom_fichier in (f"{c}.metadata.json.gz", f"{c}.metadata.json"):
            f = base / nom_fichier
            if not f.exists():
                continue
            brut = f.read_bytes()
            if nom_fichier.endswith(".gz"):
                brut = gzip.decompress(brut)
            meta = json.loads(brut.decode("utf-8"))
            resultat[c] = sorted(i["name"] for i in meta.get("indexes", []))
            break
    return resultat


def _manifeste(dossier: Path):
    """Manifeste ecrit a la sauvegarde, ou None pour un dump anterieur."""
    f = dossier / FICHIER_MANIFESTE
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return None


# --- Operations -------------------------------------------------------------

def verifier_outils() -> dict:
    """Presence et version de mongodump / mongorestore."""
    resultat = {}
    for nom in ("mongodump", "mongorestore"):
        chemin = outil(nom)
        r = subprocess.run([chemin, "--version"], capture_output=True, text=True,
                           timeout=60)
        premiere = (r.stdout or r.stderr or "").strip().splitlines()
        resultat[nom] = {
            "chemin": chemin,
            "version": premiere[0] if premiere else "inconnue",
        }
    return resultat


def etat_cible() -> dict:
    """Joignabilite de l'instance de restauration et etat de la copie."""
    infos = {
        "uri_hote": _hote_lisible(URI_RESTAURATION),
        "base_de_controle": BASE_CONTROLE,
        "joignable": False,
        "version": None,
        "copie_presente": False,
        "copie_mo": 0.0,
        "collections": {},
    }
    try:
        cli = _client(URI_RESTAURATION)
    except Exception:
        return infos
    try:
        infos["version"] = cli.admin.command("buildInfo")["version"]
        infos["joignable"] = True
        if BASE_CONTROLE in cli.list_database_names():
            db = cli[BASE_CONTROLE]
            _, _, total = stockage_mo(db)
            infos["copie_presente"] = True
            infos["copie_mo"] = round(total, 1)
            infos["collections"] = {
                c: db[c].estimated_document_count() for c in COLLECTIONS}
    except Exception as e:
        infos["erreur"] = masquer(str(e))
    finally:
        cli.close()
    return infos


# --- Progression d'une operation en cours -----------------------------------

OPERATIONS_SUIVIES = ("sauvegarde", "restauration", "production")


def progression(operation: str, sauvegarde: str | None = None) -> dict:
    """Avancement d'une operation longue, sans aucun etat cote serveur.

    On ne suit pas de tache : on lit des grandeurs qui bougent d'elles-memes.
      - sauvegarde  : le dossier que sauvegarder() a cree AVANT de lancer
                      mongodump grossit a mesure que le dump s'ecrit ;
      - restauration: les collections de la copie se remplissent ;
      - production  : la collection ecrasee se remplit.

    C'est ce qui evite un dictionnaire de jobs et des threads a defendre a
    l'oral. En contrepartie, la valeur est une observation, pas un pourcentage
    garanti : le sondage n'a aucun moyen de savoir qu'une operation a echoue.
    """
    if operation not in OPERATIONS_SUIVIES:
        raise AdminError(
            f"operation inconnue : {operation!r}. "
            f"Attendu : {', '.join(OPERATIONS_SUIVIES)}."
        )

    if operation == "sauvegarde":
        return _progression_sauvegarde()
    if operation == "restauration":
        return _progression_restauration(sauvegarde)
    return _progression_production(sauvegarde)


def _reference_attendue(nom: str | None = None) -> dict:
    """Comptages du manifeste de la sauvegarde visee, ou de la plus recente.

    Le nom vient du front, qui sait laquelle il restaure : sans lui, restaurer
    une vieille sauvegarde afficherait un denominateur faux.
    """
    if nom and not ("/" in nom or "\\" in nom):
        manifeste = _manifeste(DOSSIER_SAUVEGARDES / nom)
        if manifeste:
            return manifeste.get("collections") or {}

    dispo = lister_sauvegardes()
    if not dispo:
        return {}
    return (_manifeste(DOSSIER_SAUVEGARDES / dispo[0]["nom"]) or {}).get(
        "collections") or {}


def _progression_sauvegarde() -> dict:
    """Taille du dump en cours d'ecriture, comparee au dump complet precedent."""
    dispo = lister_sauvegardes()
    if not dispo:
        return {"nom": None, "octets": 0, "taille": "0 Ko",
                "reference_octets": None, "part": None}

    courant = dispo[0]
    octets = taille_dossier(DOSSIER_SAUVEGARDES / courant["nom"])
    # le dump precedent sert d'echelle : meme base, meme compression
    reference = dispo[1]["octets"] if len(dispo) > 1 else None
    part = round(min(100.0, octets / reference * 100), 1) if reference else None

    return {
        "nom": courant["nom"],
        "octets": octets,
        "taille": octets_lisibles(octets),
        "reference_octets": reference,
        "part": part,
    }


def _progression_restauration(sauvegarde: str | None = None) -> dict:
    """Remplissage de la copie sur l'instance cible."""
    attendu_par_coll = _reference_attendue(sauvegarde)
    attendu = sum(attendu_par_coll.values()) or None

    documents, total = {}, 0
    try:
        db = _client_cache(URI_RESTAURATION)[BASE_CONTROLE]
        for c in COLLECTIONS:
            n = db[c].estimated_document_count()
            documents[c] = n
            total += n
    except Exception as e:                 # cible injoignable pendant le sondage
        return {"documents": {}, "total": 0, "attendu": attendu, "part": None,
                "indisponible": masquer(str(e))}

    part = round(min(100.0, total / attendu * 100), 1) if attendu else None
    return {"documents": documents, "total": total, "attendu": attendu,
            "part": part}


def _progression_production(sauvegarde: str | None = None) -> dict:
    """Remplissage de la collection ecrasee sur le cluster du rendu."""
    attendu_par_coll = _reference_attendue(sauvegarde)
    collection = COLLECTIONS_RESTAURABLES_EN_PRODUCTION[0]
    attendu = attendu_par_coll.get(collection)

    try:
        db = _client_cache(charger_uri())[NOM_BASE]
        n = db[collection].estimated_document_count()
    except Exception as e:
        return {"collection": collection, "documents": 0, "attendu": attendu,
                "part": None, "indisponible": masquer(str(e))}

    part = round(min(100.0, n / attendu * 100), 1) if attendu else None
    return {"collection": collection, "documents": n, "attendu": attendu,
            "part": part}


def etat() -> dict:
    """Comptages et stockage de la base, plus l'etat de la cible de restauration.

    La marge de quota est calculee sur TOUT le cluster : le quota M0 de 512 Mo
    porte sur le cluster entier, pas sur une base.

    Attention, mesure faite sur ce projet : Atlas facture sensiblement plus que
    la somme des dbStats, et l'espace des bases supprimees n'est pas rendu. Cette
    marge est donc un plafond optimiste, pas une garantie.
    """
    uri = charger_uri()
    cli = _client(uri)
    try:
        cli.admin.command("ping")

        bases = {}
        for nom in cli.list_database_names():
            if nom in BASES_SYSTEME:
                continue
            donnees, index, total = stockage_mo(cli[nom])
            bases[nom] = {
                "donnees_mo": round(donnees, 1),
                "index_mo": round(index, 1),
                "total_mo": round(total, 1),
            }

        vide = {"donnees_mo": 0.0, "index_mo": 0.0, "total_mo": 0.0}
        principale = bases.get(NOM_BASE, vide)
        cluster = round(sum(b["total_mo"] for b in bases.values()), 1)
        db = cli[NOM_BASE]
        comptages = {c: db[c].estimated_document_count() for c in COLLECTIONS}
        index_par_collection = {
            c: len(db[c].index_information()) for c in COLLECTIONS}

        return {
            "base": NOM_BASE,
            "collections": comptages,
            "index": index_par_collection,
            "donnees_mo": principale["donnees_mo"],
            "index_mo": principale["index_mo"],
            "total_mo": principale["total_mo"],
            "bases": bases,
            "cluster_total_mo": cluster,
            "quota_mo": QUOTA_ATLAS_MO,
            "marge_mo": round(QUOTA_ATLAS_MO - cluster, 1),
            "cible": etat_cible(),
        }
    finally:
        cli.close()


def sauvegarder() -> dict:
    """mongodump de la base vers backups/<base>_<horodatage>/."""
    uri = charger_uri()
    mongodump = outil("mongodump")

    horodatage = datetime.now().strftime("%Y%m%d-%H%M%S")
    nom = f"{NOM_BASE}_{horodatage}"
    destination = DOSSIER_SAUVEGARDES / nom
    destination.mkdir(parents=True, exist_ok=True)

    cmd = [mongodump, f"--uri={uri}", f"--db={NOM_BASE}", f"--out={destination}"]
    if COMPRESSER:
        cmd.append("--gzip")

    lignes, duree = lancer(cmd, uri, DELAI_SAUVEGARDE_S)

    # Le manifeste fige CE QUE LE DUMP CONTIENT, d'apres mongodump lui-meme.
    # Sans lui, une restauration ne peut etre jugee que contre la production,
    # qui bouge : le verdict devient faux des la premiere ecriture.
    contenu = _comptes_depuis_journal(lignes, "done dumping")
    manifeste = {
        "base": NOM_BASE,
        "cree_le": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "compresse": COMPRESSER,
        "collections": contenu,
        "index": _index_du_dump(destination),
    }
    (destination / FICHIER_MANIFESTE).write_text(
        json.dumps(manifeste, indent=2, ensure_ascii=False), encoding="utf-8")

    octets = taille_dossier(destination)
    if not octets:
        raise AdminError("le dump est vide, verifie le nom de la base et les droits.")

    return {
        "nom": nom,
        "dossier": str(destination),
        "octets": octets,
        "taille": octets_lisibles(octets),
        "duree_s": round(duree, 1),
        "compresse": COMPRESSER,
        "contenu": contenu,
        "cree_le": manifeste["cree_le"],
        "journal": lignes,
    }


def lister_sauvegardes() -> list[dict]:
    """Sauvegardes presentes, de la plus recente a la plus ancienne."""
    if not DOSSIER_SAUVEGARDES.exists():
        return []
    trouvees = []
    for d in DOSSIER_SAUVEGARDES.iterdir():
        if not d.is_dir() or d.name.startswith("_"):
            continue
        octets = taille_dossier(d)
        trouvees.append({
            "nom": d.name,
            "octets": octets,
            "taille": octets_lisibles(octets),
            "modifie_le": datetime.fromtimestamp(
                d.stat().st_mtime, timezone.utc).isoformat(timespec="seconds"),
            "complete": (d / NOM_BASE).is_dir(),
            "contenu": (_manifeste(d) or {}).get("collections"),
        })
    return sorted(trouvees, key=lambda s: s["nom"], reverse=True)


def _dossier_sauvegarde(nom: str | None) -> Path:
    """Resout la sauvegarde a restaurer, la plus recente par defaut."""
    if nom is None:
        dispo = lister_sauvegardes()
        if not dispo:
            raise AdminError(
                "aucune sauvegarde dans backups/. Lance d'abord une sauvegarde.")
        nom = dispo[0]["nom"]

    # le nom vient possiblement d'une requete HTTP : on interdit tout chemin
    if "/" in nom or "\\" in nom or nom in ("", ".", ".."):
        raise AdminError("nom de sauvegarde invalide.")

    dossier = DOSSIER_SAUVEGARDES / nom
    if not dossier.is_dir():
        raise AdminError(f"sauvegarde introuvable : {nom}")
    if not (dossier / NOM_BASE).is_dir():
        raise AdminError(f"la sauvegarde {nom} ne contient pas la base {NOM_BASE}.")
    return dossier


def _garde_fou_cible(uri_production: str) -> None:
    """Interdit d'ecrire la restauration sur le cluster du rendu."""
    if URI_RESTAURATION.strip() == uri_production.strip():
        raise AdminError(
            "URI_RESTAURATION pointe sur le cluster de production : "
            "restauration refusee."
        )
    cible = etat_cible()
    if not cible["joignable"]:
        raise AdminError(
            f"instance de restauration injoignable sur {cible['uri_hote']}. "
            "Demarre MongoDB en local, ou renseigne MONGO_URI_RESTAURATION."
        )


def restaurer(nom: str | None = None) -> dict:
    """Restaure la sauvegarde sur l'instance cible, puis compare avec l'origine.

    N'ecrit jamais sur le cluster du rendu : la cible est URI_RESTAURATION et la
    base est imposee par --nsTo, elle ne vient pas de l'appelant.
    """
    uri = charger_uri()
    mongorestore = outil("mongorestore")
    dossier = _dossier_sauvegarde(nom)
    _garde_fou_cible(uri)

    cmd = [mongorestore, f"--uri={URI_RESTAURATION}", "--drop",
           f"--nsFrom={NOM_BASE}.*", f"--nsTo={BASE_CONTROLE}.*", str(dossier)]
    if COMPRESSER:
        cmd.append("--gzip")
    if not RESTAURER_LES_INDEX:
        cmd.append("--noIndexRestore")

    lignes, duree = lancer(cmd, uri, DELAI_RESTAURATION_S)

    # --- verification : la reference est le DUMP, pas la production ---------
    # restaure_par_outil = ce que mongorestore dit avoir ecrit
    # attendu            = ce que mongodump disait avoir lu (manifeste)
    restaure_par_outil = _comptes_depuis_journal(lignes, "finished restoring")
    echecs = _echecs_depuis_journal(lignes)
    manifeste = _manifeste(dossier)
    attendu = (manifeste or {}).get("collections") or {}
    index_dump = (manifeste or {}).get("index") or _index_du_dump(dossier)

    src_cli = _client(uri)
    cible_cli = _client(URI_RESTAURATION)
    try:
        src, copie = src_cli[NOM_BASE], cible_cli[BASE_CONTROLE]
        comparaison, derive = {}, {}
        for c in COLLECTIONS:
            n_copie = copie[c].count_documents({})
            n_prod = src[c].count_documents({})
            n_dump = attendu.get(c)
            n_outil = restaure_par_outil.get(c)
            idx_copie = sorted(copie[c].index_information())
            idx_dump = sorted(index_dump.get(c, []))

            comparaison[c] = {
                "dump": n_dump,
                "restaure": n_outil,
                "copie": n_copie,
                "ecart": None if n_dump is None else n_copie - n_dump,
                "identique": None if n_dump is None else n_copie == n_dump,
                "ecrit_sans_perte": None if n_outil is None else n_copie == n_outil,
                "index_dump": idx_dump,
                "index_copie": idx_copie,
                "index_identique": (sorted(idx_dump) == idx_copie) if idx_dump else None,
            }
            # information, PAS un critere d'echec : la production a le droit
            # d'avoir change depuis la sauvegarde
            reference = n_dump if n_dump is not None else n_outil
            derive[c] = {
                "production": n_prod,
                "sauvegarde": reference,
                "ecart": None if reference is None else n_prod - reference,
            }
        _, _, copie_mo = stockage_mo(copie)
    finally:
        src_cli.close()
        cible_cli.close()

    sans_perte = [v["ecrit_sans_perte"] for v in comparaison.values()
                  if v["ecrit_sans_perte"] is not None]
    ecriture_ok = echecs == 0 and bool(sans_perte) and all(sans_perte)

    verifiables = [v["identique"] for v in comparaison.values()
                   if v["identique"] is not None]
    fidelite = all(verifiables) if verifiables else None

    index_verifiables = [v["index_identique"] for v in comparaison.values()
                         if v["index_identique"] is not None]
    index_ok = all(index_verifiables) if index_verifiables else None

    derive_detectee = any(d["ecart"] not in (None, 0) for d in derive.values())

    return {
        "sauvegarde": dossier.name,
        "reference": "manifeste du dump" if attendu else "sortie de mongorestore",
        "echecs_mongorestore": echecs,
        "ecriture_sans_perte": ecriture_ok,
        "fidelite_au_dump": fidelite,
        "index_conformes": index_ok,
        "derive_production": derive,
        "derive_detectee": derive_detectee,
        "conforme": ecriture_ok and fidelite is not False
                    and (index_ok is not False or not RESTAURER_LES_INDEX),
        "cible_hote": _hote_lisible(URI_RESTAURATION),
        "base_de_controle": BASE_CONTROLE,
        "duree_s": round(duree, 1),
        "comparaison": comparaison,
        "index_restaures": RESTAURER_LES_INDEX,
        "copie_mo": round(copie_mo, 1),
        "journal": lignes,
    }


def _sauvegarde_de_securite(collection: str, uri: str) -> dict:
    """Dump de la collection telle qu'elle est AVANT d'etre ecrasee.

    Si la restauration tourne mal, c'est le seul moyen de revenir a l'etat
    precedent. Le cout est negligeable au regard de ce qu'on s'autorise a
    detruire juste apres.
    """
    mongodump = outil("mongodump")
    horodatage = datetime.now().strftime("%Y%m%d-%H%M%S")
    destination = DOSSIER_SECURITE / f"{collection}_{horodatage}"
    destination.mkdir(parents=True, exist_ok=True)

    cmd = [mongodump, f"--uri={uri}", f"--db={NOM_BASE}",
           f"--collection={collection}", f"--out={destination}"]
    if COMPRESSER:
        cmd.append("--gzip")
    lignes, duree = lancer(cmd, uri, DELAI_SAUVEGARDE_S)

    octets = taille_dossier(destination)
    return {
        "dossier": str(destination),
        "octets": octets,
        "taille": octets_lisibles(octets),
        "duree_s": round(duree, 1),
        "documents": _comptes_depuis_journal(lignes, "done dumping").get(collection),
    }


def restaurer_en_production(collection: str, nom: str | None = None,
                            confirmation: str = "") -> dict:
    """Ecrase UNE collection du cluster du rendu avec le contenu d'une sauvegarde.

    Operation destructive et assumee : c'est la seule facon de repondre par une
    demonstration a la question "votre sauvegarde restaure-t-elle vraiment en
    production ?". Trois garde-fous, dans cet ordre :

      1. la collection doit figurer dans COLLECTIONS_RESTAURABLES_EN_PRODUCTION ;
      2. l'appelant doit fournir PHRASE_CONFIRMATION mot pour mot ;
      3. un dump de securite de l'etat courant est pris avant le --drop.

    Le perimetre est impose par --nsInclude : une seule collection, jamais la
    base entiere. Une restauration complete ne tient pas dans le M0.
    """
    if collection not in COLLECTIONS_RESTAURABLES_EN_PRODUCTION:
        autorisees = ", ".join(COLLECTIONS_RESTAURABLES_EN_PRODUCTION)
        raise AdminError(
            f"collection '{collection}' non autorisee en production. "
            f"Autorisees : {autorisees}. Modifier "
            "COLLECTIONS_RESTAURABLES_EN_PRODUCTION en tete de admin.py."
        )
    if confirmation.strip() != PHRASE_CONFIRMATION:
        raise AdminError(
            f"confirmation absente ou incorrecte. Taper exactement : "
            f"{PHRASE_CONFIRMATION}"
        )

    uri = charger_uri()
    mongorestore = outil("mongorestore")
    dossier = _dossier_sauvegarde(nom)

    manifeste = _manifeste(dossier)
    attendu = (manifeste or {}).get("collections", {}).get(collection)
    fichier = dossier / NOM_BASE / f"{collection}.bson.gz"
    if not fichier.exists() and not (dossier / NOM_BASE / f"{collection}.bson").exists():
        raise AdminError(
            f"la sauvegarde {dossier.name} ne contient pas la collection {collection}.")

    cli = _client(uri)
    try:
        avant_docs = cli[NOM_BASE][collection].count_documents({})
    finally:
        cli.close()

    securite = _sauvegarde_de_securite(collection, uri)

    cmd = [mongorestore, f"--uri={uri}", "--drop",
           f"--nsInclude={NOM_BASE}.{collection}", str(dossier)]
    if COMPRESSER:
        cmd.append("--gzip")
    lignes, duree = lancer(cmd, uri, DELAI_RESTAURATION_S)

    echecs = _echecs_depuis_journal(lignes)
    restaure = _comptes_depuis_journal(lignes, "finished restoring").get(collection)

    cli = _client(uri)
    try:
        apres_docs = cli[NOM_BASE][collection].count_documents({})
        index_apres = sorted(cli[NOM_BASE][collection].index_information())
    finally:
        cli.close()

    return {
        "collection": collection,
        "sauvegarde": dossier.name,
        "base": NOM_BASE,
        "documents_avant": avant_docs,
        "documents_apres": apres_docs,
        "documents_dans_le_dump": attendu,
        "documents_restaures": restaure,
        "echecs_mongorestore": echecs,
        "index_apres": index_apres,
        "conforme": echecs == 0 and restaure is not None
                    and apres_docs == restaure
                    and (attendu is None or apres_docs == attendu),
        "fidelite_verifiable": attendu is not None,
        "sauvegarde_de_securite": securite,
        "duree_s": round(duree, 1),
        "journal": lignes,
    }


def supprimer_controle() -> dict:
    """Supprime la base de controle sur l'instance cible."""
    cible = etat_cible()
    if not cible["joignable"]:
        raise AdminError(
            f"instance de restauration injoignable sur {cible['uri_hote']}.")

    cli = _client(URI_RESTAURATION)
    try:
        presente = BASE_CONTROLE in cli.list_database_names()
        if presente:
            cli.drop_database(BASE_CONTROLE)
    finally:
        cli.close()

    return {
        "base_supprimee": BASE_CONTROLE if presente else None,
        "etait_presente": presente,
        "cible_hote": cible["uri_hote"],
    }


# --- Ligne de commande ------------------------------------------------------

def _afficher_etat(e: dict) -> None:
    log(f"    base '{e['base']}' sur le cluster du rendu")
    for c, n in e["collections"].items():
        log(f"      {c:<12} {fmt(n)} documents, {e['index'][c]} index")
    log(f"    stockage : {e['donnees_mo']:.1f} Mo de donnees "
        f"+ {e['index_mo']:.1f} Mo d'index = {e['total_mo']:.1f} Mo")
    detail = ", ".join(f"{n} {b['total_mo']:.1f} Mo" for n, b in e["bases"].items())
    log(f"    cluster  : {e['cluster_total_mo']:.1f} Mo ({detail})")
    log(f"    quota M0 : {e['quota_mo']} Mo, marge annoncee {e['marge_mo']:.1f} Mo")
    log("               Atlas facture plus que la somme des dbStats :")
    log("               cette marge est un plafond optimiste, pas une garantie.")

    c = e["cible"]
    log()
    log(f"    cible de restauration : {c['uri_hote']}")
    if not c["joignable"]:
        log("      INJOIGNABLE. Demarre MongoDB en local, ou renseigne")
        log("      MONGO_URI_RESTAURATION dans le .env.")
        return
    log(f"      MongoDB {c['version']}")
    if c["copie_presente"]:
        detail_copie = ", ".join(
            f"{k} {fmt(v)}" for k, v in c["collections"].items())
        log(f"      copie '{c['base_de_controle']}' : "
            f"{c['copie_mo']:.1f} Mo ({detail_copie})")
    else:
        log(f"      aucune copie '{c['base_de_controle']}'")


def main() -> int:
    p = argparse.ArgumentParser(
        description="Administration de la base : sauvegarde et restauration")
    sous = p.add_subparsers(dest="commande", required=True)

    sous.add_parser("etat", help="comptages, stockage, quota et cible")
    sous.add_parser("outils", help="verifier mongodump et mongorestore")
    sous.add_parser("sauvegarder", help="mongodump vers backups/")
    sous.add_parser("lister", help="lister les sauvegardes existantes")
    r = sous.add_parser(
        "restaurer",
        help=f"mongorestore vers {BASE_CONTROLE} sur l'instance de restauration")
    r.add_argument("--sauvegarde", default=None,
                   help="nom du dossier de sauvegarde (defaut : la plus recente)")
    rp = sous.add_parser(
        "restaurer-production",
        help="DESTRUCTIF : ecrase une collection du cluster du rendu")
    rp.add_argument("--collection", required=True,
                    help="collection a ecraser (autorisees : "
                         + ", ".join(COLLECTIONS_RESTAURABLES_EN_PRODUCTION) + ")")
    rp.add_argument("--sauvegarde", default=None,
                    help="nom du dossier de sauvegarde (defaut : la plus recente)")
    rp.add_argument("--confirmer", default="",
                    help=f'taper exactement "{PHRASE_CONFIRMATION}"')

    sous.add_parser("nettoyer", help="supprimer la base de controle sur la cible")

    args = p.parse_args()

    try:
        if args.commande == "outils":
            titre("Outils externes")
            for nom, info in verifier_outils().items():
                log(f"    {nom:<14} {info['version']}")
                log(f"    {'':<14} {info['chemin']}")

        elif args.commande == "etat":
            titre("Etat")
            _afficher_etat(etat())

        elif args.commande == "sauvegarder":
            titre("Sauvegarde (mongodump)")
            s = sauvegarder()
            for l in s["journal"][-6:]:
                log(f"    {l}")
            log()
            log(f"    dossier : {s['dossier']}")
            log(f"    taille  : {s['taille']}"
                f"{' (gzip)' if s['compresse'] else ''} en {s['duree_s']} s")

        elif args.commande == "lister":
            titre("Sauvegardes disponibles")
            dispo = lister_sauvegardes()
            if not dispo:
                log("    aucune. Lance : python .\\admin.py sauvegarder")
            for s in dispo:
                marque = "" if s["complete"] else "  [!] incomplete"
                log(f"    {s['nom']:<32} {s['taille']:>10}   "
                    f"{s['modifie_le']}{marque}")

        elif args.commande == "restaurer":
            titre(f"Restauration vers '{BASE_CONTROLE}' sur "
                  f"{_hote_lisible(URI_RESTAURATION)}")
            log("    le cluster du rendu n'est pas touche")
            res = restaurer(args.sauvegarde)
            for l in res["journal"][-4:]:
                log(f"    {l}")
            log()
            log(f"    sauvegarde restauree : {res['sauvegarde']} en "
                f"{res['duree_s']} s, {res['copie_mo']:.1f} Mo sur la cible")

            titre(f"Verification (reference : {res['reference']})")
            for c, v in res["comparaison"].items():
                if v["identique"] is None:
                    marque = "?    "
                elif v["identique"] and v["index_identique"] is not False:
                    marque = "OK   "
                else:
                    marque = "ECART"
                attendu = "inconnu" if v["dump"] is None else fmt(v["dump"])
                log(f"    [{marque}] {c:<12} dump {attendu:>10} -> "
                    f"copie {fmt(v['copie']):>10} | "
                    f"index {len(v['index_dump'])} -> {len(v['index_copie'])}")
                if v["index_identique"] is False:
                    manquants = sorted(set(v["index_dump"]) - set(v["index_copie"]))
                    surplus = sorted(set(v["index_copie"]) - set(v["index_dump"]))
                    if manquants:
                        log(f"             index absents de la copie : {manquants}")
                    if surplus:
                        log(f"             index en trop dans la copie : {surplus}")
            log()
            log(f"    echecs mongorestore : {res['echecs_mongorestore']}")
            log(f"    ecriture sans perte : "
                f"{'oui' if res['ecriture_sans_perte'] else 'NON'}")
            fid = res["fidelite_au_dump"]
            log(f"    fidelite au dump    : "
                f"{'oui' if fid else ('NON' if fid is False else 'non verifiable')}")
            log(f"    restauration "
                f"{'CONFORME' if res['conforme'] else 'NON CONFORME'}")

            # La production peut avoir change depuis la sauvegarde : c'est une
            # information, pas un echec de restauration.
            if res["derive_detectee"]:
                titre("Derive de la production depuis la sauvegarde")
                log("    la base a change depuis le dump : ce n'est PAS un echec")
                for c, d in res["derive_production"].items():
                    if d["ecart"]:
                        signe = "+" if d["ecart"] > 0 else ""
                        log(f"    {c:<12} sauvegarde {fmt(d['sauvegarde']):>10} | "
                            f"production {fmt(d['production']):>10} | "
                            f"{signe}{d['ecart']}")

        elif args.commande == "restaurer-production":
            titre("RESTAURATION EN PRODUCTION (destructive)")
            log(f"    collection '{args.collection}' de la base '{NOM_BASE}'")
            log("    la collection actuelle sera SUPPRIMEE puis reecrite")
            res = restaurer_en_production(
                args.collection, args.sauvegarde, args.confirmer)

            sec = res["sauvegarde_de_securite"]
            log()
            log(f"    dump de securite pris avant le drop : {sec['taille']} "
                f"({sec['documents']} documents) dans {sec['dossier']}")
            for l in res["journal"][-3:]:
                log(f"    {l}")

            titre("Resultat")
            log(f"    sauvegarde utilisee : {res['sauvegarde']}")
            log(f"    documents  : {fmt(res['documents_avant'])} avant -> "
                f"{fmt(res['documents_apres'])} apres")
            attendu = res["documents_dans_le_dump"]
            log(f"    dans le dump : "
                f"{fmt(attendu) if attendu is not None else 'inconnu'}")
            log(f"    ecrits par mongorestore : "
                f"{fmt(res['documents_restaures'] or 0)}")
            log(f"    echecs : {res['echecs_mongorestore']}")
            log(f"    index apres : {res['index_apres']}")
            log()
            log(f"    restauration "
                f"{'CONFORME' if res['conforme'] else 'NON CONFORME'}")
            if not res["fidelite_verifiable"]:
                log("    (sauvegarde sans manifeste : fidelite non verifiable)")

        elif args.commande == "nettoyer":
            titre("Suppression de la base de controle")
            n = supprimer_controle()
            if n["etait_presente"]:
                log(f"    '{n['base_supprimee']}' supprimee sur {n['cible_hote']}")
            else:
                log(f"    rien a supprimer sur {n['cible_hote']}")

    except AdminError as e:
        log(f"[X] {e}")
        return 1
    except Exception as e:                     # jamais laisser fuiter l'URI
        log(f"[X] echec inattendu : {masquer(str(e))}")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
