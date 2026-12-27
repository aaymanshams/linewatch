# Everything runs in Docker. No API key is needed.
# To use a local Python instead: make venv, then for example: make test RUN=.venv/bin/python

COMPOSE = docker compose --profile app
RUN = $(COMPOSE) run --rm app python
TICKET ?= T001

.PHONY: up seed test eval dashboard jobs investigate lint venv down

up:            ## build and start all services, the dashboard and the daily jobs
	$(COMPOSE) up -d --build --wait postgres redpanda minio opensearch dashboard scheduler

seed:          ## generate the month of data and send it through the stream (about 2 minutes)
	$(RUN) -m linewatch.seed

test:          ## all tests; they use their own databases
	$(RUN) -m pytest -q

eval:          ## score the baseline and the mock investigator
	$(RUN) -m evals.run --provider baseline
	$(RUN) -m evals.run --provider mock

dashboard:     ## start the dashboard
	$(COMPOSE) up -d --build --wait dashboard
	@echo "Open http://localhost:8501"

investigate:   ## one ticket: make investigate TICKET=T012
	$(RUN) -m linewatch.agent $(TICKET)

jobs:          ## daily jobs now, then rewrite the knowledge base drafts
	$(RUN) -m linewatch.jobs.daily
	$(RUN) -m linewatch.jobs.patterns

lint:
	$(RUN) -m ruff check .
	$(RUN) -m ruff format --check .
	$(RUN) -m mypy

venv:
	python3 -m venv .venv
	.venv/bin/pip install -e ".[dev]"

down:          ## stop everything; the data stays in Docker volumes
	$(COMPOSE) down
