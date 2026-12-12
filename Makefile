COMPOSE ?= docker compose
LOCAL_UID ?= $(shell id -u)
LOCAL_GID ?= $(shell id -g)
export LOCAL_UID LOCAL_GID FILE TASKS_DIR

.PHONY: help setup check test smoke
help:
	@echo 'make setup                         Build Docker image'
	@echo 'make check FILE=tasks/name.md       Validate one task (omit FILE for all)'
	@echo 'make test                          Run Python tests in Docker'
	@echo 'make smoke                         Validate test fixtures in Docker'
setup:
	mkdir -p tasks
	$(COMPOSE) build task-helper
check:
	mkdir -p tasks
	$(COMPOSE) run --rm task-helper check
test:
	$(COMPOSE) build tests
	$(COMPOSE) run --rm tests
smoke:
	sh tests/docker-smoke.sh
