.PHONY: up up-all down logs up-infra down-infra check-schemas verify-gate \
        train-ml test test-common test-evals new-service

# ==============================================================================
# AEGISCHAIN MICROSERVICES STACK (ORIGIN v2.2 + ADR 0001)
# ==============================================================================
COMPOSE_BASE  = docker compose --env-file .env -f infra/compose/docker-compose.base.yml
COMPOSE_STACK = $(COMPOSE_BASE) \
                -f infra/compose/docker-compose.erp.yml \
                -f infra/compose/docker-compose.ai.yml \
                -f infra/compose/docker-compose.mlops.yml
COMPOSE_FULL  = $(COMPOSE_STACK) -f infra/compose/docker-compose.obs.yml

up:
	$(COMPOSE_STACK) up -d --build

up-all:
	$(COMPOSE_FULL) --profile mlops --profile obs up -d --build

down:
	$(COMPOSE_FULL) --profile mlops --profile obs down

logs:
	$(COMPOSE_STACK) logs -f --tail=100

up-infra:
	$(COMPOSE_BASE) up -d

down-infra:
	$(COMPOSE_BASE) down

check-schemas:
	bash infra/scripts/check-schemas.sh

verify-gate:
	python3 tools/checks/verify_phase3_gate.py

train-ml:
	cd ml-pipelines && uv run python -m training.train_and_register

test-common:
	cd libs/aegis-py-common && uv run --extra dev pytest -v

test:
	cd libs/aegis-py-common && uv run --extra dev pytest -v
	cd services/platform-core-service && uv run --extra dev pytest -v
	cd services/cms-service && uv run --extra dev pytest -v
	cd services/ems-service && uv run --extra dev pytest -v
	cd ai-services/ai-orchestrator-service && uv run --extra dev pytest -v
	cd ai-services/mcp-gateway-service && uv run --extra dev pytest -v
	cd ai-services/ml-inference-service && uv run --extra dev pytest -v
	cd ml-pipelines && uv run --extra dev pytest -v tests

test-evals:
	cd ml-pipelines && uv run --extra dev pytest -v agent_evals

# Usage: make new-service name=pms
new-service:
	python3 tools/scaffold/new_service.py $(name)
