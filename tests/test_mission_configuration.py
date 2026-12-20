import unittest

from core.dictionary import TELESCOPE_INSTRUMENTS, instrument_score, is_imaging_product
from core.mast import MISSIONS, mission_matches


class MissionConfigurationTests(unittest.TestCase):
    def test_only_selected_missions_are_listed_and_hidden_from_all_results(self):
        self.assertEqual(
            MISSIONS,
            [
                "Toutes",
                "JWST",
                "Roman",
                "HST",
                "Euclid",
                "Spitzer",
                "GALEX",
                "Chandra",
                "XMM",
            ],
        )
        for mission in ("TESS", "Kepler", "FUSE"):
            observation = {"obs_collection": mission}
            with self.subTest(mission=mission):
                self.assertFalse(mission_matches(observation, "Toutes"))
                self.assertFalse(mission_matches(observation, mission))

        for mission in MISSIONS[1:]:
            with self.subTest(mission=mission):
                self.assertTrue(
                    mission_matches({"obs_collection": mission.upper()}, "Toutes")
                )
                self.assertTrue(
                    mission_matches({"obs_collection": mission.upper()}, mission)
                )

    def test_instrument_preferences_match_the_configured_imaging_set(self):
        self.assertEqual(set(TELESCOPE_INSTRUMENTS["Spitzer"]), {"IRAC", "MIPS"})
        self.assertEqual(
            set(TELESCOPE_INSTRUMENTS["Chandra"]),
            {"ACIS-I", "ACIS-S", "HRC-I"},
        )
        self.assertEqual(set(TELESCOPE_INSTRUMENTS["XMM"]), {"EPIC", "OM"})
        self.assertEqual(
            set(TELESCOPE_INSTRUMENTS["HST"]),
            {"ACS", "WFC3", "WFPC2", "NICMOS", "FOC"},
        )
        self.assertEqual(instrument_score("Chandra", "HRC-S"), 0)
        self.assertGreater(instrument_score("Chandra", "ACIS-I"), 0)
        self.assertGreater(instrument_score("XMM", "EPIC MOS1"), 0)
        self.assertEqual(instrument_score("XMM", "RGS1"), 0)

    def test_chandra_imaging_rules_keep_selected_detectors_only(self):
        base_product = {
            "obs_collection": "Chandra",
            "dataproduct_type": "IMAGE",
            "calib_level": 2,
            "productType": "SCIENCE",
            "productFilename": "observation_image.fits",
        }
        for instrument in ("ACIS-I", "ACIS-S", "HRC-I"):
            with self.subTest(instrument=instrument):
                self.assertTrue(
                    is_imaging_product({**base_product, "instrument_name": instrument})
                )
        self.assertFalse(
            is_imaging_product({**base_product, "instrument_name": "HRC-S"})
        )


if __name__ == "__main__":
    unittest.main()
