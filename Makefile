.DEFAULT_GOAL := help
COMPOSE := docker compose
# Explicit project, file and env file: the demo never reads .env and never
# touches the containers or volumes of the main stack.
DEMO_COMPOSE := docker compose -p pulse-demo --env-file demo/demo.env -f demo/docker-compose.yml
DEMO_DATA := data/raw/histdata/XAUUSD/HISTDATA_COM_ASCII_XAUUSD_M12025.zip

.PHONY: help demo demo-down env install up down logs ps db migrate lint fmt test check

help: ## List targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

demo/demo.env:
	python3 demo/make_env.py

$(DEMO_DATA):
	@echo "Missing $@"
	@echo "Download XAU/USD 2025, one-minute bars, Generic ASCII, from HistData.com and save it there."
	@exit 1

demo: demo/demo.env $(DEMO_DATA) ## Start the self-contained demo (historical replay)
	$(DEMO_COMPOSE) up -d --build --wait
	@echo ""
	@echo "DEMO ready: http://localhost:15173  (PAPER, historical replay)"
	@echo "Sign in with the 'Use demo login' button; credentials are in demo/demo.env"

demo-down: demo/demo.env ## Remove the demo (containers and demo data)
	$(DEMO_COMPOSE) down -v --remove-orphans

env: ## Create .env from .env.example, with a random session key (if missing)
	@test -f .env || ( \
		key=$$(python3 -c "import secrets; print(secrets.token_urlsafe(32))") && \
		sed "s|^PULSE_SESSION_SECRET_KEY=$$|PULSE_SESSION_SECRET_KEY=$$key|" .env.example > .env && \
		chmod 600 .env && \
		echo ".env created with a random session key - change-me is the database password (3 places)" )

install: ## Install Python deps (uv)
	uv sync

up: env ## Build and start db, api, worker
	$(COMPOSE) up -d --build

down: ## Stop all services
	$(COMPOSE) down

logs: ## Follow service logs
	$(COMPOSE) logs -f

ps: ## Service status
	$(COMPOSE) ps

db: env ## Start only the database (waits until healthy)
	$(COMPOSE) up -d --wait db

migrate: ## Apply migrations from the host
	uv run alembic upgrade head

lint: ## Ruff lint + format check
	uv run ruff check .
	uv run ruff format --check .

fmt: ## Auto-format
	uv run ruff check --fix .
	uv run ruff format .

test: db ## Local CI: ruff check + pytest against PostgreSQL
	uv run ruff check .
	uv run pytest
