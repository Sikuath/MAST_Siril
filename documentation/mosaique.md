# Mosaïques

Cette page décrit le flux de création des mosaïques dans MAST Siril. Pour les
critères propres à une mission, consultez les pages
[JWST](./JWST.md), [HST](./HST.md) et [Roman](./ROMAN.md).

## Préparer les images

Dans **Mosaïques**, indiquez le dossier contenant les fichiers téléchargés et,
si nécessaire, le dossier de sortie. L’application recherche récursivement les
images compatibles JWST, HST et Roman. Si plusieurs missions sont présentes,
choisissez celle à traiter ; si une seule est détectée, son traitement est
lancé directement. Pour traiter une autre mission, relancez la détection et
choisissez-la.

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
disponibles servent à masquer les pixels invalides ; sans carte de poids, les
valeurs nulles restent valides et un avertissement est affiché.

Roman accepte les FITS `_cal.fits` et `_coadd.fits` produits par le
convertisseur de l’application. Les images en `DN/s` sont converties en
`MJy/sr` à partir du facteur photométrique de leur ASDF d’origine : conservez
le fichier ASDF à côté du FITS. Les images `_coadd` déjà mosaïquées peuvent
être réassemblées entre elles, mais pas avec des expositions `_cal`. Les fonds
ne sont pas raccordés pour Roman.

Les sorties sont des produits de traitement à vérifier. Les empreintes des
observations MAST ne garantissent pas la couverture exacte des fichiers
scientifiques téléchargés. Pour plus de détails, consultez le
[guide principal](../README.md#mosaiques).
