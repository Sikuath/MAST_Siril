# Recherche MAST

La page **Recherche MAST** est la deuxième étape du workflow.
Elle permet de trouver des observations, d’en comparer
les empreintes, de choisir leurs produits scientifiques et de les télécharger.
Vous pouvez y accéder après avoir défini une zone lors de l'étape précédente
, ou l’ouvrir directement.

## Lancer une recherche

1. Saisissez le nom d’une cible (par exemple `M16`) ou ses coordonnées en
   degrés au format `RA, DEC` (par exemple `274.7, -13.8`).
2. Choisissez une mission et un rayon, puis lancez la recherche. Les missions
   proposées comprennent JWST, Roman, HST, Euclid, Spitzer, GALEX, Chandra et
   XMM. L’option **Toutes** permet de rechercher dans toutes les missions
   prises en charge ; TESS, Kepler et FUSE sont exclues des résultats.
3. Si nécessaire, utilisez **Arrêter la recherche MAST** pour annuler une
   recherche en cours.

Les observations dont l’empreinte intersecte le cercle de recherche sont
recherchées. MAST transmet les résultats par pages après un calcul initial :
le tableau peut rester vide pendant cette attente. Les comptes d’images de
niveaux de calibration 2 ou 3 sont mis à jour au fil de la réception des pages.

## Examiner et sélectionner les observations

Cliquez sur une ligne pour afficher l’aperçu MAST de l’observation active.
L’aperçu est distinct du fichier scientifique qui sera téléchargé. Certaines
grandes bordures blanches peuvent être détectées approximativement, rendues
transparentes et recadrées pour l’affichage ; cela ne modifie pas les fichiers
FITS.

Cochez les observations d’images de niveau de calibration 2 ou 3, puis
examinez **Couverture des filtres**. Choisissez une observation de référence
pour visualiser la couverture estimée des groupes et leur zone commune. La case
**Afficher le fond de ciel DSS** superpose par défaut une image indicative du
relevé DSS2 rouge reprojetée sur la grille. Elle ne représente pas
nécessairement les observations ou filtres sélectionnés. Les données DSS sont
réservées à un usage non commercial ; voir la licence
[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) et les
[titulaires des droits](https://archive.stsci.edu/publishing/data-use).

Un clic sur une case de la grille peut ajouter les trois candidates compatibles
les plus proches, si leurs empreintes touchent la case et se recouvrent d’au
moins 90 % dans les deux sens. Le panneau **Observations candidates** permet
d’ajouter des candidates associées à des observations déjà sélectionnées.
L’ajout groupé dépend de la disponibilité de candidates compatibles ; les
observations dont l’empreinte ne peut pas être évaluée peuvent être cochées
manuellement, mais leur couverture reste indéterminée.

L’option **Ajouter automatiquement les observations qui agrandissent la
mosaïque** ajoute les candidates qui étendent la couverture. Elle n’assemble
pas les images : le traitement des produits téléchargés reste une étape
distincte.

## Charger et télécharger les produits

Après avoir coché les observations, chargez leurs produits.
Pour JWST, les expositions admissibles des extensions successives sont
présélectionnées même lorsqu'une extension ne touche que la précédente.
Vérifiez les avertissements et les cases du tableau : une observation peut
ne fournir aucun produit compatible ou ne pas être présélectionnée.
Si la sélection ou la référence change pendant le chargement, rechargez les
produits pour la sélection actuelle.

Une observation peut correspondre à plusieurs fichiers : leur nombre ne
correspond donc pas nécessairement au nombre d'observations cochées. Après la
mise à jour de la base SQLite, les anciens résultats de produits sont conservés
mais leur cache est invalidé, car certaines associations pouvaient manquer.
Les produits sont réutilisés depuis SQLite pendant 30 jours lorsque les
métadonnées de l'observation sont inchangées ; sinon MAST est interrogé.
Les caches créés avant cette vérification seront rechargés une première fois.
Le terminal présente un bilan par observation et indique les résultats issus
de SQLite, ceux récupérés auprès de MAST et les éventuels échecs.
Se référer à la documentation télescope pour cette partie

 La suite du flux est décrite dans [Mosaïques](https://github.com/Sikuath/MAST_Siril/blob/main/documentation/mosaique.md).
