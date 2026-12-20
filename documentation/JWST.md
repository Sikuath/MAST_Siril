# JWST

> Guide pratique pour rechercher, sélectionner et télécharger les produits du télescope James Webb dans MAST, en vue de leur assemblage et de leur recomposition multibande avec MAST_Siril.

# Guide officiel

https://archive.stsci.edu/missions-and-data/jwst

## Rechercher les bons fichiers



1. Dans **Recherche MAST**, choisissez **JWST**, saisissez une cible ou des
   coordonnées, puis lancez la recherche.
2. Cochez les observations voulues et choisissez une **zone de référence** dans
   **Couverture des filtres**. Les empreintes affichées sont des estimations
   MAST au niveau des observations, pas des fichiers FITS.

Privilégier l'instrument NIRCAM/IMAGE
Sélectionner des fichiers avec 3 filtres différents.

## Images scientifiques FITS disponibles

3. Chargez les produits. L’application présélectionne les expositions
   individuelles publiques `_i2d.fits` de niveau 2 associées par MAST aux
   observations cochées et recoupant la référence. Vérifiez et ajustez la
   sélection : d’autres produits d’imagerie compatibles peuvent être choisis
   manuellement.
4. Téléchargez les fichiers sélectionnés.

## Créer des mosaïques et des palettes

- Dans **Mosaïques**, indiquez le dossier des images et, au besoin, un
  dossier de sortie. Si des images HST ou Roman sont aussi détectées,
  sélectionnez JWST avant de lancer le traitement ; sinon, il démarre automatiquement.
  L’application recherche récursivement les fichiers
  `_i2d.fits` valides et les assemble par cible, instrument, filtre, mode et
  unité. Les modes spectroscopiques sont ignorés. Par défaut, les mosaïques et
  leurs cartes d’empreinte sont enregistrées dans `MOSAICS_JWST`. Un dossier de
  sortie personnalisé reçoit directement les résultats. Pendant le traitement,
  un graphique affiche l’activité CPU du processus JWST : 100 % correspond à
  un cœur logique ; plusieurs cœurs peuvent dépasser 100 %. Le GPU n’est pas mesuré.
  Les images et tableaux de travail utilisent des fichiers temporaires sur
  disque pour limiter la RAM ; configurez le dossier temporaire dans
  **Configuration** et prévoyez de l'espace libre. La RAM n'est pas strictement limitée.
- Dans **Recomposition et palettes**, sélectionnez trois mosaïques dans l’ordre
  des longueurs d’onde courte, moyenne et longue, alignez-les puis enregistrez
  les couches FITS. Les palettes produisent une image en fausses couleurs.
