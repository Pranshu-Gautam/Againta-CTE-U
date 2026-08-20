# Convenience targets. Every target is a thin wrapper around a command you can
# also run directly -- see README.md for the raw equivalents (useful on Windows,
# where make is often unavailable).

.DEFAULT_GOAL := help
.PHONY: help install install-frontend check-scaffold test lint typecheck backend frontend up down

help:
	@echo "install          install backend package + dev tooling (editable)"
	@echo "install-frontend install frontend dependencies"
	@echo "check-scaffold   verify repository structure and documentation links"
	@echo "test             run the pytest suite"
	@echo "lint             run ruff"
	@echo "typecheck        run mypy"
	@echo "backend          run the FastAPI service"
	@echo "frontend         run the Next.js dev server"
	@echo "up / down        docker compose up --build / down"

install:
	python -m pip install -e "backend[dev]"

install-frontend:
	cd frontend && npm install

check-scaffold:
	python scripts/check_scaffold.py

test:
	python -m pytest

lint:
	python -m ruff check .

typecheck:
	python -m mypy

backend:
	cd backend && python -m uvicorn app.main:app --reload --port 8000

frontend:
	cd frontend && npm run dev

up:
	docker compose up --build

down:
	docker compose down
