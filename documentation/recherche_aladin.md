# Recherche Aladin

La page **Recherche Aladin** est la première étape du worflow.
Elle permet de choisir visuellement une région du ciel
avant de lancer une recherche d’observations dans MAST.

## Choisir une région

1. Saisissez le nom de la cible, puis affichez la carte.
2. Déplacez la carte et zoomez pour cadrer la région recherchée.
3. Le cercle jaune indique la zone transmise à MAST. Son centre correspond au
   centre de la carte et son rayon représente la moitié du plus petit côté du
   champ affiché.
4. Cliquez sur **Continuer vers la recherche MAST** pour transmettre les
   coordonnées centrales et le rayon à la page de recherche.

Le rayon transmis doit être compris entre `0,001°` et `10°`. Vous pouvez aussi
accéder directement à **Recherche MAST** depuis la barre latérale et saisir une
cible ou des coordonnées sans passer par Aladin.

## Carte et dépendances

La carte nécessite une connexion Internet et un navigateur compatible WebGL.
Elle charge Aladin Lite auprès du CDS et affiche initialement le relevé DSS
colored ; le relevé peut être modifié dans l’interface Aladin.

Le choix visuel de la zone prépare les paramètres de recherche, mais ne
sélectionne pas automatiquement les observations ni leurs produits. La
recherche et la sélection se poursuivent dans le 
[Recherche MAST](https://github.com/Sikuath/MAST_Siril/blob/main/documentation/recherche_mast.md).
