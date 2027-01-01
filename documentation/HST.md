# HST
> Guide pratique pour le télescope spatial Hubble.

## Rechercher les bons fichiers

1. Dans **Recherche MAST**, choisissez **HST**, saisissez une cible ou des coordonnées, puis lancez la recherche.
2. Privilégiez les instruments :
   - **WFC3/UVIS** : imagerie haute résolution.
   - **ACS/WFC** : champ plus large, idéal pour les mosaïques.
3. Dans **Couverture des filtres**, choisissez une zone de référence et sélectionnez trois filtres différents.

## Images scientifiques à cocher avant le téléchargement

1. Chargez les produits et privilégiez les fichiers `_drz.fits` (ACS/WFC et WFC3/UVIS).
2. Sélectionnez les fichiers correspondant aux filtres souhaités.
3. Vérifiez que les images couvrent bien la zone observée.
4. Téléchargez les fichiers sélectionnés.

Un produit partagé entre plusieurs observations n'est téléchargé qu'une fois.
Pour l'assemblage, les fichiers `_drz` et `_drc` doivent contenir une carte
`WHT` compatible ; ceux qui n'en ont pas sont signalés et ignorés. Les doublons
et certaines images issues d'expositions déjà représentées sont également
écartés. Consultez le terminal pour connaître les fichiers retenus ou ignorés.

**Exemple de fichier :** `ibdz14040_drz.fits`

- `ibdz14040` : nom racine du produit HST.
- `_drz` : image calibrée et corrigée géométriquement avec Drizzle.
- `.fits` : format astronomique FITS.

**À retenir :**
- `_drz` : image calibrée et combinée ou traitée individuellement.
- `_drc` : produit similaire, avec correction de la contamination par les pixels affectés par les rayons cosmiques.
- `_flt` et `_flc` : expositions individuelles calibrées, moins pratiques pour créer directement des mosaïques.

## Guide officiel

[Documentation HST – MAST / STScI](https://archive.stsci.edu/missions-and-data/hst)