import gzip
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

# Produits FITS pertinents pour la recherche d'images et mosaïques
IMAGE_PRODUCTS = {
    "JWST": (
        "_cal.fits",
        "_i2d.fits",
    ),
    "Roman": (
        "calibrated",
        "mosaic",
        "coadd",
    ),
    "HST": (
        "_flt.fits",
        "_flc.fits",
        "_drz.fits",
        "_drc.fits",
    ),
    "Euclid": (
        "calibrated",
        "mosaic",
        "coadd",
        "mer",
        "le3",
    ),
    "Spitzer": (
        "_bcd.fits",
        "_pbcd.fits",
    ),
    "GALEX": (
        "intensity_map",
        "intensity",
        "coadd",
    ),
    "TESS": (
        "_ffic.fits",
    ),
    "Kepler": (
        "ffi",
        "image",
    ),
    "Chandra": (
        "image",
        "evt",
    ),
    "XMM": (
        "image",
        "event",
    ),
}

APP_VERSION = "0.3"
MAST_API = "https://mast.stsci.edu/api/v0/invoke"
MAST_DOWNLOAD = "https://mast.stsci.edu/api/v0.1/Download/file"
MISSIONS = ["Toutes", *IMAGE_PRODUCTS, "FUSE"]
DEFAULT_DOWNLOAD_DIR = str(Path.home() / "Astro" / "MAST")


def mast_request(service, params):
    payload = {
        "service": service,
        "params": params,
        "format": "json",
        "pagesize": 5000,
        "page": 1,
    }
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
        with urllib.request.urlopen(request, timeout=120) as response:
            body = response.read()
            content_type = response.headers.get("Content-Type", "").lower()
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
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace").strip()
        raise RuntimeError(
            f"MAST a répondu HTTP {exc.code}: {detail or exc.reason}"
        ) from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Impossible de contacter MAST : {exc}") from exc

    if isinstance(result, dict):
        if result.get("status") == "ERROR":
            raise RuntimeError(result.get("msg", "Erreur retournée par MAST."))
        result = result.get("data", result)

    if not isinstance(result, list):
        raise RuntimeError("Réponse MAST inattendue.")
    return result


def resolve_target(target):
    result = mast_request("Mast.Name.Lookup", {"input": target})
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


def search_observations(ra, dec, radius):
    return mast_request(
        "Mast.Caom.Cone",
        {"ra": ra, "dec": dec, "radius": radius},
    )


def get_products(obsid):
    return mast_request("Mast.Caom.Products", {"obsid": obsid})


def is_fits_product(product):
    filename = str(product.get("productFilename", "")).lower()
    return filename.endswith((".fits", ".fits.gz", ".fit", ".fit.gz"))


def is_recommended(product):
    filename = str(product.get("productFilename", "")).lower()
    collection = str(product.get("_mission", "")).upper()
    if "HUBBLE" in collection:
        collection = "HST"
    mission = next(
        (name for name in IMAGE_PRODUCTS if name.upper() in collection),
        None,
    )
    if mission:
        return any(
            pattern.lower() in filename
            for pattern in IMAGE_PRODUCTS[mission]
        )
    return any(token in filename for token in ("_i2d", "_drz", "_drc", "_sci", "_cal"))

def mission_matches(obs, mission):
    if mission == "Toutes":
        return True

    collection = str(obs.get("obs_collection", "")).upper()

    aliases = {
        "JWST": ("JWST",),
        "Roman": ("ROMAN", "NANCY GRACE ROMAN"),
        "HST": ("HST", "HUBBLE"),
        "Euclid": ("EUCLID",),
        "Spitzer": ("SPITZER",),
        "GALEX": ("GALEX",),
        "XMM": ("XMM",),
        "Chandra": ("CHANDRA",),
        "TESS": ("TESS",),
        "Kepler": ("KEPLER",),
    }

    return any(alias in collection for alias in aliases.get(mission, (mission.upper(),)))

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


def validate_fits(path, expected_size=None):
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
                    pass
    except (OSError, EOFError) as exc:
        raise RuntimeError(f"Fichier FITS/GZIP invalide ou incomplet : {exc}") from exc


def product_size(product):
    try:
        return int(product.get("size") or 0)
    except (TypeError, ValueError):
        return 0


def download_product(product, destination, progress_callback=None):
    data_uri = product.get("dataURI")
    if not data_uri:
        raise ValueError("dataURI manquant pour ce produit.")

    filename = product.get("productFilename")
    if not filename:
        filename = urllib.parse.urlparse(data_uri).path.rsplit("/", 1)[-1]
    filename = safe_name(filename)
    final_path = destination / filename
    temp_path = destination / (filename + ".part")
    expected_size = product_size(product)

    if final_path.exists():
        try:
            validate_fits(final_path, expected_size or None)
            return "Déjà présent", final_path
        except RuntimeError as exc:
            raise RuntimeError(
                f"Le fichier existant est invalide et a été conservé : {final_path} ({exc})"
            ) from exc

    request = urllib.request.Request(
        f"{MAST_DOWNLOAD}?uri={urllib.parse.quote(data_uri, safe='')}",
        headers={"User-Agent": f"MAST-Siril-Explorer/{APP_VERSION}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            response_size = int(response.headers.get("Content-Length", 0) or 0)
            total_size = response_size or expected_size
            received = 0
            with open(temp_path, "wb") as output:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    output.write(chunk)
                    received += len(chunk)
                    if progress_callback and total_size:
                        progress_callback(min(received / total_size, 1.0))

            if response_size and received != response_size:
                raise RuntimeError(
                    f"Téléchargement interrompu : {received} octets reçus, "
                    f"{response_size} attendus."
                )
            validate_fits(temp_path, expected_size or None)
            temp_path.replace(final_path)
            return "Téléchargé", final_path
    except Exception:
        if temp_path.exists():
            temp_path.unlink()
        raise
