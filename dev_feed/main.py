"""Run the feed server: python -m dev_feed [port] (from the project's .venv)."""

import logging
import sys

from dev_feed.config import settings
from dev_feed.server import serve


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", stream=sys.stdout)
    return serve(int(sys.argv[1]) if len(sys.argv) > 1 else settings.port)
