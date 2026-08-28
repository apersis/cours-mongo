import os
from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.errors import PyMongoError


# ============================================================
# CONNEXION MONGODB
# ============================================================

load_dotenv()

MONGO_URI = os.getenv("MONGO_URI")

if not MONGO_URI:
    raise ValueError("❌ MONGO_URI n'est pas défini dans le fichier .env")

client = MongoClient(MONGO_URI)

try:
    client.admin.command("ping")
    print("✅ Connexion MongoDB réussie !")
except PyMongoError as e:
    print(f"❌ Erreur de connexion : {e}")
    exit()

db = client["musique"]

artistes = db["artistes"]
titres = db["titres"]


# ============================================================
# OUTILS
# ============================================================

def afficher_document(document):
    print("\n" + "-" * 60)

    for champ, valeur in document.items():
        print(f"{champ} : {valeur}")

    print("-" * 60)


def afficher_documents(documents):
    documents = list(documents)

    if not documents:
        print("\n⚠️ Aucun document trouvé.")
        return

    print(f"\n✅ {len(documents)} document(s) trouvé(s)")

    for document in documents:
        afficher_document(document)


# ============================================================
# CRUD ARTISTES
# ============================================================

def creer_artiste():
    print("\n===== CRÉER UN ARTISTE =====")

    artiste_id = input("ID de l'artiste : ").strip()
    nom = input("Nom : ").strip()

    genres_input = input(
        "Genres (séparés par des virgules, laisser vide si aucun) : "
    ).strip()

    if genres_input:
        genres = [
            genre.strip()
            for genre in genres_input.split(",")
            if genre.strip()
        ]
    else:
        genres = []

    try:
        followers = int(input("Followers : "))
        popularite = int(input("Popularité : "))
    except ValueError:
        print("❌ Followers et popularité doivent être des nombres.")
        return

    jamais_artiste_principal_input = input(
        "Jamais artiste principal ? (oui/non) : "
    ).strip().lower()

    jamais_artiste_principal = (
        jamais_artiste_principal_input == "oui"
    )

    document = {
        "_id": artiste_id,
        "nom": nom,
        "genres": genres,
        "nb_genres": len(genres),
        "followers": followers,
        "popularite": popularite,
        "jamais_artiste_principal": jamais_artiste_principal
    }

    try:
        artistes.insert_one(document)
        print("✅ Artiste créé avec succès.")

    except PyMongoError as e:
        print(f"❌ Erreur : {e}")


def lire_artistes():
    print("\n===== TOUS LES ARTISTES =====")

    try:
        documents = artistes.find().limit(25)
        afficher_documents(documents)

        print("\nℹ️ Affichage limité aux 25 premiers artistes.")

    except PyMongoError as e:
        print(f"❌ Erreur : {e}")


def rechercher_artiste():
    print("\n===== RECHERCHER UN ARTISTE =====")

    artiste_id = input("ID de l'artiste : ").strip()

    try:
        artiste = artistes.find_one({
            "_id": artiste_id
        })

        if artiste:
            afficher_document(artiste)
        else:
            print("❌ Aucun artiste trouvé.")

    except PyMongoError as e:
        print(f"❌ Erreur : {e}")


def modifier_artiste():
    print("\n===== MODIFIER UN ARTISTE =====")

    artiste_id = input("ID de l'artiste : ").strip()

    try:
        artiste = artistes.find_one({
            "_id": artiste_id
        })

        if not artiste:
            print("❌ Aucun artiste trouvé.")
            return

        print("\nArtiste actuel :")
        afficher_document(artiste)

        print("\nLaisser vide pour conserver la valeur actuelle.")

        nouveau_nom = input(
            f"Nom [{artiste.get('nom', '')}] : "
        ).strip()

        genres_input = input(
            f"Genres [{artiste.get('genres', [])}] : "
        ).strip()

        followers_input = input(
            f"Followers [{artiste.get('followers', 0)}] : "
        ).strip()

        popularite_input = input(
            f"Popularité [{artiste.get('popularite', 0)}] : "
        ).strip()

        jamais_input = input(
            f"Jamais artiste principal "
            f"[{artiste.get('jamais_artiste_principal', False)}] "
            "(oui/non) : "
        ).strip().lower()

        modifications = {}

        if nouveau_nom:
            modifications["nom"] = nouveau_nom

        if genres_input:
            genres = [
                genre.strip()
                for genre in genres_input.split(",")
                if genre.strip()
            ]

            modifications["genres"] = genres
            modifications["nb_genres"] = len(genres)

        if followers_input:
            try:
                modifications["followers"] = int(followers_input)
            except ValueError:
                print("❌ Followers doit être un nombre.")
                return

        if popularite_input:
            try:
                modifications["popularite"] = int(popularite_input)
            except ValueError:
                print("❌ Popularité doit être un nombre.")
                return

        if jamais_input in ["oui", "non"]:
            modifications["jamais_artiste_principal"] = (
                jamais_input == "oui"
            )

        if not modifications:
            print("⚠️ Aucune modification.")
            return

        artistes.update_one(
            {"_id": artiste_id},
            {"$set": modifications}
        )

        print("✅ Artiste modifié avec succès.")

    except PyMongoError as e:
        print(f"❌ Erreur : {e}")


