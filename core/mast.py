import gzip
import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import Future
from pathlib import Path

from core.dictionary import (
    MISSION_COLLECTIONS,
    instrument_score,
    is_imaging_product,
    product_type_score,
    product_quality_score,
    telescope_key,
)
from telescope.ROMAN import download_ROMAN

APP_VERSION = "0.3"
MAST_API = "https://mast.stsci.edu/api/v0/invoke"
MAST_DOWNLOAD = "https://mast.stsci.edu/api/v0.1/Download/file"
ACTIVE_MISSIONS = (
    "JWST (James Webb Space Telescope)",
    "NGRST (Nancy Grace Roman Space Telescope)",
    "HST (Hubble Space Telescope)",
    "Euclid",
    "Spitzer",
    "GALEX",
    "Chandra",
    "XMM",
)
HIDDEN_MISSIONS = frozenset({"TESS", "Kepler", "FUSE"})
MISSIONS = ["Toutes", *ACTIVE_MISSIONS]
DEFAULT_DOWNLOAD_DIR = str(Path.home() / "Astro" / "MAST")
MAST_PREVIEW_TYPES = (
    "PREVIEW",
    "PREVIEW_FULL",
    "THUMBNAIL",
    "PREVIEW_THUMB",
    "PREVIEW_2D",
)


class MastRequestCancelled(Exception):
    pass


class DownloadCancelled(Exception):
    pass


class DownloadCancellation:
    def __init__(self):
        self._event = threading.Event()
        self._paused = False
        self._lock = threading.Lock()
        self._responses = set()

    @property
    def cancelled(self):
        return self._event.is_set()

    @property
    def paused(self):
        return self._paused and self.cancelled

    def cancel(self):
        self._paused = False
        self._event.set()
        self._close_responses()

    def pause(self):
        if not self.cancelled:
            self._paused = True
            self._event.set()
            self._close_responses()

    def check(self):
        if self.cancelled:
            raise DownloadCancelled("Téléchargement arrêté.")

    def attach_response(self, response):
        with self._lock:
            if self.cancelled:
                response.close()
                raise DownloadCancelled("Téléchargement arrêté.")
            self._responses.add(response)

    def detach_response(self, response):
        with self._lock:
            self._responses.discard(response)

    def _close_responses(self):
        with self._lock:
            responses = tuple(self._responses)
        for response in responses:
            try:
                response.close()
            except OSError:
                pass


class MastRequestCancellation:
    def __init__(self):
        self._event = threading.Event()

    @property
    def cancelled(self):
        return self._event.is_set()

    def cancel(self):
        self._event.set()

    def check(self):
        if self.cancelled:
            raise MastRequestCancelled("Recherche MAST annulée.")

    def wait(self, seconds):
        if self._event.wait(seconds):
            raise MastRequestCancelled("Recherche MAST annulée.")

def _mast_request_page(payload, timeout, cancellation, diagnostic_log=None):
    request = urllib.request.Request(
        MAST_API,
        data=urllib.parse.urlencode(
            {"request": json.dumps(payload)}
        ).encode("utf-8"),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": f"MAST-Siril-Explorer/{APP_VERSION}",
        },
        method="POST",
    )
    try:
        if cancellation:
            cancellation.check()
        t_open = time.perf_counter()

        with urllib.request.urlopen(request, timeout=timeout) as response:
            open_time = time.perf_counter() - t_open

            if cancellation:
                cancellation.check()

            t_read = time.perf_counter()
            body = response.read()
            read_time = time.perf_counter() - t_read

            content_type = response.headers.get("Content-Type", "").lower()
            content_length = response.headers.get("Content-Length", "inconnu")
            http_status = response.status
        if cancellation:
            cancellation.check()
        t_decode = time.perf_counter()
        if "xml" in content_type or body.lstrip().startswith(b"<?xml"):
            root = ET.fromstring(body)
            resolved = []
            for coordinate in root.iter():
                if coordinate.tag.rsplit("}", 1)[-1] != "resolvedCoordinate":
                    continue
                resolved.append({
                    child.tag.rsplit("}", 1)[-1]: child.text
                    for child in coordinate
                })
            result = resolved
        else:
            result = json.loads(body.decode("utf-8"))
        decode_time = time.perf_counter() - t_decode

        if diagnostic_log:
            diagnostic_log.info(
                f"Réponse HTTP {http_status} | "
                f"Content-Length : {content_length} | "
                f"Reçu : {len(body):,} octets | "
                f"Attente : {open_time:.2f} s | "
                f"Réception : {read_time:.2f} s | "
                f"Décodage : {decode_time:.2f} s"
            )
        if cancellation:
            cancellation.check()
    except MastRequestCancelled:
        raise
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace").strip()
        raise RuntimeError(
            f"MAST a répondu HTTP {exc.code}: {detail or exc.reason}"
        ) from exc
    except TimeoutError as exc:
        if cancellation and cancellation.cancelled:
            raise MastRequestCancelled("Recherche MAST annulée.") from exc
        raise RuntimeError(
            f"MAST ne répond pas après {timeout:g} secondes."
        ) from exc
    except (
        urllib.error.URLError,
        OSError,
        EOFError,
        http.client.HTTPException,
        ValueError,
        json.JSONDecodeError,
        ET.ParseError,
    ) as exc:
        if cancellation and cancellation.cancelled:
            raise MastRequestCancelled("Recherche MAST annulée.") from exc
        raise RuntimeError(f"Impossible de contacter MAST : {exc}") from exc
    return result


