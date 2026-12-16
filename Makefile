.PHONY: install test eval eval-claude lint catalog dev-server worker chat chat-temporal

install:
	pip install -e ".[dev]"

test:
	pytest -q

eval:
	python -m evals.run

eval-claude:
	SHOPASSIST_BACKEND=claude python -m evals.run --backend claude

lint:
	ruff check src evals tests scripts

catalog:
	PYTHONPATH=src python scripts/build_catalog.py

dev-server:
	temporal server start-dev

worker:
	python -m shopassist.worker

chat:
	python -m shopassist.cli -v

chat-temporal:
	python -m shopassist.cli --temporal -v