def supprimer_artiste():
    print("\n===== SUPPRIMER UN ARTISTE =====")

    artiste_id = input("ID de l'artiste : ").strip()

    try:
        artiste = artistes.find_one({
            "_id": artiste_id
        })

        if not artiste:
            print("❌ Aucun artiste trouvé.")
            return

        print("\nArtiste à supprimer :")
        afficher_document(artiste)

        confirmation = input(
            "\nConfirmer la suppression ? (oui/non) : "
        ).strip().lower()

        if confirmation != "oui":
            print("❌ Suppression annulée.")
            return

        artistes.delete_one({
            "_id": artiste_id
        })

        print("✅ Artiste supprimé.")

    except PyMongoError as e:
        print(f"❌ Erreur : {e}")


# ============================================================
# CRUD TITRES
# ============================================================

def creer_titre():
    print("\n===== CRÉER UN TITRE =====")

    titre_id = input("ID du titre : ").strip()
    nom = input("Nom du titre : ").strip()

    artiste_principal_id = input(
        "ID de l'artiste principal : "
    ).strip()

    artistes_input = input(
        "IDs des artistes (séparés par des virgules) : "
    ).strip()

    if artistes_input:
        liste_artistes = [
            artiste.strip()
            for artiste in artistes_input.split(",")
            if artiste.strip()
        ]
    else:
        liste_artistes = []

    try:
        duree_ms = int(input("Durée en millisecondes : "))
        popularite = int(input("Popularité : "))
        key = int(input("Key : "))
        time_signature = int(input("Time signature : "))

        danceability = float(input("Danceability : "))
        energy = float(input("Energy : "))
        loudness = float(input("Loudness : "))
        speechiness = float(input("Speechiness : "))
        acousticness = float(input("Acousticness : "))
        instrumentalness = float(input("Instrumentalness : "))
        liveness = float(input("Liveness : "))
        valence = float(input("Valence : "))
        tempo = float(input("Tempo : "))

        mode = int(input("Mode : "))

    except ValueError:
        print("❌ Une valeur numérique est incorrecte.")
        return

    explicit_input = input(
        "Explicit ? (oui/non) : "
    ).strip().lower()

    explicit = explicit_input == "oui"

    document = {
        "_id": titre_id,
        "nom": nom,
        "artiste_principal_id": artiste_principal_id,
        "artistes": liste_artistes,
        "nb_artistes": len(liste_artistes),
        "duree_ms": duree_ms,
        "explicit": explicit,
        "popularite": popularite,
        "danceability": danceability,
        "energy": energy,
        "key": key,
        "loudness": loudness,
        "mode": mode,
        "speechiness": speechiness,
        "acousticness": acousticness,
        "instrumentalness": instrumentalness,
        "liveness": liveness,
        "valence": valence,
        "tempo": tempo,
        "time_signature": time_signature
    }

    try:
        titres.insert_one(document)
        print("✅ Titre créé avec succès.")

    except PyMongoError as e:
        print(f"❌ Erreur : {e}")


def lire_titres():
    print("\n===== TOUS LES TITRES =====")

    try:
        documents = titres.find().limit(25)
        afficher_documents(documents)

        print("\nℹ️ Affichage limité aux 25 premiers titres.")

    except PyMongoError as e:
        print(f"❌ Erreur : {e}")


def rechercher_titre():
    print("\n===== RECHERCHER UN TITRE =====")

    titre_id = input("ID du titre : ").strip()

    try:
        titre = titres.find_one({
            "_id": titre_id
        })

        if titre:
            afficher_document(titre)
        else:
            print("❌ Aucun titre trouvé.")

    except PyMongoError as e:
        print(f"❌ Erreur : {e}")


