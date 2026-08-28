"""
API Flask pour l'application CRUD "Musique" (MongoDB).
Sert à la fois l'API REST (/api/...) et le front-end statique.
"""

import math
import os
import random
import re
import string
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_from_directory
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import DuplicateKeyError, PyMongoError

# ============================================================
# CONNEXION MONGODB
# ============================================================

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR.parent / ".env")

# admin.py (livrable 6) vit a la racine du projet, a cote de populate.py
if str(BASE_DIR.parent) not in sys.path:
    sys.path.insert(0, str(BASE_DIR.parent))

import admin  # noqa: E402  (l'import depend du sys.path ci-dessus)

MONGO_URI = os.getenv("MONGO_URI")
MONGO_DB = os.getenv("MONGO_DB", "musique")

if not MONGO_URI:
    raise ValueError("MONGO_URI n'est pas défini dans le fichier .env")

client = MongoClient(MONGO_URI)
db = client[MONGO_DB]

artistes = db["artistes"]
titres = db["titres"]

app = Flask(__name__, static_folder="static", template_folder="templates")
app.url_map.strict_slashes = False


# ============================================================
# OUTILS
# ============================================================

def clean_value(value):
    """Assainit une valeur scalaire pour la sérialisation JSON (NaN/Inf -> None)."""
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    return value


def serialize(doc):
    """Convertit les types Mongo (datetime, NaN) en types JSON-compatibles."""
    if doc is None:
        return None
    if isinstance(doc, list):
        return [serialize(v) if isinstance(v, (dict, list)) else clean_value(v) for v in doc]
    if isinstance(doc, datetime):
        return doc.isoformat()

    out = {}
    for key, value in doc.items():
        if isinstance(value, datetime):
            out[key] = value.isoformat()
        elif isinstance(value, (dict, list)):
            out[key] = serialize(value)
        else:
            out[key] = clean_value(value)
    return out


def error_response(message, status=400):
    return jsonify({"erreur": message}), status


def regex_query(value):
    return {"$regex": re.escape(value), "$options": "i"}


def to_int(value, field, errors, required=True, default=None):
    if value in (None, ""):
        if required:
            errors.append(f"{field} est requis.")
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        errors.append(f"{field} doit être un nombre entier.")
        return default


def to_float(value, field, errors, required=True, default=None):
    if value in (None, ""):
        if required:
            errors.append(f"{field} est requis.")
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        errors.append(f"{field} doit être un nombre décimal.")
        return default


def csv_to_list(value):
    if not value:
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [part.strip() for part in str(value).split(",") if part.strip()]


def normalize_artistes_payload(value):
    """Normalise le champ 'artistes' d'un titre vers le schéma réel [{id, nom}, ...]."""
    if not value:
        return []

    entries = []
    ids_needing_nom = []
    for item in value:
        if isinstance(item, dict):
            aid = str(item.get("id") or item.get("_id") or "").strip()
            nom = item.get("nom")
            if not aid:
                continue
            if nom:
                entries.append({"id": aid, "nom": nom})
            else:
                entries.append({"id": aid, "nom": None})
                ids_needing_nom.append(aid)
        else:
            aid = str(item).strip()
            if aid:
                entries.append({"id": aid, "nom": None})
                ids_needing_nom.append(aid)

    if ids_needing_nom:
        found = {a["_id"]: a["nom"] for a in artistes.find({"_id": {"$in": ids_needing_nom}}, {"nom": 1})}
        for entry in entries:
            if entry["nom"] is None:
                entry["nom"] = found.get(entry["id"], entry["id"])

    return entries


def new_id():
    alphabet = string.ascii_letters + string.digits
    return "".join(random.choice(alphabet) for _ in range(22))


def paginate_args():
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1
    try:
        limit = int(request.args.get("limit", 20))
    except ValueError:
        limit = 20
    limit = min(max(limit, 1), 100)
    return page, limit


# ============================================================
# ROUTES FRONT-END
# ============================================================

@app.route("/")
def index():
    return send_from_directory(app.template_folder, "index.html")


# ============================================================
# API ARTISTES
# ============================================================

