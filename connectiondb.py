import os
from dotenv import load_dotenv
from pymongo import MongoClient

# Charger les variables du fichier .env
load_dotenv()

# Récupérer l'URI MongoDB
mongo_uri = os.getenv("MONGO_URI")

if not mongo_uri:
    raise ValueError("MONGO_URI n'est pas défini dans le fichier .env")

# Connexion à MongoDB Atlas
client = MongoClient(mongo_uri)

# Tester la connexion
client.admin.command("ping")

# Sélectionner la base musique
db = client["musique"]

if __name__ == "__main__":
    print("✅ Connexion MongoDB réussie !")
    print(f"📁 Base de données : {db.name}")

    # Afficher les collections
    collections = db.list_collection_names()

    print("📚 Collections :")

    if collections:
        for collection in collections:
            print(f"  - {collection}")
    else:
        print("  Aucune collection trouvée.")

    client.close()

