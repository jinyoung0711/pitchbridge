.PHONY: up demo airflow down test lint

CLI = docker compose run --rm cli python -m

up:
	docker compose up -d --build --wait

demo:
	$(CLI) pitchbridge.cli run --source wbc --pitcher 808971
	$(CLI) pitchbridge.cli run --source statcast --date 2026-09-02
	$(CLI) pitchbridge.cli enrich
	$(CLI) pitchbridge.demo

airflow:
	docker compose --profile airflow up -d --build --wait

down:
	docker compose --profile airflow down

test:
	uv run pytest

lint:
	uv run ruff check
	uv run ruff format --check
