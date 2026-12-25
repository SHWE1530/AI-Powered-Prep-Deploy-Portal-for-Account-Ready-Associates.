"""Persistent background worker for email retries and pending automation recovery."""

import threading
from datetime import datetime, timezone

from models import NotificationRecord
from services.notification_service import execute_notification_send

_worker_started = False
_worker_lock = threading.Lock()


def process_pending_email_queue() -> int:
    """Process all PENDING and due RETRYING emails in the persistent queue."""
    now = datetime.now(timezone.utc)
    due_records = (
        NotificationRecord.query.filter(
            (NotificationRecord.status == "PENDING")
            | (
                (NotificationRecord.status == "RETRYING")
                & ((NotificationRecord.next_retry_at.is_(None)) | (NotificationRecord.next_retry_at <= now))
            )
        )
        .order_by(NotificationRecord.id.asc())
        .all()
    )

    processed = 0
    for rec in due_records:
        execute_notification_send(rec, associate_id=rec.associate_id)
        processed += 1
    return processed


def start_background_worker(app, poll_interval_seconds: int = 15) -> None:
    """Start a single daemon thread to recover and process queued email retries."""
    global _worker_started
    if app.config.get("TESTING") or not app.config.get("START_BACKGROUND_WORKER", True):
        return

    with _worker_lock:
        if _worker_started:
            return
        _worker_started = True

    stop_event = threading.Event()

    def _loop():
        while not stop_event.is_set():
            try:
                with app.app_context():
                    process_pending_email_queue()
            except Exception as exc:
                app.logger.error("Background email worker error: %s", exc)
            stop_event.wait(poll_interval_seconds)

    thread = threading.Thread(target=_loop, name="PrepDeployEmailWorker", daemon=True)
    thread.start()
