# Roman

Dans **Recherche MAST**, sélectionnez Roman, recherchez une cible et cochez
les observations d'imagerie, puis chargez leurs produits. L'application propose
les images scientifiques WFI calibrées `_cal.asdf` et les mosaïques
`_coadd.asdf` disponibles, ainsi que les images FITS déjà prises en charge.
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
ouverts dans Siril, mais l'assemblage de mosaïques Roman dans l'application
n'est pas encore disponible. Siril peut normaliser les valeurs à l'ouverture ;
ses statistiques peuvent afficher `nan` pour les images contenant des pixels
sans données.

Pour convertir manuellement un fichier déjà téléchargé depuis la racine du
projet :

```bash
python telescope/ROMAN/convert_ROMAN.py chemin/image_cal.asdf
```

Les observations de mise en service peuvent présenter des limitations :
consultez le [guide MAST Roman](https://outerspace.stsci.edu/spaces/Roman/pages/473858394/Quick+Start+Guide)
et la [description officielle des produits WFI](https://roman-docs.stsci.edu/data-handbook/wfi-data-levels-and-products).
