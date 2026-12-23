# Recherche MAST

La page **Recherche MAST** permet de trouver des observations, d’en comparer
les empreintes, de choisir leurs produits scientifiques et de les télécharger.
Vous pouvez y accéder après avoir défini une zone dans
[Recherche Aladin](./recherche_aladin.md), ou l’ouvrir directement.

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

Après avoir coché les observations, chargez leurs produits. Les listes de
produits sont mises en cache à la racine du projet pendant 30 jours pour la
même cible, le même rayon et la même mission. Le cache contient des
métadonnées, pas les fichiers. Après une interruption, relancez la recherche
et le chargement : seules les observations absentes du cache sont redemandées.

Vérifiez les produits scientifiques proposés, leur nombre par filtre et leur
taille, puis ajustez la sélection si nécessaire. Les expositions JWST
individuelles `_i2d.fits` publiques de niveau 2 sont présélectionnées lorsqu’elles
sont associées aux observations cochées et recoupent la référence ; les images
combinées de niveau 3 ne le sont pas automatiquement. Les images Roman
`_cal.asdf` et `_coadd.asdf` sont conservées et converties automatiquement en
FITS dans le même dossier.

Les produits sont classés par score de préférence, qui est une heuristique et
non une mesure de qualité scientifique. Les empreintes MAST sont celles des
observations, pas nécessairement celles des fichiers téléchargés. Lorsque le
lien direct est disponible, seule l’image principale de chaque observation
peut être proposée ; sa taille peut être inconnue avant le téléchargement.
La taille annoncée et la signature du fichier sont vérifiées, mais son contenu
scientifique n’est pas validé.

Le téléchargement peut être parallèle (jusqu’à 100 fichiers simultanément).
Le débit dépend de MAST et de votre connexion. **Arrêter le téléchargement**
interrompt les transferts : les fichiers terminés restent disponibles et les
fichiers partiels sont supprimés. Une absence de réponse de MAST pendant
30 secondes est signalée comme une erreur.

Les fichiers sont classés par défaut sous `cible/mission/observation` dans le
dossier configuré. Un produit déjà présent et valide n’est pas téléchargé à
nouveau. La suite du flux est décrite dans [Mosaïques](./mosaique.md).
