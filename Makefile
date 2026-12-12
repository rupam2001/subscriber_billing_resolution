# Convenience only: `docker compose up -d` is all you need.
.PHONY: up down nuke ps logs psql smoke pipeline eval briefing mcp test

up:        ; docker compose up -d
down:      ; docker compose down
nuke:      ; docker compose down -v && rm -rf lakehouse/bronze lakehouse/silver lakehouse/gold lakehouse/_smoke data/*
ps:        ; docker compose ps
logs:      ; docker compose logs -f --tail=100
psql:      ; docker compose exec postgres psql -U warehouse -d warehouse
smoke:     ; docker compose exec airflow python -m spark_jobs.smoke
test:      ; docker compose exec api python -m pytest -q tests
