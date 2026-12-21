# JWST

> Guide pratique pour rechercher, sélectionner et télécharger les produits du télescope James Webb dans MAST, en vue de leur assemblage et de leur recomposition multibande avec MAST_Siril.

# Guide officiel

https://archive.stsci.edu/missions-and-data/jwst

## Rechercher les bons fichiers



1. Dans **Recherche MAST**, choisissez **JWST**, saisissez une cible ou des
   coordonnées, puis lancez la recherche.
2. Cochez les observations voulues et choisissez une **zone de référence** dans
   **Couverture des filtres**. Les empreintes affichées sont des estimations
   MAST au niveau des observations, pas des fichiers FITS.

Privilégier l'instrument NIRCAM/IMAGE
Sélectionner des fichiers avec 3 filtres différents.

## Images scientifiques FITS disponibles

3. Chargez les produits. L’application présélectionne les expositions
   individuelles publiques `_i2d.fits` de niveau 2 associées par MAST aux
   observations cochées et recoupant la référence. Vérifiez et ajustez la
   sélection : d’autres produits d’imagerie compatibles peuvent être choisis
   manuellement.
4. Téléchargez les fichiers sélectionnés.

## Créer des mosaïques et des palettes

- Dans **Mosaïques**, indiquez le dossier des images et, au besoin, un
  dossier de sortie. Si des images HST ou Roman sont aussi détectées,
  sélectionnez JWST avant de lancer le traitement ; sinon, il démarre automatiquement.
  L’application recherche récursivement les fichiers
  `_i2d.fits` valides et les assemble par cible, instrument, filtre, mode et
  unité. Les modes spectroscopiques sont ignorés. Par défaut, les mosaïques et
  leurs cartes d’empreinte sont enregistrées dans `MOSAICS_JWST`. Un dossier de
  sortie personnalisé reçoit directement les résultats. Les cartes `WHT`
  disponibles masquent les pixels invalides ; les bords sont pondérés comme pour
  HST et l'empreinte contient la somme des poids reprojetés. Sans `WHT`, seuls
  les pixels non finis sont exclus et un avertissement est affiché.
  Les différences médianes de fond sont mesurées entre images dans les
  recouvrements d'au moins 100 pixels valides ; une correction additive constante
  est appliquée relativement à la première image dans l'ordre des chemins.
  Le groupe échoue si toutes les images ne sont pas reliées à cette référence ;
  les éventuels résultats précédents restent en place. Les corrections sont
  affichées et inscrites dans l'historique FITS. Une image seule ne permet pas
  de vérifier son fond. Cette correction ne mesure ni le niveau absolu ni les
  gradients et peut modifier le signal diffus ; vérifiez scientifiquement les
  résultats. L'analyse des paires peut augmenter la durée du traitement.
  Une relance peut écraser les mosaïques de même nom ; des groupes de modes ou
  d'unités différents peuvent aussi partager un nom. Pendant le traitement, un chronomètre mesure le temps
  total, de son lancement à la fin de l'écriture. Deux graphiques affichent côte
  à côte l'activité CPU du processus JWST et l'utilisation globale du GPU NVIDIA,
  actualisées chaque seconde. Pour le CPU, 100 % correspond à un cœur logique ;
  plusieurs cœurs peuvent dépasser 100 %. La mesure GPU utilise NVML et comprend
  tous les processus, pas uniquement JWST ; elle est indisponible si NVML ou
  l'identification de la carte échoue.
  Choisissez le mode CPU ou GPU dans **Configuration**. En mode GPU, l'interpolation
  et les transformations des WCS ICRS TAN sans distorsion utilisent OpenCL en
  double précision. Pour les autres WCS (notamment SIP), les coordonnées sont
  calculées sur CPU et l'interpolation reste sur GPU ; le terminal l'indique.
  Les poids de bord et l'assemblage pondéré utilisent aussi le GPU ; l'estimation
  des décalages, les vérifications de précision et les entrées/sorties restent sur CPU.
  Si aucun GPU compatible n'est utilisable, le traitement échoue sans bascule
  automatique. Le gain de vitesse dépend des données.
  Les images sont lues et les mosaïques assemblées par blocs. Les tableaux de
  travail utilisent des fichiers temporaires sur disque : configurez leur dossier
  dans **Configuration** et prévoyez suffisamment d'espace libre. La RAM et la
  mémoire GPU ne disposent pas d'une limite globale stricte.
- Dans **Recomposition et palettes**, sélectionnez trois mosaïques dans l’ordre
  des longueurs d’onde courte, moyenne et longue, alignez-les puis enregistrez
  les couches FITS. Les palettes produisent une image en fausses couleurs.
