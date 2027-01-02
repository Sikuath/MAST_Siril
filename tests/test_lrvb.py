import tempfile
import unittest
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from core.lrvb import (
    align_mosaics,
    compose_lrvb,
    load_mosaic,
    preview_rgb,
    preview_white_level,
    save_rgb_layers,
    sky_area,
)


def make_header(crpix1=3):
    wcs = WCS(naxis=2)
    wcs.wcs.crpix = [crpix1, 3]
    wcs.wcs.cdelt = [-0.01, 0.01]
    wcs.wcs.crval = [10, 20]
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    header = wcs.to_header()
    header["BUNIT"] = "MJy/sr"
    return header


class LrvbTests(unittest.TestCase):
    def test_repaired_mosaic_uses_original_footprint(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test_mosaic_REPAIRED.fits"
            footprint = Path(folder) / "test_mosaic_footprint.fits"
            weights = np.ones((5, 5), np.float32)
            weights[0, 0] = 0
            fits.writeto(path, np.ones((5, 5), np.float32), make_header())
            fits.writeto(footprint, weights, make_header())
            data, _, _ = load_mosaic(path)
            self.assertTrue(np.isnan(data[0, 0]))
            self.assertEqual(data[1, 1], 1)

    def test_mosaic_footprint_masks_only_pixels_without_coverage(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test_mosaic.fits"
            footprint = Path(folder) / "test_mosaic_footprint.fits"
            values = np.ones((5, 5), np.float32)
            values[0, 0] = values[1, 1] = 0
            weights = np.ones((5, 5), np.float32)
            weights[0, 0] = 0
            weights[2, 2] = np.nan
            fits.writeto(path, values, make_header())
            fits.writeto(footprint, weights, make_header())
            data, _, _ = load_mosaic(path)
            self.assertTrue(np.isnan(data[0, 0]))
            self.assertTrue(np.isnan(data[2, 2]))
            self.assertEqual(data[1, 1], 0)
            self.assertEqual(data[3, 3], 1)

    def test_mosaic_rejects_misaligned_footprint(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test_mosaic.fits"
            footprint = Path(folder) / "test_mosaic_footprint.fits"
            fits.writeto(path, np.ones((5, 5)), make_header())
            fits.writeto(footprint, np.ones((5, 5)), make_header(crpix1=4))
            with self.assertRaisesRegex(ValueError, "WCS du masque.*incompatible"):
                load_mosaic(path)

    def test_compressed_roman_footprint_is_applied(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "roman_mosaic.fits"
            footprint = Path(folder) / "roman_mosaic_footprint.fits"
            weights = np.ones((5, 5), np.float32)
            weights[2, 2] = 0
            for output, values in ((path, np.ones((5, 5), np.float32)), (footprint, weights)):
                fits.HDUList([
                    fits.PrimaryHDU(),
                    fits.CompImageHDU(values, header=make_header(), compression_type="GZIP_2", quantize_level=0),
                ]).writeto(output)
            data, _, _ = load_mosaic(path)
            self.assertTrue(np.isnan(data[2, 2]))
            self.assertEqual(data[0, 0], 1)

    def test_alignment_uses_reference_wcs_and_preserves_no_coverage(self):
        with tempfile.TemporaryDirectory() as folder:
            red = Path(folder) / "red_mosaic.fits"
            shifted = Path(folder) / "shifted_mosaic.fits"
            fits.writeto(red, np.ones((7, 7), dtype=np.float32), make_header())
            fits.writeto(
                shifted,
                np.tile(np.arange(5, dtype=np.float32), (5, 1)),
                make_header(crpix1=4),
            )
            layers, header, units, reference = align_mosaics([red, red, shifted, red])

            self.assertAlmostEqual(layers[2][2, 1], 2.0, places=4)
            self.assertTrue(np.isnan(layers[2][2, -1]))
            self.assertEqual(header["BUNIT"], "MJy/sr")
            self.assertEqual(units, ["MJy/sr"] * 4)
            self.assertEqual(reference, "L")

    def test_selects_largest_sky_area_not_largest_pixel_count(self):
        with tempfile.TemporaryDirectory() as folder:
            luminance = Path(folder) / "l_mosaic.fits"
            red = Path(folder) / "r_mosaic.fits"
            wide_header = make_header()
            wide_header["CDELT1"] = -0.03
            wide_header["CDELT2"] = 0.03
            wide_header["OBJECT"] = "reference L"
            narrow_header = make_header()
            narrow_header["CRPIX1"] = 5.5
            narrow_header["CRPIX2"] = 5.5
            fits.writeto(luminance, np.ones((5, 5)), wide_header)
            fits.writeto(red, np.ones((10, 10)), narrow_header)
            layers, header, _, reference = align_mosaics(
                [luminance, red, red, red]
            )

            self.assertEqual(reference, "L")
            self.assertEqual(header["OBJECT"], "reference L")
            self.assertTrue(all(layer.shape == (5, 5) for layer in layers))
            self.assertAlmostEqual(layers[1][2, 2], 1)
            self.assertTrue(np.isnan(layers[1][0, 0]))

    def test_alignment_uses_coarsest_pixel_scale_for_output_grid(self):
        with tempfile.TemporaryDirectory() as folder:
            detailed = Path(folder) / "detailed_mosaic.fits"
            coarse = Path(folder) / "coarse_mosaic.fits"
            detailed_header = make_header()
            detailed_header["CDELT1"] = -0.005
            detailed_header["CDELT2"] = 0.005
            coarse_header = make_header()
            fits.writeto(detailed, np.ones((18, 18)), detailed_header)
            fits.writeto(coarse, np.ones((8, 8)), coarse_header)

            layers, header, _, reference = align_mosaics(
                [detailed, coarse, coarse, coarse]
            )

            self.assertEqual(reference, "L")
            self.assertEqual(layers[0].shape, (9, 9))
            self.assertTrue(all(layer.shape == (9, 9) for layer in layers))
            self.assertAlmostEqual(abs(header["CDELT1"]), 0.01)
            self.assertAlmostEqual(abs(header["CDELT2"]), 0.01)
            self.assertTrue(np.isfinite(layers[0][4, 4]))

    def test_sky_area_handles_longitude_wrap(self):
        header = make_header()
        header["CRVAL1"] = 359.999
        area = sky_area(WCS(header).celestial, (10, 10))
        expected = np.deg2rad(0.1) ** 2
        self.assertAlmostEqual(area / expected, 1.0, places=4)

    def test_composition_coefficients_masks_and_fits_export(self):
        l = np.array([[4, 4], [4, np.nan]], dtype=np.float32)
        red = np.array([[2, -1], [0, 1]], dtype=np.float32)
        green = np.array([[1, 2], [0, 1]], dtype=np.float32)
        blue = np.array([[1, 1], [0, 1]], dtype=np.float32)
        coefficients = (0.5, 1, 2, 1)
        rgb = compose_lrvb([l, red, green, blue], coefficients)
        np.testing.assert_allclose(rgb[:, 0, 0], [2.4, 2.4, 1.2])
        self.assertEqual(rgb[0, 0, 1], 0)
        np.testing.assert_array_equal(rgb[:, 1, 0], 0)
        self.assertTrue(np.isnan(rgb[:, 1, 1]).all())
        white_level = preview_white_level(rgb)
        preview = preview_rgb(rgb, white_level)
        self.assertEqual(preview.shape, (2, 2, 3))
        self.assertLess(preview_rgb(rgb * 0.5, white_level)[0, 0, 0], preview[0, 0, 0])

        with tempfile.TemporaryDirectory() as folder:
            prefix = Path(folder) / "result"
            sources = [Path(f"source_{channel}.fits") for channel in "LRVB"]
            outputs = save_rgb_layers(prefix, rgb, make_header(), sources, coefficients)
            self.assertEqual([path.name for path in outputs], [
                "result_R.fits", "result_V.fits", "result_B.fits"
            ])
            for index, (channel, output) in enumerate(zip("RVB", outputs)):
                with fits.open(output) as hdul:
                    np.testing.assert_allclose(hdul[0].data, rgb[index])
                    self.assertEqual(hdul[0].data.ndim, 2)
                    self.assertEqual(WCS(hdul[0].header).celestial.pixel_n_dim, 2)
                    self.assertIn(f"Channel {channel}", str(hdul[0].header["HISTORY"]))
                    self.assertIn("source_L.fits", str(hdul[0].header["HISTORY"]))
            with self.assertRaises(OSError):
                save_rgb_layers(prefix, rgb, make_header(), sources, coefficients)
            blocked_prefix = Path(folder) / "blocked"
            (Path(folder) / "blocked_V.fits").touch()
            with self.assertRaises(FileExistsError):
                save_rgb_layers(blocked_prefix, rgb, make_header(), sources, coefficients)
            self.assertFalse((Path(folder) / "blocked_R.fits").exists())

    def test_missing_celestial_wcs_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "invalid_mosaic.fits"
            fits.writeto(path, np.ones((3, 3)))
            with self.assertRaisesRegex(ValueError, "WCS"):
                align_mosaics([path] * 4)

    def test_layers_without_common_sky_coverage_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            red = Path(folder) / "red_mosaic.fits"
            other = Path(folder) / "other_mosaic.fits"
            distant_header = make_header()
            distant_header["CRVAL1"] = 150
            fits.writeto(red, np.ones((5, 5)), make_header())
            fits.writeto(other, np.ones((5, 5)), distant_header)
            with self.assertRaisesRegex(ValueError, "aucun pixel valide en commun"):
                align_mosaics([red, red, other, red])

if __name__ == "__main__":
    unittest.main()
