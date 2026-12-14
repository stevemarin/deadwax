# vinyl — common commands. Run `make` or `make help` for the list.
#
# Variables you can override:
#   DATE=20261101        dump month (default: latest available)
#   KINDS="releases"     which dump files (labels artists masters releases)
#   LIMIT=50000          records per file for `make sample`
#   WORKERS=8            parser processes (default: CPUs - 1)
#   JOB=serve            what start/stop/logs act on (serve, update, build, ...)
#   PORT=8000            dev API port; in production, the public port (Next.js)
#   API_PORT=8001        production API port (behind Next.js, this machine only)

SHELL := /bin/bash
.DEFAULT_GOAL := help

# Secrets/settings (e.g. ANTHROPIC_API_KEY) from .env, exported to every recipe.
# .env is read as Make syntax: plain KEY=value lines, no quotes, no `$` or `#` in values.
# Only the names defined in .env are exported, not the Makefile's own variables.
-include .env
export $(shell sed -nE 's/^([A-Za-z_][A-Za-z0-9_]*)=.*/\1/p' .env 2>/dev/null)

UV      ?= uv
NPM     ?= npm
CLI     := $(UV) run deadwax-data
DATA    := data
RUN     := $(DATA)/run
JOB     ?= serve
PIDFILE := $(RUN)/$(JOB).pid
LOG     := $(RUN)/$(JOB).log
LIMIT   ?= 50000
PORT    ?= 8000
API_PORT ?= 8001

DATE_ARG    := $(if $(DATE),--date $(DATE))
KINDS_ARG   := $(if $(KINDS),--kinds $(KINDS))
WORKERS_ARG := $(if $(WORKERS),--workers $(WORKERS))

.PHONY: help db-ready install web-install test test-pg test-fast fmt check list \
        download download-releases build build-no-fts sample update signatures musicbrainz thin stats \
        api web dev web-build serve web-e2e \
        start stop stop-all status logs backup share share-off push-to-server install-service uninstall-service \
        clean clean-partial clean-db clean-dumps distclean pg-up pg-down pg-psql pg-migrate

help: ## Show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | \
	  awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

# --- setup & tests -----------------------------------------------------------

install: ## Install Python + web dependencies
	$(UV) sync
	cd web && $(NPM) install

web-install: ## Install web dependencies only
	cd web && $(NPM) install

test: ## Run Python tests + web typecheck
	$(UV) run pytest -q
	cd web && npx tsc --noEmit

PG_TEST_URL ?= postgresql://deadwax:deadwax-dev-only@127.0.0.1:55432/deadwax
test-pg: ## Run the Python tests on Postgres (make pg-up first)
	DEADWAX_TEST_DATABASE_URL=$(PG_TEST_URL) $(UV) run pytest -q

fmt: ## Format Python (ruff) and web (prettier)
	$(UV) run ruff format .
	cd web && npx prettier --write --log-level warn .

check: ## Formatting check + type checks: ruff, mypy, prettier, tsc
	$(UV) run ruff format --check .
	$(UV) run mypy
	cd web && npx prettier --check --log-level warn .
	cd web && npx tsc --noEmit

test-fast: ## Run Python tests, stop at first failure
	$(UV) run pytest -q -x --ff

# --- Discogs data (foreground) ----------------------------------------------

list: ## List available Discogs dumps
	$(CLI) list

download: ## Download + verify dump files (DATE=, KINDS=)
	$(CLI) download $(DATE_ARG) $(KINDS_ARG)

download-releases: ## Download only the releases file (DATE=)
	$(CLI) download $(DATE_ARG) --kinds releases

build: ## Build SQLite DB from downloaded dumps; repoints data/db/current.sqlite
	$(CLI) build $(DATE_ARG) $(KINDS_ARG) $(WORKERS_ARG)

build-no-fts: ## Build without the full-text index (faster)
	$(CLI) build $(DATE_ARG) $(KINDS_ARG) $(WORKERS_ARG) --no-fts

sample: ## Quick partial build: first LIMIT records/file -> data/db/sample.sqlite
	$(CLI) build $(DATE_ARG) $(WORKERS_ARG) --limit $(LIMIT) --out $(DATA)/db/sample.sqlite

update: ## Download + build latest month (the monthly refresh)
	$(CLI) update $(DATE_ARG) $(WORKERS_ARG)

signatures: ## (Re)learn runout signatures into current.sqlite, no rebuild (~15 min on full DB)
	$(CLI) signatures

musicbrainz: ## Artist sort names from the MusicBrainz artist dump into current.sqlite (~2 GB download)
	$(CLI) musicbrainz

thin: ## Serving copy of current.sqlite (vinyl, app tables only) -> data/db/serving.sqlite
	$(CLI) thin

