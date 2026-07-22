.PHONY: setup ingest dev test lint format validate-template smoke docker-build docker-up docker-down logs clean-outputs

setup:
	uv sync

ingest:
	uv run python scripts/ingest_knowledge.py

dev:
	uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

test:
	uv run pytest

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff format .
	uv run ruff check --fix .

validate-template:
	uv run python scripts/validate_template.py

smoke:
	uv run python scripts/smoke_test.py

docker-build:
	docker compose build

docker-up:
	docker compose up --build -d

docker-down:
	docker compose down

logs:
	docker compose logs -f

clean-outputs:
	rm -rf outputs/* data/compliance.db data/compliance.db-wal data/compliance.db-shm data/checkpoints.db
