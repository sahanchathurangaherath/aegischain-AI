.PHONY: up up-all down test lint seed logs replay-dlq \
        up-infra down-infra logs-infra check-schemas test-common new-service

# ==============================================================================
# LEGACY MONOLITH TARGETS (kept green during Strangler Fig migration)
# ==============================================================================
up:
	docker compose --profile core up -d --build

up-all:
	docker compose --profile core --profile mlops --profile obs up -d --build

down:
	docker compose --profile core --profile mlops --profile obs down

test:
	cd aegis_ai && uv run pytest -v
	cd erp_core && uv run python manage.py test

lint:
	cd aegis_ai && uv run ruff check . && uv run ruff format --check .
	cd erp_core && uv run ruff check . && uv run ruff format --check .

seed:
	docker compose exec erp python manage.py seed_data

logs:
	docker compose logs -f --tail=100

replay-dlq:
	docker compose exec erp python manage.py replay_dlq

# ==============================================================================
# PHASE 0+ MICROSERVICES TARGETS (WSL2 Docker Engine)
# ==============================================================================
COMPOSE_BASE = docker compose --env-file .env -f infra/compose/docker-compose.base.yml

up-infra:
	$(COMPOSE_BASE) up -d

down-infra:
	$(COMPOSE_BASE) down

logs-infra:
	$(COMPOSE_BASE) logs -f --tail=100

check-schemas:
	bash infra/scripts/check-schemas.sh

test-common:
	cd libs/aegis-py-common && uv run pytest -v

# Usage: make new-service name=cms
new-service:
	python3 tools/scaffold/new_service.py $(name)
