# JWST
> Guide pratique pour le télescope James Webb.

## Rechercher les bons fichiers

1. Dans **Recherche MAST**, choisissez **JWST**, saisissez une cible ou des coordonnées, puis lancez la recherche.
2. Privilégiez l'instrument **NIRCam** en mode **IMAGE**.
3. Sélectionnez de préférence des fichiers de type `_i2d.fits`.
4. Choisissez trois filtres différents pour obtenir une image couleur.

## Images scientifiques à cocher avant le téléchargement

1. Pour chaque filtre, sélectionnez les fichiers correspondant à une même observation et à une même visite.

   Exemple : `jw02739001001` pour le fichier :

   `jw02739001001_02105_00002_nrcb3_i2d.fits`

2. La partie `nrcb3` identifie le détecteur utilisé.

3. Vérifiez que tous les détecteurs disponibles pour chaque filtre sont sélectionnés afin de couvrir au mieux le champ observé.

4. Téléchargez les fichiers sélectionnés.

## Caméra JWST – NIRCam

NIRCam possède 10 détecteurs répartis en deux modules et deux canaux spectraux.

**Canal Short Wave (SW) – 0,6 à 2,3 µm**

- Module A : `nrca1`, `nrca2`, `nrca3`, `nrca4`
- Module B : `nrcb1`, `nrcb2`, `nrcb3`, `nrcb4`

**Canal Long Wave (LW) – 2,4 à 5 µm**

- Module A : `nrcalong`
- Module B : `nrcblong`

## Guide officiel

[Documentation JWST – MAST / STScI](https://archive.stsci.edu/missions-and-data/jwst)