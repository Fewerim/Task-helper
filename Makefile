COMPOSE ?= docker compose
LOCAL_UID ?= $(shell id -u)
LOCAL_GID ?= $(shell id -g)
export LOCAL_UID LOCAL_GID FILE TASKS_DIR

.PHONY: help setup check pdf pdf-ready test smoke
help:
	@echo 'make setup                         Build Docker image'
	@echo 'make check FILE=tasks/name.md       Validate one task (omit FILE for all)'
	@echo 'make pdf FILE=tasks/name.md         Export one approved task'
	@echo 'make pdf-ready                     Export approved tasks'
	@echo 'make test                          Run Python tests in Docker'
	@echo 'make smoke                         Validate and export test fixtures'
setup:
	mkdir -p tasks output
	$(COMPOSE) build task-helper
check:
	mkdir -p tasks output
	$(COMPOSE) run --rm task-helper check
pdf:
	mkdir -p tasks output
	$(COMPOSE) run --rm task-helper pdf
pdf-ready:
	mkdir -p tasks output
	$(COMPOSE) run --rm task-helper pdf-ready
test:
	$(COMPOSE) build tests
	$(COMPOSE) run --rm tests
smoke:
	sh tests/docker-smoke.sh
