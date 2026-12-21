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

## Rechercher les bons fichiers

1. Dans **Recherche MAST**, choisissez **HST**, saisissez une cible ou des
   coordonnées, puis lancez la recherche.
2. Cochez les observations voulues et choisissez une **zone de référence** dans
   **Couverture des filtres**. Les empreintes affichées sont des estimations
   MAST au niveau des observations, pas des fichiers FITS.

Privilégier les instruments : WFC3/UVIS (imagerie en haute résolution) et ACS/WFC (grandes mosaïques).
Sélectionner des fichiers avec 3 filtres différents.

## Images scientifiques FITS disponibles

3. Chargez les produits en privilégiant les produits DRZ de type `_drz.fits`.
4. Téléchargez les fichiers sélectionnés.

Exemple : **`ibdz14040_drz.fits`**.

| Élément | Signification |
|---|---|
| `ibdz14040` | Nom racine (*rootname*) du produit HST. |
| `i` | Instrument WFC3. |
| `bdz` | Code du programme, associé à un identifiant de proposition HST. |
| `14` | Identifiant du groupe d’observations, généralement celui de la visite. |
| `040` | Identifiant du produit d’association ; il ne désigne pas nécessairement une exposition individuelle. |
| `_drz` | Image scientifique calibrée et corrigée géométriquement avec l’algorithme *Drizzle*. |
| `.fits` | Format de fichier astronomique FITS. |

Le code `14` correspond souvent à la visite 14. Pour confirmer l’association
de cet exemple avec la visite `12050_14` et le programme HST 12050, consultez
les métadonnées MAST ou l’en-tête FITS : le nom seul ne donne pas directement
le numéro de proposition à cinq chiffres.

Un produit `_drz` dispose normalement d’un repérage céleste WCS et peut
résulter de la combinaison de plusieurs expositions d’une association. Il peut
aussi provenir d’une seule exposition : le suffixe ne suffit pas à déterminer
combien d’images ont été combinées. Dans l’application, les fichiers `_drz`
sont pris en charge pour créer des mosaïques.

Sources : [convention de nommage HST](https://stdatu.stsci.edu/hlsp/ipppssoot.html)
et [AstroDrizzle dans le pipeline HST](https://hst-docs.stsci.edu/drizzpac/chapter-5-drizzlepac-software-package/5-3-astrodrizzle-in-the-pipeline).

## Créer des mosaïques

Dans **Mosaïques**, indiquez le dossier des images et, au besoin, un dossier
de sortie. Si des images JWST ou Roman sont aussi détectées, sélectionnez HST
avant de lancer le traitement ; sinon, il démarre automatiquement. Le traitement
recherche récursivement les produits `_drc.fits`,
`_drz.fits`, `_flc.fits` et `_flt.fits`. Chaque type de produit est assemblé
séparément, par cible, instrument, détecteur, filtre et unité. Les extensions
scientifiques `SCI` valides sont lues avec leur WCS ; pour les produits à
plusieurs détecteurs, les extensions sont incluses individuellement. Les
mosaïques et cartes d’empreinte sont enregistrées par défaut dans `MOSAICS_HST`.
Un dossier de sortie personnalisé reçoit directement les résultats.
Pendant le traitement, un chronomètre et deux graphiques côte à côte affichent
la durée et l’activité CPU et GPU. Pour le CPU du processus, 100 % correspond à
un cœur logique ; plusieurs cœurs peuvent dépasser 100 %. La mesure GPU utilise
NVML et indique l'activité globale de la carte NVIDIA, autres processus compris ;
elle peut être indisponible sans interrompre le traitement.
Les images et tableaux de travail utilisent des fichiers temporaires sur disque
pour limiter la RAM ; configurez le dossier temporaire dans **Configuration**
et prévoyez de l'espace libre, notamment pour la décompression temporaire des
FITS `.gz`. La RAM n'est pas strictement limitée.

Le mode de calcul CPU ou GPU se choisit dans **Configuration**. En mode GPU,
OpenCL en double précision est nécessaire : les poids de bord, l'interpolation
et l'assemblage pondéré sont calculés par blocs sur GPU. Les transformations
WCS ICRS TAN sans distorsion utilisent également le GPU ; les autres WCS sont
calculés sur CPU, avec un message dans le terminal, et l'interpolation reste
sur GPU. Les entrées/sorties restent sur CPU. Si aucun GPU compatible n'est
disponible, le traitement échoue explicitement.

Lors de l'assemblage, les pixels proches des bords des zones valides ont un
poids progressivement réduit sur 5 % du plus petit côté de l'image, avec un
maximum de 256 pixels. Les extensions `WHT` correspondantes servent à exclure
les pixels de poids nul ou invalide ; leurs autres valeurs ne sont pas utilisées
comme poids photométriques. Sans `WHT`, un avertissement est affiché et seuls
les pixels non finis sont exclus : les zéros restent des données valides.
La carte `footprint` contient désormais la somme des poids de bord reprojetés,
et non un nombre d'images. Là où une seule image contribue, son intensité reste
inchangée. Cette atténuation ne corrige ni un mauvais alignement ni les écarts
de fond et ne garantit pas la disparition de tous les raccords.

Les produits `_drc` et `_drz` sont déjà corrigés et peuvent être combinés ;
`_flc` et `_flt` sont des expositions calibrées individuelles. Les deux familles
ne sont jamais mélangées dans une même mosaïque. Vérifiez les unités et les
filtres avant d’interpréter les résultats.

À l’export, les couches sont nommées automatiquement avec le télescope et l’objet
de la mosaïque de référence (par exemple `HST_HH901_R.fit` et `HST_HH901_L.fit`).