def _cancellable_mast_request_page(
    payload, timeout, cancellation, diagnostic_log=None
):
    if cancellation is None:
        return _mast_request_page(
            payload, timeout, None, diagnostic_log
        )

    cancellation.check()
    future = Future()

    def request_page():
        try:
            future.set_result(
                _mast_request_page(
                    payload, timeout, cancellation, diagnostic_log
                )
            )
        except BaseException as exc:
            future.set_exception(exc)

    # urllib peut rester bloqué avant de fournir une réponse à fermer.
    threading.Thread(target=request_page, daemon=True).start()

    while not future.done():
        cancellation.wait(0.1)

    cancellation.check()
    return future.result()


def mast_request(
    service,
    params,
    cancellation=None,
    page_callback=None,
    progress_callback=None,
    request_timeout=500,
    total_timeout=600,
    diagnostic_log=None,
):
    payload = {
        "service": service,
        "params": params,
        "format": "json",
        "pagesize": 5000,
        "page": 1,
    }
    if progress_callback:
        payload["timeout"] = 20
    deadline = time.monotonic() + total_timeout
    records = []
    total_pages = None
    total_rows = None

    # Statistiques temporaires de diagnostic
    t_start = time.perf_counter()
    request_count = 0
    executing_count = 0
    http_time = 0.0
    sleep_time = 0.0
    page_count = 0

    def log_stats():
        elapsed = time.perf_counter() - t_start

        if diagnostic_log:
            diagnostic_log.success(
                f"MAST terminé | "
                f"Requêtes HTTP : {request_count} | "
                f"EXECUTING : {executing_count} | "
                f"Temps HTTP : {http_time:.2f} s | "
                f"Pauses : {sleep_time:.2f} s | "
                f"Pages : {page_count} | "
                f"Observations : {len(records)} | "
                f"Durée : {elapsed:.2f} s"
            )

    while True:
        if cancellation:
            cancellation.check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(
                f"La recherche MAST a dépassé le délai de {total_timeout} secondes."
            )
        t_request = time.perf_counter()
        request_count += 1

        result = _cancellable_mast_request_page(
            payload,
            min(request_timeout, remaining),
            cancellation,
            diagnostic_log,
        )

        http_time += time.perf_counter() - t_request
        if isinstance(result, list):
            page_count += 1
            if payload["page"] != 1:
                raise RuntimeError("Pagination MAST inattendue.")
            if page_callback:
                page_callback(result)
            log_stats()
            return result
        if not isinstance(result, dict):
            raise RuntimeError("Réponse MAST inattendue.")

        status = result.get("status")
        if status == "ERROR":
            raise RuntimeError(result.get("msg") or "Erreur retournée par MAST.")
        if status == "EXECUTING":
            executing_count += 1
            percent_complete = result.get("percent complete")

            if progress_callback and percent_complete is not None:
                try:
                    percent = float(percent_complete)
                    if 0 <= percent <= 100:
                        progress_callback(percent)
                except (TypeError, ValueError):
                    pass
            
            remaining = deadline - time.monotonic()

            if remaining <= 0:
                raise RuntimeError(
                    f"La recherche MAST a dépassé le délai de {total_timeout} secondes."
                )
            t_sleep = time.perf_counter()

            if cancellation:
                cancellation.wait(min(1, remaining))
            else:
                time.sleep(min(1, remaining))

            sleep_time += time.perf_counter() - t_sleep
            continue
        if status not in (None, "", "COMPLETE"):
            raise RuntimeError(f"État de réponse MAST inattendu : {status}.")

        page_records = result.get("data")
        if not isinstance(page_records, list):
            raise RuntimeError("Réponse MAST inattendue : données absentes ou invalides.")
        page_count += 1
        paging = result.get("paging")
        if paging is None:
            if total_pages is not None:
                raise RuntimeError("Pagination MAST absente dans une page de résultats.")
            records.extend(page_records)
            if page_callback:
                page_callback(page_records)
            log_stats()
            return records
        if not isinstance(paging, dict):
            raise RuntimeError("Pagination MAST invalide.")
        current_page = paging.get("page")
        pages = paging.get("pagesFiltered")
        rows = paging.get("rowsFiltered")
        if (
            type(current_page) is not int
            or type(pages) is not int
            or (rows is not None and (type(rows) is not int or rows < 0))
            or current_page != payload["page"]
            or pages < 0
            or (pages == 0 and (current_page != 1 or page_records))
            or (pages > 0 and current_page > pages)
            or (total_pages is not None and pages != total_pages)
            or (total_rows is not None and rows != total_rows)
        ):
            raise RuntimeError("Pagination MAST incohérente.")
        total_pages = pages
        total_rows = rows
        records.extend(page_records)
        if current_page >= total_pages:
            if total_rows is not None and len(records) != total_rows:
                raise RuntimeError("Résultats MAST incomplets : pagination incohérente.")
            if page_callback:
                page_callback(page_records)
            log_stats()
            return records
        if page_callback:
            page_callback(page_records)
        payload["page"] += 1


