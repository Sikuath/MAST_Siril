import json
import os
import threading
from pathlib import Path

from core.mast import DownloadCancellation, DownloadCancelled, download_product, safe_name

PENDING_DOWNLOAD_FILE = Path.home() / ".mast_siril" / "pending_download.json"
_active_jobs = set()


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
        filename = product.get("productFilename")
        if filename:
            (job.destination(product) / (safe_name(filename) + ".part")).unlink(
                missing_ok=True
            )
    state_file.unlink(missing_ok=True)


class DownloadJob:
    def __init__(self, products, root, target, state_file=None):
        self.state_file = Path(state_file) if state_file else None
        self.products = list(products)
        self.root = Path(root).expanduser()
        self.target = safe_name(target)
        self.cancellation = DownloadCancellation()
        self._lock = threading.Lock()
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
            return {**self._state, "errors": list(self._state["errors"])}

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

    def _save_state(self, status):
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
                    "products": self.products,
                }),
                encoding="utf-8",
            )
            os.replace(temp, self.state_file)
        except OSError:
            pass

    def _clear_state(self):
        if self.state_file:
            self.state_file.unlink(missing_ok=True)

    def run(self):
        _active_jobs.add(self)
        self._save_state("running")
        try:
            self._run()
        finally:
            _active_jobs.discard(self)

    def _run(self):
        try:
            for count, product in enumerate(self.products, start=1):
                self.cancellation.check()
                filename = product.get("productFilename", "Fichier inconnu")
                with self._lock:
                    self._state.update(count=count, filename=filename)
                destination = self.destination(product)
                try:
                    destination.mkdir(parents=True, exist_ok=True)
                    result, _ = download_product(
                        product,
                        destination,
                        progress_callback=lambda fraction: self._update_progress(
                            (count - 1 + fraction) / len(self.products)
                        ),
                        cancellation=self.cancellation,
                    )
                    with self._lock:
                        key = "skipped" if result == "Déjà présent" else "downloaded"
                        self._state[key] += 1
                except DownloadCancelled:
                    raise
                except Exception as exc:
                    with self._lock:
                        self._state["errors"].append(f"{filename} : {exc}")
                    self.cancellation.check()
                self._update_progress(count / len(self.products))
            self.cancellation.check()
        except DownloadCancelled:
            paused = self.cancellation.paused
            with self._lock:
                self._state["status"] = "paused" if paused else "cancelled"
            if paused:
                self._save_state("paused")
            else:
                self._clear_state()
        except Exception as exc:
            with self._lock:
                self._state["errors"].append(str(exc))
                self._state["status"] = "error"
            self._clear_state()
        else:
            with self._lock:
                self._state["status"] = "completed"
            self._clear_state()

    def _update_progress(self, progress):
        with self._lock:
            self._state["progress"] = min(progress, 1.0)