def modifier_titre():
    print("\n===== MODIFIER UN TITRE =====")

    titre_id = input("ID du titre : ").strip()

    try:
        titre = titres.find_one({
            "_id": titre_id
        })

        if not titre:
            print("❌ Aucun titre trouvé.")
            return

        print("\nTitre actuel :")
        afficher_document(titre)

        print("\nLaisser vide pour conserver la valeur actuelle.")

        nouveau_nom = input(
            f"Nom [{titre.get('nom', '')}] : "
        ).strip()

        nouvel_artiste = input(
            f"Artiste principal ID "
            f"[{titre.get('artiste_principal_id', '')}] : "
        ).strip()

        nouvelle_popularite = input(
            f"Popularité [{titre.get('popularite', 0)}] : "
        ).strip()

        nouvelle_duree = input(
            f"Durée ms [{titre.get('duree_ms', 0)}] : "
        ).strip()

        explicit_input = input(
            f"Explicit [{titre.get('explicit', False)}] (oui/non) : "
        ).strip().lower()

        modifications = {}

        if nouveau_nom:
            modifications["nom"] = nouveau_nom

        if nouvel_artiste:
            modifications[
                "artiste_principal_id"
            ] = nouvel_artiste

        if nouvelle_popularite:
            try:
                modifications["popularite"] = int(
                    nouvelle_popularite
                )
            except ValueError:
                print("❌ Popularité invalide.")
                return

        if nouvelle_duree:
            try:
                modifications["duree_ms"] = int(
                    nouvelle_duree
                )
            except ValueError:
                print("❌ Durée invalide.")
                return

        if explicit_input in ["oui", "non"]:
            modifications["explicit"] = (
                explicit_input == "oui"
            )

        if not modifications:
            print("⚠️ Aucune modification.")
            return

        titres.update_one(
            {"_id": titre_id},
            {"$set": modifications}
        )

        print("✅ Titre modifié avec succès.")

    except PyMongoError as e:
        print(f"❌ Erreur : {e}")


def supprimer_titre():
    print("\n===== SUPPRIMER UN TITRE =====")

    titre_id = input("ID du titre : ").strip()

    try:
        titre = titres.find_one({
            "_id": titre_id
        })

        if not titre:
            print("❌ Aucun titre trouvé.")
            return

        print("\nTitre à supprimer :")
        afficher_document(titre)

        confirmation = input(
            "\nConfirmer la suppression ? (oui/non) : "
        ).strip().lower()

        if confirmation != "oui":
            print("❌ Suppression annulée.")
            return

        titres.delete_one({
            "_id": titre_id
        })

        print("✅ Titre supprimé.")

    except PyMongoError as e:
        print(f"❌ Erreur : {e}")


# ============================================================
# MENU ARTISTES
# ============================================================

def menu_artistes():

    while True:

        print("\n")
        print("=" * 50)
        print("              CRUD ARTISTES")
        print("=" * 50)

        print("1. Créer un artiste")
        print("2. Afficher les artistes")
        print("3. Rechercher un artiste")
        print("4. Modifier un artiste")
        print("5. Supprimer un artiste")
        print("0. Retour")

        print("=" * 50)

        choix = input("Votre choix : ").strip()

        if choix == "1":
            creer_artiste()

        elif choix == "2":
            lire_artistes()

        elif choix == "3":
            rechercher_artiste()

        elif choix == "4":
            modifier_artiste()

        elif choix == "5":
            supprimer_artiste()

        elif choix == "0":
            break

        else:
            print("❌ Choix invalide.")


# ============================================================
# MENU TITRES
# ============================================================

def menu_titres():

    while True:

        print("\n")
        print("=" * 50)
        print("               CRUD TITRES")
        print("=" * 50)

        print("1. Créer un titre")
        print("2. Afficher les titres")
        print("3. Rechercher un titre")
        print("4. Modifier un titre")
        print("5. Supprimer un titre")
        print("0. Retour")

        print("=" * 50)

        choix = input("Votre choix : ").strip()

        if choix == "1":
            creer_titre()

        elif choix == "2":
            lire_titres()

        elif choix == "3":
            rechercher_titre()

        elif choix == "4":
            modifier_titre()

        elif choix == "5":
            supprimer_titre()

        elif choix == "0":
            break

        else:
            print("❌ Choix invalide.")


# ============================================================
# MENU PRINCIPAL
# ============================================================

def menu_principal():

    while True:

        print("\n")
        print("=" * 50)
        print("             CRUD - BASE MUSIQUE")
        print("=" * 50)

        print("1. Gérer les artistes")
        print("2. Gérer les titres")
        print("0. Quitter")

        print("=" * 50)

        choix = input("Votre choix : ").strip()

        if choix == "1":
            menu_artistes()

        elif choix == "2":
            menu_titres()

        elif choix == "0":
            print("\n👋 Au revoir !")
            break

        else:
            print("❌ Choix invalide.")


# ============================================================
# LANCEMENT
# ============================================================

if __name__ == "__main__":

    try:
        menu_principal()

    except KeyboardInterrupt:
        print("\n\n👋 Programme interrompu.")

    finally:
        client.close()
        print("🔌 Connexion MongoDB fermée.")
