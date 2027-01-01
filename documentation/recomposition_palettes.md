# Recomposition et palettes

La page **Recomposition et palettes** est la dernière étaoe du workflow.
Elle transforme trois mosaïques alignées en
une image couleur en fausses couleurs. Le traitement sert à la visualisation :
il ne constitue pas une calibration photométrique.

## Sélectionner et aligner les bandes

Sélectionnez trois mosaïques et attribuez-leur les longueurs d’onde courte,
moyenne et longue. Cet ordre est choisi par l’utilisateur et n’est pas déduit
automatiquement des filtres. La taille des fichiers est affichée dans la liste.
Un tableau présente les filtres détectés dans les en-têtes FITS et, lorsqu’elles
sont connues, des cibles chimiques indicatives. Ces indications ne prouvent pas
la composition de l’image ; certains filtres de pupille JWST peuvent manquer
dans les en-têtes.

Cliquez sur **Aligner les couches** pour reprojeter les trois bandes sur une
grille commune. La couverture de la mosaïque la plus étendue est conservée,
avec la résolution de pixel la plus faible des trois bandes. Les zones hors de
cette grille ne sont pas incluses. Après un changement du mode de calcul CPU/GPU
dans **Configuration**, réalignez les couches.

Lorsqu'un fichier associé `_mosaic_footprint.fits` est présent, ses poids nuls
ou invalides indiquent les pixels sans couverture. Un masque absent ou
incompatible est signalé. Après alignement, l'application indique si des
pixels couverts sur la grille n'existent pas dans les trois bandes : ils ne
seront pas présents dans la recomposition couleur. Le pourcentage ne décrit
que la grille de référence, pas les zones situées hors de celle-ci.

## Choisir et régler une palette

Choisissez une palette prédéfinie, puis ajustez ses cinq coefficients ; l’aperçu
est actualisé. Le mélange suit cette forme :

R = R_longue × longue + R_moyenne × moyenne
V = V_moyenne × moyenne + V_courte × courte
B = B_courte × courte

Les coefficients ne sont pas normalisés. Les valeurs négatives après mélange
sont ramenées à zéro et les pixels sans couverture commune restent invalides.
Les préréglages Hubble (SHO) et Foraxx Pro sont des mélanges de couleurs inspirés
de palettes astronomiques ; les bandes choisies ne correspondent pas
nécessairement à SII, Hα ou OIII. Les niveaux des bandes ne sont pas harmonisés :
vérifiez leurs unités et interprétez les couleurs comme une visualisation.

Le temps de préparation initial, de l’alignement à l’envoi de l’aperçu, est
affiché. En mode GPU, l’interpolation et le mélange des couleurs utilisent
OpenCL ; la lecture et l’écriture FITS, l’étirement de l’aperçu et les
coordonnées de WCS non compatibles restent sur CPU. Le gain dépend des images
et des transferts mémoire.

## Exporter les couches

Choisissez un dossier de sortie, puis cliquez sur **Enregistrer les couches
FITS**. L’application produit trois fichiers FITS 2D distincts, suffixés
`_R.fit`, `_V.fit` et `_B.fit`. La grille WCS, les noms des sources et les
coefficients sont conservés dans l’historique FITS. Un fichier existant bloque
l’export au lieu d’être écrasé.

Vous pouvez choisir une des trois bandes d’entrée comme luminance. Elle est
enregistrée dans un quatrième fichier `_L` comme copie de la bande alignée,
sans mélange, écrêtage ni étirement. Elle conserve ses propres zones valides et
son unité FITS si elle est renseignée ; les coefficients de palette ne lui
s’appliquent pas et elle n’est pas appliquée aux couleurs.

L'application permet de créer une couche de luminance.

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

Après cette étape il suffit d'ouvrir Siri et lancer une recomposition avec les 3 fichiers couleurs R V B,
et, éventuellement de luminance.
Voir un [guide Siril](https://siril.org/fr/tutorials/rgb_composition/)