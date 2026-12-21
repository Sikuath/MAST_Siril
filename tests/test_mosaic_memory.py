import errno
import json
import os
import tempfile
import tracemalloc
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from reproject import reproject_interp
from reproject.mosaicking import find_optimal_celestial_wcs, reproject_and_coadd

from core.mosaic_memory import (
    MosaicScratch,
    MosaicScratchError,
    coadd_on_disk,
    mosaic_temporary_directory,
    write_float32_fits,
)
from telescope.HST.HST_Mosaic import discover_images as discover_hst
from telescope.JWST.JWST_Mosaic import discover_images as discover_jwst
from telescope.ROMAN.ROMAN_Mosaic import discover_images as discover_roman
from telescope.HST import HST_Mosaic
from telescope.JWST import JWST_Mosaic
from telescope.ROMAN import ROMAN_Mosaic
from tests.test_hst_mosaic import write_hst_image
from tests.test_roman_mosaic import write_roman_fits


class MosaicMemoryTests(unittest.TestCase):
    def test_configured_directory_is_used_by_reprojection_and_cleaned(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "scratch"
            previous = tempfile.tempdir
            observed = []
            wcs = WCS(naxis=2)
            wcs.wcs.crpix = [4, 4]
            wcs.wcs.crval = [10, 20]
            wcs.wcs.cdelt = [-0.0001, 0.0001]
            wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
            inputs = [(np.ones((8, 8), dtype=np.float32), wcs)]
            output_wcs, shape = find_optimal_celestial_wcs(inputs)

            def reproject_checked(*args, **kwargs):
                observed.extend(target.glob("tmp*/array_*"))
                return reproject_interp(*args, **kwargs)

            with mosaic_temporary_directory(target) as directory:
                self.assertEqual(tempfile.gettempdir(), str(directory))
                with MosaicScratch(directory) as scratch:
                    with patch("core.mosaic_memory.reproject_interp", side_effect=reproject_checked):
                        coadd_on_disk(scratch, inputs, output_wcs, shape)
            self.assertTrue(observed)
            self.assertFalse(list(target.iterdir()))
            self.assertEqual(tempfile.tempdir, previous)

    def test_standalone_scripts_use_configured_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / "config.json"
            temporary = root / "configured" / "temp"
            config.write_text(json.dumps({"mosaic_temp_directory": str(temporary)}))
            for module in (JWST_Mosaic, HST_Mosaic, ROMAN_Mosaic):
                source = root / module.__name__.split(".")[1]
                source.mkdir()
                with patch("core.siril.CONFIG_PATH", config), patch(
                    "sys.argv", ["mosaic", str(source)]
                ), redirect_stdout(StringIO()):
                    module.main()
                self.assertTrue(temporary.is_dir())
                self.assertFalse(list(temporary.iterdir()))

    def test_configured_path_must_be_a_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "file"
            path.write_text("not a directory")
            with self.assertRaises(OSError):
                with mosaic_temporary_directory(path):
                    self.fail("A file cannot be used as a temporary directory")

    def test_discovery_caches_each_mission_on_disk_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            write_hst_image(source / "image_drz.fits")
            write_roman_fits(source / "image_cal.fits")
            wcs = WCS(naxis=2)
            wcs.wcs.crpix = [2, 2]
            wcs.wcs.crval = [10, 20]
            wcs.wcs.cdelt = [-0.0001, 0.0001]
            wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
            fits.PrimaryHDU(
                np.ones((4, 4), dtype=np.float32), header=wcs.to_header()
            ).writeto(source / "image_i2d.fits")
            with MosaicScratch(source) as scratch:
                for discover in (discover_hst, discover_jwst, discover_roman):
                    groups, ignored = discover(source, scratch)
                    self.assertFalse(ignored)
                    self.assertIsInstance(next(iter(groups.values()))[0]["data"], np.memmap)
                self.assertTrue(list(source.glob(".mast_mosaic_*")))
            self.assertFalse(list(source.glob(".mast_mosaic_*")))

    def test_blockwise_coadd_matches_weighted_reference_and_writes_fits(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            wcs = WCS(naxis=2)
            wcs.wcs.crpix = [260, 260]
            wcs.wcs.crval = [10, 20]
            wcs.wcs.cdelt = [-0.0001, 0.0001]
            wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
            second_wcs = wcs.deepcopy()
            second_wcs.wcs.crpix[0] -= 40.37
            rng = np.random.default_rng(42)
            first = rng.uniform(0, 10, (530, 530)).astype(np.float32)
            second = rng.uniform(10, 20, (530, 530)).astype(np.float32)
            first[100:120, 100:120] = np.nan
            inputs = [(first, wcs), (second, second_wcs)]
            weights = [np.full(first.shape, 0.25), np.ones(second.shape)]
            output_wcs, shape = find_optimal_celestial_wcs(inputs, auto_rotate=True)
            expected, expected_footprint = reproject_and_coadd(
                inputs, output_wcs, shape_out=shape, input_weights=weights,
                reproject_function=reproject_interp, combine_function="mean",
            )
            with MosaicScratch(path) as scratch:
                actual, footprint = coadd_on_disk(
                    scratch, inputs, output_wcs, shape, weights
                )
                self.assertIsInstance(actual, np.memmap)
                np.testing.assert_allclose(actual, expected, rtol=1e-6, atol=1e-6)
                np.testing.assert_allclose(footprint, expected_footprint, atol=1e-6)
                write_float32_fits(scratch, actual, output_wcs.to_header(), path / "out.fits")
                with fits.open(path / "out.fits") as hdul:
                    self.assertEqual(hdul[0].data.dtype.itemsize, 4)
                    np.testing.assert_allclose(hdul[0].data, expected, rtol=1e-6, atol=1e-6)

    def test_scanning_many_images_keeps_python_allocations_bounded(self):
        if tracemalloc.is_tracing():
            self.skipTest("tracemalloc already in use")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            wcs = WCS(naxis=2)
            wcs.wcs.crpix = [256, 256]
            wcs.wcs.crval = [10, 20]
            wcs.wcs.cdelt = [-0.0001, 0.0001]
            wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
            data = np.ones((512, 512), dtype=np.float32)
            for index in range(32):
                fits.PrimaryHDU(data, header=wcs.to_header()).writeto(
                    path / f"{index:03d}_i2d.fits"
                )
            del data
            with MosaicScratch(path) as scratch:
                tracemalloc.start()
                try:
                    with redirect_stdout(StringIO()):
                        groups, ignored = discover_jwst(path, scratch)
                    _, peak = tracemalloc.get_traced_memory()
                finally:
                    tracemalloc.stop()
                self.assertFalse(ignored)
                self.assertEqual(sum(map(len, groups.values())), 32)
                self.assertLess(peak, 16 * 1024**2)

    @unittest.skipUnless(hasattr(os, "posix_fallocate"), "posix_fallocate unavailable")
    def test_disk_allocation_failure_is_reported_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            with self.assertRaisesRegex(MosaicScratchError, "fichier temporaire"):
                with MosaicScratch(path) as scratch:
                    with patch("os.posix_fallocate", side_effect=OSError(errno.ENOSPC, "disk full")):
                        scratch.array((4, 4), np.float32)
            self.assertFalse(list(path.glob(".mast_mosaic_*")))

    def test_discovery_does_not_ignore_scratch_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            write_roman_fits(path / "image_cal.fits")
            with MosaicScratch(path) as scratch:
                with patch.object(scratch, "array", side_effect=MosaicScratchError("disk full")):
                    with self.assertRaisesRegex(MosaicScratchError, "disk full"):
                        discover_roman(path, scratch)


if __name__ == "__main__":
    unittest.main()
