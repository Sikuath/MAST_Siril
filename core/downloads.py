import json
import os
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from core.dictionary import telescope_key
from core.database import update_product_size
from core.mast import (
    DownloadCancellation, DownloadCancelled, download_product, product_filename, safe_name,
)
from telescope.ROMAN.download_ROMAN import is_asdf_product

PENDING_DOWNLOAD_FILE = Path.home() / ".mast_siril" / "pending_download.json"
MAX_PARALLEL_DOWNLOADS = 100
MAX_PARALLEL_ROMAN_DOWNLOADS = 4
_active_jobs = set()
_roman_conversion_lock = threading.Semaphore(1)


def load_pending_download(state_file=None):
    """Retourne un téléchargement en pause ou interrompu, sinon None."""
    state_file = Path(state_file or PENDING_DOWNLOAD_FILE)
    if any(job.state_file == state_file for job in list(_active_jobs)):
        return None
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        if data["products"] and data["root"] and data["target"]:
            return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def discard_pending_download(data, state_file=None):
    state_file = Path(state_file or PENDING_DOWNLOAD_FILE)
    job = DownloadJob(data["products"], data["root"], data["target"])
    for product in job.products:
        if not product.get("productFilename") and not product.get("dataURI"):
            continue
        filename = product_filename(product)
        (job.destination(product) / (filename + ".part")).unlink(missing_ok=True)
    state_file.unlink(missing_ok=True)