@app.get("/api/artistes")
def list_artistes():
    search = request.args.get("q", "").strip()
    page, limit = paginate_args()

    query = {}
    if search:
        query = {"$or": [{"nom": regex_query(search)}, {"_id": regex_query(search)}]}

    try:
        total = artistes.count_documents(query)
        cursor = (
            artistes.find(query)
            .sort("nom", ASCENDING)
            .skip((page - 1) * limit)
            .limit(limit)
        )
        docs = [serialize(d) for d in cursor]
        return jsonify(
            {
                "items": docs,
                "total": total,
                "page": page,
                "limit": limit,
                "pages": max(1, math.ceil(total / limit)),
            }
        )
    except PyMongoError as e:
        return error_response(str(e), 500)


@app.get("/api/artistes/search")
def search_artistes():
    q = request.args.get("q", "").strip()
    limit = min(int(request.args.get("limit", 8)), 20)
    query = {}
    if q:
        query = {"$or": [{"nom": regex_query(q)}, {"_id": regex_query(q)}]}
    try:
        cursor = artistes.find(query, {"nom": 1, "followers": 1}).sort("nom", ASCENDING).limit(limit)
        return jsonify([serialize(d) for d in cursor])
    except PyMongoError as e:
        return error_response(str(e), 500)


@app.get("/api/artistes/<artiste_id>")
def get_artiste(artiste_id):
    try:
        doc = artistes.find_one({"_id": artiste_id})
        if not doc:
            return error_response("Artiste introuvable.", 404)
        return jsonify(serialize(doc))
    except PyMongoError as e:
        return error_response(str(e), 500)


@app.post("/api/artistes")
def create_artiste():
    data = request.get_json(force=True, silent=True) or {}
    errors = []

    artiste_id = str(data.get("_id") or "").strip() or new_id()
    nom = str(data.get("nom") or "").strip()
    if not nom:
        errors.append("Le nom est requis.")

    genres = csv_to_list(data.get("genres"))
    followers = to_int(data.get("followers"), "Followers", errors, required=False, default=0)
    popularite = to_int(data.get("popularite"), "Popularité", errors, required=False, default=0)
    jamais_artiste_principal = bool(data.get("jamais_artiste_principal", False))

    if errors:
        return error_response(" ".join(errors))

    document = {
        "_id": artiste_id,
        "nom": nom,
        "genres": genres,
        "nb_genres": len(genres),
        "followers": followers,
        "popularite": popularite,
        "jamais_artiste_principal": jamais_artiste_principal,
    }

    try:
        if artistes.find_one({"_id": artiste_id}):
            return error_response("Cet identifiant d'artiste existe déjà.", 409)
        artistes.insert_one(document)
        return jsonify(serialize(document)), 201
    except DuplicateKeyError:
        return error_response("Cet identifiant d'artiste existe déjà.", 409)
    except PyMongoError as e:
        return error_response(str(e), 500)


@app.put("/api/artistes/<artiste_id>")
def update_artiste(artiste_id):
    data = request.get_json(force=True, silent=True) or {}
    errors = []

    try:
        existing = artistes.find_one({"_id": artiste_id})
        if not existing:
            return error_response("Artiste introuvable.", 404)

        modifications = {}

        if "nom" in data:
            nom = str(data.get("nom") or "").strip()
            if not nom:
                errors.append("Le nom ne peut pas être vide.")
            else:
                modifications["nom"] = nom

        if "genres" in data:
            genres = csv_to_list(data.get("genres"))
            modifications["genres"] = genres
            modifications["nb_genres"] = len(genres)

        if "followers" in data:
            modifications["followers"] = to_int(
                data.get("followers"), "Followers", errors, required=True
            )

        if "popularite" in data:
            modifications["popularite"] = to_int(
                data.get("popularite"), "Popularité", errors, required=True
            )

        if "jamais_artiste_principal" in data:
            modifications["jamais_artiste_principal"] = bool(
                data.get("jamais_artiste_principal")
            )

        if errors:
            return error_response(" ".join(errors))

        if not modifications:
            return jsonify(serialize(existing))

        artistes.update_one({"_id": artiste_id}, {"$set": modifications})
        updated = artistes.find_one({"_id": artiste_id})
        return jsonify(serialize(updated))
    except PyMongoError as e:
        return error_response(str(e), 500)


