# Mosaïques

Cette page décrit la troisème étape du workfow et le flux de création 
des mosaïques dans MAST Siril.

## Préparer les images

Dans **Mosaïques**, indiquez le dossier contenant les fichiers téléchargés et,
si nécessaire, le dossier de sortie. L’application recherche récursivement les
images compatibles JWST, HST et Roman. Si plusieurs missions sont présentes,
choisissez celle à traiter ; si une seule est détectée, son traitement est
lancé directement. Pour traiter une autre mission, relancez la détection et
choisissez-la.
Si un téléchargement de ce dossier est encore en cours ou en échec, la création
est bloquée pour éviter une mosaïque incomplète. Reprenez le téléchargement dans
**Recherche MAST** avant de relancer, ou confirmez explicitement la création
avec les seules images disponibles.

Par défaut, les résultats sont enregistrés dans un sous-dossier du répertoire
des images :

- `MOSAICS_JWST` pour JWST ;
- `MOSAICS_HST` pour HST ;
- `MOSAICS_ROMAN` pour Roman.

Si vous choisissez un dossier de sortie personnalisé, les résultats sont
écrits directement dans celui-ci. Les cartes d’empreinte sont enregistrées
avec les mosaïques.

## Ressources et calcul

Les images et tableaux de travail temporaires sont stockés dans le dossier
`mosaic_temp_directory` de la configuration. Par défaut, il s’agit de
`~/.cache/MAST_Siril/mosaics`. Prévoyez suffisamment d’espace sur le disque
temporaire et sur le disque de sortie. Les FITS HST compressés sont d’abord
décompressés dans le dossier temporaire et nécessitent un espace supplémentaire.
Les fichiers temporaires sont normalement supprimés à la fin du traitement ou
en cas d’erreur ; une interruption brutale peut en laisser.

Le mode de calcul CPU ou GPU est défini dans **Configuration**. Le mode GPU
nécessite un GPU OpenCL compatible avec la double précision ; si aucun GPU
utilisable n’est disponible, le traitement échoue explicitement au lieu de
basculer automatiquement sur CPU. Certaines opérations ou certains WCS restent
calculés sur CPU. Le gain dépend des données et du matériel et n’est pas garanti.

Pendant le traitement, une barre de progression et un terminal affichent
l’avancement. Un graphique montre l’activité CPU du processus ; un autre affiche
l’utilisation globale du GPU NVIDIA via NVML lorsque la mesure est disponible.
L’activité GPU comprend également celle des autres processus.

## Regroupement et limites

Les images sont regroupées en fonction de leur mission et de leurs métadonnées
(cible, instrument, filtre et, selon la mission, d’autres paramètres). Les
groupes incompatibles sont traités séparément. La reprojection combine les
images sur une grille commune ; les bords des zones valides sont pondérés pour
limiter leur influence dans les recouvrements.

Pour JWST, le fond est harmonisé entre les images d’un groupe par des décalages
additifs mesurés dans les recouvrements. Cette étape nécessite que les
recouvrements relient toutes les images à la référence ; sinon, le groupe
échoue. Les corrections sont consignées dans le terminal et l’historique FITS.
Cette opération ne mesure ni le niveau absolu ni les gradients et peut modifier
le signal diffus : contrôlez les résultats scientifiquement.

Le traitement HST ne corrige ni l’alignement ni le fond. Les cartes `WHT`
servent à masquer les pixels invalides. Les images `_drz` et `_drc` sans carte
`WHT` compatible sont exclues et signalées ; les fichiers `_flt` et `_flc`
restent utilisables sans `WHT`. Les pixels scientifiques à zéro ne sont pas
automatiquement masqués.

Les fichiers HST identiques sont ignorés même s'ils figurent dans plusieurs
dossiers. Pour des images `_drz` ou `_drc` du même groupe, lorsque les en-têtes
identifient complètement les expositions et détecteurs d'entrée, une image
dont les entrées sont toutes représentées par une autre est écartée au profit
de l'image combinée. Si les entrées ne sont pas identifiables ou se recoupent
partiellement, les images sont conservées et un avertissement est affiché.
Consultez la liste des fichiers ignorés dans le terminal et vérifiez la
couverture réelle : les expositions identiques ne garantissent pas des
empreintes ou des pixels valides identiques.

Roman accepte les FITS `_cal.fits` et `_coadd.fits` produits par le
convertisseur de l’application. Les images en `DN/s` sont converties en
`MJy/sr` à partir du facteur photométrique de leur ASDF d’origine : conservez
le fichier ASDF à côté du FITS. Les images `_coadd` déjà mosaïquées peuvent
être réassemblées entre elles, mais pas avec des expositions `_cal`. Les fonds
ne sont pas raccordés pour Roman.

Les sorties sont des produits de traitement à vérifier. Les empreintes des
observations MAST ne garantissent pas la couverture exacte des fichiers
scientifiques téléchargés. Pour plus de détails, consultez le
[guide principal](https://github.com/Sikuath/MAST_Siril/blob/main/README.md).
