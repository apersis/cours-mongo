# Base NoSQL — Catalogue musical Spotify

Projet final du module *Conception et intégration d'une base de données NoSQL* (MIA4 27.2).
Base MongoDB déployée sur Atlas, modélisée à partir du jeu Kaggle
[Spotify Dataset 1921-2020, 600k+ Tracks](https://www.kaggle.com/datasets/yamaerenay/spotify-dataset-19212020-600k-tracks).

> ⬜ **À compléter** : noms des quatre membres et partie dont chacun est responsable.

| Membre | Partie | Segment vidéo |
|---|---|---|
| ⬜ | Ingestion et modélisation | ⬜ |
| ⬜ | CRUD et gestion d'erreurs | ⬜ |
| ⬜ | Index et mesures | ⬜ |
| ⬜ | Agrégations et visualisation | ⬜ |

---

## 1. Le jeu de données et le périmètre retenu

Deux fichiers CSV : `tracks.csv` (586 672 titres) et `artists.csv` (1 162 095 artistes).
Aucune donnée personnelle : uniquement des métadonnées d'œuvres et d'artistes publics.

### Ce qui est chargé

| | Volume | Commentaire |
|---|---|---|
| Titres | 586 672 | **intégralité** du fichier source |
| Artistes issus du fichier | 81 776 | 7,0 % de `artists.csv` |
| Artistes reconstruits | 16 728 | cités par un titre, absents du fichier |
| **Total artistes** | **98 504** | |
| Références non résolues | 0 | |

### Décision de périmètre

Nous avons chargé **tous les titres**, et **dérivé la collection artistes des identifiants
effectivement référencés** au lieu d'importer le fichier artistes en entier.

*Ce qui a tranché* : sur 1 162 095 artistes du fichier source, seuls 98 504 sont cités par
au moins un titre. Importer les 1 063 591 autres aurait rempli la collection de documents
sans aucune relation, faussant toute agrégation portant sur les artistes et gonflant le
stockage de 100 Mo pour rien.

*Ce que ça coûte* : la collection artistes n'est pas le reflet fidèle du fichier source.
Un titre ajouté ultérieurement peut référencer un artiste absent de notre base, ce qui
exigerait une passe de réconciliation. À l'échelle actuelle nous l'acceptons ; à volume
dix fois supérieur il faudrait industrialiser cette étape.

*Alternative écartée* : restreindre les titres aux artistes actifs après 2010 (310 787 titres,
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
  "sortie": { "date": "1999-11-02T00:00:00Z", "annee": 1999, "precision": "jour" },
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

Une ligne par décision. La colonne *ce que ça coûte* est le cœur du livrable :
aucune décision n'est gratuite.

### 3.1 Titre → Artiste

| | |
|---|---|
| **Cardinalité** | N-N (1 à plusieurs dizaines d'artistes par titre ; jusqu'à plusieurs milliers de titres par artiste) |
| **Décision** | **Référencer**, avec dénormalisation du nom : `artistes: [{ id, nom }]` |
| **Ce qui a tranché** | La requête dominante est l'affichage d'une liste de titres avec le nom de leurs interprètes. Garder le nom dans le titre supprime un `$lookup` sur le chemin le plus fréquent. Garder l'`id` à côté permet la jointure quand les attributs complets de l'artiste sont nécessaires. |
| **Ce que ça coûte** | Le nom d'artiste est dupliqué dans chaque titre : un renommage impose une mise à jour multi-documents (`updateMany` sur `artistes.$[].nom`), non transactionnelle si elle porte sur plusieurs milliers de documents. MongoDB n'offre aucune contrainte d'intégrité : rien n'empêche un `artistes.id` de pointer vers un document supprimé. Nous acceptons cette incohérence potentielle car le jeu est en lecture seule après import. |
| **Alternative écartée** | Ne stocker que les `id` et joindre systématiquement. Économise ~15 octets par artiste par titre, soit environ 6 Mo, au prix d'un `$lookup` sur pratiquement toutes les requêtes de lecture. Le gain de stockage ne valait pas le coût en latence. |

### 3.2 Artiste → Titres (relation inverse)

| | |
|---|---|
| **Cardinalité** | 1-N, **non bornée** |
| **Décision** | **Ne rien embarquer** côté artiste. Pas de tableau `titres` dans le document artiste. |
| **Ce qui a tranché** | Un artiste prolifique du jeu dépasse le millier de titres. Un tableau de sous-documents de cette taille approche la limite des 16 Mo par document, et surtout impose la réécriture du document entier à chaque ajout. C'est l'anti-pattern classique du tableau non borné. |
| **Ce que ça coûte** | Obtenir la discographie d'un artiste exige une requête sur `titres`, donc un index dédié (voir §5, index 1). Sans cet index la requête est un balayage complet de 586 672 documents. |

### 3.3 Genres → Artiste

| | |
|---|---|
| **Cardinalité** | 1-N bornée en pratique (0 à ~10 genres par artiste) |
| **Décision** | **Embarquer** : `genres: []` dans le document artiste. Pas de collection `genres`. |
| **Ce qui a tranché** | Le genre est un attribut descriptif de l'artiste, jamais interrogé pour lui-même : nous ne stockons aucune métadonnée sur un genre (description, genre parent, popularité propre). Une collection séparée n'aurait porté que des chaînes de caractères, donc une jointure pour rien. |
| **Ce que ça coûte** | Aucune vue canonique des genres : la liste s'obtient par agrégation (`$unwind` + `$group`), plus lente qu'un `find` sur une collection dédiée. Un renommage ou une fusion de genres impose une mise à jour multi-documents. Surtout, **le genre n'existe pas au niveau du titre** : toute question métier « quel genre » exige un `$lookup` vers l'artiste. |
| **Alternative écartée** | Remonter les genres sur le titre à l'import. Rejetée parce qu'un titre à plusieurs artistes de genres différents n'a pas de genre défini : nous aurions inventé une donnée absente de la source. |

### 3.4 Features audio : à plat plutôt qu'en sous-document

| | |
|---|---|
| **Décision** | Les 12 features audio sont des **champs de premier niveau**, pas un sous-document `audio: { ... }` |
| **Ce qui a tranché** | Le regroupement n'apportait aucune structure réelle : ce sont 12 colonnes plates rangées dans un tiroir. Nous l'avons mesuré : l'écart de taille BSON est de 12 octets par document, soit 3,5 Mo sur la base entière. Ce n'était donc pas une décision de stockage mais de confort. Les chemins d'index restent courts (`energy` plutôt que `audio.energy`) et les documents sont lisibles tels quels dans Compass. |
| **Ce que ça coûte** | Une projection qui veut exclure l'audio doit énumérer 12 champs. Itérer sur les features en agrégation est impossible via `$objectToArray` : il faut les nommer explicitement, ce qui allonge les pipelines. |

### 3.5 Artiste principal en champ dédié

| | |
|---|---|
| **Décision** | `artiste_principal_id` duplique `artistes[0].id` |
| **Ce qui a tranché** | L'appartenance d'un titre à son artiste principal est la clé de toutes les agrégations par artiste. Un index sur un champ **scalaire** est plus compact et plus efficace qu'un index multikey sur un tableau, qui produit une entrée par élément et interdit certaines optimisations de tri. |
| **Ce que ça coûte** | Redondance interne au document : deux champs doivent rester cohérents. Un artiste crédité en second sur tous ses titres n'apparaît jamais comme principal, ce que le champ `catalogue_complet` signale. |

### 3.6 Identifiant Spotify comme `_id`

| | |
|---|---|
| **Décision** | `_id` = identifiant Spotify (chaîne de 22 caractères), pas d'`ObjectId` |
| **Ce qui a tranché** | Déduplication gratuite à l'import : un doublon est rejeté par l'index unique `_id` (erreur 11000, comptée et ignorée par le script). Économie d'un index unique supplémentaire qui aurait été nécessaire sur un champ `spotify_id`. La jointure `artistes.id → artistes._id` porte directement sur la clé primaire. |
| **Ce que ça coûte** | Clé de 22 octets contre 12 pour un `ObjectId`, répétée dans chaque entrée d'index : environ +7 Mo sur l'index `_id` des deux collections. Perte de l'ordre chronologique d'insertion qu'un `ObjectId` porte implicitement. |

### 3.7 Date de sortie : granularité variable

| | |
|---|---|
| **Décision** | `sortie: { date, annee, precision }` — date normalisée + précision explicite |
| **Ce qui a tranché** | `release_date` mélange trois granularités dans la source : `1998`, `1998-05`, `1998-05-12`. Stocker une `Date` seule aurait fabriqué un faux jour de sortie pour les valeurs imprécises. Le champ `precision` rend l'imprécision visible dans la donnée. `annee` en entier évite un `$year` dans chaque agrégation temporelle. |
| **Ce que ça coûte** | Trois champs pour une information, et une règle à respecter : toute agrégation au mois ou au jour doit filtrer sur `precision`, sinon elle compte des 1ᵉʳ janvier fictifs. ⬜ **À mesurer** : distribution de `sortie.precision` (`db.titres.aggregate([{$group:{_id:"$sortie.precision",n:{$sum:1}}}])`). |

### 3.8 Fiches reconstruites pour les références non résolues

| | |
|---|---|
| **Décision** | Créer une fiche minimale (`_id`, `nom`) pour les 16 728 artistes cités par un titre mais absents de `artists.csv`, marquée `fiche_absente: true` |
| **Ce qui a tranché** | 17 % des identifiants d'artistes référencés n'ont pas de ligne dans le fichier source. Sans ces fiches, `$lookup` renvoie un tableau plus court que `nb_artistes`, et chaque pipeline doit gérer le cas. Nous avons préféré rendre l'incomplétude **visible dans les données** plutôt que la découvrir au moment des requêtes. |
| **Ce que ça coûte** | 17 % de la collection artistes porte des attributs inconnus (`followers` et `popularite` à `null`, `genres` vide). **Toute agrégation sur ces champs doit commencer par `{ $match: { fiche_absente: false } }`**, sinon le dénominateur est faux : `$avg` ignore les `null` mais `$sum: 1` les compte. |
| **Alternative écartée** | Laisser les références pendantes. Défendable, mais oblige à se souvenir du problème dans chaque pipeline. |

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

`requirements.txt` : `pandas`, `pymongo`, `python-dotenv`, plus les dépendances du notebook.

### Configuration

Créer un fichier `.env` à la racine, **jamais versionné** :

```
MONGO_URI=mongodb+srv://<user>:<motdepasse>@<cluster>.mongodb.net/?retryWrites=true&w=majority
```

Vérifier que `.env` figure dans `.gitignore` **et** qu'il n'a jamais été commité :

```powershell
git check-ignore -v .env
git log --all --oneline -- .env    # doit ne rien renvoyer
```

Autoriser son IP dans Atlas : *Network Access → IP Access List*.

### Chargement des données

Placer `tracks.csv` et `artists.csv` dans `./data/` (fichiers non versionnés, voir `.gitignore`).

```powershell
python .\populate_atlas.py --dry-run    # comptages, aucune écriture
python .\populate_atlas.py              # import réel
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

### Occupation attendue

| Poste | Estimation | ⬜ Mesuré |
|---|---|---|
| Données | ~170 Mo | ⬜ |
| Index `_id` | ~19 Mo | ⬜ |
| Index secondaires | ~43 Mo | ⬜ |
| **Total** | **~232 Mo (45 % du quota)** | ⬜ |

---

## 5. Index justifiés et mesurés

⬜ **À compléter après exécution du notebook `notebooks/02_index.ipynb`.**
Chaque ligne exige un `explain("executionStats")` avant et après création.

### Index 1 — Discographie d'un artiste par ordre chronologique

```javascript
db.titres.createIndex({ artiste_principal_id: 1, "sortie.annee": -1 })
```

Requête servie :

```javascript
db.titres.find({ artiste_principal_id: "2d0hyoQ5ynDBnkvAbJKORj" })
         .sort({ "sortie.annee": -1 })
```

*Pourquoi ce composé* : le préfixe filtre, le suffixe fournit le tri sans étape `SORT`
en mémoire. L'ordre des clés est imposé par la règle ESR (Equality, Sort, Range).

| | Avant | Après |
|---|---|---|
| Étape gagnante | ⬜ COLLSCAN | ⬜ IXSCAN |
| `totalDocsExamined` | ⬜ | ⬜ |
| `totalKeysExamined` | ⬜ | ⬜ |
| `executionTimeMillis` | ⬜ | ⬜ |
| Étape `SORT` en mémoire | ⬜ | ⬜ |

### Index 2 — Titres les plus populaires d'une année

```javascript
db.titres.createIndex({ "sortie.annee": 1, popularite: -1 })
```

```javascript
db.titres.find({ "sortie.annee": 2015 }).sort({ popularite: -1 }).limit(20)
```

*Pourquoi* : même logique ESR. ⬜ Vérifier si l'index peut devenir **couvrant** avec une
projection restreinte (`totalDocsExamined` à 0).

| | Avant | Après |
|---|---|---|
| `totalDocsExamined` | ⬜ | ⬜ |
| `executionTimeMillis` | ⬜ | ⬜ |

### Index 3 — Recherche par nom de titre

```javascript
db.titres.createIndex({ nom: "text" })
```

*Pourquoi un index texte* : un `$regex` non ancré (`/amour/i`) ne peut utiliser aucun
index et balaye les 586 672 documents. ⬜ Mesurer le contraste entre les deux approches,
c'est la démonstration la plus parlante.

| | `$regex` sans index | `$regex` avec index simple | `$text` |
|---|---|---|---|
| `totalDocsExamined` | ⬜ | ⬜ | ⬜ |
| `executionTimeMillis` | ⬜ | ⬜ | ⬜ |

*Ce que ça coûte* : un index texte est le plus volumineux de la base (une entrée par
terme). ⬜ Relever sa taille via `db.titres.stats().indexSizes`.

### Index 4 — Toutes les apparitions d'un artiste, featurings inclus

```javascript
db.titres.createIndex({ "artistes.id": 1 })
```

*Pourquoi en plus de l'index 1* : l'index 1 ne trouve que les titres où l'artiste est
**principal**. Cet index multikey couvre aussi les featurings.

*Ce que ça coûte* : index multikey, donc une entrée par élément du tableau, soit environ
1,3 entrée par document. Ne peut pas être combiné avec un tri sur un autre champ aussi
efficacement qu'un index scalaire.

| | Avant | Après |
|---|---|---|
| `totalKeysExamined` | ⬜ | ⬜ |
| `executionTimeMillis` | ⬜ | ⬜ |

---

## 6. Rapport analytique

⬜ **À compléter** — notebook `notebooks/03_agregations.ipynb`, une visualisation par question.

### Q1 — Comment les caractéristiques sonores ont-elles évolué depuis 1921 ?

```javascript
db.titres.aggregate([
  { $match: { "sortie.annee": { $gte: 1921 } } },
  { $group: {
      _id: { $subtract: ["$sortie.annee", { $mod: ["$sortie.annee", 10] }] },
      n: { $sum: 1 },
      energie: { $avg: "$energy" },
      dansabilite: { $avg: "$danceability" },
      acoustique: { $avg: "$acousticness" },
      duree_min: { $avg: { $divide: ["$duree_ms", 60000] } }
  } },
  { $sort: { _id: 1 } }
])
```

Lecture attendue : montée de `energy`, chute de `acousticness`, raccourcissement des
durées sur les dernières décennies. ⬜ Graphe en lignes multiples, axe des décennies.

### Q2 — La musique est-elle devenue plus collaborative ?

```javascript
db.titres.aggregate([
  { $group: {
      _id: { $subtract: ["$sortie.annee", { $mod: ["$sortie.annee", 10] }] },
      total: { $sum: 1 },
      collaboratifs: { $sum: { $cond: [{ $gt: ["$nb_artistes", 1] }, 1, 0] } }
  } },
  { $addFields: { part: { $divide: ["$collaboratifs", "$total"] } } },
  { $sort: { _id: 1 } }
])
```

⬜ Barres empilées ou courbe de part. Exploite directement le tableau `artistes`.

### Q3 — Quels genres concentrent les artistes les plus suivis ?

```javascript
db.artistes.aggregate([
  { $match: { fiche_absente: false, nb_genres: { $gt: 0 } } },
  { $unwind: "$genres" },
  { $group: { _id: "$genres", n: { $sum: 1 }, followers_moy: { $avg: "$followers" } } },
  { $match: { n: { $gte: 50 } } },
  { $sort: { followers_moy: -1 } },
  { $limit: 20 }
])
```

Noter le `$match` initial : sans lui, les 16 728 fiches reconstruites faussent la moyenne.
Le second `$match` écarte les genres trop rares pour être significatifs.

---

## 7. Sauvegarde et restauration

Scripts dans `scripts/`. La restauration est vérifiée **vers une instance locale**, ce qui
prouve l'intégrité du dump sans consommer le quota Atlas.

### Sauvegarde

```powershell
# scripts\backup.ps1
$stamp = Get-Date -Format "yyyyMMdd-HHmm"
mongodump --uri="$env:MONGO_URI" --db=musique --gzip --out="dumps\$stamp"
Get-ChildItem "dumps\$stamp" -Recurse | Measure-Object -Property Length -Sum
```

### Restauration et vérification

```powershell
# scripts\restore.ps1
mongorestore --uri="mongodb://localhost:27017" --gzip `
             --nsFrom="musique.*" --nsTo="musique_restore.*" "dumps\$stamp"

mongosh "mongodb://localhost:27017" --quiet --eval @"
const a = db.getSiblingDB('musique_restore');
print('titres   : ' + a.titres.countDocuments());
print('artistes : ' + a.artistes.countDocuments());
"@
```

⬜ Relever les compteurs et vérifier qu'ils correspondent à `rapport_import.json`.
`--gzip` réduit fortement la taille du dump ; `--nsFrom/--nsTo` évitent d'écraser une base
existante.

---

## 8. Faiblesses assumées

Nommées ici volontairement, avant qu'on nous les trouve.

**17 % des références d'artistes n'existaient pas dans la source.** Corrigé par des fiches
minimales marquées `fiche_absente`, mais leurs attributs restent inconnus. Toute agrégation
sur `followers`, `popularite` ou `genres` doit les exclure. ⬜ Compter les titres concernés.

**Les genres sont absents pour une large part des artistes.** ⬜ Mesurer le taux de
`nb_genres: 0`. Les analyses par genre portent donc sur un sous-ensemble, non sur la base
entière, et ce sous-ensemble n'est pas aléatoire : les artistes documentés sont les plus
connus.

**`popularite` est un instantané non daté.** La valeur reflète l'état de Spotify au moment
de la collecte du jeu (~2020-2021), pas la popularité à la sortie du titre. Comparer la
popularité d'un titre de 1960 et d'un titre de 2019 compare deux mesures faites au même
moment sur des œuvres d'âges différents. Nous l'utilisons pour classer à l'intérieur d'une
année, jamais pour comparer des époques.

**Les features audio sont des scores algorithmiques opaques.** `danceability` ou `valence`
sont produits par un modèle Spotify non documenté et non reproductible. Nous en analysons
les tendances, pas les valeurs absolues.

**Aucune dimension géographique.** Le jeu ne porte ni pays ni coordonnées, donc pas d'index
géospatial. Un enrichissement par MusicBrainz (licence CC0, zone d'origine des artistes)
serait la voie, au prix d'une réconciliation par nom peu fiable.

**Licence de la source.** Le jeu provient d'un moissonnage de l'API Spotify, ce qui est
toléré en contexte pédagogique mais n'est pas une licence explicite. Une base construite
sur MusicBrainz serait irréprochable de ce point de vue, au prix d'un volume beaucoup plus
lourd à manipuler.

**Passage à l'échelle.** À volume cent fois supérieur (~59 M de titres), ce modèle ne
tiendrait pas en l'état :

- l'index texte sur `nom` deviendrait le poste dominant → basculer sur Atlas Search
- la dénormalisation du nom d'artiste rendrait un renommage impraticable → n'y garder que
  l'`id` et accepter le `$lookup`, ou passer par un cache applicatif
- le `$unwind` sur `genres` à l'échelle du million d'artistes exigerait une collection
  d'agrégats précalculés, rafraîchie par `$merge`
- la dérivation des artistes à l'import devrait devenir un pipeline incrémental

---

## 9. Structure du dépôt

```
.
├── data/                     # CSV source (NON versionnés)
├── dumps/                    # sauvegardes (NON versionnées)
├── notebooks/
│   ├── 01_exploration.ipynb
│   ├── 02_index.ipynb        # explain avant / après
│   └── 03_agregations.ipynb  # + visualisations
├── scripts/
│   ├── backup.ps1
│   └── restore.ps1
├── src/
│   └── crud.py               # les 4 opérations, gestion d'erreurs
├── populate_atlas.py         # import avec garde-fou de stockage
├── rapport_import.json       # trace de l'import (versionné)
├── requirements.txt
├── .env                      # NON versionné
├── .gitignore
└── README.md
```

`.gitignore` minimal :

```
.env
.venv/
data/
dumps/
__pycache__/
*.pyc
.ipynb_checkpoints/
```

---

## 10. Bonus IA

⬜ Au choix, à documenter ici :

- **Recherche vectorielle** (Atlas Vector Search) sur les 12 features audio normalisées,
  pour un « titres similaires ». Décrire le choix de la métrique de distance et la
  normalisation appliquée.
- **Usage de l'IA documenté et critiqué** : prompts utilisés, sortie du modèle, corrections
  apportées, limites constatées. Un journal de prompts sans analyse critique ne vaut rien.
