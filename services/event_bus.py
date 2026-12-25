"""Deterministic Priority-Based Event Bus for Algorithmic Automation."""

import heapq
import itertools
import threading
from typing import Callable

EVENT_PRIORITIES = {
    "ASSESSMENT_COMPLETED": 1,
    "READINESS_UPDATED": 1,
    "ASSOCIATE_PROFILE_COMPLETED": 2,
    "CLIENT_VACANCY_AVAILABLE": 2,
    "TRAINER_AVAILABILITY_UPDATED": 2,
    "CLIENT_ASSIGNED": 3,
    "TRAINER_ASSIGNED": 3,
    "ASSIGNMENT_COMPLETED": 3,
    "EMAIL_QUEUED": 4,
    "EMAIL_SENT": 4,
    "EMAIL_FAILED": 4,
}


class PriorityEventBus:
    """Thread-safe priority-ordered event dispatcher (no AI agents)."""

    def __init__(self) -> None:
        self._handlers: dict[str, list[Callable[[dict], None]]] = {}
        self._queue: list[tuple[int, int, str, dict]] = []
        self._seq = itertools.count()
        self._lock = threading.Lock()
        self._processing = False

    def subscribe(self, event_name: str, handler: Callable[[dict], None]) -> None:
        self._handlers.setdefault(event_name, []).append(handler)

    def publish(self, event_name: str, payload: dict | None = None) -> None:
        priority = EVENT_PRIORITIES.get(event_name, 5)
        with self._lock:
            heapq.heappush(
                self._queue,
                (priority, next(self._seq), event_name, payload or {}),
            )
            if self._processing:
                return
            self._processing = True

        try:
            while True:
                with self._lock:
                    if not self._queue:
                        self._processing = False
                        break
                    _, _, ev_name, ev_payload = heapq.heappop(self._queue)
                for handler in self._handlers.get(ev_name, []):
                    handler(ev_payload)
        except Exception:
            with self._lock:
                self._processing = False
            raise


event_bus = PriorityEventBus()