stats: ## Show counts for data/db/current.sqlite
	$(CLI) stats

# --- app ---------------------------------------------------------------------
# Dev:  Next.js on http://localhost:5173 with hot reload, proxying /api to FastAPI on :PORT.
# Prod: Next.js on http://localhost:PORT, proxying /api to FastAPI on 127.0.0.1:API_PORT.

# The collection is in the dev Postgres when DEADWAX_DATABASE_URL points at it: start the
# container (if Docker stopped it) and wait until it takes connections, instead of the
# app timing out on its first query.
db-ready:
	@case "$$DEADWAX_DATABASE_URL" in *:55432/*) \
	  docker compose up -d postgres >/dev/null 2>&1 || { echo "can't start Postgres: is Docker running?"; exit 1; }; \
	  for i in $$(seq 1 30); do \
	    docker compose exec -T postgres pg_isready -q -U deadwax -d deadwax && exit 0; sleep 1; done; \
	  echo "Postgres didn't come up within 30 s (docker compose logs postgres)"; exit 1;; \
	esac

api: db-ready ## Run the API with auto-reload (dev)
	$(UV) run uvicorn deadwax.api.app:app --reload --reload-dir src --host 0.0.0.0 --port $(PORT)

web: ## Run the web UI dev server (dev; needs `make api`)
	cd web && $(NPM) run dev

dev: ## Run API + web UI dev servers together; Ctrl-C stops both
	@trap 'kill 0' INT TERM EXIT; \
	  $(MAKE) --no-print-directory api & $(MAKE) --no-print-directory web & wait

# The API address is fixed into the build (Next reads its rewrites at build time).
web-build: ## Build the web UI (Next.js standalone server in web/.next/standalone)
	cd web && DEADWAX_API_URL=http://127.0.0.1:$(API_PORT) $(NPM) run build
	cp -r web/.next/static web/.next/standalone/.next/static
	cp -r web/public web/.next/standalone/public

serve: db-ready web-build ## Production: UI on :PORT, API behind it on 127.0.0.1:API_PORT
	@trap 'kill 0' INT TERM EXIT; \
	  $(UV) run uvicorn deadwax.api.app:app --host 127.0.0.1 --port $(API_PORT) & \
	  HOSTNAME=0.0.0.0 PORT=$(PORT) node web/.next/standalone/server.js & wait

web-e2e: ## Browser tests (Playwright) against a running app: `make dev` first
	cd web && npx playwright test

# --- background jobs ---------------------------------------------------------
# Survive closing the terminal. Each JOB has its own pid/log in data/run/, so the
# app and a data refresh can run side by side:
#   make start                  # the app (JOB=serve)
#   make start JOB=update       # monthly data refresh
#   make logs JOB=update  /  make stop JOB=update  /  make stop-all

start: ## Run JOB (default: serve) in the background; log in data/run/JOB.log
	@mkdir -p $(RUN)
	@if [ -f $(PIDFILE) ] && kill -0 $$(cat $(PIDFILE)) 2>/dev/null; then \
	  echo "'$(JOB)' already running (pid $$(cat $(PIDFILE))); 'make stop JOB=$(JOB)' first"; exit 1; fi
	@setsid nohup $(MAKE) --no-print-directory $(JOB) > $(LOG) 2>&1 < /dev/null & echo $$! > $(PIDFILE)
	@echo "started '$(JOB)' (pid $$(cat $(PIDFILE))); 'make logs JOB=$(JOB)' to follow"
	@if [ "$(JOB)" = serve ]; then echo "app: http://localhost:$(PORT)"; fi

stop: ## Stop background JOB (default: serve), including child processes
	@if [ -f $(PIDFILE) ] && kill -0 $$(cat $(PIDFILE)) 2>/dev/null; then \
	  kill -TERM -- -$$(cat $(PIDFILE)) && echo "stopped '$(JOB)' (pid $$(cat $(PIDFILE)))"; \
	else echo "'$(JOB)' not running"; fi
	@rm -f $(PIDFILE)

stop-all: ## Stop every background job
	@for f in $(RUN)/*.pid; do [ -e "$$f" ] || continue; \
	  $(MAKE) --no-print-directory stop JOB=$$(basename $$f .pid); done

status: ## Show background jobs and their last log line
	@found=; for f in $(RUN)/*.pid; do [ -e "$$f" ] || continue; found=1; j=$$(basename $$f .pid); \
	  if kill -0 $$(cat $$f) 2>/dev/null; then st="running (pid $$(cat $$f))"; else st="exited"; fi; \
	  echo "$$j: $$st"; \
	  echo "    $$(tr '\r' '\n' < $(RUN)/$$j.log 2>/dev/null | grep -v '^\s*$$' | tail -1)"; \
	done; [ -n "$$found" ] || echo "no background jobs"

logs: ## Follow the log of JOB (default: serve)
	@tail -f $(LOG)

# --- self-hosting (docs/deploy-laptop.md) ------------------------------------

backup: ## Back up the collection DB, photos and keys to BACKUP_DEST (deploy/backup.sh)
	@bash deploy/backup.sh

# The read-only share page (src/deadwax/api/share.py; docs/deploy-laptop.md, "Sharing").
SHARE_ARGS ?=
share: ## Build/refresh the read-only share page in data/share (SHARE_ARGS="--new-link" etc.)
	$(UV) run deadwax-share $(SHARE_ARGS)

share-off: ## Take the share page down: stop the funnel and the hourly rebuild, delete the page
	-sudo tailscale funnel --https=8443 off
	-sudo systemctl disable --now deadwax-share.timer 2>/dev/null
	$(UV) run deadwax-share --off

HOST ?=
push-to-server: ## Copy the Discogs serving DB + your collection to HOST=user@host (deploy/push-to-server.sh)
	@bash deploy/push-to-server.sh "$(HOST)"

# systemd doesn't read the shell profile, so the PATH (uv, node from nvm) is fixed here.
SERVICE_PATH := $(dir $(shell command -v $(UV))):$(dir $(shell command -v node)):/usr/local/bin:/usr/bin:/bin
SYSTEMD_DIR  := /etc/systemd/system
UNITS        := deadwax.service deadwax-backup.service deadwax-backup.timer deadwax-share.service deadwax-share.timer

install-service: ## Install + start the systemd services: the app, and a nightly backup (sudo)
	@for f in $(UNITS); do \
	  sed -e 's|@USER@|$(USER)|g' -e 's|@DIR@|$(CURDIR)|g' -e 's|@PATH@|$(SERVICE_PATH)|g' \
	    deploy/systemd/$$f | sudo tee $(SYSTEMD_DIR)/$$f >/dev/null && echo "installed $(SYSTEMD_DIR)/$$f"; \
	done
	sudo systemctl daemon-reload
	sudo systemctl enable --now deadwax.service deadwax-backup.timer
	@echo "app: systemctl status deadwax / journalctl -u deadwax -f"

uninstall-service: ## Stop and remove the systemd services (data is kept)
	-sudo systemctl disable --now deadwax.service deadwax-backup.timer deadwax-share.timer
	sudo rm -f $(addprefix $(SYSTEMD_DIR)/,$(UNITS))
	sudo systemctl daemon-reload

# --- cleanup -----------------------------------------------------------------

clean: ## Remove caches and build artifacts (Python + web/dist)
	find . -name __pycache__ -type d -prune -not -path './.venv/*' -not -path './web/node_modules/*' -exec rm -rf {} +
	rm -rf .pytest_cache build dist *.egg-info web/dist web/*.tsbuildinfo

clean-partial: ## Remove interrupted downloads (*.part) and unfinished builds (*.building)
	@if pgrep -f 'deadwax-data (download|build|update)' >/dev/null; then \
	  echo "a deadwax-data process is running; stop it first"; exit 1; fi
	find $(DATA) \( -name '*.part' -o -name '*.building' \) -print -delete 2>/dev/null || true

clean-db: ## Delete built Discogs databases (data/db) — asks first
	@read -p "Delete all databases in $(DATA)/db? [y/N] " a && [ "$$a" = y ] && rm -rf $(DATA)/db && echo deleted || echo kept

clean-dumps: ## Delete downloaded dumps (data/dumps, ~12 GB/month) — asks first
	@read -p "Delete all downloaded dumps in $(DATA)/dumps? [y/N] " a && [ "$$a" = y ] && rm -rf $(DATA)/dumps && echo deleted || echo kept

distclean: clean ## clean + remove the virtualenv and node_modules
	rm -rf .venv web/node_modules

# --- Postgres (Phase 1; needs Docker Desktop running) -------------------------

pg-up: ## Start the dev Postgres container (docker-compose.yml)
	docker compose up -d postgres

pg-down: ## Stop the dev Postgres container (data is kept in a volume)
	docker compose stop postgres

pg-psql: ## Open psql on the dev Postgres
	docker compose exec postgres psql -U deadwax deadwax

PG_URL ?= postgresql://deadwax:deadwax-dev-only@127.0.0.1:55432/deadwax
pg-migrate: ## Copy data/collection.sqlite into Postgres (PG_URL); refuses if it has records
	$(UV) run python -m deadwax.api.migrate --to $(PG_URL)

