# Application développée sous linux. La portabilité sous windows se fera ultérieurement

# MAST Siril Explorer

Application web Streamlit pour rechercher des observations astronomiques dans
MAST (Mikulski Archive for Space Telescopes), télécharger leurs produits scientifiques
et ouvrir l'interface graphique de Siril.

## Fonctionnalités

- Préparation de la recherche avec Aladin Lite : exploration de la carte céleste,
  puis transmission de son centre et de son rayon à la recherche MAST.
- Recherche d’une cible par nom résolu par MAST ou par coordonnées en degrés
  (`RA, DEC`).
- Recherche MAST en tâche de fond, avec possibilité d’annuler une recherche en
  cours. Les observations dont l'empreinte intersecte le cercle sont recherchées ;
  un tableau compte par télescope les observations filtrées au fur et à mesure
  de la réception des pages de résultats.
- Filtrage des observations par mission : JWST, Roman, HST, Euclid, Spitzer,
  GALEX, Chandra ou XMM, ainsi qu’une option « Toutes ». TESS, Kepler et FUSE
  sont masquées et exclues des résultats.
- Aperçu MAST léger de l'observation active, distinct des fichiers scientifiques.
  Les grandes bordures blanches des aperçus sont détectées approximativement,
  rendues transparentes et recadrées, sans modifier les fichiers FITS.
  Les très grands aperçus JPEG sont réduits avant affichage ; les images
  progressives trop volumineuses et les images dépassant les limites de
  sécurité restent refusées.
- Sélection et téléchargement des produits `SCIENCE` FITS et des images Roman
  ASDF calibrées des observations `IMAGE` de niveau de calibration 2 ou 3.
  Les fichiers sont classés par score
  de préférence ; les produits JWST adaptés sont présélectionnés.
- Règles de sélection propres à chaque mission dans
  [`telescope/JWST/download_JWST.py`](./telescope/JWST/download_JWST.py),
  [`telescope/HST/download_HST.py`](./telescope/HST/download_HST.py) et
  [`telescope/ROMAN/download_ROMAN.py`](./telescope/ROMAN/download_ROMAN.py).
  Les règles des autres missions restent dans
  [`core/dictionary.py`](./core/dictionary.py).
- Vérification de la taille annoncée par le serveur de téléchargement et de la
  signature des fichiers téléchargés, reprise automatique des transferts
  incomplets, puis organisation par cible,
  mission et identifiant d’observation. Les téléchargements Roman parallèles
  sont limités à quatre fichiers pour fiabiliser les gros fichiers ASDF. Les
  transferts toujours incomplets restent conservés et les fichiers en échec
  peuvent être repris depuis le suivi des téléchargements. Les tailles périmées
  sont corrigées dans SQLite.
- Ouverture de l'interface graphique de Siril.
- Recomposition de trois bandes infrarouges avec palettes prédéfinies ou
  personnelles et export séparé des couches R, V, B et éventuellement L.

## Prérequis

- Python 3
- Siril 1.4.5 avec son interface graphique, sur l'ordinateur exécutant l'application
- Une connexion Internet pour accéder aux services MAST

L’application et le traitement des mosaïques utilisent les dépendances de
[`requirements.txt`](./requirements.txt).

## Installation et démarrage linux

Depuis la racine du dépôt, créez un environnement virtuel et installez les
dépendances Python :

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Sous Windows, activez l’environnement avec `.venv\Scripts\activate`.

Configurez ensuite Siril (voir la section suivante), puis démarrez l’application :

```bash
streamlit run app.py
```

Streamlit affiche l’adresse locale à ouvrir dans un navigateur.

## Configuration

Le fichier [`config.json`](./config.json) définit le dossier des données, le
dossier temporaire des mosaïques, le chemin de l’exécutable Siril et ses arguments.
Vous pouvez les modifier dans
**Configuration**, sous la présentation MAST Siril dans la barre latérale ; les
arguments sont saisis sous forme de liste JSON.
Les modifications sont enregistrées dans ce fichier et partagées entre les
sessions de l'application. Le dossier sert de valeur par défaut aux téléchargements
et aux traitements ; les dossiers choisis pour une opération restent utilisables.
La page **Base SQLite**, sous Journalisation, permet de parcourir les tables du
cache par pages de 50 lignes, en lecture seule.
La configuration fournie utilise Flatpak sous Linux :

