"""Catalogue de filtres photométriques d'imagerie JWST, HST et Roman.

FILTRES[télescope][instrument][canal][nom] donne un Filtre. Les noms de canaux
SW/LW NIRCam désignent les groupes de détecteurs ; les valeurs sont moyennées,
pas spécifiques à un détecteur. Les canaux HST correspondent aux profils SVO.

longueur_onde_um est la longueur d'onde pivot en micromètres, issue des profils
SVO pour les filtres HST/JWST (NIRCam : version 2025) et des tables STScI pour
Roman. Ce n'est ni une bande passante ni une garantie de la longueur d'onde
d'une observation : les rampes ACS sont réglables, les filtres à quadrants ont
un champ limité et les profils peuvent varier.
Une valeur None indique une longueur d'onde réglable ou non renseignée. Les
fuites de transmission peuvent aussi déplacer le pivot loin de la raie ciblée.

cibles contient les raies ou espèces explicitement documentées comme usages
du filtre ; () signifie non renseigné ou absence de cible dédiée, et non
absence de signal chimique. Les raies peuvent être mélangées ou décalées vers
le rouge ; ne pas en déduire une composition sans courbe de transmission ni
tenir compte des métadonnées et du décalage spectral.

Les éléments spectroscopiques, polariseurs et filtres de densité neutre ne
sont pas inclus. Les filtres coronographiques MIRI sont explicitement signalés.
Ce catalogue statique ne modifie pas les recherches ou traitements de l'appli.
Les filtres Roman WFI sont des bandes larges sans cible chimique dédiée.

Sources :
https://svo2.cab.inta-csic.es/theory/fps/
https://jwst-docs.stsci.edu/jwst-near-infrared-camera/nircam-instrumentation/nircam-filters
https://jwst-docs.stsci.edu/jwst-mid-infrared-instrument/miri-instrumentation/miri-filters-and-dispersers
https://jwst-docs.stsci.edu/jppom/niriss-templates/niriss-imaging-template-parameters
https://hst-docs.stsci.edu/acsihb/chapter-10-imaging-reference-material/10-3-throughputs-and-correction-tables/sbc-f122m
https://ui.adsabs.harvard.edu/abs/2004PASP..116..965D/abstract
https://hst-docs.stsci.edu/hpiom/chapter-12-wide-field-camera-3-wfc3/12-5-wfc3-reference-information/12-5-1-wfc3-uvis-spectral-elements
https://hst-docs.stsci.edu/hpiom/chapter-12-wide-field-camera-3-wfc3/12-5-wfc3-reference-information/12-5-2-wfc3-ir-spectral-elements
https://www.stsci.edu/instruments/wfpc2/Wfpc2_hand4/wfpc2_inst_hb.pdf
https://glenn-schneider.com/FILTERS.html
https://hst-docs.stsci.edu/acsdhb/chapter-5-acs-data-analysis/5-5-ramp-filters
https://www.stsci.edu/hst/wfpc2/Wfpc2_hand_current/ch3_opticalfilters4.html
https://roman-docs.stsci.edu/roman-instruments/the-wide-field-instrument/observing-with-the-wfi/wfi-optical-elements
"""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Filtre:
    longueur_onde_um: float | None
    cibles: tuple[str, ...] = ()
    remarque: str = ""


