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

### 3.7 Fiches reconstruites pour les références non résolues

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

### Sauvegarde et restauration

`admin.py` porte les opérations d'administration. Le même code sert en ligne de
commande et derrière les boutons de l'onglet _Administration_ du front.

```powershell
python .\admin.py etat          # comptages, stockage, quota, cible de restauration
python .\admin.py outils        # versions de mongodump et mongorestore
python .\admin.py sauvegarder   # mongodump vers backups/
python .\admin.py lister        # sauvegardes disponibles
python .\admin.py restaurer     # mongorestore vers l'instance de contrôle
python .\admin.py nettoyer      # supprime la base de contrôle

# DESTRUCTIF : écrase une collection du cluster du rendu
python .\admin.py restaurer-production --collection artistes --confirmer "ECRASER LA PRODUCTION"
```

Les dumps vont dans `backups/`, **jamais versionné** (voir `.gitignore`) : la base
complète compressée pèse 75,7 Mo, produits en 28 s.

#### La restauration ne va pas sur le cluster du rendu

Elle écrit sur une **instance distincte** — `MONGO_URI_RESTAURATION`, par défaut le
MongoDB local — dans la base `musique_restore`. Un garde-fou refuse l'opération si
`MONGO_URI_RESTAURATION` désigne le cluster de production.

Ce n'est pas un contournement, c'est le scénario réel d'une reprise après sinistre :
on ne restaure pas une sauvegarde par-dessus la base qu'on cherche à sauver.

#### La référence de vérification est le dump, pas la base de production

C'est le point le moins évident du livrable, et il vient d'une erreur que nous avons
faite. Notre première version comparait la copie restaurée à la base **vivante** sur
Atlas. Conséquence : dès qu'on créait un artiste depuis l'onglet _Artistes_, la
restauration suivante était déclarée non conforme — alors que le dump s'était
restauré parfaitement. Ce n'était pas la restauration qui échouait, c'était la
référence qui bougeait.

Chaque sauvegarde écrit donc un `sauvegarde.json` dans son dossier, qui fige ce que le
dump contient : les comptages annoncés par `mongodump` lui-même et les noms d'index
lus dans les fichiers `.metadata.json.gz`. La vérification porte sur trois critères
distincts :

| Critère                 | Ce qu'il prouve                                                                    |
| ----------------------- | ---------------------------------------------------------------------------------- |
| Écritures sans perte    | `mongorestore` annonce 0 échec, et la copie contient bien ce qu'il dit avoir écrit |
| Fidélité au dump        | la copie contient exactement les comptages et index enregistrés à la sauvegarde    |
| Dérive de la production | écart entre la base actuelle et la sauvegarde — **information, jamais un échec**   |

Un dump antérieur à l'ajout du manifeste reste vérifiable sur le premier critère :
la fidélité est alors rapportée comme _non vérifiable_ plutôt que supposée bonne.

Résultat mesuré :

|            | Dump                       | Copie restaurée (locale)                 |
| ---------- | -------------------------- | ---------------------------------------- |
| `artistes` | 81 776 documents, 1 index  | 81 776 documents, 1 index                |
| `titres`   | 586 672 documents, 5 index | 586 672 documents, 5 index               |
| Durée      | 22,6 s pour le mongodump   | 12,5 s pour 668 448 documents            |
| Occupation | 75,7 Mo compressés         | 90 à 190 Mo selon le moment de la mesure |

Les index sont reconstruits à la restauration : le dump embarque leurs définitions.

L'occupation de la copie n'est **pas** un chiffre stable : trois mesures successives
juste après restauration ont donné 88, 189 puis 109 Mo. `storageSize` reflète l'état
des fichiers WiredTiger à l'instant de la lecture, pas une taille logique. C'est la
conformité des comptages et des index qui fait la preuve, pas l'occupation.

#### Pourquoi pas une base de contrôle sur le même cluster

Nous avons essayé, deux fois, et les deux échecs sont instructifs.

1. **Avec reconstruction des index.** Le cluster est passé de 230 Mo à 513 Mo alors
   que 23 % des titres seulement étaient écrits : quota dépassé, **écritures
   bloquées**. `mongorestore` crée les index avant d'insérer, et une construction
   incrémentale fragmente bien plus que l'index compact issu d'un chargement en masse.
2. **Avec `--noIndexRestore`.** Échec au même endroit, à 133 000 titres. `dbStats`
   n'annonce que 230,5 Mo et **0 Mo d'espace libre récupérable**, mais Atlas facturait
   déjà 512 Mo : l'espace des bases supprimées n'est pas rendu au volume, et `compact`
   est interdit sur un tier partagé.

Conséquence à retenir : **la marge affichée par `admin.py etat` est un plafond
optimiste, pas une garantie.** La seule mesure fiable du quota est celle d'Atlas.

#### Restaurer vraiment en production, au niveau collection

Restaurer la base entière sur le M0 est impossible (voir ci-dessus). Restaurer **une
collection** l'est : `artistes` pèse 9,8 Mo. C'est ce qui permet de répondre par une
démonstration à la question « votre sauvegarde restaure-t-elle vraiment en
production ? », au lieu d'avouer une restauration jamais testée sur la cible réelle.

