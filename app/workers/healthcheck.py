"""Container healthcheck: is the worker's event loop still turning?"""

import sys
import time

from app.workers.base import HEARTBEAT_FILE

MAX_AGE_SECONDS = 60


def healthy() -> bool:
    try:
        return time.time() - float(HEARTBEAT_FILE.read_text()) < MAX_AGE_SECONDS
    except (OSError, ValueError):
        return False


if __name__ == "__main__":
    sys.exit(0 if healthy() else 1)
