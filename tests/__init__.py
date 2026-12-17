import logging
import os
from pathlib import Path

logging.disable(logging.CRITICAL)

# The tests run against the settings file checked in here, and a test Jira token reference in the environment.
os.environ["DEV_FEED_SETTINGS"] = str(Path(__file__).with_name("settings.py"))
os.environ["DEV_FEED_JIRA_TOKEN"] = "local:jira-token.password"