FILTRES: dict[str, dict[str, dict[str, dict[str, Filtre]]]] = {
    "ROMAN": {
        "WFI": {
            "WFI": {
                "F062": Filtre(
                    0.6291, (),
                    "Bande large photométrique ; aucune raie chimique dédiée.",
                ),
                "F087": Filtre(
                    0.8696, (),
                    "Bande large photométrique ; aucune raie chimique dédiée.",
                ),
                "F106": Filtre(
                    1.0567, (),
                    "Bande large photométrique ; aucune raie chimique dédiée.",
                ),
                "F129": Filtre(
                    1.2901, (),
                    "Bande large photométrique ; aucune raie chimique dédiée.",
                ),
                "F146": Filtre(
                    1.4378, (),
                    "Bande ultra-large photométrique ; aucune raie chimique dédiée.",
                ),
                "F158": Filtre(
                    1.5749, (),
                    "Bande large photométrique ; aucune raie chimique dédiée.",
                ),
                "F184": Filtre(
                    1.8394, (),
                    "Bande large photométrique ; aucune raie chimique dédiée.",
                ),
                "F213": Filtre(
                    2.1230, (),
                    "Bande large photométrique ; aucune raie chimique dédiée.",
                ),
            },
        },
    },
    "JWST": {
        "MIRI": {
            "MIRIMAGE": {
                "F1000W": Filtre(9.953116, ('silicates',)),
                "F1065C": Filtre(10.562839, ('NH3', 'silicates'), 'Imagerie coronographique.'),
                "F1130W": Filtre(11.308501, ('HAP',)),
                "F1140C": Filtre(11.310303, (), 'Imagerie coronographique.'),
                "F1280W": Filtre(12.810138),
                "F1500W": Filtre(15.063506),
                "F1550C": Filtre(15.516774, (), 'Imagerie coronographique.'),
                "F1800W": Filtre(17.983722, ('silicates',)),
                "F2100W": Filtre(20.795005),
                "F2300C": Filtre(22.644644, (), 'Imagerie coronographique.'),
                "F2550W": Filtre(25.364002),
                "F2550WR": Filtre(25.365, (), 'Filtre redondant de F2550W ; valeur de référence STScI.'),
                "F560W": Filtre(5.635256),
                "F770W": Filtre(7.639334, ('HAP',)),
            },
        },
        "NIRCAM": {
            "LW": {
                "F250M": Filtre(2.503123, ('CH4',)),
                "F277W": Filtre(2.77621),
                "F300M": Filtre(2.996089, ('H2O glacée',)),
                "F322W2": Filtre(3.246782),
                "F323N": Filtre(3.236749, ('H2',), 'Filtre de roue pupille utilisé avec un filtre bloqueur.'),
                "F335M": Filtre(3.362248, ('HAP', 'CH4')),
                "F356W": Filtre(3.565477),
                "F360M": Filtre(3.623357),
                "F405N": Filtre(4.053118, ('H I : Br-alpha',), 'Filtre de roue pupille utilisé avec un filtre bloqueur.'),
                "F410M": Filtre(4.082973, ('H2O', 'CH4')),
                "F430M": Filtre(4.281295, ('CO2', 'N2')),
                "F444W": Filtre(4.401752),
                "F460M": Filtre(4.629602, ('CO',)),
                "F466N": Filtre(4.654399, ('CO',), 'Filtre de roue pupille utilisé avec un filtre bloqueur.'),
                "F470N": Filtre(4.707793, ('H2',), 'Filtre de roue pupille utilisé avec un filtre bloqueur.'),
                "F480M": Filtre(4.816549),
            },
            "SW": {
                "F070W": Filtre(0.70471),
                "F090W": Filtre(0.9024),
                "F115W": Filtre(1.154078),
                "F140M": Filtre(1.405341, ('H2O', 'CH4')),
                "F150W": Filtre(1.500898),
                "F150W2": Filtre(1.672016),
                "F162M": Filtre(1.627222, (), 'Filtre de roue pupille utilisé avec un filtre bloqueur.'),
                "F164N": Filtre(1.644508, ('[Fe II]',), 'Filtre de roue pupille utilisé avec un filtre bloqueur.'),
                "F182M": Filtre(1.845213, ('H2O', 'CH4')),
                "F187N": Filtre(1.874053, ('H I : Pa-alpha',)),
                "F200W": Filtre(1.987601),
                "F210M": Filtre(2.095594, ('H2O', 'CH4')),
                "F212N": Filtre(2.121242, ('H2',)),
            },
        },
        "NIRISS": {
            "NIS": {
                "F090W": Filtre(0.90039),
                "F115W": Filtre(1.150102),
                "F140M": Filtre(1.405134),
                "F150W": Filtre(1.498293),
                "F158M": Filtre(1.586646),
                "F200W": Filtre(1.983678),
                "F277W": Filtre(2.77579),
                "F356W": Filtre(3.594819),
                "F380M": Filtre(3.828358),
                "F430M": Filtre(4.28551),
                "F444W": Filtre(4.434596),
                "F480M": Filtre(4.816824),
            },
        },
    },
    "HST": {
        "ACS": {
            "HRC": {
                "F220W": Filtre(0.225444),
                "F250W": Filtre(0.271613),
                "F330W": Filtre(0.336299),
                "F344N": Filtre(0.34339, ('[Ne V]',)),
                "F435W": Filtre(0.432309),
                "F475W": Filtre(0.477573),
                "F502N": Filtre(0.502303, ('[O III]',)),
                "F550M": Filtre(0.557969),
                "F555W": Filtre(0.535574),
                "F606W": Filtre(0.588708),
                "F625W": Filtre(0.629519),
                "F658N": Filtre(0.658391, ('H I : H-alpha', '[N II]')),
                "F660N": Filtre(0.659944, ('[N II]', 'H I : H-alpha')),
                "F775W": Filtre(0.766508),
                "F814W": Filtre(0.810044),
                "F850LP": Filtre(0.914395),
                "F892N": Filtre(0.89164),
                "FR388N": Filtre(0.388026, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR459M": Filtre(0.459274, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR505N": Filtre(0.505005, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR656N": Filtre(0.655982, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR914M": Filtre(0.910581, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
            },
            "SBC": {
                "F115LP": Filtre(0.139259),
                "F122M": Filtre(0.126708, ('H I : Ly-alpha',)),
                "F125LP": Filtre(0.14262),
                "F140LP": Filtre(0.151884),
                "F150LP": Filtre(0.160502),
                "F165LP": Filtre(0.175729),
            },
            "WFC": {
                "F435W": Filtre(0.432985),
                "F475W": Filtre(0.474694),
                "F502N": Filtre(0.502302, ('[O III]',)),
                "F550M": Filtre(0.55814),
                "F555W": Filtre(0.536103),
                "F606W": Filtre(0.592188),
                "F625W": Filtre(0.631185),
                "F658N": Filtre(0.658395, ('H I : H-alpha', '[N II]')),
                "F660N": Filtre(0.659946, ('[N II]', 'H I : H-alpha')),
                "F775W": Filtre(0.769347),
                "F814W": Filtre(0.804553),
                "F850LP": Filtre(0.903148),
                "F892N": Filtre(0.891498),
                "FR1016N": Filtre(1.014949, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR388N": Filtre(0.388144, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR423N": Filtre(0.423012, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR459M": Filtre(0.458826, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR462N": Filtre(0.461985, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR505N": Filtre(0.505002, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR551N": Filtre(0.551, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR601N": Filtre(0.601012, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR647M": Filtre(0.646958, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR656N": Filtre(0.655994, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR716N": Filtre(0.715961, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR782N": Filtre(0.781897, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR853N": Filtre(0.852834, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR914M": Filtre(0.906753, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
                "FR931N": Filtre(0.930564, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
            },
        },
        "FOC": {
            "F48": {
                "F130LP": Filtre(0.372647),
                "F140W": Filtre(0.165787),
                "F150W": Filtre(0.17634),
                "F175W": Filtre(0.191547),
                "F180LP": Filtre(0.387086),
                "F195W": Filtre(0.227239),
                "F220W": Filtre(0.230453),
                "F275W": Filtre(0.278254),
                "F305LP": Filtre(0.486081),
                "F342W": Filtre(0.34023),
                "F430W": Filtre(0.415293),
            },
            "F96": {
                "F120M": Filtre(0.1544),
                "F130LP": Filtre(0.401727),
                "F130M": Filtre(0.14981),
                "F140M": Filtre(0.187663),
                "F140W": Filtre(0.163729),
                "F152M": Filtre(0.182987),
                "F165W": Filtre(0.209571),
                "F170M": Filtre(0.192153),
                "F175W": Filtre(0.197993),
                "F190M": Filtre(0.209248),
                "F195W": Filtre(0.240271),
                "F210M": Filtre(0.217905),
                "F220W": Filtre(0.232786),
                "F231M": Filtre(0.235592),
                "F253M": Filtre(0.255218),
                "F275W": Filtre(0.280026),
                "F278M": Filtre(0.280972),
                "F307M": Filtre(0.30619),
                "F320W": Filtre(0.311275),
                "F342W": Filtre(0.340371),
                "F346M": Filtre(0.347446),
                "F370LP": Filtre(0.577195),
                "F372M": Filtre(0.371033),
                "F410M": Filtre(0.408755),
                "F430W": Filtre(0.411714),
                "F437M": Filtre(0.425507),
                "F470M": Filtre(0.470256),
                "F480LP": Filtre(0.878898),
                "F486N": Filtre(0.486755),
                "F501N": Filtre(0.501958),
                "F502M": Filtre(0.498568),
                "F550M": Filtre(0.55073),
                "F600M": Filtre(0.578826),
                "F630M": Filtre(1.576798),
            },
        },
        "NICMOS": {
            "NIC1": {
                "F090M": Filtre(0.903455),
                "F095N": Filtre(0.953725, ('[S III]',)),
                "F097N": Filtre(0.971724),
                "F108N": Filtre(1.081612, ('He I',)),
                "F110M": Filtre(1.101817),
                "F110W": Filtre(1.123362),
                "F113N": Filtre(1.129769),
                "F140W": Filtre(1.426828),
                "F145M": Filtre(1.454835, ('H2O',)),
                "F160W": Filtre(1.60369),
                "F164N": Filtre(1.646, ('[Fe II]',)),
                "F165M": Filtre(1.64802),
                "F166N": Filtre(1.660626),
                "F170M": Filtre(1.705803),
                "F187N": Filtre(1.874956, ('H I : Pa-alpha',)),
                "F190N": Filtre(1.898942),
            },
            "NIC2": {
                "F110W": Filtre(1.123492),
                "F160W": Filtre(1.603037),
                "F165M": Filtre(1.650859),
                "F171M": Filtre(1.721008),
                "F180M": Filtre(1.796991, ('HCO2', 'C2')),
                "F187N": Filtre(1.874186, ('H I : Pa-alpha',)),
                "F187W": Filtre(1.871236),
                "F190N": Filtre(1.900428),
                "F204M": Filtre(2.035284, ('CH4',)),
                "F205W": Filtre(2.063608),
                "F207M": Filtre(2.08193),
                "F212N": Filtre(2.121802, ('H2',)),
                "F215N": Filtre(2.148343),
                "F216N": Filtre(2.163646, ('H I : Br-gamma',)),
                "F222M": Filtre(2.217527),
                "F237M": Filtre(2.368807, ('CO',)),
            },
            "NIC3": {
                "F108N": Filtre(1.079942, ('He I',)),
                "F110W": Filtre(1.120017),
                "F113N": Filtre(1.12834),
                "F150W": Filtre(1.534991),
                "F160W": Filtre(1.604157),
                "F164N": Filtre(1.646003, ('[Fe II]',)),
                "F166N": Filtre(1.658282),
                "F175W": Filtre(1.808994),
                "F187N": Filtre(1.874967, ('H I : Pa-alpha',)),
                "F190N": Filtre(1.900431),
                "F196N": Filtre(1.964216, ('[Si VI]',)),
                "F200N": Filtre(1.997916),
                "F212N": Filtre(2.121814, ('H2',)),
                "F215N": Filtre(2.148349),
                "F222M": Filtre(2.217563),
                "F240M": Filtre(2.395743, ('CO',)),
            },
        },
        "WFC3": {
            "IR": {
                "F098M": Filtre(0.986272),
                "F105W": Filtre(1.055025),
                "F110W": Filtre(1.153446),
                "F125W": Filtre(1.248607),
                "F126N": Filtre(1.258543, ('[Fe II]',)),
                "F127M": Filtre(1.274107),
                "F128N": Filtre(1.283665, ('H I : Pa-beta',)),
                "F130N": Filtre(1.301038),
                "F132N": Filtre(1.319346, ('H I : Pa-beta (décalée vers le rouge)',)),
                "F139M": Filtre(1.384181, ('H2O', 'CH4')),
                "F140W": Filtre(1.392321),
                "F153M": Filtre(1.533275, ('H2O', 'NH3')),
                "F160W": Filtre(1.537034),
                "F164N": Filtre(1.644996, ('[Fe II]',)),
                "F167N": Filtre(1.6676),
            },
            "UVIS1": {
                "F200LP": Filtre(0.497203),
                "F218W": Filtre(0.222517),
                "F225W": Filtre(0.237115),
                "F275W": Filtre(0.270929),
                "F280N": Filtre(0.279688, ('Mg II',)),
                "F300X": Filtre(0.281996),
                "F336W": Filtre(0.335443),
                "F343N": Filtre(0.343516, ('[Ne V]',)),
                "F350LP": Filtre(0.58739),
                "F373N": Filtre(0.373009, ('[O II]',)),
                "F390M": Filtre(0.389722),
                "F390W": Filtre(0.392367),
                "F395N": Filtre(0.395517, ('Ca II',)),
                "F410M": Filtre(0.410881),
                "F438W": Filtre(0.432624),
                "F467M": Filtre(0.46822),
                "F469N": Filtre(0.468821, ('He II',)),
                "F475W": Filtre(0.47731),
                "F475X": Filtre(0.49407),
                "F487N": Filtre(0.487143, ('H I : H-beta',)),
                "F502N": Filtre(0.500981, ('[O III]',)),
                "F547M": Filtre(0.54475),
                "F555W": Filtre(0.530842),
                "F600LP": Filtre(0.746812),
                "F606W": Filtre(0.588916),
                "F621M": Filtre(0.621887),
                "F625W": Filtre(0.624256),
                "F631N": Filtre(0.630419, ('[O I]',)),
                "F645N": Filtre(0.645341),
                "F656N": Filtre(0.656153, ('H I : H-alpha',)),
                "F657N": Filtre(0.656661, ('H I : H-alpha', '[N II]')),
                "F658N": Filtre(0.658563, ('[N II]',)),
                "F665N": Filtre(0.665589, ('H I : H-alpha (décalée vers le rouge)', '[N II] (décalée vers le rouge)')),
                "F673N": Filtre(0.676599, ('[S II]',)),
                "F680N": Filtre(0.687761, ('H I : H-alpha (décalée vers le rouge)', '[N II] (décalée vers le rouge)')),
                "F689M": Filtre(0.687676),
                "F763M": Filtre(0.761439),
                "F775W": Filtre(0.765137),
                "F814W": Filtre(0.803903),
                "F845M": Filtre(0.843908),
                "F850LP": Filtre(0.917614),
                "F953N": Filtre(0.953087, ('[S III]',)),
                "FQ232N": Filtre(0.232704, ('[C II]',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ243N": Filtre(0.242051, ('[Ne IV]',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ378N": Filtre(0.379239, ('[O II] (décalée vers le rouge)',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ387N": Filtre(0.387356, ('[Ne III]',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ422M": Filtre(0.421919, (), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ436N": Filtre(0.436735, ('[O III]', 'H I : H-gamma'), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ437N": Filtre(0.437127, ('[O III]',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ492N": Filtre(0.493348, ('H I : H-beta (décalée vers le rouge)',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ508N": Filtre(0.509113, ('[O III] (décalée vers le rouge)',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ575N": Filtre(0.575691, ('[N II]',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ619N": Filtre(0.619839, ('CH4',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ634N": Filtre(0.634926, (), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ672N": Filtre(0.671712, ('[S II]',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ674N": Filtre(0.673058, ('[S II]',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ727N": Filtre(0.727575, ('CH4',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ750N": Filtre(0.750244, (), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ889N": Filtre(0.889227, ('CH4',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ906N": Filtre(0.90579, ('CH4',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ924N": Filtre(0.924772, ('CH4',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ937N": Filtre(0.937266, ('CH4',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
            },
            "UVIS2": {
                "F200LP": Filtre(0.48753),
                "F218W": Filtre(0.222148),
                "F225W": Filtre(0.235765),
                "F275W": Filtre(0.270292),
                "F280N": Filtre(0.279687, ('Mg II',)),
                "F300X": Filtre(0.280535),
                "F336W": Filtre(0.33546),
                "F343N": Filtre(0.34352, ('[Ne V]',)),
                "F350LP": Filtre(0.585118),
                "F373N": Filtre(0.373009, ('[O II]',)),
                "F390M": Filtre(0.389699),
                "F390W": Filtre(0.39207),
                "F395N": Filtre(0.395513, ('Ca II',)),
                "F410M": Filtre(0.41087),
                "F438W": Filtre(0.432515),
                "F467M": Filtre(0.468222),
                "F469N": Filtre(0.468821, ('He II',)),
                "F475W": Filtre(0.477217),
                "F475X": Filtre(0.493739),
                "F487N": Filtre(0.487143, ('H I : H-beta',)),
                "F502N": Filtre(0.500981, ('[O III]',)),
                "F547M": Filtre(0.544725),
                "F555W": Filtre(0.53079),
                "F600LP": Filtre(0.745367),
                "F606W": Filtre(0.58877),
                "F621M": Filtre(0.621919),
                "F625W": Filtre(0.624196),
                "F631N": Filtre(0.630419, ('[O I]',)),
                "F645N": Filtre(0.645341),
                "F656N": Filtre(0.656153, ('H I : H-alpha',)),
                "F657N": Filtre(0.656658, ('H I : H-alpha', '[N II]')),
                "F658N": Filtre(0.658562, ('[N II]',)),
                "F665N": Filtre(0.665586, ('H I : H-alpha (décalée vers le rouge)', '[N II] (décalée vers le rouge)')),
                "F673N": Filtre(0.676597, ('[S II]',)),
                "F680N": Filtre(0.687742, ('H I : H-alpha (décalée vers le rouge)', '[N II] (décalée vers le rouge)')),
                "F689M": Filtre(0.68765),
                "F763M": Filtre(0.761276),
                "F775W": Filtre(0.764831),
                "F814W": Filtre(0.80293),
                "F845M": Filtre(0.84373),
                "F850LP": Filtre(0.916995),
                "F953N": Filtre(0.953079, ('[S III]',)),
                "FQ232N": Filtre(0.232704, ('[C II]',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ243N": Filtre(0.242051, ('[Ne IV]',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ378N": Filtre(0.379239, ('[O II] (décalée vers le rouge)',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ387N": Filtre(0.387356, ('[Ne III]',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ422M": Filtre(0.421919, (), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ436N": Filtre(0.436735, ('[O III]', 'H I : H-gamma'), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ437N": Filtre(0.437127, ('[O III]',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ492N": Filtre(0.493348, ('H I : H-beta (décalée vers le rouge)',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ508N": Filtre(0.509113, ('[O III] (décalée vers le rouge)',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ575N": Filtre(0.575691, ('[N II]',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ619N": Filtre(0.619839, ('CH4',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ634N": Filtre(0.634926, (), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ672N": Filtre(0.671712, ('[S II]',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ674N": Filtre(0.673058, ('[S II]',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ727N": Filtre(0.727575, ('CH4',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ750N": Filtre(0.750244, (), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ889N": Filtre(0.889227, ('CH4',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ906N": Filtre(0.90579, ('CH4',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ924N": Filtre(0.924772, ('CH4',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
                "FQ937N": Filtre(0.937266, ('CH4',), 'Filtre à quadrant : disponibilité limitée au quadrant concerné.'),
            },
        },
        "WFPC2": {
            "PC": {
                "F1042M": Filtre(1.022388),
                "F122M": Filtre(0.170927, ('H I : Ly-alpha',)),
                "F130LP": Filtre(0.580829),
                "F157W": Filtre(0.173243),
                "F160BW": Filtre(0.150698),
                "F165LP": Filtre(0.584882),
                "F170W": Filtre(0.182996),
                "F185W": Filtre(0.196862),
                "F218W": Filtre(0.220361),
                "F255W": Filtre(0.259961),
                "F300W": Filtre(0.298522),
                "F336W": Filtre(0.334429),
                "F343N": Filtre(0.342695, ('[Ne V]',)),
                "F375N": Filtre(0.373226, ('[O II]',)),
                "F380W": Filtre(0.398279),
                "F390N": Filtre(0.388833, ('CN',)),
                "F410M": Filtre(0.408781),
                "F437N": Filtre(0.43692, ('[O III]',)),
                "F439W": Filtre(0.431174),
                "F450W": Filtre(0.455711),
                "F467M": Filtre(0.466997),
                "F469N": Filtre(0.469437, ('He II',)),
                "F487N": Filtre(0.486519, ('H I : H-beta',)),
                "F502N": Filtre(0.501241, ('[O III]',)),
                "F547M": Filtre(0.548388),
                "F555W": Filtre(0.544292),
                "F569W": Filtre(0.564437),
                "F588N": Filtre(0.589351, ('He I',)),
                "F606W": Filtre(0.600125),
                "F622W": Filtre(0.61878),
                "F631N": Filtre(0.630644, ('[O I]',)),
                "F656N": Filtre(0.656381, ('H I : H-alpha',)),
                "F658N": Filtre(0.659082, ('[N II]',)),
                "F673N": Filtre(0.673227, ('[S II]',)),
                "F675W": Filtre(0.671768),
                "F702W": Filtre(0.69171),
                "F785LP": Filtre(0.868737),
                "F791W": Filtre(0.787247),
                "F814W": Filtre(0.799593),
                "F850LP": Filtre(0.911565),
                "F953N": Filtre(0.694998, ('[S III]',)),
                "FQCH4N": Filtre(0.543537, ('CH4',), 'Filtre à quadrant : identifiant de profil SVO.'),
                "FQUVN": Filtre(0.376448, ('[O II] (décalée vers le rouge)',), 'Filtre à quadrant : identifiant de profil SVO.'),
                "LRF": Filtre(None, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
            },
            "WF": {
                "F1042M": Filtre(1.02249),
                "F122M": Filtre(0.170525, ('H I : Ly-alpha',)),
                "F130LP": Filtre(0.580799),
                "F157W": Filtre(0.172982),
                "F160BW": Filtre(0.150681),
                "F165LP": Filtre(0.584916),
                "F170W": Filtre(0.182894),
                "F185W": Filtre(0.196845),
                "F218W": Filtre(0.220341),
                "F255W": Filtre(0.259941),
                "F300W": Filtre(0.298447),
                "F336W": Filtre(0.334409),
                "F343N": Filtre(0.342695, ('[Ne V]',)),
                "F375N": Filtre(0.373226, ('[O II]',)),
                "F380W": Filtre(0.398229),
                "F390N": Filtre(0.388833, ('CN',)),
                "F410M": Filtre(0.408779),
                "F437N": Filtre(0.43692, ('[O III]',)),
                "F439W": Filtre(0.431149),
                "F450W": Filtre(0.455622),
                "F467M": Filtre(0.466994),
                "F469N": Filtre(0.469437, ('He II',)),
                "F487N": Filtre(0.486519, ('H I : H-beta',)),
                "F502N": Filtre(0.501241, ('[O III]',)),
                "F547M": Filtre(0.548376),
                "F555W": Filtre(0.544221),
                "F569W": Filtre(0.564408),
                "F588N": Filtre(0.589351, ('He I',)),
                "F606W": Filtre(0.600101),
                "F622W": Filtre(0.618783),
                "F631N": Filtre(0.630644, ('[O I]',)),
                "F656N": Filtre(0.656381, ('H I : H-alpha',)),
                "F658N": Filtre(0.659082, ('[N II]',)),
                "F673N": Filtre(0.673227, ('[S II]',)),
                "F675W": Filtre(0.671809),
                "F702W": Filtre(0.691877),
                "F785LP": Filtre(0.869366),
                "F791W": Filtre(0.787556),
                "F814W": Filtre(0.800159),
                "F850LP": Filtre(0.911994),
                "F953N": Filtre(0.697291, ('[S III]',)),
                "FQCH4N33": Filtre(0.619942, ('CH4',), 'Filtre à quadrant : identifiant de profil SVO.'),
                "FQCH4N_B": Filtre(0.727852, ('CH4',), 'Filtre à quadrant : identifiant de profil SVO.'),
                "FQCH4N_C": Filtre(0.890054, ('CH4',), 'Filtre à quadrant : identifiant de profil SVO.'),
                "FQCH4N_D": Filtre(0.543538, ('CH4',), 'Filtre à quadrant : identifiant de profil SVO.'),
                "FQUVN33": Filtre(0.376446, ('[O II] (décalée vers le rouge)',), 'Filtre à quadrant : identifiant de profil SVO.'),
                "FQUVN_B": Filtre(0.38295, ('[O II] (décalée vers le rouge)',), 'Filtre à quadrant : identifiant de profil SVO.'),
                "FQUVN_C": Filtre(0.391291, ('[O II] (décalée vers le rouge)',), 'Filtre à quadrant : identifiant de profil SVO.'),
                "FQUVN_D": Filtre(0.399216, ('[O II] (décalée vers le rouge)',), 'Filtre à quadrant : identifiant de profil SVO.'),
                "LRF": Filtre(None, (), "Filtre à rampe : longueur d'onde variable selon le réglage."),
            },
        },
    },
}


def cibles_filtre(telescope, instrument, nom, detecteur=""):
    """Renvoie les cibles connues, () si non renseignées et None si non identifié."""
    telescope = str(telescope or "").strip().upper()
    instrument_parts = str(instrument or "").strip().upper().split("/", 1)
    instrument = instrument_parts[0]
    detecteur = str(detecteur or "").strip().upper().replace("/", "")
    if detecteur in {"", "UNKNOWN", "NONE", "N/A"} and len(instrument_parts) > 1:
        detecteur = instrument_parts[1].replace("/", "")
    if detecteur in {"UNKNOWN", "NONE", "N/A"}:
        detecteur = ""
    nom = str(nom or "").strip().upper()

    canaux = FILTRES.get(telescope, {}).get(instrument, {})
    if not canaux:
        return None
    if detecteur:
        if detecteur in canaux:
            canaux = {detecteur: canaux[detecteur]}
        elif instrument == "WFC3" and detecteur == "UVIS":
            canaux = {key: value for key, value in canaux.items() if key.startswith("UVIS")}
        elif instrument == "WFPC2" and detecteur in {"WF1", "WF2", "WF3", "PC1"}:
            key = "PC" if detecteur == "PC1" else "WF"
            canaux = {key: canaux[key]}
        elif instrument == "NIRCAM" and detecteur in {
            "NRCA1", "NRCA2", "NRCA3", "NRCA4",
            "NRCB1", "NRCB2", "NRCB3", "NRCB4",
        }:
            canaux = {"SW": canaux["SW"]}
        elif instrument == "NIRCAM" and detecteur in {
            "NRCALONG", "NRCBLONG", "NRCA5", "NRCB5",
        }:
            canaux = {"LW": canaux["LW"]}
        elif telescope == "ROMAN" and instrument == "WFI" and (
            detecteur == "MULTIPLE"
            or re.fullmatch(r"(?:WFI|SCA)(?:0[1-9]|1[0-8])", detecteur)
        ):
            canaux = {"WFI": canaux["WFI"]}
        else:
            return None

    cibles = {filtres[nom].cibles for filtres in canaux.values() if nom in filtres}
    return next(iter(cibles)) if len(cibles) == 1 else None


def filtres_en_tete(header):
    """Identifie les filtres explicitement renseignés dans un en-tête FITS."""
    telescope = str(header.get("TELESCOP") or "").strip().upper()
    instrument = str(header.get("INSTRUME") or "").strip().upper()
    detecteur = str(header.get("DETECTOR") or "").strip().upper()
    indisponibles = {"", "UNKNOWN", "NONE", "N/A"}

    def noms(value):
        value = str(value or "").strip().upper()
        if value in indisponibles or re.fullmatch(r"CLEAR[A-Z0-9]*", value):
            return []
        if cibles_filtre(telescope, instrument, value, detecteur) is not None:
            return [value]
        parties = re.split(r"[_/;,+\s]+", value)
        if len(parties) > 1 and all(
            part.startswith("CLEAR") or re.fullmatch(r"F[A-Z0-9]+|LRF", part)
            for part in parties
        ):
            return [part for part in parties if not part.startswith("CLEAR")]
        return [value]

    principal = noms(header.get("FILTER"))
    if not principal:
        principal = noms(header.get("FILTER1")) + noms(header.get("FILTER2"))
    pupille = str(header.get("PUPIL") or "").strip().upper()
    if pupille.startswith("F"):
        principal += noms(pupille)
    return [
        (nom, cibles_filtre(telescope, instrument, nom, detecteur))
        for nom in dict.fromkeys(principal)
    ]
