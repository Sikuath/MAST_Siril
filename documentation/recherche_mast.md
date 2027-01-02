# Recherche MAST

La page **Recherche MAST** est la deuxième étape du workflow.
Elle permet de trouver des observations, d’en comparer
les empreintes, de choisir leurs produits scientifiques et de les télécharger.
Vous pouvez y accéder après avoir défini une zone lors de l'étape précédente
, ou l’ouvrir directement.

Un journal horodaté est créé par recherche dans le sous-dossier `logs` du
dossier de données configuré. Il contient les étapes Aladin et MAST, les
observations et couvertures sélectionnées, les téléchargements et les messages
de création des mosaïques. Son chemin est affiché dans l'application. La reprise
d'un téléchargement conserve le même journal ; après redémarrage, la page
Mosaïques permet aussi de sélectionner un journal existant. Si la mosaïque est
lancée seule, un nouveau journal est créé.

Dans **Journalisation**, sous Configuration, le tableau des journaux permet de consulter leur
contenu et de supprimer les fichiers sélectionnés après confirmation. Le journal
de la session et celui d'un téléchargement à reprendre sont protégés ; les
journaux utilisés par une autre session ne sont pas détectés.

Ce fichier peut contenir des noms de cibles, des noms de fichiers et des chemins
locaux : vérifiez son contenu avant de le partager. Il facilite le diagnostic
mais ne permet pas à lui seul de déterminer la cause de tous les défauts.

## Lancer une recherche

1. Saisissez le nom d’une cible (par exemple `M16`) ou ses coordonnées en
   degrés au format `RA, DEC` (par exemple `274.7, -13.8`).
2. Choisissez une mission et un rayon, puis lancez la recherche. Les missions
   proposées comprennent JWST, Roman, HST, Euclid, Spitzer, GALEX, Chandra et
   XMM. L’option **Toutes** permet de rechercher dans toutes les missions
   prises en charge ; TESS, Kepler et FUSE sont exclues des résultats.
3. Si nécessaire, utilisez **Arrêter la recherche MAST** pour annuler une
   recherche en cours.

Pour Roman, HST et JWST, la liste **Type de fichier à inclure dans le premier
tableau** permet de choisir respectivement `CAL` ou `COADD`, `DRC`, `DRZ`,
`DRW`, `FLC` ou `FLT`, et `CAL` ou `I2D`. Le choix **Tous les types**
conserve le fonctionnement habituel.

Lorsqu'un type est choisi, une recherche globale récupère les métadonnées des
observations ; l'application filtre localement le nom de leur fichier principal.
Elle vérifie séparément les produits des observations dont le fichier principal
est absent. Si cette vérification échoue, la recherche signale l'erreur plutôt
que de présenter une liste incomplète comme complète. Une observation dont le
fichier principal est d'un autre type est exclue, même si elle possède
éventuellement un produit associé du type demandé. Le filtrage concerne le
premier tableau, pas la liste des produits chargée ultérieurement.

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

Lorsque **Tous les types** est choisi, la colonne **Types de fichiers** du premier tableau est renseignée automatiquement
en arrière-plan : par exemple `CAL` et `COADD` pour Roman,
`CAL` et `I2D` pour JWST, ou `DRZ`, `DRC`, `DRW`, `FLT` et `FLC` pour HST.
Il utilise les produits scientifiques compatibles, le cache SQLite lorsqu'il
est valide et sinon les métadonnées MAST ; il ne télécharge pas les images.
Les types complets sont conservés dans SQLite pendant 30 jours tant que les
métadonnées de l'observation restent inchangées. Pour Roman, en l'absence de
types valides en cache, la liste MAST est consultée même si un lien direct existe, afin
d'indiquer les autres types associés. En cas d'échec, l'image principale connue
reste indiquée et la liste est signalée comme incomplète. Le chargement ultérieur
des produits peut toutefois se limiter à cette image principale, même si d'autres
types apparaissent dans le premier tableau. Les échecs sont signalés et le
chargement peut être arrêté.
Lorsqu'un type est choisi, la colonne indique le type du fichier principal ou
les types trouvés lors de la vérification des observations sans fichier principal.