def resolve_target(target, cancellation=None, diagnostic_log=None):
    result = mast_request(
        "Mast.Name.Lookup",
        {"input": target},
        cancellation=cancellation,
        diagnostic_log=diagnostic_log,
    )
    if not result:
        raise ValueError(f"Cible inconnue dans MAST : {target}")
    item = result[0]
    if item.get("ra") is None or item.get("dec") is None:
        raise ValueError("MAST n'a pas retourné de coordonnées.")
    return (
        float(item["ra"]),
        float(item["dec"]),
        item.get("canonical_name", item.get("canonicalName", target)),
    )


def resolve_target_or_coordinates(
    target, cancellation=None, diagnostic_log=None
):
    target = target.strip()
    if not target:
        raise ValueError("Saisissez un nom de cible ou des coordonnées.")
    if "," not in target:
        return resolve_target(
            target,
            cancellation=cancellation,
            diagnostic_log=diagnostic_log,
        )
    parts = target.split(",")
    if len(parts) != 2:
        raise ValueError("Coordonnées attendues sous la forme RA, DEC.")
    ra, dec = (float(part.strip()) for part in parts)
    if not 0 <= ra < 360 or not -90 <= dec <= 90:
        raise ValueError("RA doit être entre 0 et 360° et DEC entre -90 et 90°.")
    return ra, dec, target


def search_observations(
    ra,
    dec,
    radius,
    cancellation=None,
    page_callback=None,
    progress_callback=None,
    mission="Toutes",
    diagnostic_log=None,
):
    columns = (
    "obsid,"
    "obs_id,"
    "obs_collection,"
    "instrument_name,"
    "filters,"
    "t_min,"
    "t_max,"
    "t_exptime,"
    "dataproduct_type,"
    "calib_level,"
    "s_region,"
    "jpegURL,"
    "dataURL,"
    "target_name"
)

    filters = [
    {"paramName": "dataproduct_type", "values": ["image"]},
    {"paramName": "calib_level", "values": [2, 3]},
]

