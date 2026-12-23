.PHONY: up down logs psql reset test lint api review-ui app readonly-role adversarial results freeze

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
	uv run ruff check . --fix

lint:
	uv run ruff check . --fix

api:
	uv run uvicorn apps.api.main:app --host 127.0.0.1 --port 8000

review-ui:
	uv run streamlit run apps/review_ui/app.py --server.address 127.0.0.1

app:
	uv run streamlit run apps/ui/app.py --server.address 127.0.0.1 --server.port 8501

readonly-role:
	uv run python -m scripts.setup_readonly_role

adversarial:
	uv run python -m scripts.run_adversarial

results:
	uv run python -m scripts.make_results

freeze:
	uv run python -m scripts.freeze
