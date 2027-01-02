# KOPI BUKA TUTUP - AI Creative Office: developer commands (local only).
# Requirements: Docker with Compose v2, uv (Python 3.13), Node.js >= 22.12 (images and CI use 24). See docs/runbooks/LOCAL_DEVELOPMENT.md.

SHELL := /bin/sh
COMPOSE ?= docker compose
# Optional CA bundle for builds behind a TLS-intercepting proxy, e.g. make build EXTRA_CA_FILE=/path/ca.crt
EXTRA_CA_FILE ?=
comma := ,
BUILD_SECRET = $(if $(EXTRA_CA_FILE),--secret id=extra_ca$(comma)src=$(EXTRA_CA_FILE),)

# Throw-away services for the backend test suite (tests/conftest.py defaults), bound to 127.0.0.1.
TEST_PG_CONTAINER := kbt-test-pg
TEST_REDIS_CONTAINER := kbt-test-redis
LOADTEST_PG_CONTAINER := kbt-loadtest-pg
LOADTEST_REDIS_CONTAINER := kbt-loadtest-redis

.PHONY: help secrets anthropic-key build up up-anthropic down ps logs worker-logs scheduler-logs reset audit-verify \
        backup restore-drill backup-storage storage-restore-drill \
        test-services test-services-down test test-backend test-idp test-frontend e2e loadtest loadtest-down \
        lint typecheck scan bundle-check secret-scan unicode-scan edge-check server-rehearsal check

help: ## list the targets
	@grep -E '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-20s %s\n", $$1, $$2}'

# ---------------------------------------------------------------- local stack
secrets: ## create missing local secrets in ./.secrets (never committed)
	@scripts/dev-secrets.sh

build: ## build the api, media sandbox, dev-idp, web and storage images
	docker build $(BUILD_SECRET) -t kbt-api:dev backend
	docker build $(BUILD_SECRET) --target sandbox -t kbt-media-sandbox:dev backend
	docker build $(BUILD_SECRET) -t kbt-dev-idp:dev tools/dev-idp
	docker build $(BUILD_SECRET) --build-arg API_INTERNAL_URL=http://api:8000 -t kbt-web:dev frontend
	docker build -t kbt-storage:dev infra/storage

up: secrets build ## start the whole stack and wait until it is healthy (http://localhost:3000)
	$(COMPOSE) up -d --no-build --wait --wait-timeout 240
	@$(COMPOSE) ps --format 'table {{.Service}}\t{{.Status}}\t{{.Ports}}'

anthropic-key: ## store an Anthropic API key for the local worker (prompted, not echoed)
	@scripts/anthropic-key.sh

up-anthropic: secrets build ## like up, but the worker plans with Claude (real API calls, real cost)
	@test -s .secrets/anthropic_api_key || { echo "no key: run make anthropic-key first" >&2; exit 1; }
	$(COMPOSE) -f docker-compose.yml -f docker-compose.anthropic.yml up -d --no-build --wait --wait-timeout 240
	@$(COMPOSE) ps --format 'table {{.Service}}\t{{.Status}}\t{{.Ports}}'

down: ## stop the stack (data is kept)
	$(COMPOSE) down

ps: ## show the services
	$(COMPOSE) ps -a

logs: ## follow the logs of all services
	$(COMPOSE) logs -f --tail=100

worker-logs: ## follow the agent worker's logs
	$(COMPOSE) logs -f --tail=100 worker

scheduler-logs: ## follow the logs of the scheduler of automations
	$(COMPOSE) logs -f --tail=100 scheduler

reset: ## DESTRUCTIVE (local only): stop the stack and delete every local volume (database, object storage)
	$(COMPOSE) down --volumes --remove-orphans

audit-verify: ## verify the audit hash chain of the local database
	$(COMPOSE) run --rm --no-deps migrate python -m app.cli audit-verify

backup: ## pg_dump of the local database into ./backups (personal data: never commit or share)
	@scripts/backup.sh

restore-drill: ## restore the newest backup into a scratch database, verify it, drop it
	@scripts/restore-drill.sh

backup-storage: ## archive the local object storage into ./backups (client media: never commit or share)
	@scripts/backup-storage.sh

storage-restore-drill: ## restore the newest storage archive into a throw-away volume and compare it with live
	@scripts/backup-storage.sh --drill

# ---------------------------------------------------------------- tests
test-services: ## start the throw-away PostgreSQL, Redis, storage, clamd and login server of the backend tests
	@docker inspect $(TEST_PG_CONTAINER) >/dev/null 2>&1 || docker run -d --name $(TEST_PG_CONTAINER) \
		-p 127.0.0.1:55432:5432 -e POSTGRES_PASSWORD=postgres --tmpfs /var/lib/postgresql postgres:18.7-alpine
	@docker inspect $(TEST_REDIS_CONTAINER) >/dev/null 2>&1 || docker run -d --name $(TEST_REDIS_CONTAINER) \
		-p 127.0.0.1:56379:6379 redis:8.12.2-alpine
	@docker start $(TEST_PG_CONTAINER) $(TEST_REDIS_CONTAINER) >/dev/null
	@until docker exec $(TEST_PG_CONTAINER) pg_isready -U postgres >/dev/null 2>&1; do sleep 1; done
	@echo "test services ready on 127.0.0.1:55432 (postgres) and 127.0.0.1:56379 (redis)"
	@EXTRA_CA_FILE="$(EXTRA_CA_FILE)" scripts/test-media-services.sh up
	@scripts/test-login-service.sh up

