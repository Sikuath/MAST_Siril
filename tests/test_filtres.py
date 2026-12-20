import unittest

from core.filtres import FILTRES, cibles_filtre, filtres_en_tete


class FilterCatalogueTests(unittest.TestCase):
    def test_reference_filters_and_targets_are_in_instrument_channels(self):
        halpha = FILTRES["HST"]["WFC3"]["UVIS1"]["F656N"]
        self.assertAlmostEqual(halpha.longueur_onde_um, 0.656, delta=0.005)
        self.assertEqual(halpha.cibles, ("H I : H-alpha",))
        iron = FILTRES["JWST"]["NIRCAM"]["SW"]["F164N"]
        self.assertAlmostEqual(iron.longueur_onde_um, 1.645, delta=0.005)
        self.assertEqual(iron.cibles, ("[Fe II]",))
        self.assertIsNone(FILTRES["HST"]["WFPC2"]["WF"]["LRF"].longueur_onde_um)
        for instrument in ("ACS", "WFC3", "WFPC2", "NICMOS", "FOC"):
            self.assertTrue(FILTRES["HST"][instrument])
        for instrument in ("NIRCAM", "MIRI", "NIRISS"):
            self.assertTrue(FILTRES["JWST"][instrument])
        self.assertEqual(len(FILTRES["ROMAN"]["WFI"]["WFI"]), 8)
        roman_filter = FILTRES["ROMAN"]["WFI"]["WFI"]["F213"]
        self.assertAlmostEqual(roman_filter.longueur_onde_um, 2.1230)
        self.assertEqual(roman_filter.cibles, ())
        self.assertIn("aucune raie", roman_filter.remarque)

    def test_identification_respects_instrument_and_detector(self):
        self.assertEqual(cibles_filtre("HST", "WFC3", "F658N", "UVIS"), ("[N II]",))
        self.assertEqual(
            cibles_filtre("HST", "ACS", "F658N", "WFC"),
            ("H I : H-alpha", "[N II]"),
        )
        self.assertIsNone(cibles_filtre("HST", "WFC3", "F658N", "IR"))
        self.assertEqual(cibles_filtre("JWST", "NIRCAM", "F164N", "NRCA1"), ("[Fe II]",))
        self.assertIsNone(cibles_filtre("JWST", "NIRCAM", "F164N", "NRCALONG"))
        self.assertIsNone(cibles_filtre("JWST", "INCONNU", "F164N"))
        self.assertEqual(cibles_filtre("JWST", "NIRCAM", "F200W"), ())
        self.assertEqual(cibles_filtre("ROMAN", "WFI", "F062", "WFI01"), ())
        self.assertEqual(cibles_filtre("ROMAN", "WFI", "F146", "SCA18"), ())
        self.assertEqual(cibles_filtre("ROMAN", "WFI", "F062", "MULTIPLE"), ())
        self.assertIsNone(cibles_filtre("ROMAN", "WFI", "GRISM", "WFI01"))
        self.assertIsNone(cibles_filtre("ROMAN", "WFI", "F062", "WFI19"))

    def test_combined_filters_pupil_and_missing_metadata(self):
        self.assertEqual(filtres_en_tete({
            "TELESCOP": "JWST", "INSTRUME": "NIRCAM",
            "FILTER": "F150W2", "PUPIL": "F164N",
        }), [("F150W2", ()), ("F164N", ("[Fe II]",))])
        self.assertEqual(filtres_en_tete({
            "TELESCOP": "HST", "INSTRUME": "ACS", "DETECTOR": "WFC",
            "FILTER1": "CLEAR1L", "FILTER2": "F502N",
        }), [("F502N", ("[O III]",))])
        self.assertEqual(filtres_en_tete({
            "TELESCOP": "HST", "INSTRUME": "ACS", "DETECTOR": "WFC",
            "FILTER": "F502N_F658N",
        }), [("F502N", ("[O III]",)), ("F658N", ("H I : H-alpha", "[N II]"))])
        self.assertEqual(filtres_en_tete({
            "TELESCOP": "HST", "INSTRUME": "WFPC2", "DETECTOR": "WF3",
            "FILTER": "FQCH4N_C",
        }), [("FQCH4N_C", ("CH4",))])
        self.assertEqual(filtres_en_tete({
            "TELESCOP": "ROMAN", "INSTRUME": "WFI", "DETECTOR": "WFI01",
            "FILTER": "F146",
        }), [("F146", ())])
        self.assertEqual(filtres_en_tete({"FILTER": "F502N"}), [("F502N", None)])
        self.assertEqual(filtres_en_tete({}), [])


if __name__ == "__main__":
    unittest.main()
