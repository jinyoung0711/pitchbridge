.PHONY: up down test lint

up:
	docker compose up -d --wait

down:
	docker compose down

test:
	uv run pytest

lint:
	uv run ruff check
	uv run ruff format --check
