# Convenience only: `docker compose up -d` is all you need.
.PHONY: up down nuke ps logs psql smoke pipeline eval calibrate baseline briefing mcp test

up:        ; docker compose up -d
down:      ; docker compose down
nuke:      ; docker compose down -v && rm -rf lakehouse/bronze lakehouse/silver lakehouse/gold lakehouse/_smoke data/*
ps:        ; docker compose ps
logs:      ; docker compose logs -f --tail=100
psql:      ; docker compose exec postgres psql -U warehouse -d warehouse
smoke:     ; docker compose exec airflow python -m spark_jobs.smoke
test:      ; docker compose exec api python -m pytest -q tests
# EVAL_SAMPLE=30 make eval → 30 golden cases end-to-end (stratified) + 5 injection + 5 refusal; 0 = everything
eval:      ; docker compose exec -e EVAL_SAMPLE=$${EVAL_SAMPLE:-30} airflow python -m pipelines.evaluate all
calibrate: ; docker compose exec airflow python -m pipelines.evaluate calibrate
baseline:  ; docker compose exec airflow python -m pipelines.evaluate baseline
# WEEK=2026-11-23 make briefing (default: last complete week) → output/briefings/<week>/*.docx + *.pptx, draft in audit.briefings
briefing:  ; docker compose exec -w /opt/project airflow python -m briefing.generate_briefing all $${WEEK:+--week $$WEEK}