```json
{
  "siril_path": "/usr/bin/flatpak",
  "siril_args": ["run", "--command=siril", "org.siril.Siril"],
  "data_directory": "~/Astro/MAST",
  "mosaic_temp_directory": "~/.cache/MAST_Siril/mosaics",
  "mosaic_compute_mode": "cpu"
}
```

Dans **Configuration**, le bouton **Tester le matériel** vérifie le processeur,
la mémoire et les GPU OpenCL disponibles sur le serveur. Il exécute un court
calcul sur le CPU et sur chaque GPU OpenCL détecté ; ce test ne garantit pas
la compatibilité ni les performances du traitement de mosaïque. Un pilote
OpenCL fonctionnel est nécessaire pour détecter et tester un GPU ; une carte
sans pilote OpenCL peut ne pas apparaître.

Le mode de calcul souhaité est enregistré dans `mosaic_compute_mode` : `cpu`
par défaut ou `gpu` si au moins un GPU réussit le test OpenCL au moment de
l'enregistrement. Le choix est partagé entre les sessions et s'applique aux
mosaïques JWST, HST et Roman ainsi qu'à la recomposition. Le mode GPU exige un GPU
OpenCL prenant en charge la double précision ; si aucun n'est utilisable,
le traitement échoue explicitement, sans basculer automatiquement sur CPU.

Si `siril` est installé directement et accessible dans le `PATH`, vous
pouvez utiliser :

```json
{
  "siril_path": "siril",
  "siril_args": []
}
```

Adaptez `siril_path` et `siril_args` à votre installation. Une configuration
existante visant `siril-cli` est adaptée pour lancer `siril` à la place.

## Utilisation

### Recherche et téléchargement

