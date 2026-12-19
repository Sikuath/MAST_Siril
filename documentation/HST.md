# HST

> Guide pratique pour rechercher, télécharger et assembler des images du
> télescope spatial Hubble depuis MAST.

# Guide officiel

https://archive.stsci.edu/missions-and-data/hst

## Rechercher et télécharger

Dans **Recherche MAST**, choisissez **HST**, recherchez une cible ou des
coordonnées, sélectionnez les observations voulues et chargez leurs produits.
Les produits FITS calibrés et combinés sont classés avant les expositions
individuelles ; vérifiez la sélection avant le téléchargement.

## Créer des mosaïques

Dans **Mosaïques**, indiquez le dossier des images et, au besoin, un dossier
de sortie. Si des images JWST sont aussi détectées, sélectionnez HST avant de
lancer le traitement ; sinon, il démarre automatiquement. Le traitement
recherche récursivement les produits `_drc.fits`,
`_drz.fits`, `_flc.fits` et `_flt.fits`. Chaque type de produit est assemblé
séparément, par cible, instrument, détecteur, filtre et unité. Les extensions
scientifiques `SCI` valides sont lues avec leur WCS ; pour les produits à
plusieurs détecteurs, les extensions sont incluses individuellement. Les
mosaïques et cartes d’empreinte sont enregistrées par défaut dans `MOSAICS_HST`.
Un dossier de sortie personnalisé reçoit directement les résultats.
Pendant le traitement, un graphique affiche l’activité CPU du processus HST :
100 % correspond à un cœur logique ; plusieurs cœurs peuvent dépasser 100 %.
Le GPU n’est pas mesuré.

Les produits `_drc` et `_drz` sont déjà corrigés et combinés ; `_flc` et `_flt`
sont des expositions calibrées individuelles. Les deux familles ne sont jamais
mélangées dans une même mosaïque. Vérifiez les unités et les filtres avant
d’interpréter les résultats.

Dans **Recomposition et palettes**, le préréglage **Hubble (SHO)** reprend les
coefficients d’Astro Studio : rouge = 0,8 × bande longue + 0,2 × moyenne,
vert = 0,7 × moyenne + 0,3 × courte et bleu = bande courte. C’est un mélange
inspiré de SHO ; les filtres HST choisis ne correspondent pas forcément aux
raies SII, Hα et OIII.
À l’export, les couches sont nommées automatiquement avec le télescope et l’objet
de la mosaïque de référence (par exemple `HST_HH901_R.fit` et `HST_HH901_L.fit`).