# Filtrage serveur lorsque la mission possède
# une correspondance MAST vérifiée.
    collections = None
    if mission != "Toutes":
        collection_key = telescope_key(mission)
        collections = MISSION_COLLECTIONS.get(collection_key)

    if collections:
        filters.append({
            "paramName": "obs_collection",
            "values": list(collections),
            "separator": ";",
        })

    return mast_request(
        "Mast.Caom.Filtered.Position",
        {
            "columns": columns,
            "filters": filters,
            "position": f"{ra}, {dec}, {radius}",
        },
        cancellation=cancellation,
        page_callback=page_callback,
        progress_callback=progress_callback,
        diagnostic_log=diagnostic_log,
    )


def get_products(obsid, cancellation=None):
    return mast_request(
        "Mast.Caom.Products", {"obsid": obsid},
        cancellation=cancellation,
        request_timeout=30, total_timeout=120,
    )


def is_science_image_observation(obs):
    if str(obs.get("dataproduct_type", "")).strip().upper() != "IMAGE":
        return False
    try:
        calib_level = float(obs.get("calib_level"))
    except (TypeError, ValueError):
        return False
    return calib_level.is_integer() and int(calib_level) in (2, 3)


def is_fits_product(product):
    filename = str(product.get("productFilename", "")).lower()
    return filename.endswith((".fits", ".fits.gz"))


def is_science_image_product(product):
    roman_asdf = (
        telescope_key(product.get("obs_collection")) == "Roman"
        and download_ROMAN.is_asdf_product(product.get("productFilename"))
    )
    return (
        str(product.get("productType", "")).strip().upper() == "SCIENCE"
        and (is_fits_product(product) or roman_asdf)
    )


def prepare_science_image_product(product, observation):
    enriched_product = dict(product)
    for field in (
        "obs_collection",
        "dataproduct_type",
        "calib_level",
        "instrument_name",
        "filters",
    ):
        if enriched_product.get(field) in (None, ""):
            enriched_product[field] = observation.get(field)

    if (
        not is_science_image_product(enriched_product)
        or not is_imaging_product(enriched_product)
    ):
        return None
    return enriched_product


SCIENCE_IMAGE_FILE_TYPES = {
    "Roman": ("CAL", "COADD"),
    "JWST": ("CAL", "I2D"),
    "HST": ("DRC", "DRZ", "DRW", "FLC", "FLT"),
}


def science_image_product_type(product):
    filename = str(product.get("productFilename") or "").lower().removesuffix(".gz")
    mission = telescope_key(product.get("obs_collection"))
    for kind in SCIENCE_IMAGE_FILE_TYPES.get(mission, ()):
        if filename.endswith((f"_{kind.lower()}.fits", f"_{kind.lower()}.asdf")):
            return kind
    subgroup = str(product.get("productSubGroupDescription") or "").strip().upper()
    if subgroup and subgroup not in {"SCIENCE", "UNKNOWN", "NONE"}:
        return subgroup
    if filename.endswith(".fits"):
        return "FITS (type non précisé)"
    if filename.endswith(".asdf"):
        return "ASDF (type non précisé)"
    return "Type non précisé"


def roman_primary_product(observation):
    if (
        telescope_key(observation.get("obs_collection")) != "Roman"
        or not is_science_image_observation(observation)
    ):
        return None
    product = download_ROMAN.primary_product(observation)
    if product is None:
        return None
    return prepare_science_image_product(product, observation)


def preview_product_priority(product):
    product_type = str(product.get("productType", "")).strip().upper()
    try:
        return MAST_PREVIEW_TYPES.index(product_type)
    except ValueError:
        return len(MAST_PREVIEW_TYPES)


def is_preview_product(product):
    return (
        str(product.get("productType", "")).strip().upper() in MAST_PREVIEW_TYPES
        and str(product.get("productFilename", "")).lower().endswith(
            (".jpg", ".jpeg", ".png")
        )
    )


def product_preview_url(product):
    data_uri = str(product.get("dataURI") or "")
    try:
        parsed_uri = urllib.parse.urlsplit(data_uri)
    except ValueError:
        return ""
    if (
        parsed_uri.scheme.lower() != "mast"
        or parsed_uri.netloc
        or "/product/" not in parsed_uri.path.lower()
    ):
        return ""
    return (
        f"{MAST_DOWNLOAD}?uri="
        f"{urllib.parse.quote(data_uri, safe='')}"
    )


