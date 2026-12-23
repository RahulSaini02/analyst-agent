.PHONY: up down logs psql reset test lint api review-ui app readonly-role adversarial results freeze langfuse-up langfuse-down langfuse-logs trace-smoke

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

# env -i: only data/langfuse/langfuse.env feeds the compose file. Compose lets shell variables
# beat the env file, so an exported DATABASE_URL (the app's database) would break Langfuse.
LANGFUSE = env -i PATH="$(PATH)" HOME="$(HOME)" $(if $(DOCKER_HOST),DOCKER_HOST="$(DOCKER_HOST)") \
	$(if $(DOCKER_CONTEXT),DOCKER_CONTEXT="$(DOCKER_CONTEXT)") \
	docker compose -p langfuse -f deploy/langfuse/docker-compose.yml --env-file data/langfuse/langfuse.env

langfuse-up:
	uv run python -m scripts.langfuse_env
	$(LANGFUSE) up -d langfuse-web langfuse-worker

langfuse-down:
	$(LANGFUSE) down

langfuse-logs:
	$(LANGFUSE) logs -f langfuse-web langfuse-worker

trace-smoke:
	uv run python -m scripts.trace_smoke
