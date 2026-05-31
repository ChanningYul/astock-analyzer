COMPOSE_FILE := deploy/docker-compose.test.yml
COMPOSE_SINGLE := deploy/docker-compose.single.yml

.PHONY: test-up test-down test-logs test-seed test-single-up test-single-down install-docker

install-docker:
	./scripts/install-docker.sh

test-up:
	./scripts/test-env-up.sh

test-down:
	./scripts/test-env-down.sh

test-logs:
	@if docker info >/dev/null 2>&1; then \
		docker compose -f $(COMPOSE_FILE) logs -f; \
	else \
		sudo docker compose -f $(COMPOSE_FILE) logs -f; \
	fi

test-seed:
	./scripts/test-env-seed.sh

test-single-up:
	./scripts/test-env-single-up.sh

test-single-down:
	@if docker info >/dev/null 2>&1; then \
		docker compose -f $(COMPOSE_SINGLE) down; \
	else \
		sudo docker compose -f $(COMPOSE_SINGLE) down; \
	fi
