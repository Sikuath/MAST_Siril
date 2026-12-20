# ROMAN

> Guide pratique pour rechercher, sélectionner et télécharger les produits du télescope James Webb dans MAST, en vue de leur assemblage et de leur recomposition multibande avec MAST_Siril.

# Guide officiel

https://archive.stsci.edu/missions-and-data/roman

## Rechercher les bons fichiers

Dans **Recherche MAST**, sélectionnez Roman, recherchez une cible et cochez
les observations d'imagerie, puis chargez leurs produits. L'application propose
les images scientifiques WFI calibrées `_cal.asdf` et les mosaïques
`_coadd.asdf` disponibles, ainsi que les images FITS déjà prises en charge.
Le catalogue des filtres WFI d'imagerie reconnaît F062, F087, F106, F129,
F146, F158, F184 et F213. Ce sont des bandes photométriques larges ; aucune
cible chimique dédiée ne leur est attribuée dans le catalogue.
Lorsque l'observation fournit directement le lien vers une image ASDF, seule
cette image principale est proposée et sa taille peut être inconnue avant le
téléchargement.
Les produits ASDF non calibrés et les cartes de segmentation ne sont pas
retenus. Vérifiez la sélection avant le téléchargement.

La taille annoncée par MAST et la signature ASDF sont contrôlées ; cette
vérification ne valide pas le contenu scientifique. Chaque image ASDF est
ensuite convertie automatiquement en FITS dans le même dossier, sans supprimer
l'original. Les conversions sont effectuées une à une, y compris pendant un
téléchargement parallèle. Un échec est signalé et l'ASDF reste disponible.

Le FITS contient l'image scientifique dans son extension principale, ses
unités et les métadonnées d'instrument et de filtre disponibles. Le WCS Roman
est approché en FITS : une grille de contrôle doit présenter une erreur
inférieure ou égale à 0,1 pixel, mesurée dans les coordonnées FITS. Cette
mesure échantillonnée n'est pas une garantie pour chaque pixel. L'erreur
maximale mesurée figure dans `GWERRPX`. Les tableaux de qualité et
d'incertitude ne sont pas transférés : conservez l'ASDF pour les analyses
scientifiques. La conversion ne modifie pas les valeurs de l'image.

Un FITS existant n'est jamais écrasé ; s'il provient déjà de la même conversion
et que ses sommes de contrôle sont valides, il est réutilisé. Il faut prévoir
de l'espace disque pour les deux fichiers. Les FITS produits peuvent être
ouverts dans Siril et assemblés dans la page **Mosaïques**. Siril peut
normaliser les valeurs à l'ouverture ;
ses statistiques peuvent afficher `nan` pour les images contenant des pixels
sans données.

Pour convertir manuellement un fichier déjà téléchargé depuis la racine du
projet :

```bash
python telescope/ROMAN/convert_ROMAN.py chemin/image_cal.asdf
```

## Créer des mosaïques

Dans **Mosaïques**, sélectionnez le dossier contenant les fichiers Roman
convertis. La détection reconnaît uniquement les FITS `_cal.fits` et
`_coadd.fits` marqués `ROMCONV` et `TELESCOP=ROMAN` par le convertisseur de
l’application. Les images sont regroupées séparément par type de produit,
cible (ou identifiant du produit si la cible manque), instrument, détecteur,
filtre et unité. Les sorties et cartes d’empreinte sont enregistrées par défaut
dans `MOSAICS_ROMAN`.

Les produits `_coadd` de MAST sont déjà des mosaïques Roman. Ils peuvent être
réassemblés entre eux, mais restent toujours séparés des expositions `_cal`.
Les fichiers d’autres formats ou non convertis sont ignorés.

Les observations de mise en service peuvent présenter des limitations :
consultez le [guide MAST Roman](https://outerspace.stsci.edu/spaces/Roman/pages/473858394/Quick+Start+Guide)
et la [description officielle des produits WFI](https://roman-docs.stsci.edu/data-handbook/wfi-data-levels-and-products).
