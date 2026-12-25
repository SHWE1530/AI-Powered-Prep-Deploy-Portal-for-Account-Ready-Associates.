"""Dedicated background automation worker for Docker Compose (email retries & pending assignments)."""

import signal
import sys
import time

from app import create_app
from services.assignment_service import reconsider_pending_associates
from services.worker import process_pending_email_queue

_running = True


def _handle_signal(signum, frame):
    global _running
    _running = False


signal.signal(signal.SIGINT, _handle_signal)
signal.signal(signal.SIGTERM, _handle_signal)


def main() -> None:
    app = create_app({"START_BACKGROUND_WORKER": False})
    poll_seconds = 15
    app.logger.info("PrepDeployPortal background worker started (poll=%ss).", poll_seconds)

    while _running:
        try:
            with app.app_context():
                process_pending_email_queue()
                reconsider_pending_associates(trigger_reason="Worker periodic check")
        except Exception as exc:
            app.logger.error("Worker iteration error: %s", exc)

        for _ in range(poll_seconds):
            if not _running:
                break
            time.sleep(1)

    app.logger.info("PrepDeployPortal background worker shutting down gracefully.")
    sys.exit(0)


if __name__ == "__main__":
    main()
