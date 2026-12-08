.PHONY: up down logs psql reset test

up:
	docker compose up -d

down:
	docker compose down

logs:
	docker compose logs -f db

psql:
	docker exec -it local-postgres psql -U postgres -d mydb

reset:
	docker compose down -v && docker compose up -d

test:
	uv run pytest
	uv run ruff check .