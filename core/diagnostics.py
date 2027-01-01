from collections import deque
from datetime import datetime
import os
from pathlib import Path
from queue import Empty, Queue
import threading
from uuid import uuid4


class WorkflowLog:
    """Journal persistant partagé entre les étapes et leurs threads."""

    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.error = None

    @classmethod
    def create(cls, data_directory):
        directory = Path(data_directory).expanduser().resolve() / "logs"
        directory.mkdir(parents=True, exist_ok=True)
        name = f"recherche_{datetime.now().astimezone():%Y%m%d_%H%M%S}_{uuid4().hex[:8]}.log"
        path = directory / name
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(descriptor)
        return cls(path)

    def write(self, stage, message, level="INFO"):
        timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
        with self.lock:
            if self.error is not None:
                return
            try:
                with self.path.open("a", encoding="utf-8") as file:
                    file.write(f"[{timestamp}] [{stage}] [{level}] {message}\n")
            except OSError as exc:
                self.error = str(exc)


class DiagnosticLog:
    """Journal de diagnostic thread-safe pour les différents traitements."""

    def __init__(self, max_lines=500, workflow_log=None, stage="MAST"):
        self.events = Queue()
        self.history = deque(maxlen=max_lines)
        self.lock = threading.Lock()
        self.workflow_log = workflow_log
        self.stage = stage

    def emit(self, message, level="INFO"):
        """Ajoute un événement horodaté dans la file."""

        event = {
            "timestamp": datetime.now().astimezone().strftime("%H:%M:%S"),
            "level": str(level).upper(),
            "message": str(message),
        }

        self.events.put(event)
        if self.workflow_log:
            self.workflow_log.write(self.stage, event["message"], event["level"])

    def info(self, message):
        self.emit(message, "INFO")

    def success(self, message):
        self.emit(message, "SUCCESS")

    def warning(self, message):
        self.emit(message, "WARNING")

    def error(self, message):
        self.emit(message, "ERROR")

    def drain(self):
        """Récupère les nouveaux événements sans bloquer."""

        new_events = []

        while True:
            try:
                event = self.events.get_nowait()
            except Empty:
                break

            new_events.append(event)

        if new_events:
            with self.lock:
                self.history.extend(new_events)

        return new_events

    def get_history(self):
        """Retourne une copie de l'historique."""

        with self.lock:
            return list(self.history)