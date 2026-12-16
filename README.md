# MAST Siril Explorer

Application web Streamlit pour rechercher des observations astronomiques dans
MAST (Mikulski Archive for Space Telescopes), télécharger leurs produits FITS
et lancer des scripts Siril en mode console.

## Fonctionnalités

- Recherche d’une cible par nom résolu par MAST ou par coordonnées en degrés
  (`RA, DEC`).
- Recherche MAST en tâche de fond, avec possibilité d’annuler une recherche en
  cours.
- Filtrage des observations par mission : JWST, Roman, HST, Euclid, Spitzer,
  GALEX, TESS, Kepler, Chandra, XMM ou FUSE, ainsi qu’une option « Toutes ».
- Galerie de previews MAST légères, distinctes des fichiers scientifiques.
- Sélection et téléchargement des produits `SCIENCE` FITS des observations
  `IMAGE` de niveau de calibration 2 ou 3. Les fichiers sont classés par score
  de préférence de leur mission et sont à sélectionner manuellement.
- Règles de sélection JWST dans
  [`telescope/JWST/download_JWST.py`](./telescope/JWST/download_JWST.py).
  Les règles des autres missions restent dans
  [`core/dictionary.py`](./core/dictionary.py).
- Vérification des fichiers FITS téléchargés et organisation par cible, mission
  et identifiant d’observation.
- Exécution en arrière-plan d’un script Siril `.ssf`, avec affichage de sa
  sortie dans l’application.

## Prérequis

- Python 3
- Siril 1.4.5 avec son exécutable console (`siril-cli`)
- Une connexion Internet pour accéder aux services MAST

L’application et le traitement des mosaïques utilisent les dépendances de
[`requirements.txt`](./requirements.txt).

## Installation et démarrage

Depuis la racine du dépôt, créez un environnement virtuel et installez les
dépendances Python :

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Sous Windows, activez l’environnement avec `.venv\Scripts\activate`.

Configurez ensuite Siril (voir la section suivante), puis démarrez l’application :

```bash
streamlit run app.py
```

Streamlit affiche l’adresse locale à ouvrir dans un navigateur.

## Configuration de Siril

Le fichier [`config.json`](./config.json) définit le chemin de l’exécutable et
les arguments à lui passer. La configuration fournie utilise Flatpak sous Linux :

```json
{
  "siril_path": "/usr/bin/flatpak",
  "siril_args": ["run", "--command=siril", "org.siril.Siril"]
}
```

Si `siril-cli` est installé directement et accessible dans le `PATH`, vous
pouvez utiliser :

```json
{
  "siril_path": "siril-cli",
  "siril_args": []
}
```

Adaptez `siril_path` et `siril_args` à votre installation. L’application vérifie
la disponibilité de Siril depuis la page **Traitement Siril**.

## Utilisation

### Recherche et téléchargement

Dans **Recherche MAST** :

1. Saisissez un nom de cible (par exemple `M16`) ou des coordonnées sous la
   forme `RA, DEC` en degrés (par exemple `274.7, -13.8`).
2. Choisissez une mission et un rayon de recherche, puis lancez la recherche.
   Le bouton **Arrêter la recherche MAST** permet de l’annuler pendant son
   exécution.
3. Sélectionnez les observations d’images de niveau de calibration 2 ou 3 et
   chargez leurs produits associés.
4. Consultez la galerie de previews, puis cochez les images scientifiques FITS
   souhaitées et téléchargez-les. Le score supérieur indique une préférence
   configurée pour la mission ; c’est une heuristique de classement, pas une
   mesure de qualité scientifique. Les previews ne sont pas les fichiers
   scientifiques utilisés pour les mosaïques. Pendant le téléchargement,
   **Arrêter le téléchargement** interrompt la sélection : les fichiers déjà
   terminés restent disponibles et le fichier partiel est supprimé. L'arrêt peut
   prendre plusieurs secondes si MAST ne répond pas ; une connexion sans
   réponse pendant 30 secondes est signalée comme une erreur.

Des pages de [documentation par télescope](./documentation/README.md) sont
accessibles dans le bandeau latéral ; certaines restent à compléter.

Par défaut, les fichiers sont enregistrés sous `~/Astro/MAST`, dans une
arborescence `cible/mission/observation`. Le dossier de téléchargement peut être
modifié dans le formulaire. Un produit déjà présent et valide n’est pas
téléchargé à nouveau.

La recherche et le téléchargement MAST utilisent le code commun à toutes les
missions. Les critères JWST de choix des produits et les scores des instruments
et des fichiers sont regroupés dans `telescope/JWST/download_JWST.py` ; les
critères généraux restent communs. Les paramètres de recherche sont pour
l'instant identiques pour les différentes missions.

### Mosaïques JWST

Dans **Mosaïques JWST** (barre latérale), indiquez le dossier contenant les
images et, si besoin, un dossier de sortie. L’application recherche
récursivement les fichiers JWST `_i2d.fits` et produit des mosaïques par cible,
instrument, filtre, mode et unité. Une barre de progression suit l’analyse et
l’assemblage. Un terminal affiche la dernière ligne et permet de remonter dans
l’historique du script.

Le script autonome
[`telescope/JWST/JWST_Mosaic.py`](./telescope/JWST/JWST_Mosaic.py) peut aussi
être lancé directement :

```bash
python telescope/JWST/JWST_Mosaic.py ~/Astro/MAST
```

Il écrit les mosaïques dans le sous-dossier `MOSAICS` ; l'option `--output`
permet de choisir un autre dossier. Le rapport final est affiché dans le
terminal, sans créer de fichier de rapport. Le traitement n'est pas lancé
automatiquement après le téléchargement.

### Traitement Siril

Dans **Traitement Siril**, sélectionnez un script `.ssf`, indiquez un dossier
de travail existant puis lancez son exécution. Le script est limité à 1 Mo,
s’exécute avec l’interface console de Siril, et sa sortie est affichée dans
l’application. Les scripts temporaires sont placés dans le sous-dossier
`.siril_scripts` du dossier de travail.

Les données provenant de MAST sont souvent déjà calibrées : vérifiez le contenu
du script et les étapes de prétraitement avant de l’exécuter.

## Technologies

- Python
- [Streamlit](https://streamlit.io/)
- [MAST](https://mast.stsci.edu/)
- [Siril](https://siril.org/)
- FITS

## État du projet

Le projet est en cours de développement.
