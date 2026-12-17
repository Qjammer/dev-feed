UNIT_DIR := $(HOME)/.config/systemd/user
PORT ?= 8472

.PHONY: test lint format serve install uninstall status logs

test:
	uv run python -m unittest

# ruff (lint and format check) and ty (types); `make format` fixes what ruff can.
lint:
	uv run ruff check
	uv run ruff format --check
	uv run ty check

format:
	uv run ruff check --fix
	uv run ruff format

# A server in the foreground, on another port than the installed one, and with its own state unless DEV_FEED_HOME
# is set, so that a manual check never writes into the installed server's.
serve:
	DEV_FEED_HOME="$(or $(DEV_FEED_HOME),$(HOME)/.cache/dev-feed-serve)" uv run python -m dev_feed $(PORT)

install:
	uv sync
	mkdir -p $(UNIT_DIR)
	sed 's|@REPO@|$(CURDIR)|' systemd/dev-feed.service > $(UNIT_DIR)/dev-feed.service
	cp systemd/dev-feed.socket $(UNIT_DIR)/dev-feed.socket
	systemctl --user daemon-reload
	systemctl --user enable --now dev-feed.socket
	systemctl --user try-restart dev-feed.service

# Removes the units; keeps the state in ~/.cache/dev-feed (delete that by hand to start over).
uninstall:
	-systemctl --user disable --now dev-feed.socket
	-systemctl --user stop dev-feed.service
	rm -f $(UNIT_DIR)/dev-feed.service $(UNIT_DIR)/dev-feed.socket
	systemctl --user daemon-reload

status:
	-systemctl --user status dev-feed.socket dev-feed.service --no-pager

logs:
	journalctl --user -u dev-feed.service -n 50 --no-pager