Dans **Recherche Aladin**, saisissez une cible, puis affichez la carte.
Déplacez-la ou zoomez pour choisir la zone : le cercle jaune est centré
sur la carte et son rayon correspond à la moitié du plus petit côté du champ.
**Continuer vers la recherche MAST** transmet les coordonnées centrales et ce
rayon, qui doit être compris entre 0,001° et 10°. La recherche MAST reste
accessible directement. La carte nécessite une connexion Internet, WebGL et
charge [Aladin Lite](https://github.com/cds-astro/aladin-lite) auprès du CDS ;
elle affiche initialement le relevé DSS colored, modifiable dans Aladin.

Dans **Recherche MAST** :

1. Saisissez un nom de cible (par exemple `M16`) ou des coordonnées sous la
   forme `RA, DEC` en degrés (par exemple `274.7, -13.8`).
2. Choisissez une mission et un rayon de recherche, puis lancez la recherche.
   Le bouton **Arrêter la recherche MAST** permet de l’annuler pendant son
   exécution. Le tableau compte les images de niveau 2 ou 3 par télescope,
   selon le filtre choisi. MAST transmet les résultats par pages après son
   calcul initial : le tableau peut donc rester vide pendant cette attente.
3. Cliquez sur une ligne pour afficher son aperçu ; la ligne active apparaît en
   bleu clair. Cochez les observations d’images de niveau de calibration 2 ou 3 et
   comparez leurs empreintes dans **Couverture des filtres**. Choisissez une
   observation comme zone de référence : la carte et les pourcentages montrent
   la couverture estimée de chaque groupe et la zone commune.
   La case **Afficher le fond de ciel DSS**, cochée par défaut, superpose une image
   indicative du relevé DSS2 rouge (POSS-II/UKSTU) fournie par STScI/MAST,
   reprojetée sur les coordonnées de la grille. La case **Afficher le fond DSS
   sans transparence**, décochée par défaut, affiche cette image à pleine
   opacité. Elle ne représente pas
   nécessairement les filtres ou observations sélectionnés. Les données DSS sont réservées à un usage
   non commercial : licence [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)
   et [titulaires des droits](https://archive.stsci.edu/publishing/data-use).
   La requête est limitée à 60 minutes d’arc par côté ; toute couverture
   partielle ou indisponibilité est signalée sans masquer la grille. Les
   résultats sont conservés en cache pendant 24 heures.
   Les observations sont regroupées par combinaison de filtres, mission,
   instrument et cible. Les empreintes absentes ou non interprétables sont
   signalées.
   Choisissez trois ou quatre filtres pour la grille, puis cliquez sur une case
   pour sélectionner un groupe compatible, en privilégiant les observations déjà
   cochées. Chaque empreinte doit couvrir toute la case et se recouvrir d'au
   moins 99 % dans les deux sens avec chacune des autres. Si aucun groupe complet
   ne convient, aucune observation n'est ajoutée. Changer ce choix réinitialise
   les groupes de la grille, sans décocher les observations.
   Le clic sélectionne les observations : il faut ensuite charger leurs produits.
   À droite de la carte, ouvrez **Observations candidates** pour voir les observations non
   cochées du même groupe susceptibles de combler la référence ou d'étendre la
   mosaïque avec recouvrement. Cocher une candidate coche aussi deux candidates
   de filtres différents déjà sélectionnés, choisies selon le meilleur
   recouvrement (au moins 90 % dans les deux sens). Si elles ne sont pas toutes
   deux disponibles, la sélection est refusée. Les décocher retire leur
   sélection groupée, sans toucher aux observations déjà sélectionnées hors du
   panneau. Le dernier groupe sélectionné apparaît en gris dans le tableau.
   Les candidates retirées ensemble restent visibles barrées et peuvent
   être recochées. **Sélectionner toutes les candidates** coche toutes celles
   du tableau, même lorsqu'elles ne forment pas de groupe de trois filtres ;
   les observations non évaluables restent à ajouter manuellement.
   **Réinitialiser les candidates** décoche celles du tableau et
   efface leurs marques, sans toucher aux autres observations sélectionnées ;
   elles restent disponibles dans le tableau. Cet état est aussi réinitialisé
   à la prochaine recherche. Cochez **Ajouter
   automatiquement les observations qui agrandissent la mosaïque** pour
   ajouter les candidates qui étendent la couverture ; après chargement de
   leurs produits, leurs expositions JWST sont
   présélectionnées. Le classement utilise les empreintes estimées des
   observations, pas les empreintes propres aux fichiers. Cochez les
   observations voulues dans le tableau de recherche. Les candidates dont
   l'empreinte est inutilisable sont listées avec leur motif et peuvent être
   ajoutées manuellement ; leur couverture reste indéterminée. Chargez ensuite
   les produits associés. Les expositions JWST individuelles `_i2d.fits`
   publiques de niveau 2, associées par MAST aux observations cochées et
   recoupant la référence, sont présélectionnées ; les images combinées de
   niveau 3 ne le sont pas. Les empreintes MAST sont celles des observations,
   pas celles de chaque fichier : elles ne garantissent pas la couverture réelle
   des FITS téléchargés.
   Les listes de produits récupérées sont enregistrées au fur et à mesure dans
   `.cache/` à la racine du projet et réutilisées pendant 30 jours pour la même cible, le
   même rayon et la même mission, même si les observations cochées changent.
   Après une interruption, relancez la recherche et le chargement des produits :
   seules les observations absentes du cache sont redemandées à MAST. Ce cache
   contient des métadonnées, pas les fichiers téléchargés.
4. Vérifiez les images scientifiques
   sélectionnées, leur nombre par filtre et leur taille, ajustez-les si besoin,
   puis téléchargez-les. Les images Roman `_cal.asdf` et `_coadd.asdf` sont
   conservées et converties automatiquement en FITS dans le même dossier.
   Leur WCS FITS est une approximation vérifiée sur une grille ; les tableaux
   de qualité et d'incertitude restent uniquement dans l'ASDF. Lorsque le lien
   direct est disponible, seule l'image principale de chaque observation est
   proposée ;
   sa taille peut être inconnue avant téléchargement. La signature ASDF et la
   taille annoncée par le serveur sont vérifiées ; le contenu scientifique n'est pas validé.
   Le score supérieur indique une préférence
   configurée pour la mission ; c’est une heuristique de classement, pas une
   mesure de qualité scientifique. Les previews ne sont pas les fichiers
   scientifiques utilisés pour les mosaïques. Pendant le téléchargement, un
   graphique affiche le débit réseau mesuré sur les 60 dernières secondes.
   Un terminal défilant affiche les fichiers en cours. L'option
   **Téléchargement parallèle** permet de télécharger jusqu'à 100 fichiers
   simultanément (4 pour Roman). Les transferts incomplets sont repris
   automatiquement ; les échecs restent relançables depuis le suivi.
   Le choix parallèle est conservé lors d'une reprise après pause ou interruption.
   **Arrêter le téléchargement** interrompt la sélection : les fichiers déjà
   terminés restent disponibles et les fichiers partiels sont supprimés. L'arrêt peut
   prendre plusieurs secondes si MAST ne répond pas ; une connexion sans
   réponse pendant 30 secondes est signalée comme une erreur.

Des pages de [documentation par télescope](./documentation/README.md) sont
accessibles dans le bandeau latéral ; certaines restent à compléter.

Par défaut, les fichiers sont enregistrés dans le dossier configuré, dans une
arborescence `cible/mission/observation`. Le dossier de téléchargement peut être
modifié dans le formulaire. Un produit déjà présent et valide n’est pas
téléchargé à nouveau.

La recherche et le téléchargement MAST utilisent le code commun à toutes les
missions. Les critères de choix des produits et les scores des instruments et
des fichiers propres à JWST, HST et Roman sont regroupés respectivement dans
`telescope/JWST/download_JWST.py`, `telescope/HST/download_HST.py` et
`telescope/ROMAN/download_ROMAN.py` ; les critères généraux restent communs.
Ces modules ne téléchargent pas eux-mêmes
les fichiers. Les paramètres de recherche sont pour l'instant identiques pour
les différentes missions.

### Mosaïques

Dans **Mosaïques** (barre latérale), indiquez le dossier contenant les images
et, si besoin, un dossier de sortie. L’application détecte récursivement les
fichiers JWST, HST et Roman compatibles. Si plusieurs types sont présents,
choisissez le télescope à traiter ; sinon, le script adapté est lancé
automatiquement. Pour traiter un autre télescope, relancez la détection et
sélectionnez-le. Par défaut, les résultats vont dans `MOSAICS_JWST`,
`MOSAICS_HST` ou `MOSAICS_ROMAN`. Avec un dossier de sortie personnalisé, les
résultats sont écrits directement dans celui-ci.
La création est bloquée si un téléchargement du dossier est en cours ou en
échec ; reprenez-le depuis **Recherche MAST** ou confirmez explicitement la
création avec les seules images disponibles.

Pour limiter la mémoire utilisée, les images et les tableaux de travail sont
stockés temporairement dans le dossier défini par `mosaic_temp_directory` et
la reprojection est découpée en blocs. Les FITS HST compressés sont d'abord
décompressés dans ce dossier et demandent donc un espace supplémentaire.
Le dossier est créé si nécessaire ;
prévoyez suffisamment d'espace libre sur son disque et sur celui de sortie.
Si le réglage est absent, `~/.cache/MAST_Siril/mosaics` est utilisé par défaut.
Un dossier temporaire situé en RAM réduit le bénéfice : choisissez plutôt un
emplacement sur disque si nécessaire.
Les fichiers temporaires sont supprimés à la fin normale du traitement ou en
cas d'erreur ; une interruption brutale peut en laisser. La consommation de
RAM reste dépendante notamment de la taille des images individuelles et ne
dispose pas d'une limite stricte.
Les scripts de mosaïque autonomes acceptent `--temp-dir` pour remplacer
ponctuellement ce dossier configuré.

Les fichiers JWST `_i2d.fits` sont assemblés par cible,
instrument, filtre, mode et unité. Les cartes `WHT` disponibles masquent les
pixels invalides ; sans carte, seuls les pixels non finis sont exclus. Comme
pour HST, les bords des zones valides sont progressivement sous-pondérés et
l'empreinte contient la somme des poids reprojetés.

Avant assemblage, le fond est harmonisé par décalages additifs constants :
la médiane des différences est mesurée dans chaque recouvrement d'au moins
100 pixels valides, puis les décalages sont déterminés conjointement en gardant
le niveau de la première image dans l'ordre des chemins. Si les recouvrements ne
relient pas toutes les images à cette référence, le groupe échoue sans créer de
mosaïque ; les éventuels résultats précédents restent en place. Les écarts,
résidus et corrections sont affichés ; les corrections sont aussi inscrites
dans l'historique FITS. Une image seule ne permet pas de vérifier son fond.
Cette opération ne mesure pas le niveau absolu ni les gradients et peut modifier
le signal diffus : les résultats doivent être contrôlés scientifiquement.
Elle examine les paires d'images et peut augmenter la durée de traitement.
Des groupes JWST de modes ou d'unités différents peuvent encore avoir le même
nom de sortie ; dans ce cas, le fichier précédent peut être écrasé.

Une barre de progression suit l’analyse et
l’assemblage. Un terminal affiche la dernière ligne et permet de remonter dans
l’historique du script. Pendant le traitement, un graphique affiche
chaque seconde l’activité CPU du processus : 100 % correspond à un cœur logique ; une
utilisation de plusieurs cœurs peut dépasser 100 %. Pour JWST, HST et Roman, un chronomètre
mesure la durée totale du lancement, jusqu'à la fin de l'écriture. Un graphique
voisin affiche chaque seconde l'utilisation globale du GPU NVIDIA via NVML,
en modes CPU et GPU ; il comprend donc aussi l'activité des autres processus.
Si NVML est indisponible ou que la carte ne peut pas être identifiée sans
ambiguïté, la mesure GPU est indiquée comme indisponible sans arrêter la mosaïque.
Le mode GPU JWST utilise OpenCL pour l'interpolation et, pour les WCS ICRS TAN
sans distorsion, les transformations de coordonnées par blocs. Les autres WCS
restent calculés sur CPU ; le terminal le signale. Les poids de bord et
l'assemblage pondéré utilisent aussi le GPU. L'estimation des décalages de fond,
les vérifications et les entrées/sorties restent sur CPU. Le gain dépend des
données et du matériel et n'est pas garanti.

Le script autonome
[`telescope/JWST/JWST_Mosaic.py`](./telescope/JWST/JWST_Mosaic.py) peut aussi
être lancé directement :

```bash
python telescope/JWST/JWST_Mosaic.py ~/Astro/MAST
```

Il écrit les mosaïques dans le sous-dossier `MOSAICS_JWST` ; l'option `--output`
permet de choisir un autre dossier. L'option `--compute-mode cpu` ou
`--compute-mode gpu` remplace ponctuellement le mode enregistré. Le rapport final est affiché dans le
terminal, sans créer de fichier de rapport. Le traitement n'est pas lancé
automatiquement après le téléchargement.

L’application recherche également les produits HST
`_drc.fits`, `_drz.fits`, `_flc.fits` et `_flt.fits`. Chaque type est traité
séparément, par cible, instrument, détecteur, filtre et unité. Les mosaïques et
leurs cartes d’empreinte sont enregistrées dans `MOSAICS_HST` par défaut. Les
produits à plusieurs extensions scientifiques utilisent chaque extension `SCI`
valide avec son WCS. Le poids des bords des zones valides est progressivement
réduit dans les recouvrements ; les cartes `WHT` disponibles servent à masquer
les pixels invalides. Sans carte `WHT`, les valeurs nulles restent valides et
un avertissement est affiché. La carte d'empreinte HST contient la somme des
poids de bord reprojetés. Ce traitement ne corrige ni l'alignement ni le fond.
En mode GPU, les poids de bord, l'interpolation et l'assemblage pondéré sont
calculés avec OpenCL par blocs. Les transformations WCS ICRS TAN sans distorsion
sont également calculées sur GPU ; pour les autres WCS, les coordonnées restent
sur CPU et le terminal le signale. Les lectures et écritures restent sur CPU.

Le script autonome
[`telescope/HST/HST_Mosaic.py`](./telescope/HST/HST_Mosaic.py) peut aussi être
lancé directement :

```bash
python telescope/HST/HST_Mosaic.py ~/Astro/MAST
```

L'option `--output` permet de choisir un autre dossier de sortie et
`--compute-mode cpu` ou `--compute-mode gpu` remplace ponctuellement le mode
enregistré. Les mosaïques
HST peuvent être sélectionnées dans **Recomposition et palettes** comme les
mosaïques JWST.

Roman prend en charge les FITS `_cal.fits` et `_coadd.fits` produits par le
convertisseur de l’application, identifiés par `ROMCONV` et `TELESCOP=ROMAN`.
Ils sont regroupés par produit, cible, instrument et filtre, tous détecteurs
confondus. Chaque groupe possède sa propre grille ; les filtres doivent être alignés avant
leur composition. Comme pour HST, la reprojection utilise une interpolation et
les bords sont pondérés ; le GPU est utilisable en mode OpenCL. La résolution
reste réglable. Si la cible manque dans l'en-tête, le dossier de téléchargement
de la cible est utilisé ou, à défaut, l'identifiant du produit. Avant
assemblage, les images en `DN/s` sont converties en `MJy/sr` avec le facteur
photométrique de leur ASDF d'origine, qui doit rester à côté du FITS. Les images
déjà en `MJy/sr` peuvent être assemblées avec les images ainsi calibrées ; les
fonds ne sont pas raccordés. Les produits
`_coadd` de MAST sont déjà des mosaïques ; ils peuvent être réassemblés entre
eux, mais jamais avec les expositions `_cal`. Les sorties et cartes d’empreinte
sont enregistrées dans `MOSAICS_ROMAN` par défaut. Les FITS qui ne portent pas
les marqueurs de conversion Roman sont ignorés.

### Prétraitement mosaïques

Dans **Prétraitement mosaïques**, le dossier de sortie des mosaïques est proposé
par défaut et peut être modifié. Les fichiers FITS sont recherchés aussi dans
les sous-dossiers : cochez ceux à traiter puis choisissez la réparation des
pixels noirs JWST monochrome (FITS 2D) ou RVB (FITS couleur à trois plans
R, V, B). Le mode RVB sépare les couches en fichiers temporaires, applique le
script monochrome à chacune puis recompose l'image. Les étapes sont affichées
pendant le traitement. Prévoyez de l'espace dans le dossier du fichier source :
les fichiers temporaires y sont créés puis supprimés à la fin.
Les originaux sont conservés ; chaque fichier produit
une image `_REPAIRED` et une carte `_REPAIR_MASK.fits` dans son dossier.
La carte RVB contient trois plans de correction distincts dans le même ordre.
Une sortie existante bloque le traitement du fichier correspondant.

Les scripts reconstruisent tous les pixels non finis, y compris hors couverture, et
certains petits trous noirs entourés de pixels lumineux. Contrôlez les résultats
et la carte avant utilisation scientifique. Les mosaïques réparées sont proposées
en recomposition avec leur carte de couverture d'origine si elle est présente.

### Recomposition et palettes

Dans **Recomposition et palettes**, sélectionnez les trois mosaïques **Canal R**,
**Canal V** et **Canal B** (de la plus grande à la plus petite longueur d'onde) : le choix revient à l'utilisateur,
il n'est pas déduit automatiquement des filtres. La taille sur disque est affichée
à côté de chaque fichier. Un tableau présente les filtres détectés dans les
en-têtes FITS des mosaïques et leurs cibles chimiques indicatives, lorsqu’elles
sont connues. Les raies et espèces répertoriées ne prouvent pas la composition
de l’image ; certains filtres de pupille JWST peuvent manquer dans les en-têtes
des mosaïques. Le bouton **Aligner les couches**
conserve la couverture de la mosaïque la plus étendue, sur une grille à la
résolution de pixel la plus faible des trois canaux. Les zones hors de cette grille
ne sont pas incluses. Après alignement, choisissez une palette prédéfinie et
ajustez ses cinq coefficients ; l'aperçu est actualisé. Le temps de préparation
initial, de l'alignement à l'envoi de l'aperçu, est affiché et conservé pendant
les réglages ; il exclut l'affichage dans le navigateur.
En mode GPU, l'interpolation des couches et le mélange des couleurs utilisent
OpenCL, pour l'aperçu et l'export. Les coordonnées des WCS non compatibles TAN,
la lecture et l'écriture FITS et l'étirement de l'aperçu restent sur CPU.
Le gain dépend notamment de la taille des images et des transferts mémoire.
Après un changement de mode, réalignez les couches.
Ces mélanges sont inspirés des palettes SHO mais utilisent les canaux choisis,
sans supposer qu'elles correspondent à SII, Hα ou OIII :

Le préréglage **Hubble (SHO)** reprend les coefficients d’Astro Studio :
`R = 0,8 × canal R + 0,2 × canal V`, `V = 0,7 × canal V + 0,3 × canal B` et
`B = canal B`. Il s'agit d'un mélange de couleurs ; les filtres sélectionnés ne
sont pas nécessairement les raies SII, Hα et OIII.
Le préréglage **Foraxx Pro**, également repris d’Astro Studio, utilise
`R = 0,6 × canal R + 0,4 × canal V`, `V = 0,4 × canal V + 0,6 × canal B`
et `B = canal B`. Les préréglages possèdent chacun une combinaison de coefficients distincte.
Les noms des couches utilisent automatiquement le télescope (`TELESCOP`) et
l'objet (`OBJECT` ou `TARGNAME`) de la mosaïque de référence, par exemple
`HST_M16_R.fit`. Ces métadonnées doivent être présentes pour l'export.

```text
R = R_R × canal R + R_V × canal V
V = V_V × canal V + V_B × canal B
B = B_B × canal B
```

Les coefficients ne sont pas normalisés. Les valeurs négatives après mélange
sont ramenées à zéro et les pixels sans couverture commune restent invalides.
Il s'agit de fausses couleurs destinées à la visualisation, pas d'une
calibration photométrique ; vérifiez les unités, car les niveaux des canaux ne
sont pas harmonisés. L'étirement ne concerne que l'aperçu. Choisissez un dossier
de sortie et cliquez sur **Enregistrer les canaux R, V, B** pour obtenir trois FITS 2D
distincts, suffixés `_R.fit`, `_V.fit` et `_B.fit`. Chaque fichier conserve la grille WCS,
les noms des sources et les coefficients dans son historique. Un fichier
existant bloque l'export plutôt que d'être écrasé.

Ces trois canaux mono sont destinés à être reconstruits en RVB dans Siril.

Le module **LRVB : image couleur**, sélectionnable en haut de la même page,
prend quatre mosaïques L, R, V et B et enregistre un seul FITS couleur
`_LRVB.fit` (voir le [guide des palettes](documentation/recomposition_palettes.md#module-lrvb)).

Le module **4 filtres : image couleur** attribue une couleur modifiable à chacun
de quatre filtres et enregistre un FITS couleur `_4F.fit` (voir le
[guide](documentation/recomposition_palettes.md#module-4-filtres)).

Pour réutiliser un mélange, donnez-lui un nom dans **Enregistrer une palette
personnelle**. Il est conservé dans `personal_palettes` de
[`config.json`](./config.json), partagé entre les sessions, et apparaît dans le
sélecteur lors de la prochaine interaction. Un nom existant ne peut pas être
écrasé. Dans **Configuration**, vous pouvez renommer ou supprimer une palette
personnelle ; la suppression nécessite une confirmation. Les palettes
prédéfinies ne sont pas modifiables. Les palettes de l'ancien fichier
`~/.config/MAST_Siril/palettes.json`
sont importées une fois à l'ouverture des palettes ; le fichier d'origine est
conservé. Un conflit de nom avec des coefficients différents est signalé sans
écraser les données.

### Traitement Siril/Gimp

Cliquez sur **Traitement Siril/Gimp** pour lancer l'interface graphique de Siril. Elle
s'ouvre sur l'ordinateur qui exécute l'application, avec une session graphique
disponible, pas sur un éventuel ordinateur distant utilisant le navigateur.
Le workflow de traitement s'affiche dans l'application avec sa barre latérale.
Siril est lancé une fois par session ; une erreur de lancement est signalée sur
la page et une nouvelle tentative est effectuée au prochain rafraîchissement.

## Technologies

- Python
- [Streamlit](https://streamlit.io/)
- [MAST](https://mast.stsci.edu/)
- [Siril](https://siril.org/)
- FITS

## État du projet

Le projet est en cours de développement.
