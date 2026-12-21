import base64
import math
import threading
import urllib.error
import urllib.parse
import urllib.request
from io import BytesIO

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.wcs import WCS
from PIL import Image
from reproject import reproject_interp


_DSS_URL = "https://archive.stsci.edu/cgi-bin/dss_search"
_DSS_LOCK = threading.Lock()
_MAX_RESPONSE_BYTES = 32 * 1024 * 1024


def coverage_wcs(center, bounds, size=550):
    xmin, ymin, xmax, ymax = bounds
    if size <= 0:
        raise ValueError("Dimensions de la grille céleste invalides.")
    step = (xmax - xmin) / (size * 60)
    if not np.isfinite(step) or step <= 0 or not np.isclose(ymax - ymin, xmax - xmin):
        raise ValueError("Dimensions de la grille céleste invalides.")
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---ZEA", "DEC--ZEA"]
    wcs.wcs.crval = np.rad2deg(center)
    wcs.wcs.cdelt = [-step, -step]
    wcs.wcs.crpix = [0.5 + xmax / (60 * step), 0.5 + ymax / (60 * step)]
    return wcs


def dss_request_parameters(wcs, size):
    points = np.linspace(-0.5, size - 0.5, 9)
    x = np.concatenate((points, points, np.full(9, -0.5), np.full(9, size - 0.5)))
    y = np.concatenate((np.full(9, -0.5), np.full(9, size - 0.5), points, points))
    center_ra, center_dec = wcs.all_pix2world((size - 1) / 2, (size - 1) / 2, 0)
    ra, dec = wcs.all_pix2world(x, y, 0)
    if not np.isfinite([center_ra, center_dec, *ra, *dec]).all():
        raise ValueError("Impossible de déterminer la zone céleste du fond DSS.")
    center = SkyCoord(ra=center_ra * u.deg, dec=center_dec * u.deg, frame="icrs")
    edge = SkyCoord(ra=ra * u.deg, dec=dec * u.deg, frame="icrs")
    longitude, latitude = center.spherical_offsets_to(edge)
    width = max(0.1, math.ceil(2 * np.max(np.abs(longitude.arcmin)) * 1.05 * 100) / 100)
    height = max(0.1, math.ceil(2 * np.max(np.abs(latitude.arcmin)) * 1.05 * 100) / 100)
    if width > 60 or height > 60:
        raise ValueError("La zone dépasse la limite DSS de 60 minutes d'arc par côté.")
    return {
        "r": float(center_ra) % 360, "d": float(center_dec), "e": "J2000",
        "h": height, "w": width, "f": "fits", "c": "none", "v": "poss2ukstu_red",
    }


class _DSSRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urllib.parse.urlsplit(newurl)
        if url.scheme != "https" or url.hostname != "archive.stsci.edu":
            raise RuntimeError("Redirection DSS vers un serveur non autorisé.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_dss_fits(parameters):
    url = f"{_DSS_URL}?{urllib.parse.urlencode(parameters)}"
    request = urllib.request.Request(url, headers={"User-Agent": "MAST-Siril-Explorer/0.3"})
    opener = urllib.request.build_opener(_DSSRedirectHandler())
    try:
        with _DSS_LOCK, opener.open(request, timeout=30) as response:
            data = response.read(_MAX_RESPONSE_BYTES + 1)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Impossible de récupérer le fond DSS : {exc}") from exc
    if len(data) > _MAX_RESPONSE_BYTES:
        raise RuntimeError("Le fond DSS dépasse la taille maximale de 32 Mio.")
    if not data.startswith(b"SIMPLE  ="):
        raise RuntimeError("Le serveur DSS n'a pas retourné une image FITS disponible.")
    return data


def project_dss_background(data, target_wcs, size=550):
    try:
        with fits.open(BytesIO(data), memmap=False) as hdus:
            source = hdus[0]
            if source.data is None or source.data.ndim != 2 or not source.data.size:
                raise ValueError("L'image DSS ne contient pas de données 2D.")
            source_wcs = WCS(source.header, hdus).celestial
            if not source_wcs.has_celestial or source_wcs.pixel_n_dim != 2:
                raise ValueError("L'image DSS ne contient pas de WCS céleste 2D.")
            projected, footprint = reproject_interp(
                (source.data, source_wcs), target_wcs, shape_out=(size, size)
            )
            survey = str(source.header.get("SURVEY") or "DSS")
    except (OSError, ValueError, TypeError) as exc:
        raise RuntimeError(f"Fond DSS invalide ou impossible à reprojeter : {exc}") from exc
    valid = np.isfinite(projected) & (footprint > 0)
    if not np.any(valid):
        raise RuntimeError("L'image DSS ne couvre pas la grille céleste.")
    low, high = np.percentile(projected[valid], (1, 99))
    if not np.isfinite(low) or not np.isfinite(high) or high <= low:
        raise RuntimeError("L'image DSS n'a pas de contraste exploitable.")
    normalized = np.zeros(projected.shape, dtype=np.float64)
    normalized[valid] = np.clip((projected[valid] - low) / (high - low), 0, 1)
    scaled = (np.arcsinh(normalized * 10) / np.arcsinh(10) * 255).astype(np.uint8)
    rgba = np.empty((*scaled.shape, 4), dtype=np.uint8)
    rgba[:, :, :3] = scaled[:, :, None]
    rgba[:, :, 3] = np.where(valid, 255, 0).astype(np.uint8)
    output = BytesIO()
    Image.fromarray(rgba).save(output, format="PNG")
    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}", survey, not valid.all()