def is_recommended(product):
    return product_preference_score(product) > 0


def product_preference_score(product):
    return product_type_score(
        product.get("_mission"),
        product.get("productFilename"),
    )


def observation_instrument_score(obs):
    return instrument_score(
        obs.get("obs_collection"),
        obs.get("instrument_name"),
    )

def mission_matches(obs, mission):
    collection_key = telescope_key(obs.get("obs_collection", ""))
    if mission == "Toutes":
        return collection_key not in HIDDEN_MISSIONS

    mission_key = telescope_key(mission)
    return (
        mission_key not in HIDDEN_MISSIONS
        and collection_key == mission_key
    )

def safe_name(value):
    value = re.sub(r"[^\w.-]+", "_", str(value).strip(), flags=re.UNICODE)
    return value[:120].strip("._") or "cible"


def get_obsid(obs):
    return obs.get("obsid", obs.get("observation_id", ""))


def observation_preview_url(obs):
    preview_url = str(obs.get("jpegURL") or "")
    try:
        parsed_url = urllib.parse.urlsplit(preview_url)
    except ValueError:
        return ""
    if (
        parsed_url.scheme == "mast"
        and not parsed_url.netloc
        and "/product/" in parsed_url.path
        and parsed_url.path.lower().endswith((".jpg", ".jpeg", ".png"))
    ):
        return (
            f"{MAST_DOWNLOAD}?uri="
            f"{urllib.parse.quote(preview_url, safe='')}"
        )
    if parsed_url.scheme == "https" and parsed_url.hostname == "archive.stsci.edu":
        return preview_url
    return ""


def fetch_preview_image(preview_url):
    parsed_url = urllib.parse.urlsplit(preview_url)
    if parsed_url.scheme != "https" or parsed_url.hostname not in {
        "archive.stsci.edu", "mast.stsci.edu",
    }:
        raise ValueError("URL d’aperçu MAST non autorisée.")

    request = urllib.request.Request(
        preview_url,
        headers={"User-Agent": f"MAST-Siril-Explorer/{APP_VERSION}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            image_data = response.read(10 * 1024 * 1024 + 1)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"MAST a répondu HTTP {exc.code} pour l’aperçu.") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"Impossible de récupérer l’aperçu MAST : {exc}") from exc

    if len(image_data) > 10 * 1024 * 1024:
        raise RuntimeError("L’image d’aperçu MAST dépasse la taille maximale de 10 Mo.")
    if not image_data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):
        raise RuntimeError("MAST n’a pas retourné une image JPEG ou PNG valide.")
    return image_data


def crop_preview_background(image):
    import numpy as np
    from PIL import Image
    from scipy.ndimage import binary_propagation

    rgba = image.convert("RGBA")
    pixels = np.asarray(rgba)
    white = np.all(pixels[:, :, :3] >= 250, axis=2) & (pixels[:, :, 3] > 0)
    border = np.zeros(white.shape, dtype=bool)
    border[0, :] = border[-1, :] = True
    border[:, 0] = border[:, -1] = True
    if np.count_nonzero(white) <= white.size // 2 or (
        np.count_nonzero(white & border) <= np.count_nonzero(border) // 2
    ):
        return image

    background = binary_propagation(white & border, mask=white)
    alpha = pixels[:, :, 3].copy()
    alpha[background] = 0
    alpha_image = Image.fromarray(alpha)
    bounds = alpha_image.getbbox()
    if not bounds:
        return image
    rgba.putalpha(alpha_image)
    return rgba.crop(bounds)


