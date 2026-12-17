"""The server: the app under uvicorn on 127.0.0.1, wired to its sources. Started by systemd's socket on the first
request, it exits when idle."""

import logging
import os
import socket
import threading
import time
from datetime import UTC, datetime, timedelta

import uvicorn

from dev_feed.app import Activity, create_app
from dev_feed.cli import Cli
from dev_feed.config import settings
from dev_feed.service import Services
from dev_feed.store import Store

log = logging.getLogger("dev_feed.server")


def systemd_socket() -> socket.socket | None:
    """The listening socket systemd passes to a socket-activated service (fd 3), if any."""
    if os.environ.get("LISTEN_PID") == str(os.getpid()) and os.environ.get("LISTEN_FDS") == "1":
        return socket.socket(fileno=3)
    return None


def _exit_when_idle(server: uvicorn.Server, activity: Activity) -> None:
    while not server.should_exit:
        time.sleep(30)
        if activity.idle_for() > settings.idle_exit_seconds:
            log.info("no requests for %d seconds, exiting until the next one", settings.idle_exit_seconds)
            server.should_exit = True


def serve(port: int) -> int:
    store = Store(settings.home / "state.sqlite3")
    services = Services.create(Cli(), store)  # each feed module creates its tables
    store.prune((datetime.now(UTC) - timedelta(days=settings.events_keep_days)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    activity = Activity()
    app = create_app(services, activity)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None, access_log=False))
    listening = systemd_socket()
    if listening:
        threading.Thread(target=_exit_when_idle, args=(server, activity), daemon=True).start()
    try:
        server.run(sockets=[listening] if listening else None)
    finally:
        store.close()
    return 0
