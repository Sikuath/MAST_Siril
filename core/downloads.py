import threading
from pathlib import Path

from core.mast import DownloadCancellation, DownloadCancelled, download_product, safe_name


class DownloadJob:
    def __init__(self, products, root, target):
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

    def run(self):
        try:
            for count, product in enumerate(self.products, start=1):
                self.cancellation.check()
                filename = product.get("productFilename", "Fichier inconnu")
                with self._lock:
                    self._state.update(count=count, filename=filename)
                destination = (
                    self.root / self.target
                    / safe_name(product.get("_mission") or "MAST")
                    / safe_name(product.get("_obsid") or "observation")
                )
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
            with self._lock:
                self._state["status"] = "cancelled"
        except Exception as exc:
            with self._lock:
                self._state["errors"].append(str(exc))
                self._state["status"] = "error"
        else:
            with self._lock:
                self._state["status"] = "completed"

    def _update_progress(self, progress):
        with self._lock:
            self._state["progress"] = min(progress, 1.0)
