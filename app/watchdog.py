"""Keeps the app small on the SAP server without anyone starting or stopping it.

Every minute it checks the app's own memory. When the app is idle (no request for 2 minutes) it quietly exits if
  - its memory is above [app] max_memory_mb (default 400), or
  - it is the daily restart time [app] daily_restart (default 03:00; blank = never).
start_server.bat starts it again within a few seconds, so users never have to do anything.
Only runs on the server install (not on Vercel, not in tests)."""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime

log = logging.getLogger("watchdog")
last_request = time.time()


def touch():
    global last_request
    last_request = time.time()


def memory_mb() -> float:
    try:
        import psutil
        return psutil.Process(os.getpid()).memory_info().rss / 1048576
    except Exception:
        return 0.0


def _loop(max_mb: float, restart_at: str):
    done_today = ""
    while True:
        time.sleep(60)
        idle = time.time() - last_request > 120
        mb = memory_mb()
        now = datetime.now()
        reason = ""
        if max_mb and mb > max_mb:
            reason = f"memory {mb:.0f} MB above {max_mb:.0f} MB"
        elif restart_at and now.strftime("%H:%M") >= restart_at and done_today != now.strftime("%Y-%m-%d") \
                and now.hour < 6:
            reason = f"daily restart {restart_at}"
            done_today = now.strftime("%Y-%m-%d")
        if reason and idle:
            log.warning("watchdog: restarting (%s)", reason)
            logging.shutdown()
            os._exit(3)          # start_server.bat starts the app again


def start(settings):
    if os.environ.get("VERCEL") or os.environ.get("PYTEST_CURRENT_TEST") or os.name != "nt" and not os.environ.get(
            "PRODAPP_WATCHDOG"):
        return
    t = threading.Thread(target=_loop, args=(settings.max_memory_mb, settings.daily_restart), daemon=True,
                         name="watchdog")
    t.start()