class DownloadJob:
    def __init__(self, products, root, target, state_file=None, parallel=False, workflow_log=None):
        self.state_file = Path(state_file) if state_file else None
        self.products = list(products)
        self.root = Path(root).expanduser()
        self.target = safe_name(target)
        self.parallel = parallel
        self.workflow_log = workflow_log
        self.cancellation = DownloadCancellation()
        self._lock = threading.Lock()
        self._destination_locks = {
            self.destination(product) / product_filename(product): threading.Lock()
            for product in self.products
        }
        self._fractions = [0.0] * len(self.products)
        self._fraction_sum = 0.0
        self._active_files = {}
        self._failed_products = []
        self._bytes_received = 0
        self._sample_time = time.monotonic()
        self._sample_bytes = 0
        self._speed_history = deque([(self._sample_time, 0.0)])
        self._state = {
            "status": "running",
            "filename": "",
            "count": 0,
            "total": len(self.products),
            "progress": 0.0,
            "downloaded": 0,
            "skipped": 0,
            "errors": [],
        }

    def snapshot(self):
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._sample_time
            if self._state["status"] == "running" and elapsed >= 1:
                speed = (self._bytes_received - self._sample_bytes) / elapsed
                self._speed_history.append((now, speed))
                self._sample_time = now
                self._sample_bytes = self._bytes_received
            while len(self._speed_history) > 1 and self._speed_history[0][0] < now - 60:
                self._speed_history.popleft()
            return {
                **self._state,
                "errors": list(self._state["errors"]),
                "active_files": list(self._active_files.values()),
                "speed_history": [
                    (timestamp - now, speed)
                    for timestamp, speed in self._speed_history
                ],
            }

    @property
    def failed_products(self):
        with self._lock:
            return list(self._failed_products)

    def cancel(self):
        with self._lock:
            if self._state["status"] == "running":
                self.cancellation.cancel()

    def pause(self):
        with self._lock:
            if self._state["status"] == "running":
                self.cancellation.pause()

    def destination(self, product):
        return (
            self.root / self.target
            / safe_name(product.get("_mission") or "MAST")
            / safe_name(product.get("_obsid") or "observation")
        )

    def _save_state(self, status, products=None):
        if not self.state_file:
            return
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            temp = self.state_file.with_suffix(".tmp")
            temp.write_text(
                json.dumps({
                    "status": status,
                    "root": str(self.root),
                    "target": self.target,
                    "products": self.products if products is None else products,
                    "parallel": self.parallel,
                    "workflow_log": str(self.workflow_log.path) if self.workflow_log else None,
                }),
                encoding="utf-8",
            )
            os.replace(temp, self.state_file)
        except OSError as exc:
            message = f"Impossible d'enregistrer la reprise du téléchargement : {exc}"
            with self._lock:
                self._state["errors"].append(message)
            if self.workflow_log:
                self.workflow_log.write("TÉLÉCHARGEMENT", message, "ERROR")

    def _clear_state(self):
        if self.state_file:
            self.state_file.unlink(missing_ok=True)

    def run(self):
        _active_jobs.add(self)
        self._save_state("running")
        if self.workflow_log:
            self.workflow_log.write(
                "TÉLÉCHARGEMENT",
                f"Début : cible={self.target}, dossier={self.root}, "
                f"produits={len(self.products)}, parallèle={self.parallel}",
            )
        try:
            self._run()
        finally:
            if self.workflow_log:
                state = self.snapshot()
                self.workflow_log.write(
                    "TÉLÉCHARGEMENT",
                    f"Fin : état={state['status']}, téléchargés={state['downloaded']}, "
                    f"déjà présents={state['skipped']}, erreurs={state['errors']}",
                )
            _active_jobs.discard(self)

    def _run(self):
        try:
            remaining = iter(enumerate(self.products))

            def worker():
                while True:
                    self.cancellation.check()
                    with self._lock:
                        item = next(remaining, None)
                    if item is None:
                        return
                    self._download_one(*item)

            max_workers = MAX_PARALLEL_DOWNLOADS if self.parallel else 1
            if self.parallel and any(
                telescope_key(
                    product.get("_mission") or product.get("obs_collection")
                ) == "Roman"
                for product in self.products
            ):
                max_workers = min(max_workers, MAX_PARALLEL_ROMAN_DOWNLOADS)
            workers = min(max_workers, len(self.products))
            if workers:
                with ThreadPoolExecutor(max_workers=workers) as executor:
                    futures = [executor.submit(worker) for _ in range(workers)]
                    for future in futures:
                        future.result()
            self.cancellation.check()
        except DownloadCancelled:
            paused = self.cancellation.paused
            if paused:
                self._save_state("paused")
            else:
                for product in self.products:
                    if not product.get("productFilename") and not product.get("dataURI"):
                        continue
                    part = self.destination(product) / (product_filename(product) + ".part")
                    try:
                        part.unlink(missing_ok=True)
                    except OSError as exc:
                        with self._lock:
                            self._state["errors"].append(f"{part.name} : {exc}")
                self._clear_state()
            with self._lock:
                self._state["status"] = "paused" if paused else "cancelled"
        except Exception as exc:
            with self._lock:
                self._state["errors"].append(str(exc))
            self._clear_state()
            with self._lock:
                self._state["status"] = "error"
        else:
            failed_products = self.failed_products
            if failed_products:
                self._save_state("interrupted", failed_products)
                with self._lock:
                    self._state["status"] = "error"
            else:
                self._clear_state()
                with self._lock:
                    self._state["status"] = "completed"

    def _download_one(self, index, product):
        destination = self.destination(product)
        filename = product_filename(product)
        with self._destination_locks[destination / filename]:
            self.cancellation.check()
            with self._lock:
                self._state.update(count=index + 1, filename=filename)
                self._active_files[index] = filename
            if self.workflow_log:
                self.workflow_log.write(
                    "TÉLÉCHARGEMENT",
                    f"Produit : observation={product.get('_obsid')}, "
                    f"mission={product.get('_mission')}, fichier={filename}, dossier={destination}",
                )
            try:
                destination.mkdir(parents=True, exist_ok=True)
                def save_size(size):
                    updated = update_product_size(product["dataURI"], size)
                    product["size"] = size
                    if self.workflow_log:
                        self.workflow_log.write(
                            "TÉLÉCHARGEMENT",
                            f"{filename} : taille vérifiée ({size} octets), "
                            f"{updated} entrée(s) SQLite actualisée(s).",
                        )

                roman_asdf = (
                    telescope_key(product.get("_mission") or product.get("obs_collection"))
                    == "Roman"
                    and is_asdf_product(filename)
                )
                result, path = download_product(
                    product,
                    destination,
                    progress_callback=lambda fraction: self._update_progress(
                        index, fraction * 0.9 if roman_asdf else fraction
                    ),
                    cancellation=self.cancellation,
                    bytes_callback=self._record_bytes,
                    size_callback=save_size,
                )
                if roman_asdf:
                    with self._lock:
                        self._active_files[index] = f"Conversion FITS : {filename}"
                        self._state["filename"] = f"Conversion FITS : {filename}"
                    while not _roman_conversion_lock.acquire(timeout=0.2):
                        self.cancellation.check()
                    try:
                        self.cancellation.check()
                        try:
                            from telescope.ROMAN.convert_ROMAN import convert_roman_asdf
                        except ModuleNotFoundError as exc:
                            raise RuntimeError(
                                "Dépendance de conversion Roman absente ; "
                                "installez requirements.txt. L'ASDF est conservé."
                            ) from exc
                        try:
                            convert_roman_asdf(path, cancellation=self.cancellation)
                        except (OSError, ValueError, TypeError, RuntimeError) as exc:
                            raise RuntimeError(
                                f"Conversion FITS impossible ; ASDF conservé : {exc}"
                            ) from exc
                    finally:
                        _roman_conversion_lock.release()
                with self._lock:
                    key = "skipped" if result == "Déjà présent" else "downloaded"
                    self._state[key] += 1
                if self.workflow_log:
                    self.workflow_log.write("TÉLÉCHARGEMENT", f"{filename} : {result}")
            except DownloadCancelled:
                raise
            except Exception as exc:
                with self._lock:
                    self._state["errors"].append(f"{filename} : {exc}")
                    self._failed_products.append(product)
                if self.workflow_log:
                    self.workflow_log.write("TÉLÉCHARGEMENT", f"{filename} : {exc}", "ERROR")
                self.cancellation.check()
            finally:
                with self._lock:
                    self._active_files.pop(index, None)
            self._update_progress(index, 1.0)

    def _update_progress(self, index, progress):
        with self._lock:
            progress = min(progress, 1.0)
            self._fraction_sum += progress - self._fractions[index]
            self._fractions[index] = progress
            self._state["progress"] = min(self._fraction_sum / len(self.products), 1.0)

    def _record_bytes(self, count):
        with self._lock:
            self._bytes_received += count
