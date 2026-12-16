.PHONY: up airflow down test lint

up:
	docker compose up -d --wait

airflow:
	docker compose --profile airflow up -d --build --wait

down:
	docker compose --profile airflow down

test:
	uv run pytest

lint:
	uv run ruff check
	uv run ruff format --check
