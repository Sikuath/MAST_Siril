# ROMAN
> Guide pratique pour le télescope spatial Nancy Grace Roman.

## Rechercher les bons fichiers

1. Dans **Recherche MAST**, choisissez **Roman**, saisissez une cible ou des coordonnées, puis lancez la recherche.
2. Privilégiez l'instrument **WFI** (Wide Field Instrument) en mode imagerie.
3. Sélectionnez trois filtres différents pour obtenir une image couleur.

**Filtres disponibles :**

`F062`, `F087`, `F106`, `F129`, `F146`, `F158`, `F184`, `F213`.

Les produits Grism, Prism et Dark ne sont pas destinés à l'imagerie classique.

## Images scientifiques à cocher avant le téléchargement

1. Chargez les produits et privilégiez :
   - `_cal.asdf` : images calibrées individuelles.
   - `_coadd.asdf` : images mosaïquées et combinées.

2. Vérifiez la sélection avant le téléchargement.

3. Les fichiers ASDF sélectionnés sont automatiquement convertis en FITS par MAST_Siril. Les fichiers originaux sont conservés.

**À retenir :**
- `_cal` : produit calibré, adapté à la création de mosaïques.
- `_coadd` : produit déjà assemblé, pouvant être combiné avec d'autres mosaïques.
- Les fichiers FITS convertis sont directement exploitables dans MAST_Siril.

**Important :** conservez les fichiers ASDF à côté des FITS convertis. Ils contiennent notamment les informations de calibration photométrique nécessaires au traitement.

## Guides officiels

- [Documentation Roman – STScI](https://roman-docs.stsci.edu/)
- [Guide de démarrage MAST Roman](https://outerspace.stsci.edu/spaces/Roman/pages/473858394/Quick+Start+Guide)
- [Produits scientifiques WFI](https://roman-docs.stsci.edu/data-handbook/wfi-data-levels-and-products)