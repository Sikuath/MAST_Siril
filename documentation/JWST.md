# JWST

> Guide pratique pour rechercher, sélectionner et télécharger les produits du télescope James Webb dans MAST, en vue de leur assemblage et de leur recomposition multibande avec MAST_Siril.

# Guide officiel

https://archive.stsci.edu/missions-and-data/jwst

## Recherche des observations

- Rechercher la cible astronomique dans les archives [MAST](https://archive.stsci.edu/missions-and-data/jwst).
- Identifier les programmes d'observation disponibles.
- Vérifier les instruments utilisés : NIRCam, MIRI, NIRISS ou NIRSpec.
- Privilégier les observations en mode imagerie pour construire des mosaïques photographiques.
- Repérer les filtres disponibles et leur couverture du champ.
- Vérifier si plusieurs observations ou visites couvrent différentes parties de la cible.
- Ne pas supposer que toutes les observations d'un même programme couvrent la même zone du ciel.

## Choix des produits à télécharger

### Produits recommandés

- L'application présélectionne les expositions individuelles publiques
  **`_i2d.fits` de niveau 2**, associées par MAST aux observations cochées.
  Leur nom indique le programme, l'observation, la visite et le groupe.
- Les produits d'association de niveau 3 combinent généralement plusieurs
  expositions ; ils restent disponibles mais ne sont pas présélectionnés.
- Sélectionner des filtres différents couvrant la même région du ciel.
- Télécharger les produits dans des groupes séparés par instrument, observation, visite et filtre.
- Vérifier la liste et confirmer le téléchargement avant de lancer la mosaïque.

## Comprendre les noms de fichiers JWST

Les noms de fichiers JWST permettent d'identifier le programme, l'observation, la visite, le détecteur, le filtre et le type de produit.

### Exemple 1 : produit individuel par détecteur

`jw02739001001_02103_00001_nrcalong_i2d.fits`

| Élément | Signification |
|---|---|
| `jw` | Télescope James Webb |
| `02739` | Numéro du programme d'observation |
| `001` | Numéro de l'observation |
| `001` | Numéro de la visite |
| `02103` | Groupe de visite, séquence parallèle et activité |
| `00001` | Numéro de l'exposition |
| `nrcalong` | Détecteur NIRCam A longue longueur d'onde |
| `i2d` | Image individuelle calibrée et reprojetée de niveau 2 |

Le préfixe `jw02739001001` identifie donc le programme 02739, l'observation 001 et la visite 001.

Les expositions de toutes les visites associées à l'observation MAST cochée
sont retenues si leurs métadonnées satisfont les critères de présélection.

### Exemple 2 : produit d'association

`jw02739-o001_t001_nircam_clear-f200w_i2d.fits`

| Élément | Signification |
|---|---|
| `jw` | James Webb |
| `02739` | Programme |
| `o001` | Observation 001 |
| `t001` | Identifiant de cible défini dans le programme |
| `nircam` | Instrument NIRCam |
| `clear-f200w` | Éléments optiques utilisés |
| `i2d` | Produit image de Stage 3 |

Ce type de produit peut combiner plusieurs expositions et détecteurs associés à une observation.

**Attention :** un produit d'association et un produit individuel par détecteur ne couvrent pas nécessairement la même surface. Vérifier les dimensions et le WCS avant de les utiliser ensemble.

## Vérifications et limites

- Vérifier la présence d'un WCS céleste valide dans chaque FITS.
- Contrôler les dimensions, l'échelle angulaire et les coordonnées de référence.
- Vérifier le recouvrement réel des images : des centres célestes proches ne garantissent pas des champs identiques.
- Les filtres différents peuvent avoir des échelles et dimensions différentes.
- Une reprojection sur une grille WCS commune peut être nécessaire avant la recomposition.
- Les produits `_i2d.fits` sont déjà calibrés : ne pas leur appliquer un prétraitement classique de calibration astrophotographique.
- Conserver les filtres séparés jusqu'à l'étape de reprojection.
- Les coefficients de recomposition servent à la pondération visuelle et ne constituent pas une calibration photométrique.
- Vérifier les unités physiques, notamment `BUNIT`, avant de combiner les images.

## Règle de sélection rapide

Pour réaliser une première mosaïque multibande JWST :

1. Rechercher une cible dans MAST.
2. Choisir les observations NIRCam ou MIRI en mode imagerie.
3. Sélectionner plusieurs filtres complémentaires.
4. Vérifier les expositions individuelles `_i2d.fits` présélectionnées.
5. Vérifier leur couverture céleste.
6. Télécharger les produits dans des dossiers séparés par programme, observation, visite et filtre.
7. Utiliser MAST_Siril pour construire les mosaïques et préparer la recomposition multibande.