L'opération est **destructive** : `mongorestore --drop` supprime la collection vivante
avant de la réécrire. Elle est disponible en ligne de commande et dans l'onglet
_Administration_, dans un panneau séparé et signalé comme tel.

Trois garde-fous, dans cet ordre :

| Garde-fou              | Effet                                                                                                                                                                                                                                        |
| ---------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Liste blanche          | seules les collections de `COLLECTIONS_RESTAURABLES_EN_PRODUCTION` sont acceptées. `titres` en est absente : 130 Mo à réécrire sur un cluster dont on ne sait pas mesurer la place libre, c'est ainsi qu'on a bloqué les écritures deux fois |
| Phrase de confirmation | l'appelant doit fournir `ECRASER LA PRODUCTION` mot pour mot. Dans le front, le bouton reste désactivé jusqu'à la frappe exacte. Une case à cocher se clique par réflexe, une phrase se tape                                                 |
| Dump de sécurité       | l'état courant de la collection est sauvegardé dans `backups/_avant_restauration/` **avant** le `--drop`. C'est le seul chemin de retour si la restauration tourne mal                                                                       |

Les trois sont implémentés dans `admin.py`, pas dans le front : la route HTTP se
contente de transmettre, et `admin.py` revalide tout. Un appel direct à l'API sans
la phrase exacte reçoit un 400.

Le périmètre est imposé par `--nsInclude` : une seule collection, jamais la base.

#### Suivi des opérations dans l'interface

Les opérations sont **synchrones** : la requête HTTP dure le temps de l'outil, 24 s pour
un `mongodump`, ~13 s pour une restauration. Le panneau _Journal_ affiche donc, dès le
clic, une ligne de lancement et un chrono qui s'incrémente, et la page défile jusqu'à lui.
Sans ça, on ne sait pas si l'action est partie — les boutons sont dans la barre du haut,
le journal en bas de page.

La progression chiffrée vient d'un endpoint **sans état** :
`GET /api/admin/progression?operation=...`. Aucun dictionnaire de tâches, aucun thread à
suivre côté serveur : on lit des grandeurs qui bougent d'elles-mêmes.

| Opération                  | Grandeur observée                                             |
| -------------------------- | ------------------------------------------------------------- |
| Sauvegarde                 | taille du dossier de dump, créé avant que `mongodump` démarre |
| Restauration               | comptages de `musique_restore` qui se remplissent             |
| Restauration en production | comptage de la collection écrasée                             |

Deux conséquences à assumer. D'une part le sondage ne sait pas qu'une opération a
échoué : il observe, il ne suit pas. D'autre part la première valeur relevée n'est
jamais affichée, parce qu'au début d'une restauration l'ancienne copie est encore
complète et on afficherait 100 % pendant les secondes qui précèdent le `--drop`. La
progression n'apparaît donc qu'une fois qu'elle a bougé ; le chrono, lui, part de zéro.

Mesuré pendant une restauration : 22,7 % → 42,3 % → 63,4 % → 82,8 % → 100 %. Et pendant
qu'un dump bloque sa propre requête, `GET /api/admin/etat` répond en 0,35 s : Flask sert
bien les sondages en parallèle (`threaded` est actif par défaut).

#### Aucun identifiant n'est jamais affiché

L'URI de production contient le mot de passe. Toute sortie de `mongodump` /
`mongorestore` traverse un masquage avant d'être journalisée ou renvoyée au
navigateur, y compris sur les erreurs inattendues. C'est indispensable : la
soutenance est un enregistrement d'écran continu.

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
terme).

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

---

## 6. Faiblesses assumées

Nommées ici volontairement, avant qu'on nous les trouve.

**La restauration ne tient pas sur le cluster du rendu.** Restaurer une copie de
contrôle sur le M0 lui-même est impossible, et nous l'avons mesuré deux fois plutôt
qu'une. Avec reconstruction des index, le cluster passe de 230 Mo à 513 Mo pour 23 %
des titres seulement : quota dépassé, écritures bloquées. Avec `--noIndexRestore`,
échec au même endroit à 133 000 titres, parce que `dbStats` annonce 230,5 Mo et
0 Mo d'espace récupérable quand Atlas facture déjà 512 Mo : l'espace des bases
supprimées n'est pas rendu au volume et `compact` est interdit sur un tier partagé.

La restauration va donc sur une instance distincte, ce qui est de toute façon le
scénario réel d'une reprise après sinistre. Ce que ça coûte : la conformité est
démontrée ailleurs que sur la cible de production, et nous ne pouvons pas prouver
qu'un écrasement de `musique` par son propre dump aboutirait. Sur un M10, la question
ne se poserait pas.

**La marge de stockage que nous affichons est optimiste.** `admin.py etat` additionne
les `dbStats` du cluster, or Atlas facture sensiblement plus. Le chiffre sert à repérer
une dérive, pas à décider qu'une écriture de 200 Mo passera. La seule mesure fiable
est celle de l'interface Atlas.

**Écrire est lent sur le M0.** La même restauration prend 12,4 s en local pour 668 448
documents, contre plus de dix minutes sur le M0 pour en écrire un cinquième. Le tier
gratuit convient à la lecture et à la démonstration, pas à un chargement répété.