@app.delete("/api/artistes/<artiste_id>")
def delete_artiste(artiste_id):
    try:
        existing = artistes.find_one({"_id": artiste_id})
        if not existing:
            return error_response("Artiste introuvable.", 404)
        artistes.delete_one({"_id": artiste_id})
        return jsonify({"ok": True})
    except PyMongoError as e:
        return error_response(str(e), 500)


# ============================================================
# API TITRES
# ============================================================

TITRE_LOOKUP_PIPELINE_BASE = [
    {
        "$lookup": {
            "from": "artistes",
            "localField": "artiste_principal_id",
            "foreignField": "_id",
            "as": "_artiste_principal",
        }
    },
    {
        "$addFields": {
            "artiste_principal_nom": {
                "$ifNull": [{"$arrayElemAt": ["$_artiste_principal.nom", 0]}, None]
            }
        }
    },
    {"$project": {"_artiste_principal": 0}},
]


@app.get("/api/titres")
def list_titres():
    search = request.args.get("q", "").strip()
    page, limit = paginate_args()

    query = {}
    if search:
        query = {"$or": [{"nom": regex_query(search)}, {"_id": regex_query(search)}]}

    # Beaucoup de titres importés n'ont pas de nom renseigné (NaN/None) ; en tri
    # alphabétique ascendant, Mongo les place en tête, ce qui rend la première
    # page illisible. Sans recherche active, on trie par popularité pour que
    # des titres reconnaissables s'affichent d'emblée.
    sort_stage = (
        {"$sort": {"nom": ASCENDING}}
        if search
        else {"$sort": {"popularite": DESCENDING, "nom": ASCENDING}}
    )

    try:
        total = titres.count_documents(query)
        pipeline = (
            [{"$match": query}]
            + TITRE_LOOKUP_PIPELINE_BASE
            + [
                sort_stage,
                {"$skip": (page - 1) * limit},
                {"$limit": limit},
            ]
        )
        docs = [serialize(d) for d in titres.aggregate(pipeline)]
        return jsonify(
            {
                "items": docs,
                "total": total,
                "page": page,
                "limit": limit,
                "pages": max(1, math.ceil(total / limit)),
            }
        )
    except PyMongoError as e:
        return error_response(str(e), 500)


@app.get("/api/titres/<titre_id>")
def get_titre(titre_id):
    try:
        pipeline = [{"$match": {"_id": titre_id}}] + TITRE_LOOKUP_PIPELINE_BASE
        docs = list(titres.aggregate(pipeline))
        if not docs:
            return error_response("Titre introuvable.", 404)
        doc = serialize(docs[0])

        # "artistes" est stocké comme [{id, nom}, ...] ; on le normalise pour
        # le front (compatible aussi avec d'anciens documents en simples IDs).
        raw_artistes = doc.get("artistes") or []
        artistes_details = []
        for entry in raw_artistes:
            if isinstance(entry, dict):
                artistes_details.append({"_id": entry.get("id"), "nom": entry.get("nom") or entry.get("id")})
            else:
                artistes_details.append({"_id": entry, "nom": entry})
        doc["artistes_details"] = artistes_details

        return jsonify(doc)
    except PyMongoError as e:
        return error_response(str(e), 500)


