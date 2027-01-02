# Recomposition et palettes

La page **Recomposition et palettes** est la dernière étaoe du workflow.
Le choix **Module de recomposition**, en haut de page, propose trois modules :

- **RVB : canaux mono pour Siril** : trois mosaïques, export de trois fichiers
  `_R`, `_V` et `_B` (décrit ci-dessous) ;
- **LRVB : image couleur** : quatre mosaïques, export d'un seul fichier couleur
  (voir [Module LRVB](#module-lrvb)) ;
- **4 filtres : image couleur** : une couleur par filtre, export d'un seul
  fichier couleur (voir [Module 4 filtres](#module-4-filtres)).

Le module RVB transforme trois mosaïques alignées en
une image couleur en fausses couleurs. Le traitement sert à la visualisation :
il ne constitue pas une calibration photométrique.

## Sélectionner et aligner les canaux

Sélectionnez trois mosaïques et attribuez-les aux **Canal R**, **Canal V** et
**Canal B** (de la plus grande à la plus petite longueur d’onde). Ce choix
revient à l’utilisateur et n’est pas déduit
automatiquement des filtres. La taille des fichiers est affichée dans la liste.
Les mosaïques `_mosaic_REPAIRED.fits` issues du prétraitement sont également
proposées ; leur carte de couverture d'origine est utilisée si elle est présente.
Un tableau présente les filtres détectés dans les en-têtes FITS et, lorsqu’elles
sont connues, des cibles chimiques indicatives. Ces indications ne prouvent pas
la composition de l’image ; certains filtres de pupille JWST peuvent manquer
dans les en-têtes.

Cliquez sur **Aligner les couches** pour reprojeter les trois canaux sur une
grille commune. La couverture de la mosaïque la plus étendue est conservée,
avec la résolution de pixel la plus faible des trois canaux. Les zones hors de
cette grille ne sont pas incluses. Après un changement du mode de calcul CPU/GPU
dans **Configuration**, réalignez les couches.

Lorsqu'un fichier associé `_mosaic_footprint.fits` est présent, ses poids nuls
ou invalides indiquent les pixels sans couverture. Un masque absent ou
incompatible est signalé. Après alignement, l'application indique si des
pixels couverts sur la grille n'existent pas dans les trois canaux : ils ne
seront pas présents dans la recomposition couleur. Le pourcentage ne décrit
que la grille de référence, pas les zones situées hors de celle-ci.

## Choisir et régler une palette

Choisissez une palette prédéfinie, puis ajustez ses cinq coefficients ; l’aperçu
est actualisé. Le mélange suit cette forme :

R = R_R × canal R + R_V × canal V
V = V_V × canal V + V_B × canal B
B = B_B × canal B

Les coefficients ne sont pas normalisés. Les valeurs négatives après mélange
sont ramenées à zéro et les pixels sans couverture commune restent invalides.
Les préréglages Hubble (SHO) et Foraxx Pro sont des mélanges de couleurs inspirés
de palettes astronomiques ; les canaux choisis ne correspondent pas
nécessairement à SII, Hα ou OIII. Les niveaux des canaux ne sont pas harmonisés :
vérifiez leurs unités et interprétez les couleurs comme une visualisation.

Le temps de préparation initial, de l’alignement à l’envoi de l’aperçu, est
affiché. En mode GPU, l’interpolation et le mélange des couleurs utilisent
OpenCL ; la lecture et l’écriture FITS, l’étirement de l’aperçu et les
coordonnées de WCS non compatibles restent sur CPU. Le gain dépend des images
et des transferts mémoire.

## Exporter les couches

Choisissez un dossier de sortie, puis cliquez sur **Enregistrer les canaux
R, V, B**. L’application produit trois fichiers FITS 2D distincts, suffixés
`_R.fit`, `_V.fit` et `_B.fit`. La grille WCS, les noms des sources et les
coefficients sont conservés dans l’historique FITS. Un fichier existant bloque
l’export au lieu d’être écrasé.

## Module LRVB

Sélectionnez les mosaïques **L**, **R**, **V** et **B**, puis **Aligner les
couches**. La palette mélange les canaux R, V et B ; **Naturelle** les garde sans mélange. La
couche L fixe ensuite la brillance : la moyenne des trois canaux de chaque pixel
vaut L multipliée par **Intensité de la luminance**, en conservant la teinte.
Un pixel dont R, V et B sont nuls reste noir.

**Enregistrer l'image couleur** crée un seul fichier `télescope_objet_LRVB.fit` :
un FITS couleur 32 bits à trois plans, avec WCS et historique. Les données sont
linéaires (l'étirement de l'aperçu n'est pas appliqué). Un fichier existant
n'est pas écrasé. L'application de la luminance se fait sur CPU, même en mode
GPU.

## Module 4 filtres

Sélectionnez quatre mosaïques, de la plus petite à la plus grande longueur
d'onde, et choisissez la couleur de chacune. Par défaut : bleu, cyan, orange et
rouge (par exemple F090W, F200W, F335M et F444W). Cliquez sur **Aligner les
couches**, puis réglez l'intensité de chaque filtre.

Les niveaux de chaque filtre sont équilibrés : le 1er percentile devient le
noir et le percentile 99,5 le blanc, mesurés à l'alignement. Les quatre
contributions colorées sont ensuite additionnées, puis divisées par le plus
grand total d'un canal des quatre couleurs. Les rapports de flux entre filtres
ne sont donc pas conservés.

**Enregistrer l'image couleur** crée `télescope_objet_4F.fit`, un FITS couleur
32 bits linéaire (sans l'étirement de l'aperçu), avec les couleurs, intensités
et niveaux dans l'historique. Un fichier existant n'est pas écrasé. En mode GPU,
seul l'alignement utilise OpenCL ; le mélange se fait sur CPU.

## Palettes personnelles

Pour réutiliser un mélange, donnez-lui un nom dans **Enregistrer une palette
personnelle**. La palette est enregistrée dans `personal_palettes` de
`config.json`, partagée entre les sessions, et disponible dans le sélecteur lors
de la prochaine interaction. Un nom existant ne peut pas être écrasé. Les
palettes personnelles peuvent être renommées ou supprimées dans **Configuration** ;
la suppression nécessite une confirmation. Les palettes prédéfinies ne sont
pas modifiables.

Pour plus de détails, consultez le
[guide principal](https://github.com/Sikuath/MAST_Siril/blob/main/README.md).

Après cette étape il suffit d'ouvrir Siril et lancer une recomposition avec les 3 fichiers couleurs R V B.
Voir un [guide Siril](https://siril.org/fr/tutorials/rgb_composition/)