Les cases des groupes au-dessus de la carte permettent d'afficher un, plusieurs
ou aucun contour de filtre. Elles ne modifient ni les observations cochées, ni
les calculs du tableau, ni la zone commune jaune.

Le tableau distingue la couverture de l'observation de référence et celle de
l'union des empreintes de la mosaïque, pour une même mission, un même
instrument et une même cible. Une référence couverte à 100 % ne signifie pas
que toutes les extensions sont couvertes dans chaque filtre. Ces estimations
reposent sur les empreintes des observations : elles ne garantissent pas la
couverture réelle des produits téléchargés ni des pixels exploitables.

Choisissez trois ou quatre filtres pour la grille (trois par défaut). Un clic
sur une case sélectionne un seul groupe compatible du nombre de filtres choisi,
parmi les filtres déjà sélectionnés, sans réutiliser une observation dans plusieurs
groupes. Un groupe déjà formé peut être utilisé pour une autre case. Chaque empreinte
doit couvrir 100 % de la case, et les empreintes des observations du groupe
doivent se recouvrir deux à deux à au moins 99 % dans les deux sens, à une
tolérance numérique près. Les observations déjà cochées sont conservées ; le
groupe qui ajoute le moins d'observations est privilégié. Chaque
observation du groupe doit indiquer un seul filtre scientifique, hors CLEAR.
Si aucun groupe n'est compatible, aucune observation n'est ajoutée. Changer le
nombre de filtres réinitialise les groupes de la grille, mais conserve les
observations cochées. Les empreintes invalides ou indisponibles sont signalées. Ces contours
MAST restent des estimations et ne garantissent pas la couverture des pixels.
Pour une référence Roman COADD, la grille laisse davantage de place autour des
tuiles sélectionnées : cliquez sur une case extérieure pour ajouter les tuiles
voisines compatibles. Les règles de couverture et de recouvrement restent identiques.
Le panneau **Observations candidates** permet d’ajouter des candidates
associées à des observations déjà sélectionnées ; sa sélection groupée reste
indépendante du choix de la grille et utilise trois filtres avec un recouvrement
de 90 %.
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
Les observations sans produit sélectionné sont signalées avant téléchargement.
Dans le tableau des produits, leurs lignes sont surlignées en orange lorsque
des produits sont disponibles. Le surlignage disparaît dès qu'un produit
représente l'observation, y compris lorsqu'il est partagé entre observations.
Si la sélection ou la référence change pendant le chargement, rechargez les
produits pour la sélection actuelle.

La case **Afficher la grille des produits sélectionnés** affiche une seconde
grille mise à jour selon les produits cochés. Elle utilise les polygones des
observations associées, y compris celles partageant un même produit : ces
contours restent des estimations et ne décrivent pas nécessairement les
empreintes ou les pixels réels des fichiers. Les empreintes indisponibles sont
signalées. La grille utilise la référence choisie si elle est représentée et
valide ; sinon elle choisit une observation représentée dont l'empreinte est
valide. Le fond de ciel DSS peut être activé ou désactivé indépendamment de la
première grille.

Si plusieurs observations HST proposent le même produit MAST, il n'est
téléchargé qu'une fois. La présence d'une carte `WHT` ne peut être vérifiée
qu'après téléchargement : les `_drz` et `_drc` qui n'en ont pas sont exclus
de la mosaïque et signalés dans son terminal.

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

Si l’application s’ouvre alors qu’un téléchargement a été mis en pause ou
interrompu, elle propose de le reprendre ou de l’abandonner. La reprise conserve
les fichiers terminés et continue les fichiers partiels.

 La suite du flux est décrite dans [Mosaïques](https://github.com/Sikuath/MAST_Siril/blob/main/documentation/mosaique.md).