def build_titre_document(data, errors, existing=None):
    """Construit le document/patch titre à partir du payload JSON."""
    doc = {}

    def get(field, default=None):
        if field in data:
            return data.get(field)
        return default if existing is None else existing.get(field, default)

    nom = str(get("nom", "") or "").strip()
    if not nom:
        errors.append("Le nom est requis.")
    doc["nom"] = nom

    artiste_principal_id = str(get("artiste_principal_id", "") or "").strip()
    if not artiste_principal_id:
        errors.append("L'artiste principal est requis.")
    doc["artiste_principal_id"] = artiste_principal_id

    liste_artistes = normalize_artistes_payload(get("artistes", []))
    doc["artistes"] = liste_artistes
    doc["nb_artistes"] = len(liste_artistes)

    doc["duree_ms"] = to_int(get("duree_ms"), "Durée", errors)
    doc["popularite"] = to_int(get("popularite"), "Popularité", errors)
    doc["key"] = to_int(get("key"), "Key", errors)
    doc["time_signature"] = to_int(get("time_signature"), "Time signature", errors)
    doc["mode"] = to_int(get("mode"), "Mode", errors)

    for field in (
        "danceability",
        "energy",
        "loudness",
        "speechiness",
        "acousticness",
        "instrumentalness",
        "liveness",
        "valence",
        "tempo",
    ):
        doc[field] = to_float(get(field), field, errors)

    doc["explicit"] = bool(get("explicit", False))

    annee = get("sortie_annee", None)
    if annee not in (None, ""):
        annee_int = to_int(annee, "Année de sortie", errors, required=False)
        if annee_int is not None:
            doc["sortie"] = {
                "annee": annee_int,
                "date": datetime(annee_int, 1, 1, tzinfo=timezone.utc),
                "precision": "annee",
            }
    elif "sortie_annee" in data:
        doc["sortie"] = {"annee": None, "date": None, "precision": None}

    return doc


@app.post("/api/titres")
def create_titre():
    data = request.get_json(force=True, silent=True) or {}
    errors = []

    titre_id = str(data.get("_id") or "").strip() or new_id()
    doc = build_titre_document(data, errors)
    doc["_id"] = titre_id

    if errors:
        return error_response(" ".join(errors))

    try:
        if titres.find_one({"_id": titre_id}):
            return error_response("Cet identifiant de titre existe déjà.", 409)
        titres.insert_one(doc)
        return jsonify(serialize(doc)), 201
    except DuplicateKeyError:
        return error_response("Cet identifiant de titre existe déjà.", 409)
    except PyMongoError as e:
        return error_response(str(e), 500)


@app.put("/api/titres/<titre_id>")
def update_titre(titre_id):
    data = request.get_json(force=True, silent=True) or {}
    errors = []

    try:
        existing = titres.find_one({"_id": titre_id})
        if not existing:
            return error_response("Titre introuvable.", 404)

        modifications = build_titre_document(data, errors, existing=existing)

        if errors:
            return error_response(" ".join(errors))

        titres.update_one({"_id": titre_id}, {"$set": modifications})
        updated = titres.find_one({"_id": titre_id})
        return jsonify(serialize(updated))
    except PyMongoError as e:
        return error_response(str(e), 500)


@app.delete("/api/titres/<titre_id>")
def delete_titre(titre_id):
    try:
        existing = titres.find_one({"_id": titre_id})
        if not existing:
            return error_response("Titre introuvable.", 404)
        titres.delete_one({"_id": titre_id})
        return jsonify({"ok": True})
    except PyMongoError as e:
        return error_response(str(e), 500)


# ============================================================
# API TABLEAU DE BORD
# ============================================================

@app.get("/api/stats")
def stats():
    try:
        nb_artistes = artistes.count_documents({})
        nb_titres = titres.count_documents({})

        top_artiste = artistes.find_one(sort=[("followers", -1)])
        top_titre = titres.find_one(sort=[("popularite", -1)])

        genres_pipeline = [
            {"$unwind": "$genres"},
            {"$group": {"_id": "$genres", "count": {"$sum": 1}}},
            {"$sort": {"count": -1}},
            {"$limit": 6},
        ]
        top_genres = list(artistes.aggregate(genres_pipeline))

        avg_pop_pipeline = [{"$group": {"_id": None, "avg": {"$avg": "$popularite"}}}]
        avg_pop = list(titres.aggregate(avg_pop_pipeline))
        popularite_moyenne = round(avg_pop[0]["avg"], 1) if avg_pop else 0

        return jsonify(
            {
                "nb_artistes": nb_artistes,
                "nb_titres": nb_titres,
                "top_artiste": serialize(top_artiste),
                "top_titre": serialize(top_titre),
                "top_genres": [{"genre": g["_id"], "count": g["count"]} for g in top_genres],
                "popularite_moyenne": popularite_moyenne,
            }
        )
    except PyMongoError as e:
        return error_response(str(e), 500)


# ============================================================
# API README
# ============================================================

README_PATH = BASE_DIR.parent / "README.md"