test-services-down: ## remove the backend test services
	-docker rm -f $(TEST_PG_CONTAINER) $(TEST_REDIS_CONTAINER)
	-scripts/test-media-services.sh down
	-scripts/test-login-service.sh down

test-backend: test-services ## backend unit + integration tests with branch coverage
	cd backend && uv run --frozen pytest --cov --cov-report=term --cov-fail-under=85

test-idp: ## dev identity provider tests
	cd tools/dev-idp && uv run --frozen pytest

test-frontend: ## frontend unit tests (Vitest)
	cd frontend && npm test

test: test-backend test-idp test-frontend ## all unit and integration tests

e2e: ## Playwright end-to-end tests against the running stack (make up first)
	cd frontend && npx playwright test

# PostgreSQL on a disk of its own (the image's volume), as a server has it: tmpfs would hide the cost of writing.
loadtest: ## load test: a year of data, ten times the peak, 10 minutes (not in CI; backend/loadtest/README.md)
	@docker inspect $(LOADTEST_PG_CONTAINER) >/dev/null 2>&1 || docker run -d --name $(LOADTEST_PG_CONTAINER) \
		-p 127.0.0.1:55442:5432 -e POSTGRES_PASSWORD=postgres --shm-size 256m postgres:18.7-alpine
	@docker inspect $(LOADTEST_REDIS_CONTAINER) >/dev/null 2>&1 || docker run -d --name $(LOADTEST_REDIS_CONTAINER) \
		-p 127.0.0.1:56389:6379 redis:8.12.2-alpine
	@docker start $(LOADTEST_PG_CONTAINER) $(LOADTEST_REDIS_CONTAINER) >/dev/null
	@until docker exec $(LOADTEST_PG_CONTAINER) pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; do sleep 1; done
	cd backend && $(foreach name,MINUTES DAYS ORDERS_PER_DAY KEEP_DATA,$(if $(LOADTEST_$(name)),LOADTEST_$(name)=$(LOADTEST_$(name)))) \
		uv run --frozen python -m loadtest.run

loadtest-down: ## remove the load test's containers and their data
	-docker rm -f -v $(LOADTEST_PG_CONTAINER) $(LOADTEST_REDIS_CONTAINER)

# ---------------------------------------------------------------- static checks
lint: ## ruff (backend, dev-idp) and eslint (frontend)
	cd backend && uv run --frozen ruff check app migrations tests loadtest && \
		uv run --frozen ruff format --check app migrations tests loadtest
	cd tools/dev-idp && uv run --frozen ruff check . && uv run --frozen ruff format --check .
	cd frontend && npm run lint

typecheck: ## mypy --strict (backend, dev-idp) and tsc (frontend)
	cd backend && uv run --frozen mypy
	cd tools/dev-idp && uv run --frozen mypy
	cd frontend && npm run typecheck

# pip-audit has one recorded exception: a Pillow advisory without a fixed release, unreachable here (ADR-018,
# 2026-12-22). backend/tests/unit/test_pillow_exposure.py guards it and fails once Pillow changes.
scan: ## bandit and dependency audits
	cd backend && uv run --frozen bandit -q -r app -c pyproject.toml
	cd backend && uv run --frozen pip-audit --strict --ignore-vuln GHSA-rr9w-vmjp-9cg9
	cd frontend && npm audit --omit=dev

# Canary values stand in for server-side secrets during the build; none may reach the output.
CANARIES := canary-oidc-client-secret-5d81c2,canary-db-password-93fa07,canary-audit-hmac-key-c7e260,canary-anthropic-api-key-48d1f3
bundle-check: ## build the frontend with canary secrets and prove none reaches the build output
	cd frontend && NEXT_TELEMETRY_DISABLED=1 OIDC_CLIENT_SECRET=canary-oidc-client-secret-5d81c2 \
		DATABASE_URL=postgresql://canary:canary-db-password-93fa07@db:5432/kbt \
		AUDIT_HMAC_KEYS=canary-audit-hmac-key-c7e260 ANTHROPIC_API_KEY=canary-anthropic-api-key-48d1f3 \
		npm run build && BUNDLE_CANARIES=$(CANARIES) npm run check:bundle

secret-scan: ## gitleaks over the full git history (install gitleaks >= 8.25 first)
	gitleaks git --redact --no-banner --config .gitleaks.toml .

unicode-scan: ## no invisible or bidi-override characters in source files ("Trojan Source")
	python3 scripts/check-hidden-unicode.py

edge-check: ## nginx -t on both edge configurations, offline, with the image the stacks run
	@mkdir -p .secrets
	@openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=edge-check -keyout /dev/null -out .secrets/edge-check-ca 2>/dev/null
	@for config in nginx.conf nginx.server.conf; do \
		docker run --rm --network none --tmpfs /tmp -v $(CURDIR)/infra/edge/$$config:/etc/nginx/nginx.conf:ro \
			-v $(CURDIR)/infra/edge/kbt-http.conf:/etc/nginx/kbt-http.conf:ro \
			-v $(CURDIR)/infra/edge/kbt-routes.conf:/etc/nginx/kbt-routes.conf:ro \
			-v $(CURDIR)/infra/edge/kbt-storage-proxy.conf:/etc/nginx/kbt-storage-proxy.conf:ro \
			-v $(CURDIR)/.secrets/edge-check-ca:/run/secrets/internal_ca:ro \
			nginx:1.30.9-alpine nginx -t || exit 1; \
	done

server-rehearsal: ## the server package in production mode on this machine: sign in, back up, lose everything, restore
	scripts/rehearse-server.sh

check: lint typecheck test scan bundle-check secret-scan unicode-scan edge-check ## everything CI runs except the end-to-end tests
