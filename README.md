# Base NoSQL — Catalogue musical Spotify

Projet final du module _Conception et intégration d'une base de données NoSQL_ (MIA4 27.2).
Base MongoDB déployée sur Atlas, modélisée à partir du jeu Kaggle
[Spotify Dataset 1921-2020, 600k+ Tracks](https://www.kaggle.com/datasets/yamaerenay/spotify-dataset-19212020-600k-tracks).

LESELLIER Eloïc, VAUTHIER Antoine

---

## 1. Le jeu de données et le périmètre retenu

Deux fichiers CSV : `tracks.csv` (586 672 titres) et `artists.csv` (1 162 095 artistes).
Aucune donnée personnelle : uniquement des métadonnées d'œuvres et d'artistes publics.

### Ce qui est chargé

|                           | Volume     | Commentaire                            |
| ------------------------- | ---------- | -------------------------------------- |
| Titres                    | 586 672    | **intégralité** du fichier source      |
| Artistes issus du fichier | 81 776     | 7,0 % de `artists.csv`                 |
| Artistes reconstruits     | 16 728     | cités par un titre, absents du fichier |
| **Total artistes**        | **98 504** |                                        |
| Références non résolues   | 0          |                                        |

### Décision de périmètre

Nous avons chargé **tous les titres**, et **dérivé la collection artistes des identifiants
effectivement référencés** au lieu d'importer le fichier artistes en entier.

_Ce qui a tranché_ : sur 1 162 095 artistes du fichier source, seuls 98 504 sont cités par
au moins un titre. Importer les 1 063 591 autres aurait rempli la collection de documents
sans aucune relation, faussant toute agrégation portant sur les artistes et gonflant le
stockage de 100 Mo pour rien.

_Ce que ça coûte_ : la collection artistes n'est pas le reflet fidèle du fichier source.
Un titre ajouté ultérieurement peut référencer un artiste absent de notre base, ce qui
exigerait une passe de réconciliation. À l'échelle actuelle nous l'acceptons ; à volume
dix fois supérieur il faudrait industrialiser cette étape.

_Alternative écartée_ : restreindre les titres aux artistes actifs après 2010 (310 787 titres,
42 210 artistes, 122 Mo). Le périmètre était plus léger et se justifiait bien, mais il
introduisait un **biais de sélection** : ne subsistaient des décennies anciennes que les
titres d'artistes à carrière longue, rendant toute courbe temporelle antérieure à 2010
non interprétable. Prendre l'intégralité supprime ce biais.

---

## 2. Schéma

```mermaid
erDiagram
    TITRES }o--|| ARTISTES : "artiste_principal_id"
    TITRES }o--o{ ARTISTES : "artistes[].id (multikey)"

    TITRES {
        string _id PK "identifiant Spotify (22 car.)"
        string nom
        string artiste_principal_id FK
        array  artistes "[{ id, nom }] — noms dénormalisés"
        int    nb_artistes
        object sortie "{ date, annee, precision }"
        int    duree_ms
        bool   explicit
        int    popularite
        double danceability "12 features audio à plat"
    }

    ARTISTES {
        string _id PK "identifiant Spotify"
        string nom
        array  genres "[] de chaînes"
        int    nb_genres
        int    followers "null si fiche_absente"
        int    popularite "null si fiche_absente"
        bool   catalogue_complet
        bool   fiche_absente "true = attributs inconnus"
    }
```

### Exemple de document `titres`

```json
{
  "_id": "7lmeHLHBe4nmXzuXc0HDjk",
  "nom": "Testify",
  "artiste_principal_id": "2d0hyoQ5ynDBnkvAbJKORj",
  "artistes": [
    { "id": "2d0hyoQ5ynDBnkvAbJKORj", "nom": "Rage Against The Machine" }
  ],
  "nb_artistes": 1,
  "sortie": {
    "date": "1999-11-02T00:00:00Z",
    "annee": 1999,
    "precision": "jour"
  },
  "duree_ms": 209240,
  "explicit": false,
  "popularite": 61,
  "danceability": 0.47,
  "energy": 0.978,
  "key": 7,
  "loudness": -5.399,
  "mode": 1,
  "speechiness": 0.0727,
  "acousticness": 0.0261,
  "instrumentalness": 0.0000846,
  "liveness": 0.356,
  "valence": 0.503,
  "tempo": 117.906,
  "time_signature": 4
}
```

### Exemple de document `artistes`

```json
{
  "_id": "2d0hyoQ5ynDBnkvAbJKORj",
  "nom": "Rage Against The Machine",
  "genres": ["alternative metal", "funk metal", "nu metal", "rap metal"],
  "nb_genres": 4,
  "followers": 4132895,
  "popularite": 74,
  "catalogue_complet": true,
  "fiche_absente": false
}
```

---

## 3. Fiche de modélisation

Une ligne par décision. La colonne _ce que ça coûte_ est le cœur du livrable :
aucune décision n'est gratuite.

### 3.1 Titre → Artiste

|                         |                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Cardinalité**         | N-N (1 à plusieurs dizaines d'artistes par titre ; jusqu'à plusieurs milliers de titres par artiste)                                                                                                                                                                                                                                                                                                                                  |
| **Décision**            | **Référencer**, avec dénormalisation du nom : `artistes: [{ id, nom }]`                                                                                                                                                                                                                                                                                                                                                               |
| **Ce qui a tranché**    | La requête dominante est l'affichage d'une liste de titres avec le nom de leurs interprètes. Garder le nom dans le titre supprime un `$lookup` sur le chemin le plus fréquent. Garder l'`id` à côté permet la jointure quand les attributs complets de l'artiste sont nécessaires.                                                                                                                                                    |
| **Ce que ça coûte**     | Le nom d'artiste est dupliqué dans chaque titre : un renommage impose une mise à jour multi-documents (`updateMany` sur `artistes.$[].nom`), non transactionnelle si elle porte sur plusieurs milliers de documents. MongoDB n'offre aucune contrainte d'intégrité : rien n'empêche un `artistes.id` de pointer vers un document supprimé. Nous acceptons cette incohérence potentielle car le jeu est en lecture seule après import. |
| **Alternative écartée** | Ne stocker que les `id` et joindre systématiquement. Économise ~15 octets par artiste par titre, soit environ 6 Mo, au prix d'un `$lookup` sur pratiquement toutes les requêtes de lecture. Le gain de stockage ne valait pas le coût en latence.                                                                                                                                                                                     |

### 3.2 Artiste → Titres (relation inverse)

|                      |                                                                                                                                                                                                                                                                            |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Cardinalité**      | 1-N, **non bornée**                                                                                                                                                                                                                                                        |
| **Décision**         | **Ne rien embarquer** côté artiste. Pas de tableau `titres` dans le document artiste.                                                                                                                                                                                      |
| **Ce qui a tranché** | Un artiste prolifique du jeu dépasse le millier de titres. Un tableau de sous-documents de cette taille approche la limite des 16 Mo par document, et surtout impose la réécriture du document entier à chaque ajout. C'est l'anti-pattern classique du tableau non borné. |
| **Ce que ça coûte**  | Obtenir la discographie d'un artiste exige une requête sur `titres`, donc un index dédié (voir §5, index 1). Sans cet index la requête est un balayage complet de 586 672 documents.                                                                                       |

### 3.3 Genres → Artiste

|                         |                                                                                                                                                                                                                                                                                                                                                             |
| ----------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Cardinalité**         | 1-N bornée en pratique (0 à ~10 genres par artiste)                                                                                                                                                                                                                                                                                                         |
| **Décision**            | **Embarquer** : `genres: []` dans le document artiste. Pas de collection `genres`.                                                                                                                                                                                                                                                                          |
| **Ce qui a tranché**    | Le genre est un attribut descriptif de l'artiste, jamais interrogé pour lui-même : nous ne stockons aucune métadonnée sur un genre (description, genre parent, popularité propre). Une collection séparée n'aurait porté que des chaînes de caractères, donc une jointure pour rien.                                                                        |
| **Ce que ça coûte**     | Aucune vue canonique des genres : la liste s'obtient par agrégation (`$unwind` + `$group`), plus lente qu'un `find` sur une collection dédiée. Un renommage ou une fusion de genres impose une mise à jour multi-documents. Surtout, **le genre n'existe pas au niveau du titre** : toute question métier « quel genre » exige un `$lookup` vers l'artiste. |
| **Alternative écartée** | Remonter les genres sur le titre à l'import. Rejetée parce qu'un titre à plusieurs artistes de genres différents n'a pas de genre défini : nous aurions inventé une donnée absente de la source.                                                                                                                                                            |

### 3.4 Features audio : à plat plutôt qu'en sous-document

|                      |                                                                                                                                                                                                                                                                                                                                                                                                                     |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Décision**         | Les 12 features audio sont des **champs de premier niveau**, pas un sous-document `audio: { ... }`                                                                                                                                                                                                                                                                                                                  |
| **Ce qui a tranché** | Le regroupement n'apportait aucune structure réelle : ce sont 12 colonnes plates rangées dans un tiroir. Nous l'avons mesuré : l'écart de taille BSON est de 12 octets par document, soit 3,5 Mo sur la base entière. Ce n'était donc pas une décision de stockage mais de confort. Les chemins d'index restent courts (`energy` plutôt que `audio.energy`) et les documents sont lisibles tels quels dans Compass. |
| **Ce que ça coûte**  | Une projection qui veut exclure l'audio doit énumérer 12 champs. Itérer sur les features en agrégation est impossible via `$objectToArray` : il faut les nommer explicitement, ce qui allonge les pipelines.                                                                                                                                                                                                        |

### 3.5 Artiste principal en champ dédié

|                      |                                                                                                                                                                                                                                                                                              |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Décision**         | `artiste_principal_id` duplique `artistes[0].id`                                                                                                                                                                                                                                             |
| **Ce qui a tranché** | L'appartenance d'un titre à son artiste principal est la clé de toutes les agrégations par artiste. Un index sur un champ **scalaire** est plus compact et plus efficace qu'un index multikey sur un tableau, qui produit une entrée par élément et interdit certaines optimisations de tri. |
| **Ce que ça coûte**  | Redondance interne au document : deux champs doivent rester cohérents. Un artiste crédité en second sur tous ses titres n'apparaît jamais comme principal, ce que le champ `catalogue_complet` signale.                                                                                      |

### 3.6 Identifiant Spotify comme `_id`

|                      |                                                                                                                                                                                                                                                                                                                     |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Décision**         | `_id` = identifiant Spotify (chaîne de 22 caractères), pas d'`ObjectId`                                                                                                                                                                                                                                             |
| **Ce qui a tranché** | Déduplication gratuite à l'import : un doublon est rejeté par l'index unique `_id` (erreur 11000, comptée et ignorée par le script). Économie d'un index unique supplémentaire qui aurait été nécessaire sur un champ `spotify_id`. La jointure `artistes.id → artistes._id` porte directement sur la clé primaire. |
| **Ce que ça coûte**  | Clé de 22 octets contre 12 pour un `ObjectId`, répétée dans chaque entrée d'index : environ +7 Mo sur l'index `_id` des deux collections. Perte de l'ordre chronologique d'insertion qu'un `ObjectId` porte implicitement.                                                                                          |

### 3.8 Fiches reconstruites pour les références non résolues

|                         |                                                                                                                                                                                                                                                                                                                                |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **Décision**            | Créer une fiche minimale (`_id`, `nom`) pour les 16 728 artistes cités par un titre mais absents de `artists.csv`, marquée `fiche_absente: true`                                                                                                                                                                               |
| **Ce qui a tranché**    | 17 % des identifiants d'artistes référencés n'ont pas de ligne dans le fichier source. Sans ces fiches, `$lookup` renvoie un tableau plus court que `nb_artistes`, et chaque pipeline doit gérer le cas. Nous avons préféré rendre l'incomplétude **visible dans les données** plutôt que la découvrir au moment des requêtes. |
| **Ce que ça coûte**     | 17 % de la collection artistes porte des attributs inconnus (`followers` et `popularite` à `null`, `genres` vide). **Toute agrégation sur ces champs doit commencer par `{ $match: { fiche_absente: false } }`**, sinon le dénominateur est faux : `$avg` ignore les `null` mais `$sum: 1` les compte.                         |
| **Alternative écartée** | Laisser les références pendantes. Défendable, mais oblige à se souvenir du problème dans chaque pipeline.                                                                                                                                                                                                                      |

---

## 4. Installation et lancement

### Prérequis

- Python 3.10+
- MongoDB Database Tools (`mongodump`, `mongorestore`) — [téléchargement](https://www.mongodb.com/try/download/database-tools)
- Un cluster MongoDB Atlas M0 (512 Mo)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

`requirements.txt` : `pandas`, `pymongo`, `python-dotenv`

### Configuration

Créer un fichier `.env` à la racine, **jamais versionné** :

```
MONGO_URI=mongodb+srv://<user>:<motdepasse>@<cluster>.mongodb.net/?retryWrites=true&w=majority
```

Autoriser son IP dans Atlas : _Network Access → IP Access List_.

### Chargement des données

Placer `tracks.csv` et `artists.csv` dans `./data/` (dossier non versionnés, voir `.gitignore`).

```powershell
python .\populate.py --dry-run    # comptages, aucune écriture
python .\populate.py              # import réel
```

Le script écrit un `rapport_import.json` contenant les volumes, les anomalies mesurées
et le stockage occupé. Ce fichier est versionné : c'est la trace de l'import.

**Garde-fou de stockage.** Le M0 bloque les écritures à 512 Mo. Le script mesure le
stockage réel après un lot-sonde de 5 000 documents, extrapole le total, et contrôle
à nouveau tous les 5 lots. En cas de dépassement du budget il vide les collections
(remise à zéro) et retente avec un périmètre plus restreint (`PIVOTS_DE_REPLI`).

Toutes les constantes de périmètre et de budget sont regroupées en tête du script.

**Le script ne crée aucun index**, volontairement : la mesure `explain` avant index
fait partie du livrable (§5). Le budget réserve la place nécessaire.

### Lancement du front

Une application Flask dans `webapp/` sert une console CRUD sur les deux collections,
plus un onglet qui affiche cette documentation.

```powershell
pip install -r .\webapp\requirements.txt   # flask, pymongo, python-dotenv
python .\webapp\app.py
```

Puis ouvrir <http://localhost:5000>.

Le serveur lit le **même** `.env` que `populate.py` : `MONGO_URI`, plus `MONGO_DB`
facultatif qui vaut `musique` par défaut. Au démarrage il teste la connexion et
s'arrête en code 1 si Atlas est injoignable.

Quatre vues : _Tableau de bord_, _Artistes_, _Titres_ et _Documentation_.

**L'onglet Documentation** rend ce fichier `README.md`, relu sur disque à chaque
ouverture via `GET /api/readme`. Il n'y a donc aucune copie à régénérer : une
modification du fichier apparaît au rafraîchissement de la page, sans redémarrer Flask.
Le rendu markdown et le diagramme de la §2 reposent sur `marked` et `mermaid` chargés
depuis un CDN, donc un accès internet est requis — ce que la démonstration exige déjà
puisque la base est sur Atlas. Sans CDN la page se replie sur la source markdown brute
plutôt que de rester vide.

---

## 5. Index justifiés et mesurés

### Index 1 — Discographie d'un artiste par ordre chronologique

```javascript
db.titres.createIndex({ artiste_principal_id: 1, "sortie.annee": -1 });
```

Requête servie :

```javascript
db.titres
  .find({ artiste_principal_id: "2d0hyoQ5ynDBnkvAbJKORj" })
  .sort({ "sortie.annee": -1 });
```

_Pourquoi ce composé_ : le préfixe filtre, le suffixe fournit le tri sans étape `SORT`
en mémoire. L'ordre des clés est imposé par la règle ESR (Equality, Sort, Range).

|           | Avant  | Après  |
| --------- | ------ | ------ |
| Execution | 422 ms | < 1 ms |

### Index 2 — Titres les plus populaires d'une année

```javascript
db.titres.createIndex({ "sortie.annee": 1, popularite: -1 });
```

```javascript
db.titres.find({ "sortie.annee": 2015 }).sort({ popularite: -1 }).limit(20);
```

|           | Avant  | Après  |
| --------- | ------ | ------ |
| Execution | 418 ms | < 1 ms |

### Index 3 — Recherche par nom de titre

```javascript
db.titres.createIndex({ nom: "text" });
```

Requête servie :

```javascript
db.titres.find({ $text: { $search: "amour" } });
```

Les deux premières colonnes du tableau ci-dessous mesurent la **même** requête `$regex`,
d'abord sans aucun index sur `nom`, puis avec un index simple `{ nom: 1 }` :

```javascript
db.titres.find({ nom: /amour/i });
```

_Pourquoi un index texte_ : un `$regex` non ancré (`/amour/i`) ne peut utiliser aucun
index et balaye les 586 672 documents.

|           | `$regex` sans index | `$regex` avec index simple | `$text` |
| --------- | ------------------- | -------------------------- | ------- |
| Execution | 577 ms              | 608 ms                     | < 1 ms  |

_Ce que ça coûte_ : un index texte est le plus volumineux de la base (une entrée par
terme). ⬜ Relever sa taille via `db.titres.stats().indexSizes`.

### Index 4 — Toutes les apparitions d'un artiste, featurings inclus

```javascript
db.titres.createIndex({ "artistes.id": 1 });
```

Requête servie :

```javascript
db.titres.find({ "artistes.id": "2d0hyoQ5ynDBnkvAbJKORj" });
```

_Pourquoi en plus de l'index 1_ : l'index 1 ne trouve que les titres où l'artiste est
**principal**. Cet index multikey couvre aussi les featurings.

_Ce que ça coûte_ : index multikey, donc une entrée par élément du tableau, soit environ
1,3 entrée par document. Ne peut pas être combiné avec un tri sur un autre champ aussi
efficacement qu'un index scalaire.

|           | Avant  | Après  |
| --------- | ------ | ------ |
| execution | 653 ms | < 1 ms |