@app.get("/api/readme")
def get_readme():
    """Renvoie le README brut, relu sur disque a chaque appel.

    Le chemin est constant : aucun segment ne vient de la requete, donc pas de
    traversee de repertoire possible. Aucun cache cote serveur, c'est ce qui
    rend la lecture dynamique.
    """
    try:
        contenu = README_PATH.read_text(encoding="utf-8")
        infos = README_PATH.stat()
    except FileNotFoundError:
        return error_response("README.md introuvable.", 404)
    except OSError as e:
        return error_response(str(e), 500)

    return jsonify(
        {
            "markdown": contenu,
            "modifie_le": datetime.fromtimestamp(
                infos.st_mtime, timezone.utc
            ).isoformat(),
            "octets": infos.st_size,
        }
    )


# ============================================================
# API ADMINISTRATION  (livrable 6 : sauvegarde et restauration)
# ============================================================

def executer_admin(operation):
    """Lance une operation d'administration et traduit ses echecs en JSON.

    admin.py leve AdminError au lieu d'appeler sys.exit : c'est ce qui permet
    d'appeler exactement le meme code depuis la ligne de commande et depuis ici.
    Le masquage de l'URI est fait dans admin.py, y compris sur les erreurs
    inattendues : aucun mot de passe ne doit atteindre le navigateur.
    """
    try:
        return jsonify(operation())
    except admin.AdminError as e:
        return error_response(str(e), 400)
    except Exception as e:  # noqa: BLE001
        return error_response(admin.masquer(str(e)), 500)


@app.get("/api/admin/etat")
def admin_etat():
    return executer_admin(admin.etat)


@app.get("/api/admin/progression")
def admin_progression():
    """Sondage pendant une operation longue. Volontairement sans etat serveur.

    Le front l'interroge toutes les 1,5 s : la reponse doit rester minuscule,
    d'ou le parametre operation qui ne renvoie que la tranche utile.
    """
    operation = (request.args.get("operation") or "").strip()
    sauvegarde = (request.args.get("sauvegarde") or "").strip() or None
    return executer_admin(lambda: admin.progression(operation, sauvegarde))


@app.get("/api/admin/outils")
def admin_outils():
    return executer_admin(admin.verifier_outils)


@app.get("/api/admin/sauvegardes")
def admin_lister_sauvegardes():
    return executer_admin(lambda: {"items": admin.lister_sauvegardes()})


@app.post("/api/admin/sauvegardes")
def admin_sauvegarder():
    return executer_admin(admin.sauvegarder)


@app.post("/api/admin/restauration")
def admin_restaurer():
    data = request.get_json(force=True, silent=True) or {}
    nom = (data.get("sauvegarde") or "").strip() or None
    return executer_admin(lambda: admin.restaurer(nom))


@app.delete("/api/admin/controle")
def admin_supprimer_controle():
    return executer_admin(admin.supprimer_controle)


@app.get("/api/admin/production")
def admin_production_options():
    """Ce que le front doit savoir avant de proposer le bouton destructif."""
    return jsonify(
        {
            "base": admin.NOM_BASE,
            "collections_autorisees": list(
                admin.COLLECTIONS_RESTAURABLES_EN_PRODUCTION),
            "phrase_confirmation": admin.PHRASE_CONFIRMATION,
        }
    )


@app.post("/api/admin/production")
def admin_restaurer_production():
    """DESTRUCTIF : ecrase une collection du cluster du rendu.

    La collection et la phrase de confirmation viennent du client, mais c'est
    admin.py qui les valide : liste blanche de collections, phrase exacte, dump
    de securite avant le --drop. Rien de tout cela ne depend du front.
    """
    data = request.get_json(force=True, silent=True) or {}
    collection = (data.get("collection") or "").strip()
    sauvegarde = (data.get("sauvegarde") or "").strip() or None
    confirmation = data.get("confirmation") or ""
    return executer_admin(
        lambda: admin.restaurer_en_production(collection, sauvegarde, confirmation)
    )


if __name__ == "__main__":
    try:
        client.admin.command("ping")
        print("Connexion MongoDB réussie !")
    except PyMongoError as e:
        print(f"Erreur de connexion MongoDB : {e}")
        raise SystemExit(1)

    app.run(debug=True, port=5000)
