import base64
import json
import unittest
import urllib.error
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
from astropy.io import fits
from PIL import Image
from streamlit.testing.v1 import AppTest

from core.coverage import project_region
from core.sky_background import (
    coverage_wcs,
    dss_request_parameters,
    fetch_dss_fits,
    project_dss_background,
)


class SkyBackgroundTests(unittest.TestCase):
    def test_wcs_matches_coverage_projection_at_ra_wrap_and_high_declination(self):
        bounds = (-2, -1, 1, 2)
        size = 90
        pixels = np.array([[10, 10], [72, 12], [65, 75], [14, 70]])
        for ra, dec in ((359.999, 0), (0.001, 82), (150, -75)):
            with self.subTest(ra=ra, dec=dec):
                center = tuple(np.deg2rad([ra, dec]))
                wcs = coverage_wcs(center, bounds, size)
                sky = np.column_stack(wcs.all_pix2world(pixels[:, 0], pixels[:, 1], 0))
                polygon = project_region(sky, center)
                expected = np.column_stack((
                    bounds[2] - (pixels[:, 0] + 0.5) * 3 / size,
                    bounds[3] - (pixels[:, 1] + 0.5) * 3 / size,
                ))
                np.testing.assert_allclose(np.asarray(polygon.exterior.coords)[:-1], expected, atol=1e-8)

    def test_rotated_source_reprojects_feature_and_reports_partial_coverage(self):
        size = 80
        target = coverage_wcs(tuple(np.deg2rad([359.99, 78])), (-2, -2, 2, 2), size)
        source = target.deepcopy()
        angle = np.deg2rad(28)
        source.wcs.pc = [[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]
        y, x = np.indices((size, size))
        data = np.exp(-((x - 52) ** 2 + (y - 35) ** 2) / 40).astype(np.float32)
        output = BytesIO()
        fits.PrimaryHDU(data, header=source.to_header()).writeto(output)
        url, survey, partial = project_dss_background(output.getvalue(), target, size)
        image = np.array(Image.open(BytesIO(base64.b64decode(url.split(",", 1)[1]))))
        ra, dec = source.all_pix2world(52, 35, 0)
        px, py = target.all_world2pix(ra, dec, 0)
        self.assertGreater(image[round(float(py)), round(float(px)), 0], 245)
        self.assertLess(image[35, 27, 0], 20)
        self.assertEqual(survey, "DSS")
        self.assertTrue(partial)
        self.assertEqual(image[0, 0, 3], 0)

    def test_request_limits_and_bad_responses(self):
        center = tuple(np.deg2rad([0.001, 80]))
        params = dss_request_parameters(coverage_wcs(center, (-1, -1, 1, 1)), 550)
        self.assertLess(params["w"], 60)
        with self.assertRaisesRegex(ValueError, "60 minutes"):
            dss_request_parameters(coverage_wcs(center, (-31, -31, 31, 31)), 550)
        with self.assertRaisesRegex(ValueError, "Dimensions"):
            coverage_wcs(center, (-1, -1, 1, 1), 0)
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b"not FITS"
        opener = MagicMock()
        opener.open.return_value = response
        with patch("core.sky_background.urllib.request.build_opener", return_value=opener):
            with self.assertRaisesRegex(RuntimeError, "FITS"):
                fetch_dss_fits(params)
            opener.open.side_effect = urllib.error.URLError("indisponible")
            with self.assertRaisesRegex(RuntimeError, "indisponible"):
                fetch_dss_fits(params)
        with self.assertRaisesRegex(RuntimeError, "invalide"):
            project_dss_background(b"not FITS", coverage_wcs(center, (-1, -1, 1, 1)))
        output = BytesIO()
        fits.PrimaryHDU(np.ones((10, 10))).writeto(output)
        with self.assertRaisesRegex(RuntimeError, "WCS céleste"):
            project_dss_background(output.getvalue(), coverage_wcs(center, (-1, -1, 1, 1)))

    def test_optional_background_and_failure_keep_chart_available(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        app.session_state["observation_types_auto_started"] = True
        app.session_state["observations"] = [{
            "obsid": "1", "filters": "F090W", "s_region": "POLYGON 0 0 0.01 0 0.01 0.01 0 0.01",
            "obs_collection": "JWST", "instrument_name": "NIRCAM", "target_name": "test",
            "dataproduct_type": "IMAGE", "calib_level": 3,
        }]
        app.session_state["selected_observation_ids"] = ["1"]
        with patch("ui.coverage.cached_dss_background", side_effect=RuntimeError("test DSS")) as fetch:
            app.run()
            self.assertFalse(app.exception)
            checkbox = next(item for item in app.checkbox if item.label == "Afficher le fond de ciel DSS")
            opaque = next(item for item in app.checkbox if item.label == "Afficher le fond DSS sans transparence")
            self.assertTrue(checkbox.value)
            self.assertFalse(opaque.value)
            fetch.assert_called_once()
            self.assertTrue(any("test DSS" in warning.value for warning in app.warning))
            self.assertTrue(app.get("vega_lite_chart"))
            checkbox.uncheck().run()
            self.assertFalse(app.exception)
            fetch.assert_called_once()
            self.assertTrue(next(item for item in app.checkbox if item.label == opaque.label).disabled)
            self.assertFalse(any("test DSS" in warning.value for warning in app.warning))
            fetch.side_effect = None
            fetch.return_value = ("data:image/png;base64,abc", "DSS", True)
            checkbox.check().run()
            self.assertFalse(app.exception)
            self.assertTrue(any("partie de la grille" in warning.value for warning in app.warning))
            self.assertTrue(app.get("vega_lite_chart"))
            spec = json.loads(app.get("vega_lite_chart")[0].proto.spec)
            self.assertEqual(spec["layer"][0]["mark"]["opacity"], 0.25)
            opaque = next(item for item in app.checkbox if item.label == opaque.label)
            opaque.check().run()
            self.assertFalse(app.exception)
            spec = json.loads(app.get("vega_lite_chart")[0].proto.spec)
            self.assertEqual(spec["layer"][0]["mark"]["opacity"], 1)
            opaque.uncheck().run()
            spec = json.loads(app.get("vega_lite_chart")[0].proto.spec)
            self.assertEqual(spec["layer"][0]["mark"]["opacity"], 0.25)

    def test_background_chart_fills_scaled_plot(self):
        from shapely.geometry import box
        from ui.coverage import coverage_chart

        reference = box(-1, -1, 1, 1)
        filters = {"test": {"geometry": reference}}
        spec = coverage_chart(reference, filters, reference, "data:image/png;base64,abc").to_dict()
        image = spec["layer"][0]
        self.assertFalse(image["mark"]["aspect"])
        self.assertEqual(image["encoding"]["x2"]["field"], "x2")
        self.assertEqual(image["encoding"]["y2"]["field"], "y2")
        records = spec["datasets"][image["data"]["name"]]
        self.assertEqual(records[0]["x"], -records[0]["x2"])
        self.assertEqual(records[0]["y"], -records[0]["y2"])

    def test_successful_background_is_cached(self):
        from ui.coverage import cached_dss_background

        cached_dss_background.clear()
        try:
            with patch("ui.coverage.fetch_dss_fits", return_value=b"FITS") as fetch:
                with patch("ui.coverage.project_dss_background", return_value=("image", "DSS", False)):
                    center = tuple(np.deg2rad([10, 20]))
                    bounds = (-1, -1, 1, 1)
                    self.assertEqual(cached_dss_background(center, bounds), ("image", "DSS", False))
                    self.assertEqual(cached_dss_background(center, bounds), ("image", "DSS", False))
                    fetch.assert_called_once()
        finally:
            cached_dss_background.clear()


if __name__ == "__main__":
    unittest.main()
