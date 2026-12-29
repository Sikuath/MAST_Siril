from collections import deque
from datetime import datetime
from queue import Empty, Queue
import threading


class DiagnosticLog:
    """Journal de diagnostic thread-safe pour les différents traitements."""

    def __init__(self, max_lines=500):
        self.events = Queue()
        self.history = deque(maxlen=max_lines)
        self.lock = threading.Lock()

    def emit(self, message, level="INFO"):
        """Ajoute un événement horodaté dans la file."""

        event = {
            "timestamp": datetime.now().astimezone().strftime("%H:%M:%S"),
            "level": str(level).upper(),
            "message": str(message),
        }

        self.events.put(event)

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