def resize_preview_image(image_data, max_dimension=2048):
    from io import BytesIO

    from PIL import Image, JpegImagePlugin

    try:
        oversized_jpeg = False
        try:
            image = Image.open(BytesIO(image_data))
        except Image.DecompressionBombError:
            if not image_data.startswith(b"\xff\xd8\xff"):
                raise
            # Inspect the JPEG header directly, then bound and downsample before decoding.
            image = JpegImagePlugin.JpegImageFile(BytesIO(image_data))
            oversized_jpeg = True
        with image:
            if oversized_jpeg:
                width, height = image.size
                if width * height > 400_000_000:
                    raise ValueError("L’aperçu JPEG dépasse 400 millions de pixels.")
                # Progressive JPEG decoding may buffer the full-resolution image.
                if image.info.get("progressive") or image.info.get("progression"):
                    raise ValueError("L’aperçu JPEG progressif est trop volumineux.")
                if max_dimension <= 0:
                    raise ValueError("La taille maximale de l’aperçu doit être positive.")
                scale = min(1, max_dimension / max(width, height))
                image.draft(None, (
                    max(1, int(width * scale)),
                    max(1, int(height * scale)),
                ))
                if image.width * image.height > 16_000_000:
                    raise ValueError("L’aperçu JPEG réduit reste trop volumineux.")
            elif image.format == "JPEG" and image.width * image.height > 16_000_000:
                # Bound the decoded image before looking for the background.
                for divisor in (2, 4, 8):
                    if ((image.width + divisor - 1) // divisor) * (
                        (image.height + divisor - 1) // divisor
                    ) <= 16_000_000:
                        image.draft(None, (
                            max(1, image.width // divisor),
                            max(1, image.height // divisor),
                        ))
                        break
            image_format = image.format
            if image_format != "JPEG":
                image.thumbnail(
                    (max_dimension, max_dimension),
                    Image.Resampling.LANCZOS,
                )
            preview = crop_preview_background(image)
            preview.thumbnail(
                (max_dimension, max_dimension),
                Image.Resampling.LANCZOS,
            )
            resized = BytesIO()
            preview.save(resized, format="PNG" if preview.mode == "RGBA" else image_format)
    except (Image.DecompressionBombError, OSError, ValueError) as exc:
        raise RuntimeError(f"Impossible de réduire l’aperçu MAST : {exc}") from exc
    return resized.getvalue()


def validate_fits(path, expected_size=None, cancellation=None):
    if cancellation:
        cancellation.check()
    if not path.exists() or path.stat().st_size == 0:
        raise RuntimeError("Le fichier téléchargé est vide.")
    actual_size = path.stat().st_size
    if expected_size and actual_size != expected_size:
        raise RuntimeError(
            f"Taille incomplète : {actual_size} octets reçus, "
            f"{expected_size} attendus."
        )

    opener = gzip.open if path.name.lower().endswith(".gz") else open
    try:
        with opener(path, "rb") as source:
            first_block = source.read(2880)
            if len(first_block) != 2880 or not (
                first_block.startswith(b"SIMPLE  =") or first_block.startswith(b"XTENSION=")
            ):
                raise RuntimeError("Le contenu reçu ne possède pas une signature FITS valide.")
            header_blocks = bytearray(first_block)
            header_complete = any(
                header_blocks[offset:offset + 8] == b"END     "
                for offset in range(0, len(header_blocks), 80)
            )
            while not header_complete and len(header_blocks) < 1024 * 1024:
                if cancellation:
                    cancellation.check()
                block = source.read(2880)
                if len(block) != 2880:
                    raise RuntimeError("En-tête FITS incomplet (carte END absente).")
                header_blocks.extend(block)
                header_complete = any(
                    header_blocks[offset:offset + 8] == b"END     "
                    for offset in range(0, len(header_blocks), 80)
                )
            if not header_complete:
                raise RuntimeError("En-tête FITS invalide ou trop volumineux.")
            if path.name.lower().endswith(".gz"):
                while source.read(8 * 1024 * 1024):
                    if cancellation:
                        cancellation.check()
            if cancellation:
                cancellation.check()
    except (OSError, EOFError) as exc:
        raise RuntimeError(f"Fichier FITS/GZIP invalide ou incomplet : {exc}") from exc


def validate_product(path, filename, expected_size=None, cancellation=None):
    if not filename.lower().endswith(".asdf"):
        validate_fits(path, expected_size, cancellation)
        return
    if cancellation:
        cancellation.check()
    if not path.exists() or path.stat().st_size == 0:
        raise RuntimeError("Le fichier téléchargé est vide.")
    if expected_size and path.stat().st_size != expected_size:
        raise RuntimeError(
            f"Taille incomplète : {path.stat().st_size} octets reçus, "
            f"{expected_size} attendus."
        )
    try:
        with path.open("rb") as source:
            header = source.readline(100)
    except OSError as exc:
        raise RuntimeError(f"Impossible de lire le fichier ASDF : {exc}") from exc
    if not re.fullmatch(rb"#ASDF \d+\.\d+\.\d+\r?\n", header):
        raise RuntimeError("Le contenu reçu ne possède pas une signature ASDF valide.")
    if cancellation:
        cancellation.check()


class _RomanDownloadRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        parsed = urllib.parse.urlsplit(newurl)
        hostname = parsed.hostname or ""
        if (
            redirected is not None
            and parsed.scheme == "https"
            and parsed.port == 443
            and ".s3." in hostname
            and hostname.endswith(".amazonaws.com")
        ):
            # S3 signs the host without the default HTTPS port.
            redirected.add_unredirected_header("Host", hostname)
        return redirected


def _open_product(request, data_uri):
    if str(data_uri).lower().startswith("mast:roman/product/"):
        return urllib.request.build_opener(_RomanDownloadRedirectHandler()).open(
            request, timeout=300
        )
    return urllib.request.urlopen(request, timeout=300)


def remote_product_size(data_uri, cancellation=None):
    request = urllib.request.Request(
        f"{MAST_DOWNLOAD}?uri={urllib.parse.quote(data_uri, safe='')}",
        headers={"User-Agent": f"MAST-Siril-Explorer/{APP_VERSION}", "Range": "bytes=0-0"},
    )
    if cancellation:
        cancellation.check()
    with _open_product(request, data_uri) as response:
        if cancellation:
            cancellation.attach_response(response)
        try:
            if cancellation:
                cancellation.check()
            if getattr(response, "status", 200) == 206:
                match = re.fullmatch(
                    r"bytes 0-0/(\d+)", response.headers.get("Content-Range", "")
                )
                size = int(match.group(1)) if match else 0
            else:
                try:
                    size = int(response.headers.get("Content-Length", 0) or 0)
                except ValueError as exc:
                    raise RuntimeError("Taille du fichier ASDF invalide sur MAST.") from exc
            if size <= 0:
                raise RuntimeError("Taille du fichier ASDF indisponible sur MAST.")
            return size
        finally:
            if cancellation:
                cancellation.detach_response(response)


def product_size(product):
    try:
        return int(product.get("size") or 0)
    except (TypeError, ValueError):
        return 0


def product_filename(product):
    filename = product.get("productFilename")
    if not filename:
        filename = urllib.parse.urlparse(product.get("dataURI") or "").path.rsplit("/", 1)[-1]
    return safe_name(filename)


def download_product(
    product, destination, progress_callback=None, cancellation=None, bytes_callback=None,
    size_callback=None,
):
    if cancellation:
        cancellation.check()
    data_uri = product.get("dataURI")
    if not data_uri:
        raise ValueError("dataURI manquant pour ce produit.")

    filename = product_filename(product)
    final_path = destination / filename
    temp_path = destination / (filename + ".part")
    expected_size = 0

    def finish(result, path, verified_size):
        size = path.stat().st_size
        if size_callback and verified_size and size != product_size(product):
            size_callback(size)
        return result, path

    if final_path.exists():
        expected_size = remote_product_size(data_uri, cancellation)
        try:
            validate_product(final_path, filename, expected_size or None, cancellation)
        except RuntimeError as exc:
            raise RuntimeError(
                f"Le fichier existant est invalide et a été conservé : {final_path} ({exc})"
            ) from exc
        return finish("Déjà présent", final_path, expected_size)

    offset = temp_path.stat().st_size if temp_path.exists() else 0
    if offset:
        expected_size = remote_product_size(data_uri, cancellation)
        if offset > expected_size:
            raise RuntimeError(
                f"Le fichier partiel dépasse la taille du serveur et a été conservé : {temp_path}"
            )
        if offset == expected_size:
            validate_product(temp_path, filename, expected_size, cancellation)
            temp_path.replace(final_path)
            return finish("Téléchargé", final_path, expected_size)

    for attempt in range(3):
        try:
            result, path, verified_size = _fetch_product(
                data_uri, temp_path, final_path, expected_size, offset,
                progress_callback, cancellation, bytes_callback,
                preserve_partial_on_error=True,
            )
        except urllib.error.HTTPError as exc:
            if exc.code != 416 or not offset:
                temp_path.unlink(missing_ok=True)
                raise
            # Le fichier partiel ne correspond plus au serveur : on repart de zéro.
            temp_path.unlink(missing_ok=True)
            offset = 0
        except (OSError, RuntimeError) as exc:
            if offset and str(exc).startswith("Réponse de reprise"):
                raise
            actual_size = temp_path.stat().st_size if temp_path.exists() else 0
            retryable = (
                isinstance(exc, OSError)
                or "Téléchargement interrompu" in str(exc)
                or "Taille incomplète" in str(exc)
            )
            has_remaining_bytes = (
                actual_size > 0
                and (not expected_size or actual_size < expected_size)
            )
            can_resume = (
                attempt < 2
                and has_remaining_bytes
                and retryable
            )
            if not can_resume:
                if attempt < 2 or not (has_remaining_bytes and retryable):
                    temp_path.unlink(missing_ok=True)
                raise
            offset = actual_size
        else:
            return finish(result, path, verified_size)

    raise RuntimeError("Le téléchargement n’a pas pu être terminé après 3 essais.")


def _fetch_product(
    data_uri, temp_path, final_path, expected_size, offset,
    progress_callback, cancellation, bytes_callback, preserve_partial_on_error=False,
):
    headers = {"User-Agent": f"MAST-Siril-Explorer/{APP_VERSION}"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    request = urllib.request.Request(
        f"{MAST_DOWNLOAD}?uri={urllib.parse.quote(data_uri, safe='')}",
        headers=headers,
    )
    try:
        with _open_product(request, data_uri) as response:
            if cancellation:
                cancellation.attach_response(response)
            try:
                if cancellation:
                    cancellation.check()
                resumed = bool(offset) and getattr(response, "status", 200) == 206
                response_size = int(response.headers.get("Content-Length", 0) or 0)
                if resumed:
                    content_range = response.headers.get("Content-Range", "")
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", content_range)
                    if not match:
                        raise RuntimeError("Réponse de reprise sans Content-Range valide.")
                    start, end, total = map(int, match.groups())
                    if (start != offset or end < start or end >= total
                            or (response_size and response_size != end - start + 1)
                            or (expected_size and total != expected_size)):
                        raise RuntimeError("Réponse de reprise incohérente avec le fichier demandé.")
                    expected_size = total
                    response_size += offset
                else:
                    expected_size = response_size
                total_size = response_size or expected_size
                if final_path.name.lower().endswith(".asdf") and not total_size:
                    raise RuntimeError("Taille du fichier ASDF indisponible sur MAST.")
                received = offset if resumed else 0
                with open(temp_path, "ab" if resumed else "wb") as output:
                    while True:
                        if cancellation:
                            cancellation.check()
                        read = getattr(response, "read1", response.read)
                        chunk = read(1024 * 1024)
                        if cancellation:
                            cancellation.check()
                        if not chunk:
                            break
                        output.write(chunk)
                        received += len(chunk)
                        if bytes_callback:
                            bytes_callback(len(chunk))
                        if progress_callback and total_size:
                            progress_callback(min(received / total_size, 1.0))

                if response_size and received != response_size:
                    raise RuntimeError(
                        f"Téléchargement interrompu : {received} octets reçus, "
                        f"{response_size} attendus."
                    )
                validate_product(
                    temp_path, final_path.name, expected_size or None, cancellation
                )
                if cancellation:
                    cancellation.check()
                temp_path.replace(final_path)
                return "Téléchargé", final_path, expected_size
            finally:
                if cancellation:
                    cancellation.detach_response(response)
    except Exception as exc:
        keep_partial = bool(
            cancellation and cancellation.paused
        ) or bool(
            preserve_partial_on_error
            and not (cancellation and cancellation.cancelled)
        )
        if temp_path.exists() and not keep_partial:
            temp_path.unlink()
        if cancellation and cancellation.cancelled:
            raise DownloadCancelled("Téléchargement arrêté.") from exc
        raise
