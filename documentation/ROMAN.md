# ROMAN

> Guide pratique pour rechercher, sélectionner et télécharger les produits du télescope spatial Nancy Grace Roman dans MAST, en vue de leur assemblage et de leur recomposition multibande avec MAST_Siril.

# Guide officiel

https://roman-docs.stsci.edu/

## Rechercher les bons fichiers

1. Dans **Recherche MAST**, choisissez **Roman**, saisissez une cible ou des
   coordonnées, puis lancez la recherche.
2. Cochez les observations d'imagerie voulues et chargez leurs produits.

Privilégier l'instrument WFI.
Sélectionner des fichiers avec 3 filtres différents.

Le catalogue reconnaît les filtres larges du WFI : F062, F087, F106, F129,
F146, F158, F184 et F213. Ils ne sont associés à aucune cible chimique dédiée.
Les fichiers Grism, Prism et Dark ne sont pas retenus.

## Images scientifiques ASDF et FITS disponibles

3. Chargez les produits. L'application propose les images WFI calibrées
   `_cal.asdf`, les mosaïques `_coadd.asdf` et les images FITS déjà prises en
   charge. Lorsque l'observation fournit directement le lien vers une image
   principale, seule cette image est proposée et sa taille peut être inconnue
   avant le téléchargement.
4. Vérifiez la sélection avant le téléchargement. Les produits ASDF non
   calibrés et les cartes de segmentation ne sont pas retenus.

La taille annoncée par MAST et la signature ASDF sont vérifiées ; cette
vérification ne garantit pas la qualité scientifique du contenu. Chaque ASDF
calibré ou mosaïque sélectionné est ensuite converti automatiquement en FITS
dans le même dossier, sans supprimer l'original. Les conversions sont réalisées
une à une, y compris pendant un téléchargement parallèle.

Le FITS contient l'image scientifique dans son extension principale, ses unités
et les métadonnées disponibles de l'instrument et du filtre. Le WCS Roman est
approché : il doit présenter une erreur inférieure ou égale à 0,1 pixel sur une
grille de contrôle dans les coordonnées FITS. Les tableaux de qualité et
d'incertitude ne sont pas transférés ; conservez l'ASDF pour une analyse
scientifique détaillée.

Un FITS existant n'est pas écrasé. S'il provient déjà de la même conversion
et que ses sommes de contrôle sont valides, il est réutilisé. Prévoyez
l'espace disque nécessaire pour conserver à la fois l'ASDF et le FITS.

Pour convertir manuellement un fichier déjà téléchargé depuis la racine du
projet :

```bash
python telescope/ROMAN/convert_ROMAN.py chemin/image_cal.asdf
```

## Créer des mosaïques

- Dans **Mosaïques**, indiquez le dossier contenant les fichiers Roman
  convertis et, au besoin, un dossier de sortie. Si des images HST ou JWST sont
  aussi détectées, sélectionnez Roman avant de lancer le traitement.
- Après la détection et la sélection éventuelle de Roman, les options
  **Optimisation Roman** apparaissent dans la page, avant le bouton de lancement.
  Choisissez la résolution native ou une réduction de 1,5× (haute qualité),
  2× (équilibré, par défaut) ou 3× (léger), puis cliquez sur
  **Lancer le traitement sélectionné**.
  L'estimation affichée concerne le nombre de pixels et la taille float32 non
  compressée, pas la RAM. La grille calculée et une estimation en Mo sont
  également indiquées dans le terminal lors du traitement.
- L'application accepte récursivement les produits `_cal.fits` et
  `_coadd.fits` identifiés par `ROMCONV=True` et `TELESCOP=ROMAN`. Les images
  sont regroupées par type de produit, cible, instrument, filtre et unité,
  y compris entre détecteurs WFI.
- Les sorties et leurs cartes d'empreinte sont enregistrées par défaut dans
  `MOSAICS_ROMAN`. Un dossier de sortie personnalisé reçoit directement les
  résultats.
- Les images et tableaux de travail utilisent des fichiers temporaires sur
  disque pour limiter la RAM ; configurez le dossier temporaire dans
  **Configuration** et prévoyez de l'espace libre. La RAM n'est pas strictement limitée.

La grille de sortie est calculée directement à la résolution choisie, sans
construire de mosaïque native intermédiaire. Les bordures exclusivement non
finies sont exclues de la délimitation ; les zéros restent des données valides.
Les produits d'une même cible et d'un même instrument partagent la même grille
céleste, y compris entre filtres, types de produit et couvertures différentes.
Les pixels sans couverture sont marqués NaN et les empreintes sont conservées.
Des produits de cibles ou d'instruments différents doivent encore être alignés
avant leur composition.

La reprojection par recouvrement sphérique calcule une moyenne surfacique des
pixels valides, sans convertir les données en entiers ; elle peut être plus
lente que l'interpolation. La sortie reste en float32, en `MJy/sr`, avec le WCS,
les métadonnées de groupe et l'historique de calibration. Elle ne remplace pas
les ASDF scientifiques ni leurs cartes de qualité et d'incertitude. Les images
sont rééchantillonnées même à résolution native : leurs valeurs ne sont donc pas
identiques aux données d'origine.

La compression facultative **GZIP2** est sans quantification des flottants :
elle produit un FITS compressé par tuiles dont l'image est dans une extension,
lisible par l'outil de palettes. Elle économise éventuellement de l'espace disque,
mais pas nécessairement de RAM à l'ouverture ou à l'écriture. Les empreintes
sont elles aussi compressées. La taille et le taux de compression réels dépendent
des données ; prévoyez également l'espace des empreintes et fichiers temporaires.
Les ASDF et FITS convertis ne sont pas modifiés ; relancer le traitement peut
en revanche écraser une mosaïque de sortie existante de même nom.

En ligne de commande :

```bash
python telescope/ROMAN/ROMAN_Mosaic.py chemin/images --reduction 2 --gzip2
```

Omettez `--gzip2` pour un FITS non compressé ; `--reduction` accepte `1`,
`1.5`, `2` et `3`. Traitez les bandes ensemble dans le même lancement pour
garantir leur grille commune. Des groupes de même cible, type, instrument et
filtre mais d'unités différentes échouent explicitement pour éviter d'écraser
une sortie du même nom.

Avant l'assemblage, chaque image en `DN/s` est convertie en `MJy/sr` avec son
facteur photométrique Roman enregistré dans l'ASDF d'origine. Celui-ci doit
rester à côté du FITS et correspondre à la conversion. Si la calibration ou
l'ASDF manque ou est invalide, le groupe échoue explicitement. Les images déjà
en `MJy/sr` ne sont pas recalibrées.

Les produits `_coadd` sont déjà des mosaïques Roman. Ils peuvent être assemblés
entre eux, mais restent séparés des expositions `_cal`. Les fichiers d'autres
formats ou non convertis sont ignorés. Les fonds ne sont pas raccordés : des
écarts peuvent rester visibles.

## Créer des palettes

- Dans **Recomposition et palettes**, sélectionnez trois mosaïques dans
  l'ordre des longueurs d'onde courte, moyenne et longue, alignez-les puis
  enregistrez les couches FITS. Les palettes produisent une image en fausses
  couleurs.

Les observations de mise en service peuvent présenter des limitations :
consultez le [guide MAST Roman](https://outerspace.stsci.edu/spaces/Roman/pages/473858394/Quick+Start+Guide)
et la [description officielle des produits WFI](https://roman-docs.stsci.edu/data-handbook/wfi-data-levels-and-products).
